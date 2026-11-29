"""Canvas-metadata change prompts for quizzes (ADR 0076).

Mirrors ``apps.projects.sync_prompts`` (ADR 0075) with quiz semantics:
course metadata sync (``apps.lms.sync.sync_course_metadata``) calls
``record_assignment_changes`` after upserting each ``lms.Assignment``
row. For every synced field that maps to a quiz concern and actually
changed versus the previously stored provider values, one
``QuizSyncPrompt`` per ``(quiz, field)`` is kept pending until staff
accept or dismiss it.

Date prompts exist only while the quiz carries an override: an unset
``open_at``/``due_at`` already inherits the Canvas value, so a provider
change needs no decision. Accepting a date prompt clears the override —
the effective window tracks Canvas again. ``points_possible`` prompts
are warnings only: quiz points live on leaf questions validated at
publish (Phase 26), not on a quiz setting.

Remembering decisions: ``provider_value`` always holds the provider
value last surfaced or decided. A later sync re-opens a decided prompt
only when the provider value differs from that snapshot — answering
"no" (or "yes") is not re-asked until Canvas changes the field again.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any

from django.db import transaction
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.lms.adapter import ProviderAssignment
from apps.lms.models import Assignment
from apps.quizzes import services as quiz_services
from apps.quizzes.models import Quiz, QuizSyncPrompt
from config.exceptions import ConflictError

# Assignment attribute -> (prompt field, provider attribute carrying the
# new value). ``name``/``published`` intentionally absent: the quiz
# display name derives from the assignment row (auto-updates), and
# published state has no quiz setting.
_FIELD_MAP = {
    "unlock_at": (QuizSyncPrompt.Field.OPEN_AT, "unlock_at"),
    "due_at": (QuizSyncPrompt.Field.DUE_AT, "due_at"),
    "points_possible": (QuizSyncPrompt.Field.POINTS_POSSIBLE, "points_possible"),
}

_DATE_FIELDS = {QuizSyncPrompt.Field.OPEN_AT, QuizSyncPrompt.Field.DUE_AT}


def _encode(field: str, value: Any) -> Any:
    """JSON-safe snapshot of a value for prompt ``field``."""
    if value is None:
        return None
    if field in _DATE_FIELDS:
        if not isinstance(value, datetime):
            raise ValueError(f"Expected datetime for {field}, got {type(value).__name__}.")
        return value.isoformat()
    if isinstance(value, Decimal):
        # DecimalField stores two places; normalize so provider and stored
        # snapshots compare equal ("10" -> "10.00").
        return str(value.quantize(Decimal("0.01")))
    return value


def provider_value_for(field: str, provider_assignment: ProviderAssignment) -> Any:
    """Encoded current provider value for a prompt ``field``."""
    prompt_field, provider_attr = _FIELD_MAP[field]
    return _encode(prompt_field, getattr(provider_assignment, provider_attr))


def quiz_value_for(quiz: Quiz, field: str) -> Any:
    """Encoded quiz-side value shown next to the provider value.

    Date prompts only exist while an override is set, so the quiz-side
    value is always the override; ``points_possible`` has no quiz
    setting (points live on leaf questions).
    """
    if field == QuizSyncPrompt.Field.OPEN_AT:
        return _encode(field, quiz.open_at)
    if field == QuizSyncPrompt.Field.DUE_AT:
        return _encode(field, quiz.due_at)
    return None


def _override_set(quiz: Quiz, field: str) -> bool:
    """Whether a date prompt is meaningful for this quiz right now."""
    if field == QuizSyncPrompt.Field.OPEN_AT:
        return quiz.open_at is not None
    if field == QuizSyncPrompt.Field.DUE_AT:
        return quiz.due_at is not None
    return True


def record_assignment_changes(
    *,
    assignment: Assignment,
    provider_assignment: ProviderAssignment,
    changed_fields: dict[str, Any],
) -> None:
    """Upsert pending sync prompts for changed provider fields.

    ``changed_fields`` maps ``Assignment`` attribute names
    (``unlock_at``/``due_at``/``points_possible``) to the value the row
    held *before* this sync — i.e. the previous provider value, kept as
    prompt context. Only pre-existing assignments produce prompts; the
    caller passes an empty mapping for newly created rows. Assignments
    without a linked ``Quiz`` produce nothing.
    """
    try:
        quiz = assignment.quiz
    except Quiz.DoesNotExist:
        return
    for attr, previous_value in sorted(changed_fields.items()):
        mapping = _FIELD_MAP.get(attr)
        if mapping is None:
            continue
        prompt_field, _provider_attr = mapping
        if not _override_set(quiz, prompt_field):
            # No override: the effective window already tracks Canvas,
            # so there is no decision to surface.
            continue
        new_value = provider_value_for(attr, provider_assignment)
        prompt, created = QuizSyncPrompt.objects.get_or_create(
            quiz=quiz,
            field=prompt_field,
            defaults={
                "provider_value": new_value,
                "previous_provider_value": _encode(prompt_field, previous_value),
            },
        )
        if created:
            continue
        # Re-open only when the provider value moved again since the last
        # surfaced/decided snapshot; an unchanged value keeps the recorded
        # decision (dismissed/accepted stay closed). The provider_value
        # predicate guards against a concurrent resolve flipping the row
        # between our read and this write.
        if prompt.provider_value == new_value:
            continue
        QuizSyncPrompt.objects.filter(pk=prompt.pk, provider_value=prompt.provider_value).update(
            previous_provider_value=prompt.provider_value,
            provider_value=new_value,
            status=QuizSyncPrompt.Status.PENDING,
            decided_by=None,
            decided_at=None,
        )


def resolve_sync_prompt(
    *, prompt: QuizSyncPrompt, action: str, actor: User | None
) -> QuizSyncPrompt:
    """Apply or dismiss a pending prompt.

    ``accept`` clears the quiz's schedule override so the effective
    window matches Canvas again — only valid for ``open_at``/``due_at``;
    ``points_possible`` prompts are warnings with no quiz setting to
    update. ``dismiss`` records that staff saw the change and chose to
    keep the override; either decision is remembered against the
    snapshotted provider value (ADR 0076).
    """
    if action not in ("accept", "dismiss"):
        raise exceptions.ValidationError({"action": "Must be 'accept' or 'dismiss'."})
    with transaction.atomic():
        locked = QuizSyncPrompt.objects.select_for_update().get(pk=prompt.pk)
        if locked.status != QuizSyncPrompt.Status.PENDING:
            raise ConflictError("This change was already resolved.")
        if action == "accept":
            if locked.field == QuizSyncPrompt.Field.POINTS_POSSIBLE:
                raise exceptions.ValidationError(
                    {"action": "Points changes cannot be applied automatically."}
                )
            if locked.field == QuizSyncPrompt.Field.OPEN_AT:
                quiz_services.update_quiz(quiz=locked.quiz, open_at=None, open_at_set=True)
            else:
                quiz_services.update_quiz(quiz=locked.quiz, due_at=None, due_at_set=True)
            locked.status = QuizSyncPrompt.Status.ACCEPTED
        else:
            locked.status = QuizSyncPrompt.Status.DISMISSED
        locked.decided_by = actor
        locked.decided_at = timezone.now()
        locked.save(update_fields=["status", "decided_by", "decided_at", "updated_at"])
    return locked


def pending_prompts_for_course(course_id: int) -> list[dict[str, Any]]:
    """API document rows for a course's pending sync prompts."""
    prompts = (
        QuizSyncPrompt.objects.filter(
            quiz__course_id=course_id, status=QuizSyncPrompt.Status.PENDING
        )
        .select_related("quiz__assignment", "decided_by")
        .order_by("id")
    )
    return [prompt_document(p) for p in prompts]


def prompt_document(prompt: QuizSyncPrompt) -> dict[str, Any]:
    quiz = prompt.quiz
    field = prompt.field
    return {
        "id": prompt.id,
        "quiz_id": quiz.id,
        "assignment_id": quiz.assignment_id,
        "assignment_name": quiz.assignment.name,
        "field": field,
        "provider_value": prompt.provider_value,
        "previous_provider_value": prompt.previous_provider_value,
        "quiz_value": quiz_value_for(quiz, field),
        "created_at": prompt.created_at.isoformat(),
    }
