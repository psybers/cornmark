"""Canvas-metadata change prompts for code projects (ADR 0075).

Course metadata sync (``apps.lms.sync.sync_course_metadata``) calls
``record_assignment_changes`` after upserting each ``lms.Assignment`` row.
For every synced field that maps to a code-project concern and actually
changed versus the previously stored provider values, one
``ProjectSyncPrompt`` per ``(project, field)`` is kept pending until staff
accept or dismiss it.

Remembering decisions: ``provider_value`` always holds the provider value
last surfaced or decided. A later sync re-opens a decided prompt only when
the provider value differs from that snapshot — answering "no" (or "yes")
is not re-asked until Canvas changes the field again.

Only assignments with a linked ``CodeProject`` produce prompts; exam-mapped
assignments have no project settings to update.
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
from apps.projects import services as project_services
from apps.projects.models import CodeProject, ProjectSyncPrompt
from config.exceptions import ConflictError

# Assignment attribute -> (prompt field, provider attribute carrying the
# new value). ``name``/``published`` intentionally absent: the project
# display name derives from the assignment row (auto-updates), and
# published state has no project setting.
_FIELD_MAP = {
    "unlock_at": (ProjectSyncPrompt.Field.OPEN_AT, "unlock_at"),
    "due_at": (ProjectSyncPrompt.Field.DUE_AT, "due_at"),
    "points_possible": (ProjectSyncPrompt.Field.POINTS_POSSIBLE, "points_possible"),
}

_DATE_FIELDS = {ProjectSyncPrompt.Field.OPEN_AT, ProjectSyncPrompt.Field.DUE_AT}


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


def _decode_datetime(raw: Any) -> datetime | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError(f"Expected ISO datetime string, got {type(raw).__name__}.")
    return datetime.fromisoformat(raw)


def provider_value_for(field: str, provider_assignment: ProviderAssignment) -> Any:
    """Encoded current provider value for a prompt ``field``."""
    prompt_field, provider_attr = _FIELD_MAP[field]
    return _encode(prompt_field, getattr(provider_assignment, provider_attr))


def project_value_for(project: CodeProject, field: str) -> Any:
    """Encoded project-side value shown next to the provider value."""
    if field == ProjectSyncPrompt.Field.OPEN_AT:
        return _encode(field, project.open_at)
    if field == ProjectSyncPrompt.Field.DUE_AT:
        return _encode(field, project.due_at)
    # points_possible has no project setting; the Canvas maximum lives on
    # the assignment and already reflects the new provider value.
    return None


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
    caller passes an empty mapping for newly created rows.
    """
    try:
        project = assignment.code_project
    except CodeProject.DoesNotExist:
        return
    for attr, previous_value in sorted(changed_fields.items()):
        mapping = _FIELD_MAP.get(attr)
        if mapping is None:
            continue
        prompt_field, _provider_attr = mapping
        new_value = provider_value_for(attr, provider_assignment)
        prompt, created = ProjectSyncPrompt.objects.get_or_create(
            project=project,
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
        ProjectSyncPrompt.objects.filter(pk=prompt.pk, provider_value=prompt.provider_value).update(
            previous_provider_value=prompt.provider_value,
            provider_value=new_value,
            status=ProjectSyncPrompt.Status.PENDING,
            decided_by=None,
            decided_at=None,
        )


def resolve_sync_prompt(
    *, prompt: ProjectSyncPrompt, action: str, actor: User | None
) -> ProjectSyncPrompt:
    """Apply or dismiss a pending prompt.

    ``accept`` copies the provider value onto the project setting — only
    valid for ``open_at``/``due_at``; ``points_possible`` prompts are
    warnings with no project setting to update. ``dismiss`` records that
    staff saw the change and chose not to match it; either decision is
    remembered against the snapshotted provider value (ADR 0075).
    """
    if action not in ("accept", "dismiss"):
        raise exceptions.ValidationError({"action": "Must be 'accept' or 'dismiss'."})
    with transaction.atomic():
        locked = ProjectSyncPrompt.objects.select_for_update().get(pk=prompt.pk)
        if locked.status != ProjectSyncPrompt.Status.PENDING:
            raise ConflictError("This change was already resolved.")
        if action == "accept":
            if locked.field == ProjectSyncPrompt.Field.POINTS_POSSIBLE:
                raise exceptions.ValidationError(
                    {"action": "Points changes cannot be applied automatically."}
                )
            if locked.field == ProjectSyncPrompt.Field.OPEN_AT:
                project_services.update_project(
                    project=locked.project,
                    open_at=_decode_datetime(locked.provider_value),
                    open_at_set=True,
                )
            else:
                project_services.update_project(
                    project=locked.project,
                    due_at=_decode_datetime(locked.provider_value),
                    due_at_set=True,
                )
            locked.status = ProjectSyncPrompt.Status.ACCEPTED
        else:
            locked.status = ProjectSyncPrompt.Status.DISMISSED
        locked.decided_by = actor
        locked.decided_at = timezone.now()
        locked.save(update_fields=["status", "decided_by", "decided_at", "updated_at"])
    return locked


def pending_prompts_for_course(course_id: int) -> list[dict[str, Any]]:
    """API document rows for a course's pending sync prompts."""
    prompts = (
        ProjectSyncPrompt.objects.filter(
            project__course_id=course_id, status=ProjectSyncPrompt.Status.PENDING
        )
        .select_related("project__assignment", "decided_by")
        .order_by("id")
    )
    return [prompt_document(p) for p in prompts]


def prompt_document(prompt: ProjectSyncPrompt) -> dict[str, Any]:
    project = prompt.project
    field = prompt.field
    return {
        "id": prompt.id,
        "project_id": project.id,
        "assignment_id": project.assignment_id,
        "assignment_name": project.assignment.name,
        "field": field,
        "provider_value": prompt.provider_value,
        "previous_provider_value": prompt.previous_provider_value,
        "project_value": project_value_for(project, field),
        "created_at": prompt.created_at.isoformat(),
    }
