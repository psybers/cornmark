"""Authoritative leaf-score computation and transactional saves.

P06-01 owns the pure scoring math used by the score-preview API;
P06-02 adds the transactional result-save path: one current
``GradingResult`` per (submission version, question), optimistic
``expected_revision`` checks, atomic input/score/audit writes,
graded-on-save results, and the first-save ``grading_started_at``
configuration lock (ADR 0029). All inputs are bounded to two decimal
places and rejected rather than rounded; calculated values quantize
half-up to two decimals (PLAN.md §3 invariants 2-8).
"""

import csv
import io
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from fractions import Fraction
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import Count, F, Prefetch
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assignments.models import OutlinePublication, Question, RubricEntry
from apps.assignments.services import leaf_questions_in_outline_order
from apps.courses import regrade_windows
from apps.courses.models import CourseMember
from apps.courses.name_sorting import display_name_sort_key, display_name_table_label
from apps.exams import services as exam_services
from apps.grading.models import (
    ExamGradeRelease,
    ExportBatch,
    ExportItem,
    GradingClaim,
    GradingResult,
    GradingResultEntry,
    GradingResultItem,
    ReviewApproval,
    SavedComment,
    SavedCommentUsage,
)
from apps.lms.assignment_points import MAX_POINTS, POINT_QUANTUM
from apps.lms.models import (
    Assignment,
    Enrollment,
    Student,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)
from apps.pdfassignments import services as pdf_services
from apps.penalties import services as penalties_services
from config.exceptions import ConflictError

if TYPE_CHECKING:
    from apps.pdfassignments.models import PdfAssignment, PdfAssignmentGradeRelease

ZERO = Decimal("0")

logger = logging.getLogger(__name__)


def _mark_grouping_stale(assignment: Assignment, reason: str) -> None:
    """Best-effort staleness flag for answer-grouping runs (P12-01).

    Active-version/submission-state changes alter the answer universe
    grouping runs pinned; marking must never fail the grading mutation.
    """
    try:
        from apps.grouping import services as grouping_services

        grouping_services.mark_stale_for_assignment(assignment, reason=reason)
    except Exception:
        logger.exception("Grouping staleness marking failed for assignment %s", assignment.pk)


# Sentinel distinguishing "field absent from the PATCH" from an explicit
# null/empty value (e.g. clearing ``manual_score`` back to the base).
_UNSET: Any = object()


@dataclass(frozen=True)
class ScoreComputation:
    """Result of ``compute_score``; ``score`` is already clamped/rounded."""

    score: Decimal
    scoring_mode: str
    base: Decimal
    items_total: Decimal
    adjustment: Decimal
    max_points: Decimal
    selected_item_ids: tuple[int, ...]


def _decimal_input(value: Any, field_name: str, *, quantum: Decimal = POINT_QUANTUM) -> Decimal:
    """Validate a numeric input: decimal, finite, bounded decimal places."""
    if isinstance(value, (bool, float)):
        raise exceptions.ValidationError(
            {field_name: "Score inputs must be decimal strings or integers."}
        )
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, str):
        try:
            dec = Decimal(value.strip())
        except InvalidOperation:
            raise exceptions.ValidationError({field_name: "Must be a decimal number."}) from None
    else:
        raise exceptions.ValidationError({field_name: "Must be a decimal number."})
    if not dec.is_finite():
        raise exceptions.ValidationError({field_name: "Must be a finite decimal number."})
    if abs(dec) > MAX_POINTS:
        raise exceptions.ValidationError({field_name: "Value exceeds the supported maximum."})
    if dec != dec.quantize(quantum):
        exponent = quantum.as_tuple().exponent
        places = -exponent if isinstance(exponent, int) else 0
        raise exceptions.ValidationError(
            {field_name: f"Value allows at most {places} decimal places."}
        )
    return dec.quantize(quantum)


def _round_score(value: Decimal) -> Decimal:
    """Calculated-value rounding policy: half-up to two decimals."""
    return value.quantize(POINT_QUANTUM, rounding=ROUND_HALF_UP)


def _check_bounds(value: Decimal, question: Question, field_name: str) -> None:
    """Manual-score bound check against the leaf's configured policies."""
    assert question.points is not None  # caller guarantees a pointed leaf
    if value < ZERO and not question.allow_negative:
        raise exceptions.ValidationError(
            {field_name: "Negative scores require the leaf's allow-negative policy."}
        )
    if value > question.points and not question.allow_over_max:
        raise exceptions.ValidationError(
            {field_name: "Score exceeds the leaf maximum; enable allow-over-max."}
        )


def _resolve_items(question: Question, selected_item_ids: Iterable[int]) -> list[RubricEntry]:
    """Resolve selected ids to this leaf's item-kind rubric entries.

    Ids that are unknown, belong to another question, or name a group
    are all rejected — groups organize but never score (invariant 4).
    """
    requested = list(dict.fromkeys(selected_item_ids))
    if not requested:
        return []
    entries = {
        entry.pk: entry for entry in RubricEntry.objects.filter(question=question, pk__in=requested)
    }
    unknown = [item_id for item_id in requested if item_id not in entries]
    if unknown:
        raise exceptions.ValidationError(
            {"selected_item_ids": "Unknown rubric item ids for this question."}
        )
    non_items = [item_id for item_id in requested if entries[item_id].kind != RubricEntry.Kind.ITEM]
    if non_items:
        raise exceptions.ValidationError(
            {"selected_item_ids": "Only rubric items can be selected; groups do not score."}
        )
    return [entries[item_id] for item_id in requested]


def compute_score(
    question: Question,
    *,
    selected_item_ids: Iterable[int] = (),
    manual_score: Any = None,
    adjustment: Any = None,
) -> ScoreComputation:
    """Compute the authoritative score for one leaf question.

    Score = mode base (0 additive / leaf maximum deductive / manual base
    or override) + selected item values + signed adjustment, then
    clamped to ``[0, leaf maximum]`` unless the leaf's
    ``allow_negative``/``allow_over_max`` policies relax a bound
    (invariant 6). Raises ``ValidationError`` on non-leaf questions,
    unpointed leaves, unknown/foreign/group selections, mode-incompatible
    inputs, and malformed decimals.
    """
    if question.children.exists():
        raise exceptions.ValidationError({"question": "Only leaf questions can be scored."})
    max_points = question.points
    if max_points is None:
        raise exceptions.ValidationError({"question": "Leaf question has no maximum points."})
    max_points = max_points.quantize(POINT_QUANTUM)

    adj = ZERO if adjustment is None else _decimal_input(adjustment, "adjustment")

    mode = question.scoring_mode
    chosen: tuple[int, ...] = ()
    if mode == "manual":
        if selected_item_ids:
            raise exceptions.ValidationError(
                {"selected_item_ids": "Manual-scored questions do not use rubric items."}
            )
        if manual_score is None:
            if question.manual_base is None:
                raise exceptions.ValidationError(
                    {"manual_score": "Leaf is not configured for manual scoring."}
                )
            base = question.manual_base
        else:
            base = _decimal_input(manual_score, "manual_score")
        _check_bounds(base, question, "manual_score")
        items_total = ZERO
    elif mode in ("additive", "deductive"):
        if manual_score is not None:
            raise exceptions.ValidationError(
                {"manual_score": "Manual scores apply only to manual-scored questions."}
            )
        items = _resolve_items(question, selected_item_ids)
        # Defensive sign/mode check: rubric config enforces this at write
        # time, but scoring must not trust stored rows blindly.
        for entry in items:
            points = entry.points
            if points is None:
                raise exceptions.ValidationError(
                    {"selected_item_ids": "Rubric item is missing points."}
                )
            if mode == "additive" and points < ZERO:
                raise exceptions.ValidationError(
                    {"selected_item_ids": "Additive rubrics only award nonnegative points."}
                )
            if mode == "deductive" and points > ZERO:
                raise exceptions.ValidationError(
                    {"selected_item_ids": "Deductive rubrics only carry nonpositive penalties."}
                )
        chosen = tuple(entry.pk for entry in items)
        items_total = sum((entry.points or ZERO for entry in items), ZERO)
        base = ZERO if mode == "additive" else max_points
    else:
        raise exceptions.ValidationError({"question": "Unknown scoring mode."})

    score = _round_score(base + items_total + adj)
    if score < ZERO and not question.allow_negative:
        score = ZERO
    if score > max_points and not question.allow_over_max:
        score = max_points
    return ScoreComputation(
        score=score,
        scoring_mode=mode,
        base=base,
        items_total=items_total,
        adjustment=adj,
        max_points=max_points,
        selected_item_ids=chosen,
    )


# --- time-limited soft grading claims ----------------------------------------


GRADING_CLAIM_TTL = timedelta(minutes=5)


def _question_has_ungraded_work(*, assignment: Assignment, question: Question) -> bool:
    """Whether any gradable active version still lacks a graded result for ``question``."""
    submissions = list(
        Submission.objects.filter(assignment=assignment).prefetch_related(
            _submission_versions_prefetch()
        )
    )
    pairs = _gradable_versions(submissions)
    if not pairs:
        return False
    version_ids = [version.pk for _submission, version in pairs]
    graded_version_ids = set(
        GradingResult.objects.filter(
            version_id__in=version_ids,
            question=question,
            status=GradingResult.Status.GRADED,
        ).values_list("version_id", flat=True)
    )
    for _submission, version in pairs:
        applicable = _exam_version_applicable_ids(version)
        if applicable is not None and question.pk not in applicable:
            continue
        if version.pk not in graded_version_ids:
            return True
    return False


def _release_claims_if_question_complete(*, assignment: Assignment, question: Question) -> None:
    """Discard advisory claims once no applicable answer for ``question`` remains ungraded."""
    claims = GradingClaim.objects.filter(
        version__submission__assignment=assignment,
        question=question,
    )
    if not claims.exists():
        return
    if _question_has_ungraded_work(assignment=assignment, question=question):
        return
    claims.delete()


# --- transactional result saves (P06-02) ------------------------------------


def _result_snapshot(result: GradingResult) -> dict[str, Any]:
    """Audit snapshot of a result's mutable state (decimal strings)."""
    return {
        "revision": result.revision,
        "status": result.status,
        "score": (str(result.score.quantize(POINT_QUANTUM)) if result.score is not None else None),
        "manual_score": (str(result.manual_score) if result.manual_score is not None else None),
        "adjustment": str(result.adjustment.quantize(POINT_QUANTUM)),
        "comment": result.comment,
        "selected_item_ids": sorted(result.selected_items.values_list("pk", flat=True)),
    }


def _coerce_item_ids(value: Any) -> list[int]:
    if not isinstance(value, (list, tuple)):
        raise exceptions.ValidationError(
            {"selected_item_ids": "Must be a list of rubric item ids."}
        )
    ids: list[int] = []
    for item_id in value:
        if isinstance(item_id, bool) or not isinstance(item_id, int):
            raise exceptions.ValidationError(
                {"selected_item_ids": "Rubric item ids must be integers."}
            )
        ids.append(item_id)
    return ids


def _save_result(
    *,
    version: SubmissionVersion,
    question: Question,
    actor: User,
    expected_revision: int,
    create: bool,
    result: GradingResult | None = None,
    selected_item_ids: Any = _UNSET,
    manual_score: Any = _UNSET,
    adjustment: Any = _UNSET,
    comment: Any = _UNSET,
    skip_if_unchanged: bool = False,
) -> GradingResult:
    """Shared transactional save for create and update paths.

    Everything runs under the assignment row lock — the same lock every
    outline/rubric mutation and ``publish_outline`` take — so a first
    grading save cannot interleave with a configuration change, and the
    ``grading_started_at`` marker is set atomically with the first
    persisted result (ADR 0029). The score is always recomputed
    server-side; clients never supply one. Inputs, computed score,
    status, grader metadata, and the append-only audit entry commit
    together or not at all.
    """
    with transaction.atomic():
        assignment = Assignment.objects.select_for_update().get(pk=question.assignment_id)
        if OutlinePublication.objects.filter(assignment=assignment).first() is None:
            raise ConflictError("Publish grading setup before saving grading results.")
        # Lock the version and submission rows before the eligibility
        # check so acknowledgment/exclusion (which lock the submission
        # row) cannot commit between the check and this save. Lock order
        # is assignment -> version -> submission; exclusion paths never
        # take the assignment lock, so no cycle is possible.
        version = SubmissionVersion.objects.select_for_update().get(pk=version.pk)
        submission = Submission.objects.select_for_update().get(pk=version.submission_id)
        if submission.assignment_id != assignment.pk or question.assignment_id != assignment.pk:
            raise exceptions.ValidationError(
                {"detail": "Submission version and question must belong to this assignment."}
            )
        ineligibility = _version_ineligibility(version, submission)
        if ineligibility is not None:
            raise ConflictError(ineligibility)
        applicable = _exam_version_applicable_ids(version)
        if applicable is not None and question.pk not in applicable:
            raise exceptions.ValidationError(
                {"question": "This question is not on the student's exam version."}
            )

        if create:
            if expected_revision != 0:
                raise exceptions.ValidationError(
                    {"expected_revision": "New results require expected_revision 0."}
                )
            existing = GradingResult.objects.filter(version=version, question=question).first()
            if existing is not None:
                raise ConflictError(
                    "A grading result already exists for this question; reload and update it.",
                    payload={"result": result_document(existing)},
                )
            assert result is None
            result = GradingResult(version=version, question=question)
        else:
            assert result is not None
            result = GradingResult.objects.select_for_update().get(pk=result.pk)
            if result.revision != expected_revision:
                # PLAN.md: stale writes return the current authorized
                # result/revision so the client can compare or reapply.
                raise ConflictError(
                    f"Result revision {result.revision} does not match "
                    f"expected_revision {expected_revision}; reload and retry.",
                    payload={"result": result_document(result)},
                )

        # Resolve effective inputs: absent PATCH fields keep stored values.
        if selected_item_ids is _UNSET:
            eff_item_ids = (
                _coerce_item_ids(list(result.selected_items.values_list("pk", flat=True)))
                if not create
                else []
            )
        else:
            eff_item_ids = _coerce_item_ids(selected_item_ids)
        eff_manual = result.manual_score if manual_score is _UNSET and not create else manual_score
        if manual_score is _UNSET and create:
            eff_manual = None
        eff_adjustment = result.adjustment if adjustment is _UNSET and not create else adjustment
        if adjustment is _UNSET and create:
            eff_adjustment = ZERO
        eff_comment = result.comment if comment is _UNSET and not create else comment
        if comment is _UNSET and create:
            eff_comment = ""
        if not isinstance(eff_comment, str):
            raise exceptions.ValidationError({"comment": "Comment must be text."})

        computation = compute_score(
            question,
            selected_item_ids=eff_item_ids,
            manual_score=eff_manual,
            adjustment=eff_adjustment,
        )
        normalized_manual = (
            _decimal_input(eff_manual, "manual_score") if eff_manual is not None else None
        )
        normalized_adjustment = (
            ZERO if eff_adjustment is None else _decimal_input(eff_adjustment, "adjustment")
        )
        if (
            skip_if_unchanged
            and not create
            and result.status == GradingResult.Status.GRADED
            and result.score == computation.score
            and result.manual_score == normalized_manual
            and result.adjustment == normalized_adjustment
            and result.comment == eff_comment
            and sorted(result.selected_items.values_list("pk", flat=True))
            == sorted(computation.selected_item_ids)
        ):
            return result

        before = None if create else _result_snapshot(result)
        # Every persisted result is graded: there is no draft state
        # (PLAN.md invariant 7). graded_at records the first save.
        result.status = GradingResult.Status.GRADED
        result.manual_score = normalized_manual
        result.adjustment = normalized_adjustment
        result.comment = eff_comment
        result.score = computation.score
        result.revision += 1
        result.last_grader = actor
        if create:
            result.first_grader = actor
        if result.graded_at is None:
            result.graded_at = timezone.now()
        result.save()

        # Rewrite the selection from the authoritative computation so
        # stored links always match the ids that produced the score.
        GradingResultItem.objects.filter(result=result).delete()
        GradingResultItem.objects.bulk_create(
            [
                GradingResultItem(result=result, entry_id=entry_id)
                for entry_id in computation.selected_item_ids
            ]
        )
        GradingResultEntry.objects.create(
            result=result,
            actor=actor,
            revision=result.revision,
            before=before,
            after=_result_snapshot(result),
        )
        if create or before is None or before["status"] != GradingResult.Status.GRADED:
            _release_claims_if_question_complete(assignment=assignment, question=question)

        # Every persisted score change bumps the assignment's results
        # revision — Phase 9 review acknowledgment binds to it (P06-04).
        update_fields = ["grading_revision"]
        assignment.grading_revision += 1
        if assignment.grading_started_at is None:
            assignment.grading_started_at = timezone.now()
            update_fields.append("grading_started_at")
        assignment.save(update_fields=update_fields)

        # Record comment reuse (P07-02): a non-empty saved comment becomes
        # a course+question+author suggestion. usage_count tracks distinct
        # submission versions via SavedCommentUsage — re-saving the same
        # comment on the same version is not a new use.
        if eff_comment.strip():
            saved, created = SavedComment.objects.get_or_create(
                course=assignment.course,
                question=question,
                author=actor,
                text=eff_comment,
                defaults={"usage_count": 1, "last_used_at": timezone.now()},
            )
            if not created:
                _, new_use = SavedCommentUsage.objects.get_or_create(
                    comment=saved, version_id=result.version_id
                )
                if new_use:
                    saved.usage_count += 1
                saved.last_used_at = timezone.now()
                saved.save(update_fields=["usage_count", "last_used_at"])
            else:
                SavedCommentUsage.objects.get_or_create(comment=saved, version_id=result.version_id)
        return result


def create_result(
    *,
    version: SubmissionVersion,
    question: Question,
    actor: User,
    expected_revision: int = 0,
    selected_item_ids: Iterable[int] = (),
    manual_score: Any = None,
    adjustment: Any = None,
    comment: str = "",
) -> GradingResult:
    """Create the current result for (version, question); 409 if present."""
    return _save_result(
        version=version,
        question=question,
        actor=actor,
        expected_revision=expected_revision,
        create=True,
        selected_item_ids=list(selected_item_ids),
        manual_score=manual_score,
        adjustment=adjustment,
        comment=comment,
    )


def update_result(
    *,
    result: GradingResult,
    actor: User,
    expected_revision: int,
    selected_item_ids: Any = _UNSET,
    manual_score: Any = _UNSET,
    adjustment: Any = _UNSET,
    comment: Any = _UNSET,
    skip_if_unchanged: bool = False,
) -> GradingResult:
    """Update a result under expected-revision CAS; 409 on stale revision.

    With ``skip_if_unchanged``, an update whose effective inputs and
    computed score exactly match the locked current row returns that row
    without incrementing its revision or appending a no-op audit entry.
    Eligibility and CAS checks still run first.
    """
    return _save_result(
        version=result.version,
        question=result.question,
        actor=actor,
        expected_revision=expected_revision,
        create=False,
        result=result,
        selected_item_ids=selected_item_ids,
        manual_score=manual_score,
        adjustment=adjustment,
        comment=comment,
        skip_if_unchanged=skip_if_unchanged,
    )


def result_document(result: GradingResult) -> dict[str, Any]:
    """API document for a result; decimals serialize as strings."""
    question = result.question
    return {
        "id": result.pk,
        "submission_version_id": result.version_id,
        "question_id": result.question_id,
        "status": result.status,
        "score": str(result.score.quantize(POINT_QUANTUM)),
        "max_points": (
            str(question.points.quantize(POINT_QUANTUM)) if question.points is not None else None
        ),
        "selected_item_ids": sorted(result.selected_items.values_list("pk", flat=True)),
        "manual_score": (str(result.manual_score) if result.manual_score is not None else None),
        "adjustment": str(result.adjustment.quantize(POINT_QUANTUM)),
        "comment": result.comment,
        "revision": result.revision,
        "first_grader_email": (result.first_grader.email if result.first_grader else None),
        "last_grader_email": (result.last_grader.email if result.last_grader else None),
        "graded_at": result.graded_at.isoformat() if result.graded_at else None,
        "created_at": result.created_at.isoformat(),
        "updated_at": result.updated_at.isoformat(),
    }


def result_history(result: GradingResult) -> list[dict[str, Any]]:
    """Append-only audit entries for one result, oldest first (P08-03).

    Authorized read for course members via the owning API view; entries
    are never mutated, so this is a straight ordered read.
    """
    return [
        {
            "id": entry.pk,
            "revision": entry.revision,
            "actor_email": entry.actor.email if entry.actor else None,
            "created_at": entry.created_at.isoformat(),
            "before": entry.before,
            "after": entry.after,
        }
        for entry in result.entries.select_related("actor").order_by("id")
    ]


# --- submission-version eligibility, acknowledgment, exclusion (P06-03) -----


def _non_superseded_versions(submission: Submission) -> list[SubmissionVersion]:
    if "versions" in getattr(submission, "_prefetched_objects_cache", {}):
        versions = [version for version in submission.versions.all() if not version.superseded]
        versions.sort(key=lambda version: (version.attempt, version.pk), reverse=True)
        return versions
    return list(submission.versions.filter(superseded=False).order_by("-attempt", "-id"))


def _submission_versions_prefetch() -> "Prefetch[Any]":
    """Bulk active-version input for grading queues and matrices.

    Exam-packet/template relations are joined here because applicability
    checks otherwise add per-row lookups on large courses.
    """
    return Prefetch(
        "versions",
        queryset=SubmissionVersion.objects.filter(superseded=False)
        .select_related(
            "exam_packet__version",
            "exam_packet__batch__version",
            "exam_packet__batch__template",
        )
        .order_by("-attempt", "-id"),
    )


def active_version(submission: Submission) -> SubmissionVersion | None:
    """The active acknowledged version (user decision, ADR 0032).

    Derived, not stored: the newest non-superseded attempt is active,
    except while ``pending_replacement`` is set — then the newest attempt
    awaits instructor acknowledgment and the previous attempt remains
    active. When only one non-superseded candidate remains (older
    versions superseded), there is no acknowledged attempt to fall back
    to, so nothing is active until the pending attempt is acknowledged.
    Historical (superseded/replaced) versions keep their results
    but are never gradable again.
    """
    candidates = _non_superseded_versions(submission)
    if not candidates:
        return None
    if submission.pending_replacement:
        return candidates[1] if len(candidates) > 1 else None
    return candidates[0]


def _exam_version_applicable_ids(version: SubmissionVersion | None) -> set[int] | None:
    """Leaf-question ids applicable on the exam version behind ``version``.

    ``None`` means unrestricted: LMS-imported submissions have no
    exam packet, and versions whose template predates versioning resolve
    to a default version that applies every leaf question (ADR 0058).
    """
    if version is None or version.exam_packet_id is None:
        return None
    packet = version.exam_packet
    if packet is None:
        return None
    from apps.exams import services as exam_services

    template_version = exam_services.packet_version(packet)
    if template_version is None:
        return None
    return {int(q) for q in (template_version.applicable_questions or [])}


def _version_ineligibility(version: SubmissionVersion, submission: Submission) -> str | None:
    """None when the version may receive grading results, else a reason.

    ``submission`` must be the row-locked instance so the check reflects
    committed state at save time (P06-03 race fix).
    """
    if submission.state == Submission.State.EXCLUDED:
        return "This submission is excluded from grading."
    if submission.state != Submission.State.SUBMITTED:
        return "Only submitted work can be graded."
    candidates = _non_superseded_versions(submission)
    if version.superseded or version not in candidates:
        return "Only the active acknowledged attempt can be graded."
    if version.excused:
        return "Excused work is not graded."
    active = active_version(submission)
    if active is None or active.pk != version.pk:
        if submission.pending_replacement and candidates[0].pk == version.pk:
            return (
                "A newer attempt is awaiting instructor acknowledgment; "
                "grade the acknowledged attempt or acknowledge the replacement."
            )
        return "Only the active acknowledged attempt can be graded."
    return None


def acknowledge_attempt(*, submission: Submission, actor: User) -> Submission:
    """Instructor accepts the pending replacement attempt (P06-03).

    Clears ``pending_replacement`` so the newest non-superseded version
    becomes the active gradable attempt; old results stay as history.
    """
    with transaction.atomic():
        # Bump the results revision BEFORE taking the submission lock:
        # every path that touches grading state acquires the assignment
        # row first (saves, correction), so this preserves the global
        # assignment -> submission order and cannot deadlock a save.
        Assignment.objects.filter(pk=submission.assignment_id).update(
            grading_revision=F("grading_revision") + 1
        )
        locked = Submission.objects.select_for_update().get(pk=submission.pk)
        if not locked.pending_replacement:
            raise ConflictError("No replacement attempt is awaiting acknowledgment.")
        locked.pending_replacement = False
        locked.attempt_acknowledged_by = actor
        locked.attempt_acknowledged_at = timezone.now()
        locked.save(
            update_fields=[
                "pending_replacement",
                "attempt_acknowledged_by",
                "attempt_acknowledged_at",
            ]
        )
        _mark_grouping_stale(locked.assignment, "submission_version")
        return locked


def set_submission_exclusion(
    *, submission: Submission, actor: User, excluded: bool, reason: str = ""
) -> Submission:
    """Instructor excludes/reinstates a submission; reason is required.

    Exclusion records who/when/why and is visible in review/export;
    reinstating recomputes state from non-superseded versions. Existing
    results are preserved either way.
    """
    reason = reason.strip()
    if excluded and not reason:
        raise exceptions.ValidationError(
            {"reason": "A recorded reason is required to exclude a submission."}
        )
    if len(reason) > 500:
        raise exceptions.ValidationError({"reason": "Reason is too long."})
    with transaction.atomic():
        # Assignment row first — see acknowledge_attempt; preserves the
        # global lock order and rolls back with the mutation on failure.
        Assignment.objects.filter(pk=submission.assignment_id).update(
            grading_revision=F("grading_revision") + 1
        )
        locked = Submission.objects.select_for_update().get(pk=submission.pk)
        if excluded:
            locked.state = Submission.State.EXCLUDED
            locked.excluded_reason = reason
            locked.excluded_by = actor
            locked.excluded_at = timezone.now()
            locked.save(
                update_fields=[
                    "state",
                    "excluded_reason",
                    "excluded_by",
                    "excluded_at",
                ]
            )
        else:
            if locked.state != Submission.State.EXCLUDED:
                raise ConflictError("This submission is not excluded.")
            has_work = locked.versions.filter(superseded=False).exists()
            locked.state = Submission.State.SUBMITTED if has_work else Submission.State.MISSING
            locked.excluded_reason = ""
            locked.excluded_by = None
            locked.excluded_at = None
            locked.save(
                update_fields=[
                    "state",
                    "excluded_reason",
                    "excluded_by",
                    "excluded_at",
                ]
            )
        _mark_grouping_stale(locked.assignment, "submission_version")
        return locked


def _gradable_versions(
    submissions: list[Submission],
) -> list[tuple[Submission, SubmissionVersion]]:
    """(submission, active version) pairs that accept grading results.

    Same eligibility rule as ``_version_ineligibility``: submitted state,
    an acknowledged active version, and not excused.
    """
    pairs: list[tuple[Submission, SubmissionVersion]] = []
    for s in submissions:
        if s.state != Submission.State.SUBMITTED:
            continue
        active = active_version(s)
        if active is not None and not active.excused:
            pairs.append((s, active))
    return pairs


def _scored_leaves(assignment: Assignment) -> list[tuple[int, str, Decimal | None]]:
    """Ordered (id, title, points) for leaf questions that carry points.

    Single definition shared by the queue, progress, matrix, and
    next-ungraded paths so "leaf question" can never diverge (P08-01).
    Order is outline pre-order — the same sequence the outline page and
    grading question picker show — not a flat position sort, which
    interleaves unrelated sibling groups.
    """
    return [
        (q.pk, q.title, q.points)
        for q in leaf_questions_in_outline_order(assignment.id)
        if q.points is not None
    ]


def _sorted_gradable_pairs(
    submissions: list[Submission],
) -> list[tuple[Submission, SubmissionVersion]]:
    """Gradable (submission, active version) pairs in queue order.

    Student name case-insensitive, then submission id — the same order
    instructors see in the grading queue.
    """
    pairs = _gradable_versions(submissions)
    pairs.sort(key=lambda p: (p[0].display_name.casefold(), p[0].pk))
    return pairs


def grading_queue(*, assignment: Assignment) -> dict[str, Any]:
    """Ordered gradable-version queue for submission navigation (P07-04).

    Versions are ordered by student name then submission id — the same
    roster order instructors see elsewhere. Each entry carries the leaf
    question ids already marked ``graded`` so the client can find the
    next ungraded submission without extra requests.
    """
    submissions = list(
        Submission.objects.filter(assignment=assignment)
        .select_related("enrollment__student", "enrollment__course")
        .prefetch_related(_submission_versions_prefetch())
    )
    pairs = _sorted_gradable_pairs(submissions)
    leaf_ids = [pk for pk, _title, _points in _scored_leaves(assignment)]
    graded: dict[int, list[int]] = {}
    version_ids = [v.pk for _s, v in pairs]
    if version_ids and leaf_ids:
        for version_id, question_id in (
            GradingResult.objects.filter(
                version_id__in=version_ids,
                question_id__in=leaf_ids,
                status=GradingResult.Status.GRADED,
            )
            .order_by("version_id", "question_id")
            .values_list("version_id", "question_id")
        ):
            graded.setdefault(version_id, []).append(question_id)
    applicable_cache: dict[int, set[int] | None] = {}

    def _applicable(version: SubmissionVersion) -> set[int] | None:
        if version.pk not in applicable_cache:
            applicable_cache[version.pk] = _exam_version_applicable_ids(version)
        return applicable_cache[version.pk]

    return {
        "versions": [
            {
                "version_id": v.pk,
                "submission_id": s.pk,
                "student_name": s.display_name,
                "attempt": v.attempt,
                "graded_question_ids": graded.get(v.pk, []),
                # ADR 0058: questions absent from the student's exam
                # version are never "ungraded work" — ``None`` means
                # unrestricted (LMS imports / single-version exams).
                "applicable_question_ids": (
                    sorted(a) if (a := _applicable(v)) is not None else None
                ),
            }
            for s, v in pairs
        ]
    }


def grading_progress(*, assignment: Assignment) -> dict[str, Any]:
    """Aggregate grading progress (PLAN.md §3 concurrency-and-progress).

    Denominator: eligible active versions x published leaf questions.
    Submission states are counted separately — missing, excluded,
    import-failed, and pending-replacement are distinct from eligible
    work, and an empty denominator reports zero progress rather than a
    misleading 100%.
    """
    leaves = [(pk, title) for pk, title, _points in _scored_leaves(assignment)]
    submissions = list(
        Submission.objects.filter(assignment=assignment).select_related(
            "enrollment__student", "enrollment__course"
        )
    )
    eligible_pairs = _gradable_versions(submissions)
    eligible_versions = [v for _s, v in eligible_pairs]
    version_ids = [v.pk for v in eligible_versions]
    leaf_ids = [pk for pk, _ in leaves]
    counts = {"draft": 0, "graded": 0}
    scored_leaf_ids = set(leaf_ids)
    per_question: dict[int, dict[str, Any]] = {
        pk: {"draft": 0, "graded": 0, "applicable": 0, "first": set(), "last": set()}
        for pk in leaf_ids
    }
    # Per-version applicable denominators (ADR 0058): a question absent
    # from a student's exam version is not part of their grading total.
    applicable_map: dict[int, set[int]] = {}
    for v in eligible_versions:
        applicable = _exam_version_applicable_ids(v)
        applicable_map[v.pk] = (
            scored_leaf_ids if applicable is None else applicable & scored_leaf_ids
        )
        for qid in applicable_map[v.pk]:
            per_question[qid]["applicable"] += 1
    if version_ids and leaf_ids:
        rows = (
            GradingResult.objects.filter(version_id__in=version_ids, question_id__in=leaf_ids)
            .values("question_id", "status")
            .annotate(n=Count("pk"))
        )
        for row in rows:
            per = per_question.get(row["question_id"])
            if row["status"] == GradingResult.Status.GRADED:
                counts["graded"] += row["n"]
                if per is not None:
                    per["graded"] += row["n"]
            else:
                counts["draft"] += row["n"]
                if per is not None:
                    per["draft"] += row["n"]
        # First/last grader metadata per question (issue #38): distinct
        # grader emails across that question's results on eligible
        # versions, so progress shows who has touched each leaf.
        grader_rows = (
            GradingResult.objects.filter(version_id__in=version_ids, question_id__in=leaf_ids)
            .values_list("question_id", "first_grader__email", "last_grader__email")
            .distinct()
        )
        for qid, first_email, last_email in grader_rows:
            per = per_question.get(qid)
            if per is None:
                continue
            if first_email:
                per["first"].add(first_email)
            if last_email:
                per["last"].add(last_email)
    total_cells = sum(len(applicable_map.get(v.pk, set())) for v in eligible_versions)
    ungraded = total_cells - counts["draft"] - counts["graded"]
    percent = (
        str(
            (Decimal(counts["graded"]) / Decimal(total_cells) * 100).quantize(
                POINT_QUANTUM, rounding=ROUND_HALF_UP
            )
        )
        if total_cells
        else None
    )
    return {
        "refreshed_at": timezone.now().isoformat(),
        "leaf_question_count": len(leaf_ids),
        "eligible_version_count": len(version_ids),
        "total_cells": total_cells,
        "draft_count": counts["draft"],
        "graded_count": counts["graded"],
        "ungraded_count": ungraded,
        "percent_graded": percent,
        "per_question": [
            {
                "question_id": pk,
                "title": title,
                "draft": per_question[pk]["draft"],
                "graded": per_question[pk]["graded"],
                "applicable": per_question[pk]["applicable"],
                "first_grader_emails": sorted(per_question[pk]["first"]),
                "last_grader_emails": sorted(per_question[pk]["last"]),
            }
            for pk, title in leaves
        ],
        "submissions": {
            "eligible": len(version_ids),
            "missing": sum(1 for s in submissions if s.state == Submission.State.MISSING),
            "excluded": sum(1 for s in submissions if s.state == Submission.State.EXCLUDED),
            "import_failed": sum(1 for s in submissions if s.import_error),
            "pending_replacement": sum(1 for s in submissions if s.pending_replacement),
        },
    }


# --- submission/question status matrix + advisory navigation (P08-01) -----

MATRIX_PAGE_SIZE = 50
MATRIX_STATE_FILTERS = {
    "all",
    "submitted",
    "missing",
    "excluded",
    "import_failed",
    "pending_replacement",
}
# ``result`` filters match rows that have at least one eligible leaf cell
# in that state; ``complete`` requires every scored leaf graded.
MATRIX_RESULT_FILTERS = {"all", "draft", "graded", "ungraded", "complete"}
MATRIX_STUDENT_SORTS = {
    "first_last_asc",
    "first_last_desc",
    "last_first_asc",
    "last_first_desc",
}
MATRIX_SORT_PATTERN = re.compile(
    r"^(first_last|last_first|status|question_[1-9][0-9]{0,18})_(asc|desc)$"
)
# Pre-four-mode API/query values remain accepted as first-last aliases so
# existing bookmarked matrix URLs and API callers keep their meaning.
MATRIX_SORT_ALIASES = {
    "name_asc": "first_last_asc",
    "name_desc": "first_last_desc",
}
MATRIX_SEARCH_MAX_LENGTH = 100


def _displayed_student_name_is_person(submission: Submission) -> bool:
    """Whether the submission's staff-facing label is a person name."""
    if submission.enrollment_id is None:
        return False
    return submission.enrollment is not None and submission.enrollment.display_name_is_person


def _cell_result_map(
    version_ids: list[int], leaf_ids: list[int]
) -> dict[int, dict[int, tuple[str, Decimal]]]:
    """version_id -> {question_id: (result status, score)} for scored leaves."""
    results: dict[int, dict[int, tuple[str, Decimal]]] = {}
    if not version_ids or not leaf_ids:
        return results
    for version_id, question_id, result_status, score in (
        GradingResult.objects.filter(version_id__in=version_ids, question_id__in=leaf_ids)
        .order_by("version_id", "question_id")
        .values_list("version_id", "question_id", "status", "score")
    ):
        results.setdefault(version_id, {})[question_id] = (result_status, score)
    return results


def _matrix_cells(
    leaf_ids: list[int],
    result_map: dict[int, dict[int, tuple[str, Decimal]]],
    display_version: SubmissionVersion | None,
    applicable: set[int] | None,
) -> tuple[dict[str, str], dict[str, str]]:
    """Status cells plus graded-result scores for one matrix row."""
    cells: dict[str, str] = {}
    scores: dict[str, str] = {}
    if display_version is None:
        return cells, scores
    per_question = result_map.get(display_version.pk, {})
    for qid in leaf_ids:
        key = str(qid)
        if applicable is not None and qid not in applicable:
            cells[key] = "n/a"
            continue
        result = per_question.get(qid)
        cell = result[0] if result is not None else "ungraded"
        cells[key] = cell
        if result is not None and cell == GradingResult.Status.GRADED:
            scores[key] = _q2(result[1])
    return cells, scores


def _gradable_info(
    submission: Submission,
) -> tuple[SubmissionVersion | None, str | None]:
    """(active version, None) when the submission accepts grading, else a reason.

    Mirrors ``_gradable_versions`` exactly: submitted state, an
    acknowledged active version, and not excused. ``active_version``
    already resolves pending-replacement fallbacks, so a submission
    awaiting acknowledgment of a *newer* attempt still grades its
    acknowledged attempt.
    """
    if submission.state == Submission.State.EXCLUDED:
        return None, "excluded"
    if submission.state != Submission.State.SUBMITTED:
        return None, submission.state
    active = active_version(submission)
    if active is None:
        return (
            None,
            "pending_replacement" if submission.pending_replacement else "no_active_attempt",
        )
    if active.excused:
        return None, "excused"
    return active, None


def _matrix_row(
    submission: Submission,
    leaf_ids: list[int],
    result_map: dict[int, dict[int, tuple[str, Decimal]]],
    display_version: SubmissionVersion | None,
    gradable_version: SubmissionVersion | None,
    reason: str | None,
    applicable: set[int] | None = None,
    *,
    student_name_is_person: bool,
) -> dict[str, Any]:
    # Cells reflect the active acknowledged attempt whenever one exists —
    # including preserved results on excluded submissions — while
    # ``gradable`` marks whether new saves are accepted right now.
    # Questions absent from the student's exam version render ``n/a``
    # and never count toward completeness (ADR 0058).
    cells, cell_scores = _matrix_cells(leaf_ids, result_map, display_version, applicable)
    first_ungraded: int | None = None
    if display_version is not None:
        for qid in leaf_ids:
            cell = cells.get(str(qid))
            if first_ungraded is None and cell != GradingResult.Status.GRADED and cell != "n/a":
                first_ungraded = qid
    return {
        "submission_id": submission.pk,
        "student_name": submission.display_name,
        "student_name_is_person": student_name_is_person,
        "state": submission.state,
        "attempt": display_version.attempt if display_version else None,
        "version_id": display_version.pk if display_version else None,
        "gradable": gradable_version is not None,
        "ungradable_reason": reason,
        "import_error": submission.import_error,
        "pending_replacement": submission.pending_replacement,
        "excluded_reason": submission.excluded_reason,
        "excluded_by_email": (submission.excluded_by.email if submission.excluded_by else None),
        "excluded_at": submission.excluded_at,
        "first_ungraded_question_id": first_ungraded,
        "cells": cells,
        "cell_scores": cell_scores,
    }


def _matches_result_filter(
    cells: dict[str, str],
    applicable_ids: list[int],
    gradable: bool,
    result_status: str,
) -> bool:
    if result_status == "all":
        return True
    if not gradable or not applicable_ids:
        return False
    statuses = [cells.get(str(qid), "ungraded") for qid in applicable_ids]
    if result_status == "draft":
        return any(s == GradingResult.Status.DRAFT for s in statuses)
    if result_status == "graded":
        return any(s == GradingResult.Status.GRADED for s in statuses)
    if result_status == "ungraded":
        return any(s == "ungraded" for s in statuses)
    if result_status == "complete":
        return all(s == GradingResult.Status.GRADED for s in statuses)
    return True


def _matrix_status_progress(row: dict[str, Any]) -> Fraction | None:
    """Completion fraction shown in the row's Status column, if meaningful."""
    cells = list(row["cells"].values())
    applicable_count = sum(1 for cell in cells if cell != "n/a")
    if not cells or applicable_count == 0:
        return None
    graded_count = sum(1 for cell in cells if cell == GradingResult.Status.GRADED)
    return Fraction(graded_count, applicable_count)


def _matrix_question_score(row: dict[str, Any], question_id: int) -> Decimal | None:
    raw = row["cell_scores"].get(str(question_id))
    return Decimal(raw) if raw is not None else None


def grading_matrix(
    *,
    assignment: Assignment,
    state: str = "all",
    result_status: str = "all",
    search: str = "",
    sort: str = "first_last_asc",
    page: int = 1,
    page_size: int = MATRIX_PAGE_SIZE,
) -> dict[str, Any]:
    """Paginated submission-by-leaf-question grading status matrix (P08-01).

    Rows are submissions in the selected matrix order, with visible-name
    order as the deterministic tie-breaker; each row's ``cells`` maps
    scored-leaf question ids to ``graded`` /
    ``draft`` / ``ungraded`` for the active acknowledged attempt, while
    ``cell_scores`` carries decimal-string scores for graded result cells.
    Top-level
    ``active_claimant_names`` maps those ids to the display names of staff
    holding unexpired soft claims on currently gradable versions, omitting
    questions whose applicable answers are all graded.
    ``state`` filters submission-level conditions (missing, excluded,
    import-failed, pending replacement); ``result_status`` keeps rows
    whose eligible cells include the given state — advisory navigation
    aid only, it reserves no work.
    """
    if state not in MATRIX_STATE_FILTERS:
        raise exceptions.ValidationError({"state": "Unsupported status filter."})
    if result_status not in MATRIX_RESULT_FILTERS:
        raise exceptions.ValidationError({"result_status": "Unsupported result filter."})
    sort = MATRIX_SORT_ALIASES.get(sort, sort)
    if MATRIX_SORT_PATTERN.fullmatch(sort) is None:
        raise exceptions.ValidationError({"sort": "Unsupported matrix sort."})
    search = search.strip()
    if len(search) > MATRIX_SEARCH_MAX_LENGTH:
        raise exceptions.ValidationError(
            {"search": f"Must be at most {MATRIX_SEARCH_MAX_LENGTH} characters."}
        )

    leaves = _scored_leaves(assignment)
    leaf_ids = [pk for pk, _t, _p in leaves]
    question_sort_id: int | None = None
    if sort.startswith("question_"):
        question_sort_id = int(sort.removeprefix("question_").rsplit("_", 1)[0])
        if question_sort_id not in leaf_ids:
            raise exceptions.ValidationError({"sort": "Unknown matrix question sort."})

    submissions_qs = (
        Submission.objects.filter(assignment=assignment)
        .select_related("enrollment__student", "enrollment__course", "excluded_by")
        .prefetch_related(_submission_versions_prefetch())
    )
    submissions = sorted(submissions_qs, key=lambda s: s.pk)
    student_sort = sort if sort in MATRIX_STUDENT_SORTS else "first_last_asc"
    name_format = "last_first" if student_sort.startswith("last_first") else "first_last"
    submissions.sort(
        key=lambda s: display_name_sort_key(s.display_name, name_format),
        reverse=student_sort.endswith("_desc"),
    )

    # Eligibility/display info and summary counts cover the FULL
    # assignment population — filters narrow the returned rows only,
    # never the coordination summary.
    info: dict[int, tuple[SubmissionVersion | None, str | None, SubmissionVersion | None]] = {}
    counts = {
        "eligible": 0,
        "missing": 0,
        "excluded": 0,
        "import_failed": 0,
        "pending_replacement": 0,
    }
    for submission in submissions:
        gradable_version, reason = _gradable_info(submission)
        # Cells are only shown for states that can hold work history
        # (submitted or excluded); missing rows never display cells.
        display_version = (
            active_version(submission)
            if submission.state in (Submission.State.SUBMITTED, Submission.State.EXCLUDED)
            else None
        )
        info[submission.pk] = (gradable_version, reason, display_version)
        counts["import_failed"] += 1 if submission.import_error else 0
        counts["pending_replacement"] += 1 if submission.pending_replacement else 0
        if submission.state == Submission.State.MISSING:
            counts["missing"] += 1
        elif submission.state == Submission.State.EXCLUDED:
            counts["excluded"] += 1
        if gradable_version is not None:
            counts["eligible"] += 1

    result_map = _cell_result_map([v.pk for _g, _r, v in info.values() if v is not None], leaf_ids)

    def _state_match(submission: Submission) -> bool:
        if state == "all":
            return True
        if state == "submitted":
            return submission.state == Submission.State.SUBMITTED
        if state == "missing":
            return submission.state == Submission.State.MISSING
        if state == "excluded":
            return submission.state == Submission.State.EXCLUDED
        if state == "import_failed":
            return bool(submission.import_error)
        if state == "pending_replacement":
            return submission.pending_replacement
        return True

    rows: list[dict[str, Any]] = []
    search_folded = search.casefold()
    for submission in submissions:
        student_name_is_person = _displayed_student_name_is_person(submission)
        if search_folded:
            display_folded = submission.display_name.casefold()
            formatted_folded = display_name_table_label(
                submission.display_name,
                name_format,
                treat_as_person_name=student_name_is_person,
            ).casefold()
            if search_folded not in display_folded and search_folded not in formatted_folded:
                continue
        if not _state_match(submission):
            continue
        gradable_version, reason, display_version = info[submission.pk]
        applicable = _exam_version_applicable_ids(display_version)
        applicable_ids = (
            leaf_ids if applicable is None else [qid for qid in leaf_ids if qid in applicable]
        )
        cells, _cell_scores = _matrix_cells(leaf_ids, result_map, display_version, applicable)
        if not _matches_result_filter(
            cells, applicable_ids, gradable_version is not None, result_status
        ):
            continue
        rows.append(
            _matrix_row(
                submission,
                leaf_ids,
                result_map,
                display_version,
                gradable_version,
                reason,
                applicable,
                student_name_is_person=student_name_is_person,
            )
        )

    if question_sort_id is not None:
        descending = sort.endswith("_desc")

        def question_key(row: dict[str, Any]) -> tuple[bool, Decimal]:
            score = _matrix_question_score(row, question_sort_id)
            if score is None:
                return True, ZERO
            return False, -score if descending else score

        rows.sort(key=question_key)
    elif sort.startswith("status_"):
        descending = sort.endswith("_desc")

        def status_key(row: dict[str, Any]) -> tuple[bool, Fraction]:
            progress = _matrix_status_progress(row)
            if progress is None:
                return True, Fraction(0)
            return False, -progress if descending else progress

        rows.sort(key=status_key)

    total = len(rows)
    start = (page - 1) * page_size
    page_rows = rows[start : start + page_size]

    # Question-column ownership is assignment-wide staff coordination
    # metadata, independent of matrix pagination/filtering. Restrict it to
    # currently gradable versions and questions with unfinished applicable
    # answers, matching the population next-ungraded uses.
    gradable_version_ids = [g.pk for g, _r, _v in info.values() if g is not None]
    unfinished_question_ids: set[int] = set()
    for gradable_version, _reason, _display in info.values():
        if gradable_version is None:
            continue
        applicable = _exam_version_applicable_ids(gradable_version)
        version_results = result_map.get(gradable_version.pk, {})
        for qid in leaf_ids:
            if applicable is not None and qid not in applicable:
                continue
            cell_result = version_results.get(qid)
            if cell_result is None or cell_result[0] != GradingResult.Status.GRADED:
                unfinished_question_ids.add(qid)
    claimants: dict[int, dict[int, str]] = {}
    if gradable_version_ids and unfinished_question_ids:
        active_claims = GradingClaim.objects.filter(
            version_id__in=gradable_version_ids,
            question_id__in=unfinished_question_ids,
            expires_at__gt=timezone.now(),
        ).values_list(
            "question_id", "user_id", "user__first_name", "user__last_name", "user__email"
        )
        for question_id, user_id, first_name, last_name, email in active_claims:
            full_name = " ".join(part for part in (first_name.strip(), last_name.strip()) if part)
            claimants.setdefault(question_id, {})[user_id] = full_name or email

    return {
        "count": total,
        "page": page,
        "page_size": page_size,
        "supports_answer_groups": pdf_services.supports_answer_groups(assignment),
        "active_claimant_names": {
            str(qid): sorted(users.values(), key=str.casefold)
            for qid, users in claimants.items()
            if users
        },
        "questions": [
            {
                "id": pk,
                "title": title,
                "points": str(points) if points is not None else None,
            }
            for pk, title, points in leaves
        ],
        "summary": {
            "leaf_question_count": len(leaf_ids),
            **counts,
        },
        "results": page_rows,
    }


def acquire_grading_claim(
    *, version: SubmissionVersion, question: Question, actor: User
) -> GradingClaim | None:
    """Create or renew the actor's soft claim, or return none when the question is complete.

    Claims never lock grading writes; they only coordinate advisory
    next-ungraded assignment. The same eligibility and exam-version
    applicability rules as result saves apply so unusable rows cannot
    affect work distribution. Once every applicable gradable answer for
    the question is graded, claims for that question are discarded rather
    than renewed.
    """
    submission = version.submission
    if submission.assignment_id != question.assignment_id:
        raise exceptions.ValidationError(
            {"detail": "Submission version and question must belong to this assignment."}
        )
    if question.children.exists() or question.points is None:
        raise exceptions.ValidationError({"question_id": "Not a scored leaf question."})
    ineligibility = _version_ineligibility(version, submission)
    if ineligibility is not None:
        raise ConflictError(ineligibility)
    applicable = _exam_version_applicable_ids(version)
    if applicable is not None and question.pk not in applicable:
        raise exceptions.ValidationError(
            {"question_id": "This question is not on the student's exam version."}
        )
    assignment = submission.assignment
    if not _question_has_ungraded_work(assignment=assignment, question=question):
        GradingClaim.objects.filter(
            version__submission__assignment=assignment,
            question=question,
        ).delete()
        return None
    claim, _created = GradingClaim.objects.update_or_create(
        user=actor,
        version=version,
        question=question,
        defaults={"expires_at": timezone.now() + GRADING_CLAIM_TTL},
    )
    return claim


def _active_claimed_cells(
    *, version_ids: list[int], question_ids: list[int], actor: User
) -> tuple[set[tuple[int, int]], set[tuple[int, int]]]:
    """Active claimed cells, partitioned into the actor's and others' claims."""
    if not version_ids or not question_ids:
        return set(), set()
    own: set[tuple[int, int]] = set()
    other: set[tuple[int, int]] = set()
    for version_id, question_id, user_id in GradingClaim.objects.filter(
        version_id__in=version_ids,
        question_id__in=question_ids,
        expires_at__gt=timezone.now(),
    ).values_list("version_id", "question_id", "user_id"):
        cell = (int(version_id), int(question_id))
        if user_id == actor.pk:
            own.add(cell)
        else:
            other.add(cell)
    return own, other


def next_ungraded(
    *,
    assignment: Assignment,
    actor: User,
    question_id: int | None = None,
    after_version_id: int | None = None,
) -> dict[str, Any]:
    """Advisory next-ungraded target, prioritizing the actor's active claims.

    ``question_id`` scopes the search to one scored leaf; without it the
    actor's first unfinished actively claimed cell in queue order is
    preferred, even when another grader also claims it, so interrupted work
    can be finished. That resume priority applies to head-of-queue matrix
    entry points; workspace scans using ``after_version_id`` keep cyclic
    forward order so older claimed cells cannot pre-empt never-started work.
    Without a prioritized cell, the ordinary scan returns the
    first submission with any ungraded leaf not actively claimed by another
    grader. Other users' claims skip cells but never lock them: direct
    navigation and result saves remain allowed. ``exhausted`` means no
    unclaimed target remains; ``claimed_ungraded_count`` reports ungraded
    cells skipped because another grader holds an active claim.
    ``after_version_id`` starts the cyclic search after that queue position
    when it is still gradable, preserving workspace "next" semantics while
    allowing wrap; the current cell's own claim does not pre-empt that
    forward movement.
    """
    leaves = _scored_leaves(assignment)
    leaf_ids = [pk for pk, _t, _p in leaves]
    leaf_titles = {pk: title for pk, title, _p in leaves}

    if question_id is not None and question_id not in leaf_titles:
        raise exceptions.ValidationError(
            {"question_id": "Not a scored leaf question of this assignment."}
        )

    submissions = list(
        Submission.objects.filter(assignment=assignment)
        .select_related("enrollment__student", "enrollment__course")
        .prefetch_related(_submission_versions_prefetch())
    )
    pairs = _sorted_gradable_pairs(submissions)
    version_ids = [v.pk for _s, v in pairs]

    wanted = [question_id] if question_id is not None else leaf_ids
    graded_qids: dict[int, set[int]] = {}
    if version_ids and wanted:
        for version_id, qid in (
            GradingResult.objects.filter(
                version_id__in=version_ids,
                question_id__in=wanted,
                status=GradingResult.Status.GRADED,
            )
            .order_by("version_id", "question_id")
            .values_list("version_id", "question_id")
        ):
            graded_qids.setdefault(version_id, set()).add(qid)
    own_claimed_cells, claimed_cells = _active_claimed_cells(
        version_ids=version_ids, question_ids=[q for q in wanted if q is not None], actor=actor
    )

    applicable_cache: dict[int, set[int]] = {}

    def _applicable(version: SubmissionVersion) -> set[int]:
        if version.pk not in applicable_cache:
            applicable = _exam_version_applicable_ids(version)
            applicable_cache[version.pk] = (
                set(leaf_ids) if applicable is None else applicable & set(leaf_ids)
            )
        return applicable_cache[version.pk]

    positions = {version.pk: index for index, (_s, version) in enumerate(pairs)}
    ordered_pairs = pairs
    if after_version_id in positions:
        start = positions[after_version_id] + 1
        ordered_pairs = pairs[start:] + pairs[:start]

    def target_dict(
        submission: Submission, version: SubmissionVersion, qid: int, index: int
    ) -> dict[str, Any]:
        return {
            "exhausted": False,
            "version_id": version.pk,
            "submission_id": submission.pk,
            "student_name": submission.display_name,
            "attempt": version.attempt,
            "question_id": qid,
            "question_title": leaf_titles[qid],
            "position": index + 1,
            "total": len(pairs),
        }

    target: dict[str, Any] | None = None
    claimed_ungraded_count = 0
    priority_claimed_count = 0

    # Active own claims are resumable work at matrix/head-of-queue entry
    # points: prefer them over starting a new unclaimed cell. Workspace
    # requests carry after_version_id and keep cyclic forward order instead;
    # otherwise stale claims behind the current position could ping-pong
    # ahead of never-started work.
    if after_version_id is None:
        for submission, version in ordered_pairs:
            index = positions[version.pk]
            done = graded_qids.get(version.pk, set())
            applicable = _applicable(version)
            for qid in wanted:
                assert qid is not None
                cell = (version.pk, qid)
                if qid not in applicable or qid in done:
                    continue
                if cell in own_claimed_cells:
                    target = target_dict(submission, version, qid, index)
                    break
                if cell in claimed_cells:
                    priority_claimed_count += 1
            if target is not None:
                break

    if target is not None:
        claimed_ungraded_count = priority_claimed_count
    else:
        for submission, version in ordered_pairs:
            index = positions[version.pk]
            done = graded_qids.get(version.pk, set())
            applicable = _applicable(version)
            for qid in wanted:
                assert qid is not None
                if qid not in applicable or qid in done:
                    continue
                cell = (version.pk, qid)
                if cell in claimed_cells and cell not in own_claimed_cells:
                    claimed_ungraded_count += 1
                    continue
                target = target_dict(submission, version, qid, index)
                break
            if target is not None:
                break
    if target is not None:
        target["claimed_ungraded_count"] = claimed_ungraded_count
        return target
    return {
        "exhausted": True,
        "total": len(pairs),
        "claimed_ungraded_count": claimed_ungraded_count,
    }


# --- review totals, statistics, CSV (P09-01) ---------------------------------

TWO_PLACES = Decimal("0.01")
HISTOGRAM_BUCKETS = 10


def _late_penalty_context(assignment: Assignment) -> dict[str, Any] | None:
    """Late-submission penalty context for PDF assignments (ADR 0117).

    Returns ``None`` for assignments without a ``PdfAssignment`` profile
    — uploaded exams have no learner-submission window, so their totals
    are untouched. Otherwise carries the profile policy, the resolved
    base due, per-scope extensions keyed like intake, and the points
    total used as the percent-of-possible denominator.
    """
    from apps.pdfassignments.models import (
        PdfAssignment,
        PdfAssignmentExtension,
    )

    pdf = PdfAssignment.objects.filter(assignment=assignment).first()
    if pdf is None:
        return None
    _open_at, base_due = pdf.effective_window()
    scope_exts = {}
    for ext in PdfAssignmentExtension.objects.filter(pdf_assignment=pdf):
        key = ("g", ext.group_id) if ext.group_id is not None else ("e", ext.enrollment_id)
        scope_exts[key] = ext
    return {
        "policy": pdf.late_penalty if pdf.allow_late_submissions else None,
        "base_due": base_due,
        "extensions": scope_exts,
        "possible": assignment.points_possible or ZERO,
    }


def _late_scope_due(ctx: dict[str, Any], submission: Submission) -> Any:
    """Effective due for one submission's scope (extension can only extend)."""
    base = ctx["base_due"]
    if base is None:
        return None
    key = (
        ("g", submission.submission_group_id)
        if submission.submission_group_id is not None
        else ("e", submission.enrollment_id)
    )
    ext = ctx["extensions"].get(key)
    if ext is not None and ext.extended_due_at is not None:
        return max(base, ext.extended_due_at)
    return base


def _q2(value: Decimal) -> str:
    return str(value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP))


def _distribution(values: list[Decimal]) -> dict[str, Any]:
    """count/mean/median/population-stddev/min/max over Decimal scores."""
    if not values:
        return {
            "count": 0,
            "mean": None,
            "median": None,
            "stddev": None,
            "min": None,
            "max": None,
        }
    ordered = sorted(values)
    n = len(ordered)
    total = sum(ordered, Decimal(0))
    mean = total / Decimal(n)
    median = ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / Decimal(2)
    variance = sum((v - mean) ** 2 for v in ordered) / Decimal(n)
    return {
        "count": n,
        "mean": _q2(mean),
        "median": _q2(median),
        "stddev": _q2(variance.sqrt()),
        "min": _q2(ordered[0]),
        "max": _q2(ordered[-1]),
    }


def _histogram(values: list[Decimal]) -> list[dict[str, str]]:
    """Equal-width buckets over [min, max]; the last bucket is inclusive."""
    if not values:
        return []
    low, high = min(values), max(values)
    if low == high:
        single: dict[str, Any] = {
            "lower": _q2(low),
            "upper": _q2(high),
            "count": len(values),
        }
        return [single]
    width = (high - low) / Decimal(HISTOGRAM_BUCKETS)
    buckets: list[dict[str, Any]] = [
        {"lower": low + width * i, "upper": low + width * (i + 1), "count": 0}
        for i in range(HISTOGRAM_BUCKETS)
    ]
    for v in values:
        idx = min(int((v - low) / width), HISTOGRAM_BUCKETS - 1)
        buckets[idx]["count"] += 1
    return [
        {"lower": _q2(b["lower"]), "upper": _q2(b["upper"]), "count": b["count"]} for b in buckets
    ]


def _formula_escape(value: str) -> str:
    """Prefix spreadsheet-formula-leading cells so CSV stays inert."""
    if value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def review_completion_counts(*, assignment: Assignment) -> dict[str, int]:
    """Eligible/complete/incomplete counts using review eligibility rules.

    This is the lightweight counterpart to ``review_dataset`` for detail
    rows: it uses the same scored-leaf, active-version, applicability, and
    graded-on-save definitions without materializing student names,
    per-question distributions, or CSV detail. The implementation is shared
    with the batched course-overview path so the two cannot diverge.
    """
    return review_completion_counts_for_assignments(assignments=[assignment])[assignment.pk]


def review_completion_counts_for_assignments(
    *, assignments: Iterable[Assignment]
) -> dict[int, dict[str, int]]:
    """Bulk counterpart to ``review_completion_counts`` for overview rows.

    The per-assignment helper is correct for one detail surface but makes
    course-level summaries perform repeated question, submission, version,
    and result scans. This implementation keeps the same eligibility and
    applicability rules while batching those scans across the assignment
    set. Ordering is irrelevant because only aggregate counts are returned.
    """
    assignment_list = list(assignments)
    assignment_ids = [assignment.pk for assignment in assignment_list]
    if not assignment_ids:
        return {}

    question_rows = list(
        Question.objects.filter(assignment_id__in=assignment_ids).values(
            "id", "assignment_id", "parent_id", "points"
        )
    )
    parent_ids = {row["parent_id"] for row in question_rows if row["parent_id"] is not None}
    leaf_ids_by_assignment: dict[int, set[int]] = {pk: set() for pk in assignment_ids}
    for row in question_rows:
        if row["points"] is not None and row["id"] not in parent_ids:
            leaf_ids_by_assignment[row["assignment_id"]].add(row["id"])

    submissions = list(
        Submission.objects.filter(assignment_id__in=assignment_ids).prefetch_related(
            _submission_versions_prefetch()
        )
    )

    pairs_by_assignment: dict[int, list[tuple[Submission, SubmissionVersion]]] = {
        pk: [] for pk in assignment_ids
    }
    version_ids: list[int] = []
    active_versions: list[SubmissionVersion] = []
    for submission in submissions:
        if submission.state != Submission.State.SUBMITTED:
            continue
        active = active_version(submission)
        if active is None or active.excused:
            continue
        pairs_by_assignment[submission.assignment_id].append((submission, active))
        version_ids.append(active.pk)
        active_versions.append(active)

    # Legacy packets can resolve through the batch template's default
    # version. Load those versions once rather than letting each row hit
    # the template versions relation independently.
    template_ids = {
        version.exam_packet.batch.template_id
        for version in active_versions
        if version.exam_packet_id is not None
        and version.exam_packet is not None
        and version.exam_packet.version_id is None
        and version.exam_packet.batch is not None
        and not version.exam_packet.batch.version_hold
        and version.exam_packet.batch.version_id is None
    }
    default_versions: dict[int, Any] = {}
    if template_ids:
        from apps.exams.models import TemplateVersion

        template_versions = TemplateVersion.objects.filter(template_id__in=template_ids).order_by(
            "template_id", "position", "id"
        )
        for template_version in template_versions:
            default_versions.setdefault(template_version.template_id, template_version)

    graded: set[tuple[int, int]] = set()
    all_leaf_ids = set().union(*leaf_ids_by_assignment.values())
    if version_ids and all_leaf_ids:
        graded = set(
            GradingResult.objects.filter(
                version_id__in=version_ids,
                question_id__in=all_leaf_ids,
                status=GradingResult.Status.GRADED,
            ).values_list("version_id", "question_id")
        )

    def applicable_ids(version: SubmissionVersion) -> set[int] | None:
        if version.exam_packet_id is None or version.exam_packet is None:
            return None
        packet = version.exam_packet
        template_version = None
        if packet.version_id is not None:
            template_version = packet.version
        else:
            batch = packet.batch
            if batch is not None and not batch.version_hold:
                if batch.version_id is not None:
                    template_version = batch.version
                else:
                    template_version = default_versions.get(batch.template_id)
        if template_version is None:
            return None
        return {int(q) for q in (template_version.applicable_questions or [])}

    counts: dict[int, dict[str, int]] = {}
    for assignment in assignment_list:
        leaf_ids = leaf_ids_by_assignment[assignment.pk]
        complete = 0
        incomplete = 0
        pairs = pairs_by_assignment[assignment.pk]
        applicable_cache: dict[int, set[int]] = {}
        for _submission, version in pairs:
            if version.pk not in applicable_cache:
                applicable = applicable_ids(version)
                applicable_cache[version.pk] = (
                    leaf_ids if applicable is None else applicable & leaf_ids
                )
            required_ids = applicable_cache[version.pk]
            if required_ids and all(
                (version.pk, question_id) in graded for question_id in required_ids
            ):
                complete += 1
            else:
                incomplete += 1
        counts[assignment.pk] = {
            "eligible": len(pairs),
            "complete": complete,
            "incomplete": incomplete,
        }
    return counts


def review_dataset(*, assignment: Assignment) -> dict[str, Any]:
    """Authoritative review totals for one assignment (P09-01).

    Total-score statistics are computed ONLY over fully graded eligible
    active submissions — every scored leaf marked ``graded``. Incomplete,
    missing, excluded, import-failed, and pending-replacement work is
    counted and labeled but never contributes a total, and missing work
    is never treated as zero. Per-question statistics are independent:
    a leaf contributes once every eligible applicable answer for that
    leaf is graded, even when other leaves remain ungraded. The same
    dataset backs the JSON review document and the CSV export so
    UI/CSV/payload totals cannot diverge.
    """
    leaves = _scored_leaves(assignment)
    leaf_ids = [pk for pk, _t, _p in leaves]
    submissions = list(
        Submission.objects.filter(assignment=assignment).select_related(
            "enrollment__student", "enrollment__course", "submission_group"
        )
    )
    # Roster order by displayed subject name — group submissions sort
    # under their "Group <id>" label alongside individual students.
    submissions.sort(key=lambda s: (s.display_name.lower(), s.pk))

    counts = {
        "eligible": 0,
        "incomplete": 0,
        "missing": 0,
        "excluded": 0,
        "import_failed": 0,
        "pending_replacement": 0,
    }
    pairs = _sorted_gradable_pairs(submissions)
    counts["eligible"] = len(pairs)
    for s in submissions:
        if s.state == Submission.State.MISSING:
            counts["missing"] += 1
        elif s.state == Submission.State.EXCLUDED:
            counts["excluded"] += 1
        counts["import_failed"] += 1 if s.import_error else 0
        counts["pending_replacement"] += 1 if s.pending_replacement else 0

    # Results for eligible versions across all scored leaves.
    version_ids = [v.pk for _s, v in pairs]
    results: dict[tuple[int, int], GradingResult] = {}
    if version_ids and leaf_ids:
        for r in GradingResult.objects.filter(
            version_id__in=version_ids, question_id__in=leaf_ids
        ).select_related("question"):
            results[(r.version_id, r.question_id)] = r

    # ADR 0117: PDF assignments derive a late-submission penalty per
    # complete row; ``total`` becomes the adjusted score export/approval
    # carry while ``earned_total`` preserves the raw score. Exams (no
    # PdfAssignment profile) get a ``None`` context and are untouched.
    late_ctx = _late_penalty_context(assignment)
    students: list[dict[str, Any]] = []
    complete_totals: list[Decimal] = []
    applicable_cache: dict[int, set[int]] = {}
    for submission, version in pairs:
        if version.pk not in applicable_cache:
            applicable = _exam_version_applicable_ids(version)
            applicable_cache[version.pk] = (
                set(leaf_ids) if applicable is None else applicable & set(leaf_ids)
            )
        applicable_ids = applicable_cache[version.pk]
        per_q: dict[int, str] = {}
        # A version applying no scored leaf questions can never be fully
        # graded — it must not report "complete" with a 0.00 total,
        # which would become an export target writing zero to the LMS.
        complete = bool(applicable_ids)
        for qid in leaf_ids:
            if qid not in applicable_ids:
                per_q[qid] = "n/a"
                continue
            res = results.get((version.pk, qid))
            if res is not None and res.status == GradingResult.Status.GRADED:
                per_q[qid] = _q2(res.score)
            else:
                complete = False
        earned_total: Decimal | None = None
        adjusted_total: Decimal | None = None
        late_penalty = "0.00"
        late = False
        late_detail: dict[str, Any] | None = None
        if complete:
            earned_total = sum((Decimal(per_q[qid]) for qid in applicable_ids), Decimal(0))
            adjusted_total = earned_total
            if late_ctx is not None:
                penalty = penalties_services.compute_penalty(
                    # ADR 0118: staff on-behalf uploads may waive the
                    # penalty; ``late`` still reports truthfully.
                    policy=(None if version.late_penalty_exempt else late_ctx["policy"]),
                    submitted_at=version.submitted_at,
                    due_at=_late_scope_due(late_ctx, submission),
                    earned=earned_total,
                    possible=late_ctx["possible"],
                )
                adjusted_total = Decimal(penalty["adjusted"])
                late_penalty = penalty["penalty"]
                late = penalty["late"]
                late_detail = penalty["detail"]
            complete_totals.append(adjusted_total)
            state_label = "complete"
        else:
            counts["incomplete"] += 1
            state_label = "incomplete"
        # First scored leaf with no graded result — the same jump target
        # the grading matrix exposes per row (None when fully graded).
        first_ungraded = next((qid for qid in leaf_ids if per_q.get(qid) is None), None)
        students.append(
            {
                "submission_id": submission.pk,
                "student_name": submission.display_name,
                "student_name_is_person": _displayed_student_name_is_person(submission),
                "state": state_label,
                "scores": {str(qid): per_q.get(qid) for qid in leaf_ids},
                "total": _q2(adjusted_total) if adjusted_total is not None else None,
                "earned_total": (_q2(earned_total) if earned_total is not None else None),
                "late": late,
                "late_penalty": late_penalty,
                "late_detail": late_detail,
                "version_id": version.pk,
                "first_ungraded_question_id": first_ungraded,
            }
        )

    # Per-question breakdowns are independent of whole-submission totals:
    # once every eligible applicable answer for a leaf is graded, that
    # complete question population contributes statistics even when other
    # questions remain ungraded. Until then, expose the graded/applicable
    # denominator but withhold partial distribution statistics so an
    # incomplete grading pass is not presented as representative.
    questions = []
    for qid, title, points in leaves:
        key = str(qid)
        applicable_count = sum(1 for s in students if s["scores"].get(key) != "n/a")
        graded_vals = [
            Decimal(s["scores"][key]) for s in students if s["scores"].get(key) not in (None, "n/a")
        ]
        graded_count = len(graded_vals)
        question_complete = applicable_count > 0 and graded_count == applicable_count
        questions.append(
            {
                "question_id": qid,
                "title": title,
                "points": str(points) if points is not None else None,
                "graded": graded_count,
                "applicable": applicable_count,
                "complete": question_complete,
                **_distribution(graded_vals if question_complete else []),
            }
        )

    totals = _distribution(complete_totals)
    return {
        "assignment_id": assignment.pk,
        "leaf_question_count": len(leaf_ids),
        "counts": counts,
        "complete_count": totals["count"],
        "totals": totals,
        "per_question": questions,
        "histogram": _histogram(complete_totals),
        "students": students,
    }


def review_csv(*, assignment: Assignment, dataset: dict[str, Any]) -> str:
    """Formula-escaped CSV of the review dataset (P09-01).

    One row per assignment submission in roster order: student name,
    eligibility state, one column per scored leaf (graded score or
    blank), and the authoritative total — present only for fully graded
    eligible submissions, blank otherwise so incomplete/missing work is
    never zeroed.

    Names are the real record names (``Submission.record_name``), not
    the anonymized staff display names: this CSV is a permanent record
    or a re-import artifact, so anonymous grading must not leak into it.
    """
    leaves = _scored_leaves(assignment)
    buf = io.StringIO()
    writer = csv.writer(buf)
    header = (
        ["student_name", "state"]
        + [title for _qid, title, _p in leaves]
        + ["total", "earned_total", "late_penalty"]
    )
    writer.writerow([_formula_escape(c) for c in header])
    by_submission = {s["submission_id"]: s for s in dataset["students"]}
    submissions = sorted(
        Submission.objects.filter(assignment=assignment).select_related(
            "enrollment__student", "enrollment__course"
        ),
        key=lambda s: (s.record_name.lower(), s.pk),
    )
    leaf_ids = [str(qid) for qid, _t, _p in leaves]
    for s in submissions:
        row = by_submission.get(s.pk)
        if row is not None:
            cells = [
                s.record_name,
                row["state"],
                *[row["scores"].get(qid) or "" for qid in leaf_ids],
                row["total"] or "",
                row.get("earned_total") or row["total"] or "",
                row.get("late_penalty") or "",
            ]
        else:
            _v, reason = _gradable_info(s)
            cells = [
                s.record_name,
                reason or s.state,
                *([""] * len(leaf_ids)),
                "",
                "",
                "",
            ]
        writer.writerow([_formula_escape(str(c)) for c in cells])
    return buf.getvalue()


def gradebook_csv(*, assignment: Assignment, dataset: dict[str, Any]) -> str:
    """Canvas gradebook-import CSV for this assignment's approved totals.

    Emits the wide gradebook layout Canvas's importer accepts
    (``GradebookImporter`` in canvas-lms): a ``Student, ID, SIS User ID,
    SIS Login ID, Section`` identity block, one column named after the
    LMS assignment, a ``Points Possible`` row, then one row per student
    with the earned total. Canvas matches rows by user ID first, then
    SIS ids, then the display name, so every identifier we synced is
    emitted.

    Only fully graded (``complete``) students get rows — incomplete,
    missing, and excluded work has no total and must never be zeroed.
    Group submissions fan out to every current member, mirroring the
    LMS export path (ADR 0073). Cells are NOT formula-escaped: the file
    is consumed by Canvas's importer, not a spreadsheet, and an
    apostrophe-prefixed name would fail Canvas's exact-match lookup.
    """
    complete_ids = {
        s["submission_id"]
        for s in dataset["students"]
        if s["state"] == "complete" and s["total"] is not None
    }
    totals = {
        s["submission_id"]: s["total"]
        for s in dataset["students"]
        if s["submission_id"] in complete_ids
    }
    submissions = (
        Submission.objects.filter(assignment=assignment, pk__in=complete_ids)
        .select_related("enrollment__student", "enrollment__course")
        .prefetch_related("submission_group__members__enrollment__student")
    )
    # (sort key, student, total) — one row per Canvas-matched student.
    rows: list[tuple[str, Student, str]] = []
    for submission in submissions:
        total = totals[submission.pk]
        for student in _export_subject_students(submission):
            if student.connection_id is None or student.manually_added:
                continue
            rows.append((student.name.lower(), student, total))
    rows.sort(key=lambda r: (r[0], r[1].provider_user_id))

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Student",
            "ID",
            "SIS User ID",
            "SIS Login ID",
            "Section",
            assignment.name,
        ]
    )
    writer.writerow(["Points Possible", "", "", "", "", str(assignment.points_possible)])
    for _key, student, total in rows:
        writer.writerow(
            [
                student.name,
                student.provider_user_id,
                student.sis_user_id or "",
                student.login_id or "",
                "",
                total,
            ]
        )
    return buf.getvalue()


# --- review approval / export preview (P09-02) -------------------------------


def identity_blockers(*, assignment: Assignment) -> list[dict[str, Any]]:
    """Assignment-wide match blockers for review approval/export.

    Uploaded-scan assignments block only while a scan batch is still
    queued/processing or failed mid-split — matches that are not yet
    visible. Individual CANDIDATE packets are *not* blockers: packets
    the instructor never confirms are simply ignored for grading
    (PLAN.md §3). LMS-imported assignments have no packet surface
    and therefore no identity blockers.
    """
    if assignment.ingestion_mode != "uploaded_scans":
        return []
    return exam_services.unresolved_batch_blockers(assignment=assignment)


def _export_destination(assignment: Assignment) -> dict[str, Any] | None:
    """The LMS write target an approval/preview binds to (P09-02).

    Identity is provider + connection base URL + external assignment
    id — the fields that determine where totals would be written. The
    display name is intentionally excluded: renaming the LMS
    assignment does not change the destination.
    """
    connection = assignment.course.lms_connection
    if connection is None or not assignment.lms_linked:
        return None
    return {
        "provider": connection.provider,
        "base_url": connection.base_url,
        "external_assignment_id": assignment.external_assignment_id,
    }


def review_approval_state(*, assignment: Assignment) -> dict[str, Any]:
    """Latest review approval plus its currency against live state.

    An approval is current only while its bound ``grading_revision``
    equals the assignment's current one AND its bound export
    destination matches the course's current LMS connection/target —
    reconnecting or retargeting invalidates it just like a score
    change, without deleting the audit record.
    """
    approval = assignment.review_approvals.first()
    approval_current = False
    if approval is not None and approval.grading_revision == assignment.grading_revision:
        approval_current = (approval.snapshot or {}).get("destination") == _export_destination(
            assignment
        )
    return {
        "grading_revision": assignment.grading_revision,
        "approval": approval,
        "approval_current": approval_current,
        "blockers": identity_blockers(assignment=assignment),
    }


def approve_review(*, assignment: Assignment, actor: User) -> ReviewApproval:
    """Record instructor acknowledgment of the exact current review state.

    Blocked (409 with the blocker list) while scan batches remain
    unresolved. The approval binds ``grading_revision`` and a snapshot of
    the review dataset under the assignment row lock, so a concurrent
    grading mutation either lands first (and is reflected in the bound
    revision) or makes this approval stale immediately — never silently
    approves a state the instructor did not see.
    """
    with transaction.atomic():
        locked = Assignment.objects.select_for_update().get(pk=assignment.pk)
        blockers = identity_blockers(assignment=locked)
        if blockers:
            raise ConflictError(
                "Review approval is blocked by unresolved exam matches.",
                payload={"blockers": blockers},
            )
        dataset = review_dataset(assignment=locked)
        return ReviewApproval.objects.create(
            assignment=locked,
            approved_by=actor,
            grading_revision=locked.grading_revision,
            snapshot={
                "counts": dataset["counts"],
                "complete_count": dataset["complete_count"],
                "totals": dataset["totals"],
                "students": dataset["students"],
                "destination": _export_destination(locked),
            },
        )


def _per_version_point_totals(*, assignment: Assignment) -> list[dict[str, Any]]:
    """Max points per exam version present among gradable submissions.

    A question absent from a version is excluded from that version's
    denominator, so versions can have different totals (ADR 0058). The
    LMS assignment has one fixed point value — exports send the raw
    earned score, so differing totals are surfaced as a warning.
    """
    from apps.exams import services as exam_services

    points = {pk: p for pk, _t, p in _scored_leaves(assignment)}
    scored = set(points)
    submissions = list(
        Submission.objects.filter(assignment=assignment).select_related(
            "enrollment__student", "enrollment__course"
        )
    )
    seen: set[int] = set()
    out: list[dict[str, Any]] = []
    for _s, version in _gradable_versions(submissions):
        packet = version.exam_packet
        if packet is None:
            continue
        template_version = exam_services.packet_version(packet)
        if template_version is None or template_version.pk in seen:
            continue
        seen.add(template_version.pk)
        applicable = _exam_version_applicable_ids(version)
        applicable_ids = scored if applicable is None else applicable & scored
        max_points = sum(
            (p for q in applicable_ids if (p := points.get(q)) is not None),
            Decimal(0),
        )
        out.append(
            {
                "version_label": template_version.label,
                "max_points": _q2(max_points),
            }
        )
    return out


def export_preview(*, assignment: Assignment) -> dict[str, Any]:
    """Bound export preview: destination, score snapshot, blockers (P09-02).

    Everything — dataset, revision, destination, approval state, and
    blockers — is read inside one transaction holding the assignment
    row lock, the same lock every grading-relevant mutation takes to
    bump ``grading_revision``. A concurrent score/attempt/identity
    change therefore cannot interleave: the preview either reflects
    the pre-mutation state fully or waits and reflects the new one,
    never a mix labeled with the wrong revision. The payload carries
    the bound ``grading_revision`` so a later export can verify the
    reviewed revision still matches before any remote write. Only
    fully graded eligible submissions contribute student totals —
    incomplete/missing work is labeled by ``counts`` and never
    exported as zero.
    """
    with transaction.atomic():
        locked = Assignment.objects.select_for_update().get(pk=assignment.pk)
        dataset = review_dataset(assignment=locked)
        destination = _export_destination(locked)
        if destination is not None:
            destination = {**destination, "name": locked.name}
        state = review_approval_state(assignment=locked)
        version_totals = _per_version_point_totals(assignment=locked)
        distinct_totals = {t["max_points"] for t in version_totals}
        warnings = ["per_version_totals_differ"] if len(distinct_totals) > 1 else []
        return {
            "assignment_id": locked.pk,
            "grading_revision": state["grading_revision"],
            "destination": destination,
            "approval": state["approval"],
            "approval_current": state["approval_current"],
            "blockers": state["blockers"],
            "counts": dataset["counts"],
            "complete_count": dataset["complete_count"],
            # Raw earned totals are exported unscaled; when exam versions
            # have different point totals the LMS assignment total cannot
            # represent them fairly — surface the caveat (ADR 0058).
            "version_totals": version_totals,
            "warnings": warnings,
            "students": [
                {
                    "submission_id": s["submission_id"],
                    "student_name": s["student_name"],
                    "total": s["total"],
                }
                for s in dataset["students"]
                if s["state"] == "complete"
            ],
            # ADR 0072: accepted LMS writes made stale by post-export
            # regrade resolutions — explicit divergence until the
            # instructor re-approves and runs the targeted re-export.
            "needs_reexport": len(
                {
                    row["provider_user_id"]
                    for row in ExportItem.objects.filter(
                        batch__assignment=locked, needs_reexport=True
                    ).values("provider_user_id")
                }
            ),
        }


# --- controlled grade export (P09-04) ----------------------------------------
#
# Policies: ADR 0035 (per-student outcomes, uncertain reconciliation,
# corrective repair) and ADR 0036 (per-write rechecks, stop-on-
# invalidation, no rollback of accepted writes). Export is always an
# explicit action by staff permitted under the course grade-export
# policy (ADR 0136) bound to a *current* review approval;
# nothing exports automatically, missing/incomplete work is never
# zeroed, and no comments are sent (PLAN.md §3/Phase 9).


KIND_EXPORT = "grading.export"


def _export_item_keys(course: Any, lms_connection: Any) -> list[str]:
    """One job item per pending export item in the course.

    Course-scoped like the other sync kinds: ``create_job`` dedups on
    kind+course, so concurrent exports for different assignments share
    one active job whose items are keyed by ``ExportItem`` pk.
    """
    if course is None:
        return []
    return [
        str(pk)
        for pk in ExportItem.objects.filter(
            batch__assignment__course=course, status=ExportItem.Status.PENDING
        ).values_list("pk", flat=True)
    ]


def _ensure_export_items(job: Any, batch: ExportBatch) -> None:
    """Append JobItems for ``batch``'s pending items missing from ``job``.

    Mirrors ``exams.services._ensure_keyed_item``: the resolver only
    returns currently-pending units, so items created after the job
    resolved (or belonging to a batch enqueued into an already-active
    job) need explicit items; ``total_items`` stays consistent.
    """
    from apps.jobs.models import Job, JobItem

    existing = set(JobItem.objects.filter(job=job).values_list("key", flat=True))
    max_pos = (
        JobItem.objects.filter(job=job)
        .order_by("-position")
        .values_list("position", flat=True)
        .first()
    )
    position = (max_pos or 0) + 1
    added = 0
    for export_item in batch.items.filter(status=ExportItem.Status.PENDING).order_by(
        "position", "id"
    ):
        key = str(export_item.pk)
        if key in existing:
            continue
        JobItem.objects.create(job=job, key=key, position=position)
        position += 1
        added += 1
    if added:
        Job.objects.filter(pk=job.pk).update(total_items=F("total_items") + added)


def _enqueue_export(batch: ExportBatch, *, actor: User) -> Any:
    """Attach ``batch`` to the course's active export job (or a new one).

    Same dedup/ensure pattern as ``enqueue_batch_split``: one active
    ``grading.export`` job per course; each attempt runs in one
    transaction so items and the post-commit dispatch publish commit
    atomically.
    """
    from apps.jobs.models import Job
    from apps.jobs.services import create_job

    course = batch.assignment.course
    for _attempt in range(2):
        with transaction.atomic():
            job, _created = create_job(kind=KIND_EXPORT, actor=actor, course=course)
            locked = Job.objects.select_for_update().get(pk=job.pk)
            if locked.status in Job.ACTIVE_STATUSES:
                _ensure_export_items(locked, batch)
                ExportBatch.objects.filter(pk=batch.pk).update(job=locked)
                batch.job = locked
                return locked
    ExportBatch.objects.filter(pk=batch.pk).update(job=job)
    batch.job = job
    return job


def _export_subject_students(submission: Submission) -> list[Student]:
    """Provider export targets for one submission (ADR 0073).

    Individual submissions resolve to their enrollment's student; group
    submissions fan out to every current group member — each member's
    LMS row receives the shared total.
    """
    if submission.enrollment_id is not None:
        enrollment = submission.enrollment
        return [enrollment.student] if enrollment is not None else []
    group = submission.submission_group
    if group is None:
        return []
    return [
        member.enrollment.student
        for member in group.members.select_related("enrollment__student")
        if member.enrollment is not None
    ]


def start_export(*, assignment: Assignment, actor: User) -> ExportBatch:
    """Create an export batch bound to the current approval (P09-04).

    Runs under the assignment row lock shared with every
    grading-relevant mutation: the approval currency check, blocker
    check, destination binding, and immutable per-student targets are
    all captured atomically, so the batch can never bind a state the
    instructor did not approve. Only fully graded eligible students
    from the approval snapshot become items — incomplete, missing,
    and excluded work produces no item and is never zeroed.
    """
    with transaction.atomic():
        locked = Assignment.objects.select_for_update().get(pk=assignment.pk)
        state = review_approval_state(assignment=locked)
        approval = state["approval"]
        if approval is None or not state["approval_current"]:
            raise ConflictError(
                "Review approval is missing or stale; "
                "approve the current review state before exporting."
            )
        if state["blockers"]:
            raise ConflictError(
                "Export is blocked by unresolved exam matches.",
                payload={"blockers": state["blockers"]},
            )
        destination = _export_destination(locked)
        course = locked.course
        if destination is None or not course.external_course_id:
            raise ConflictError("This assignment is not linked to an LMS course.")

        targets = [
            s
            for s in (approval.snapshot or {}).get("students", [])
            if s.get("state") == "complete" and s.get("total") is not None
        ]
        submissions = {
            s.pk: s
            for s in Submission.objects.filter(pk__in=[t["submission_id"] for t in targets])
            .select_related("enrollment__student", "enrollment__course")
            .prefetch_related("submission_group__members__enrollment__student")
        }
        batch = ExportBatch.objects.create(
            assignment=locked,
            approval=approval,
            requested_by=actor,
            grading_revision=locked.grading_revision,
            destination=destination,
        )
        position = 0
        for target in targets:
            submission = submissions.get(target["submission_id"])
            if submission is None:
                continue
            for student in _export_subject_students(submission):
                ExportItem.objects.create(
                    batch=batch,
                    submission=submission,
                    position=position,
                    student_name=student.name,
                    provider_user_id=student.provider_user_id,
                    intended_total=Decimal(str(target["total"])),
                )
                position += 1
        _enqueue_export(batch, actor=actor)
        return batch


def mark_reexport_if_changed(*, assignment: Assignment, submission: Submission) -> None:
    """Flag the student's latest accepted export item when their current
    total differs from what LMS received (ADR 0072).

    "Previously exported" means the student's latest ``ExportItem``
    reached ``ACCEPTED`` — in-flight, failed, and unreconciled items are
    not exported state and resolve through the existing reconcile path.
    The comparison is against the item's stored ``intended_total``
    snapshot, so a resolution that nets to the same total marks nothing —
    and a later resolution that reconverges the total clears the mark.
    """
    dataset = review_dataset(assignment=assignment)
    current = next(
        (s["total"] for s in dataset["students"] if s["submission_id"] == submission.pk),
        None,
    )
    current_total = Decimal(str(current)) if current is not None else None
    # Group submissions fan the shared total out to every member's
    # LMS row, so each member's latest accepted item is evaluated.
    for student in _export_subject_students(submission):
        item = (
            ExportItem.objects.filter(
                batch__assignment=assignment,
                provider_user_id=student.provider_user_id,
                status=ExportItem.Status.ACCEPTED,
            )
            .order_by("-id")
            .first()
        )
        if item is None:
            continue
        ExportItem.objects.filter(pk=item.pk).update(
            needs_reexport=current_total != item.intended_total,
            updated_at=timezone.now(),
        )


def start_reexport(*, assignment: Assignment, actor: User) -> ExportBatch:
    """Create a targeted re-export batch for diverged students (ADR 0072).

    Same approval/destination/blocker binding as ``start_export`` — the
    instructor must re-approve after grading settles, then this writes
    ONLY the students whose latest accepted export total differs from
    the approved snapshot total. Students absent from the approved
    complete set are skipped: their divergence stays visible via
    ``needs_reexport`` marks rather than being silently zeroed.
    """
    with transaction.atomic():
        locked = Assignment.objects.select_for_update().get(pk=assignment.pk)
        state = review_approval_state(assignment=locked)
        approval = state["approval"]
        if approval is None or not state["approval_current"]:
            raise ConflictError(
                "Review approval is missing or stale; "
                "approve the current review state before re-exporting."
            )
        if state["blockers"]:
            raise ConflictError(
                "Export is blocked by unresolved exam matches.",
                payload={"blockers": state["blockers"]},
            )
        destination = _export_destination(locked)
        course = locked.course
        if destination is None or not course.external_course_id:
            raise ConflictError("This assignment is not linked to an LMS course.")

        # "Previously exported" = the student's latest item reached
        # ACCEPTED. Divergence is computed against the approved snapshot
        # totals — not just the needs_reexport flag — so totals changed
        # by ANY post-export mutation (resolutions, publish regrades,
        # manual edits) are caught, and net-same totals write nothing.
        latest_accepted: dict[str, ExportItem] = {}
        for item in (
            ExportItem.objects.filter(batch__assignment=locked, status=ExportItem.Status.ACCEPTED)
            .order_by("provider_user_id", "-id")
            .only("provider_user_id", "intended_total")
        ):
            latest_accepted.setdefault(item.provider_user_id, item)

        targets = [
            s
            for s in (approval.snapshot or {}).get("students", [])
            if s.get("state") == "complete" and s.get("total") is not None
        ]
        submissions = {
            s.pk: s
            for s in Submission.objects.filter(pk__in=[t["submission_id"] for t in targets])
            .select_related("enrollment__student", "enrollment__course")
            .prefetch_related("submission_group__members__enrollment__student")
        }
        diverged: list[tuple[dict[str, Any], Submission, Student]] = []
        for target in targets:
            submission = submissions.get(target["submission_id"])
            if submission is None:
                continue
            for student in _export_subject_students(submission):
                accepted_item = latest_accepted.get(student.provider_user_id)
                if (
                    accepted_item is not None
                    and Decimal(str(target["total"])) != accepted_item.intended_total
                ):
                    diverged.append((target, submission, student))
        if not diverged:
            raise ConflictError("No previously exported totals differ from the approved state.")

        batch = ExportBatch.objects.create(
            assignment=locked,
            approval=approval,
            requested_by=actor,
            grading_revision=locked.grading_revision,
            destination=destination,
            reexport=True,
        )
        for position, (target, submission, student) in enumerate(diverged):
            ExportItem.objects.create(
                batch=batch,
                submission=submission,
                position=position,
                student_name=student.name,
                provider_user_id=student.provider_user_id,
                intended_total=Decimal(str(target["total"])),
            )
        _enqueue_export(batch, actor=actor)
        return batch


def _export_item_recheck(export_item: ExportItem) -> str | None:
    """Return a reason the item's write must not proceed, else None.

    ADR 0036: before EVERY remote write, re-verify from fresh state —
    bound revision, approval currency, destination, empty blockers —
    plus that the submission still resolves to the approved provider
    target. ``grading_revision`` equality subsumes every grading,
    attempt, and identity mutation because each bumps it atomically.
    """
    batch = export_item.batch
    assignment = (
        Assignment.objects.select_related("course__lms_connection")
        .filter(pk=batch.assignment_id)
        .first()
    )
    if assignment is None:
        return "assignment_removed"
    course = assignment.course
    connection = course.lms_connection
    if connection is None or not course.external_course_id:
        return "destination_removed"
    if _export_destination(assignment) != batch.destination:
        return "destination_changed"
    if assignment.grading_revision != batch.grading_revision:
        return "revision_changed"
    if identity_blockers(assignment=assignment):
        return "blockers_present"
    state = review_approval_state(assignment=assignment)
    if state["approval"] is None or not state["approval_current"]:
        return "approval_stale"
    # The item's stored target is mutable row data — verify it still
    # equals the total the bound approval actually approved, so a
    # tampered or drifted item can never send an unapproved score.
    approval = batch.approval
    if approval is None:
        return "approval_missing"
    approved_total = None
    for s in (approval.snapshot or {}).get("students", []):
        if s.get("submission_id") == export_item.submission_id:
            approved_total = s.get("total")
            break
    if approved_total is None or Decimal(str(approved_total)) != export_item.intended_total:
        return "snapshot_mismatch"
    # The approved provider target must still belong to the
    # submission's subject — a roster/identity drift that escaped the
    # revision guard must never redirect a write. Group submissions
    # accept any current member's provider id.
    submission = export_item.submission
    if submission is not None:
        subjects = _export_subject_students(submission)
        valid_targets = {s.provider_user_id for s in subjects}
        if export_item.provider_user_id not in valid_targets:
            return "target_changed"
        target = next(
            (s for s in subjects if s.provider_user_id == export_item.provider_user_id), None
        )
        if target is not None and (target.connection_id is None or target.manually_added):
            return "roster_row_not_lms_exportable"
    return None


def _finish_export_item(export_item: ExportItem, status: str, *, error: str = "") -> None:
    ExportItem.objects.filter(pk=export_item.pk).update(
        status=status,
        error=error[:2000],
        finished_at=timezone.now(),
        updated_at=timezone.now(),
    )
    if status == ExportItem.Status.ACCEPTED:
        # ADR 0072: an accepted write supersedes this student's stale
        # marks — but only proves LMS holds THIS item's intended_total.
        # When grading state moved while the write was in flight (a newer
        # resolution landed), re-derive the mark against the now-latest
        # accepted item so a newer divergence is never silently erased.
        ExportItem.objects.filter(
            batch__assignment_id=export_item.batch.assignment_id,
            provider_user_id=export_item.provider_user_id,
            needs_reexport=True,
        ).update(needs_reexport=False)
        assignment = Assignment.objects.filter(pk=export_item.batch.assignment_id).first()
        submission = export_item.submission
        if (
            assignment is not None
            and submission is not None
            and assignment.grading_revision != export_item.batch.grading_revision
        ):
            mark_reexport_if_changed(assignment=assignment, submission=submission)


def export_grade_item(item: Any, _job: Any) -> None:
    """JobItem handler: one approved student total → one remote write.

    Rechecks eligibility immediately before the write (ADR 0036),
    records ``SENT`` before dispatch so a worker lost mid-request
    leaves an auditable ambiguous state, then persists the outcome:
    ``ACCEPTED`` on success, ``UNCERTAIN`` on ambiguous provider
    failure (never auto-retried — ADR 0035), ``FAILED`` on definite
    rejection, ``NOT_SENT`` when invalidated. Unexpected errors are
    recorded then re-raised so the JobItem fails honestly.
    """
    from apps.jobs.services import sanitize_error
    from apps.lms.adapter import LMSAmbiguousError, LMSError
    from apps.lms.registry import adapter_for_connection

    try:
        export_item = (
            ExportItem.objects.select_related(
                "batch__assignment__course__lms_connection",
                "submission__enrollment__student",
                "submission__enrollment__course",
            )
            .filter(pk=int(item.key))
            .first()
        )
    except (TypeError, ValueError):
        export_item = None
    if export_item is None:
        return
    if export_item.status == ExportItem.Status.SENT:
        # A previous delivery dispatched the write but never recorded
        # the outcome (worker loss). The remote state is unknowable —
        # mark uncertain for reconciliation, never blindly rewrite.
        _finish_export_item(
            export_item,
            ExportItem.Status.UNCERTAIN,
            error="Worker lost after dispatch; remote outcome unknown.",
        )
        return
    if export_item.status != ExportItem.Status.PENDING:
        return

    reason = _export_item_recheck(export_item)
    if reason is not None:
        _finish_export_item(
            export_item, ExportItem.Status.NOT_SENT, error=f"Export invalidated: {reason}."
        )
        return

    batch = export_item.batch
    assignment = batch.assignment
    course = assignment.course
    connection = course.lms_connection
    assert connection is not None  # recheck guarantees it
    assert course.external_course_id  # recheck guarantees it

    ExportItem.objects.filter(pk=export_item.pk).update(
        status=ExportItem.Status.SENT,
        attempts=F("attempts") + 1,
        sent_at=timezone.now(),
        updated_at=timezone.now(),
    )
    try:
        adapter = adapter_for_connection(connection)
        # Total-only passback: no comment is ever sent (PLAN.md §3).
        adapter.update_grade(
            course.external_course_id,
            assignment.external_assignment_id,
            export_item.provider_user_id,
            export_item.intended_total,
        )
    except LMSAmbiguousError as exc:
        _finish_export_item(export_item, ExportItem.Status.UNCERTAIN, error=sanitize_error(exc))
    except LMSError as exc:
        _finish_export_item(export_item, ExportItem.Status.FAILED, error=sanitize_error(exc))
    except Exception as exc:
        _finish_export_item(export_item, ExportItem.Status.FAILED, error=sanitize_error(exc))
        raise
    else:
        _finish_export_item(export_item, ExportItem.Status.ACCEPTED)


def _batch_outcome_counts(batch: ExportBatch) -> dict[str, int]:
    counts = {status: 0 for status, _label in ExportItem.Status.choices}
    for row in ExportItem.objects.filter(batch=batch).values("status").annotate(n=Count("id")):
        counts[row["status"]] = row["n"]
    return counts


def export_batch_status(batch: ExportBatch) -> str:
    """Derived batch status: job state while active, else item outcomes."""
    job = batch.job
    if job is not None and job.status in Job.ACTIVE_STATUSES:
        return job.status
    if job is not None and job.status == Job.Status.CANCELLED:
        return "cancelled"
    counts = _batch_outcome_counts(batch)
    total = sum(counts.values())
    accepted = counts[ExportItem.Status.ACCEPTED]
    if total == 0 or accepted == total:
        return "succeeded"
    if accepted == 0:
        return "failed"
    return "partial"


def _export_items_abandoned(job: Any, keys: Any, reason: str) -> None:
    """Mark pending ExportItems terminal when their JobItems are skipped.

    Job cancellation or requester revocation abandons items without
    running the handler; without this hook the ExportItems would stay
    ``pending`` and a later export job's resolver could pick them up —
    sending writes the instructor never re-authorized (ADR 0036).
    """
    pks = [int(k) for k in keys if str(k).isdigit()]
    if not pks:
        return
    ExportItem.objects.filter(pk__in=pks, status=ExportItem.Status.PENDING).update(
        status=ExportItem.Status.NOT_SENT,
        error=f"Export {reason} before this item ran.",
        finished_at=timezone.now(),
        updated_at=timezone.now(),
    )


def export_batches(*, assignment: Assignment) -> list[dict[str, Any]]:
    """Export batch summaries newest-first for the review UI."""
    batches = (
        ExportBatch.objects.filter(assignment=assignment)
        .select_related("job", "approval", "requested_by", "assignment")
        .order_by("-created_at", "-pk")[:20]
    )
    return [
        {
            "id": b.pk,
            "assignment_id": b.assignment_id,
            "status": export_batch_status(b),
            "grading_revision": b.grading_revision,
            "destination": {**b.destination, "name": b.assignment.name},
            "requested_by_email": b.requested_by.email if b.requested_by else None,
            "created_at": b.created_at,
            "outcome_counts": _batch_outcome_counts(b),
            "reexport": b.reexport,
        }
        for b in batches
    ]


def _export_item_display_name(item: ExportItem) -> str:
    """Staff-facing name for an export item: the enrollment's display
    name (anonymized when the course setting is on). The stored
    ``student_name`` snapshot is the audit record and stays real; it is
    only the fallback when the submission/enrollment was deleted."""
    submission = item.submission
    if submission is not None:
        return submission.display_name
    return item.student_name


def export_batch_detail(*, assignment: Assignment, batch_id: int) -> dict[str, Any] | None:
    """One batch with its per-student outcomes, or None when absent."""
    batch = (
        ExportBatch.objects.filter(pk=batch_id, assignment=assignment)
        .select_related("job", "approval", "requested_by")
        .first()
    )
    if batch is None:
        return None
    item_rows = (
        batch.items.select_related(
            "submission__enrollment__student", "submission__enrollment__course"
        )
        .prefetch_related("submission__versions")
        .all()
    )
    items: list[dict[str, Any]] = []
    for i in item_rows:
        active = active_version(i.submission) if i.submission is not None else None
        items.append(
            {
                "id": i.pk,
                "submission_id": i.submission_id,
                "version_id": active.pk if active is not None else None,
                "student_name": _export_item_display_name(i),
                "provider_user_id": i.provider_user_id,
                "intended_total": str(i.intended_total),
                "status": i.status,
                "attempts": i.attempts,
                "error": i.error or None,
                "needs_reexport": i.needs_reexport,
            }
        )
    return {
        "id": batch.pk,
        "assignment_id": batch.assignment_id,
        "status": export_batch_status(batch),
        "job_status": batch.job.status if batch.job else None,
        "grading_revision": batch.grading_revision,
        "destination": {**batch.destination, "name": batch.assignment.name},
        "approval_id": batch.approval_id,
        "requested_by_email": batch.requested_by.email if batch.requested_by else None,
        "created_at": batch.created_at,
        "outcome_counts": _batch_outcome_counts(batch),
        "reexport": batch.reexport,
        "items": items,
    }


def _remote_submissions_by_user(
    adapter: Any, *, course_id: str, assignment_id: str
) -> dict[str, Any]:
    """Provider submissions for the export target, keyed by user id.

    Pages through ``list_submissions``; the highest-attempt record per
    user wins so read-back resolves the current remote state.
    """
    submissions: dict[str, Any] = {}
    page: int | str = 1
    while True:
        chunk = adapter.list_submissions(course_id, assignment_id, page=page, per_page=100)
        for submission in chunk.items:
            current = submissions.get(submission.user_id)
            if current is None or submission.attempt > current.attempt:
                submissions[submission.user_id] = submission
        if chunk.next_page is None:
            return submissions
        page = chunk.next_page


def _reconcile_uncertain_items(batch: ExportBatch) -> None:
    """Read-back reconcile a batch's UNCERTAIN items (ADR 0035).

    Remote score equal to the approved total → ``ACCEPTED``; definite
    absence or a different remote value → ``FAILED`` (retryable); a
    failed read-back leaves the item ``UNCERTAIN`` — it is never
    blindly rewritten.
    """
    from apps.jobs.services import sanitize_error
    from apps.lms.registry import adapter_for_connection

    uncertain = list(batch.items.filter(status=ExportItem.Status.UNCERTAIN))
    if not uncertain:
        return
    assignment = (
        Assignment.objects.select_related("course__lms_connection")
        .filter(pk=batch.assignment_id)
        .first()
    )
    course = assignment.course if assignment is not None else None
    connection = course.lms_connection if course is not None else None
    # The read-back must hit the SAME LMS the write went to: if the
    # connection/provider/base URL or assignment target changed since
    # the batch was bound, reconciling against the current destination
    # could misstate the original write's outcome. Leave items
    # uncertain and explain — retry already refuses stale bindings.
    destination = _export_destination(assignment) if assignment is not None else None
    if (
        course is None
        or connection is None
        or not course.external_course_id
        or destination != batch.destination
    ):
        for item in uncertain:
            ExportItem.objects.filter(pk=item.pk).update(
                error=(
                    f"{item.error} Reconciliation skipped: the LMS "
                    "destination no longer matches this export's bound "
                    "target; the original write cannot be verified."
                ).strip()[:2000],
                updated_at=timezone.now(),
            )
        return
    try:
        adapter = adapter_for_connection(connection)
        remote = _remote_submissions_by_user(
            adapter,
            course_id=course.external_course_id,
            assignment_id=str(batch.destination.get("external_assignment_id", "")),
        )
    except Exception as exc:
        detail = sanitize_error(exc)
        for item in uncertain:
            ExportItem.objects.filter(pk=item.pk).update(
                error=(f"{item.error} Reconciliation failed: {detail}".strip())[:2000],
                updated_at=timezone.now(),
            )
        return
    for item in uncertain:
        submission = remote.get(item.provider_user_id)
        if submission is None:
            _finish_export_item(
                item,
                ExportItem.Status.FAILED,
                error="Reconciled: no remote submission found; the write did not land.",
            )
        elif submission.score is not None and submission.score == item.intended_total:
            _finish_export_item(
                item,
                ExportItem.Status.ACCEPTED,
                error="Reconciled: remote score matches the approved total.",
            )
        else:
            _finish_export_item(
                item,
                ExportItem.Status.FAILED,
                error=(
                    f"Reconciled: remote score {submission.score} differs from "
                    f"approved {item.intended_total}."
                ),
            )


def reconcile_export(*, assignment: Assignment, batch_id: int) -> ExportBatch | None:
    """Reconcile a batch's UNCERTAIN items via provider read-back (P09-05).

    Read-only against the provider — safe to run while other export
    work is in flight, and it never triggers a remote write.
    """
    batch = ExportBatch.objects.filter(pk=batch_id, assignment=assignment).first()
    if batch is None:
        return None
    _reconcile_uncertain_items(batch)
    return batch


def retry_export(*, assignment: Assignment, batch_id: int, actor: User) -> ExportBatch | None:
    """Re-enqueue a batch's FAILED items for another write attempt (P09-05).

    Only definite failures retry, and only while the batch's bound
    approval, revision, and destination are still current — anything
    else requires a new approved export (ADR 0035/0036). ``UNCERTAIN``
    items are never retried directly; they must be reconciled first.
    """
    with transaction.atomic():
        locked = Assignment.objects.select_for_update().get(pk=assignment.pk)
        batch = (
            ExportBatch.objects.select_for_update().filter(pk=batch_id, assignment=locked).first()
        )
        if batch is None:
            return None
        job = batch.job
        if job is not None and job.status in Job.ACTIVE_STATUSES:
            raise ConflictError("This export is still running; wait for it to finish.")
        state = review_approval_state(assignment=locked)
        if (
            state["approval"] is None
            or not state["approval_current"]
            or state["blockers"]
            or locked.grading_revision != batch.grading_revision
            or _export_destination(locked) != batch.destination
        ):
            raise ConflictError(
                "The approved state this export was bound to is no longer "
                "current; approve the review again and start a new export."
            )
        failed = batch.items.filter(status=ExportItem.Status.FAILED)
        if not failed.exists():
            raise ConflictError("This export has no failed items to retry.")
        ExportItem.objects.filter(
            pk__in=failed.values("pk"), status=ExportItem.Status.FAILED
        ).update(
            status=ExportItem.Status.PENDING,
            error="",
            finished_at=None,
            updated_at=timezone.now(),
        )
        _enqueue_export(batch, actor=actor)
        return batch


from apps.jobs.models import Job  # noqa: E402
from apps.jobs.registry import register_job_kind  # noqa: E402

register_job_kind(
    KIND_EXPORT,
    export_grade_item,
    item_keys=_export_item_keys,
    on_abandoned=_export_items_abandoned,
    member_roles=(CourseMember.Role.INSTRUCTOR, CourseMember.Role.TA),
)


# --- viewer state / rotation (P07-01) --------------------------------------


def version_workspace(*, version: SubmissionVersion) -> dict[str, Any]:
    """Workspace payload for the grading PDF pane: version identity plus
    its imported files (downloadable via the private file endpoint)."""
    files = [
        {
            "id": f.pk,
            "filename": f.filename,
            "position": f.position,
            "page_count": f.page_count,
            "status": f.status,
        }
        for f in version.files.order_by("position", "id")
    ]
    submission = version.submission
    assignment = submission.assignment
    # Per-leaf grading status strip (P07-03): leaf = question with no
    # children in this assignment.
    parent_ids = Question.objects.filter(parent__assignment=assignment).values_list(
        "parent_id", flat=True
    )
    leaves = Question.objects.filter(assignment=assignment).exclude(pk__in=parent_ids)
    statuses = {
        row["question_id"]: row["status"]
        for row in GradingResult.objects.filter(version=version, question__in=leaves)
        .order_by("question_id")
        .values("question_id", "status")
    }
    # Per-question template regions (uploaded scans only): packet page i
    # is template page i, so a marked rect frames the grading default
    # view. Regions come from the template's *current* revision — they
    # are instructor-authored view hints on the latest layout, and
    # packets split against an older revision should still pick them
    # up. LMS-imported versions have no packet and get an empty map.
    question_regions: dict[str, list[dict[str, Any]]] = {}
    packet = version.exam_packet
    packet_id = packet.pk if packet is not None else None
    packet_page_count = len(packet.page_map) if packet is not None else None
    if packet is not None:
        from apps.exams import services as exam_services

        revision = exam_services.packet_current_revision(packet)
        packet_pages = len(packet.page_map)
        for region in (revision.regions if revision else None) or []:
            if region.get("kind") != "question" or region.get("question_id") is None:
                continue
            page = int(region.get("page", 0))
            if page >= packet_pages:
                continue
            question_regions.setdefault(str(region["question_id"]), []).append(
                {"page": page, "rect": region.get("rect")}
            )
        for regions in question_regions.values():
            regions.sort(key=lambda r: r["page"])
    applicable = _exam_version_applicable_ids(version)
    # Per-attempt question page selections (P23-01, ADR 0074): only PDF
    # assignments have them; other assignment kinds get an empty list.
    page_selections: list[dict[str, Any]] = []
    if getattr(assignment, "pdf_assignment", None) is not None:
        from apps.pdfassignments import selections as pdf_selections

        page_selections = pdf_selections.selections_for_version(version)
    return {
        "version": {
            "id": version.pk,
            "attempt": version.attempt,
            "source_type": version.source_type,
            "superseded": version.superseded,
            "excused": version.excused,
            "student_name": submission.display_name,
            "state": submission.state,
        },
        # Leaf question ids applicable on this student's exam version;
        # ``None`` means unrestricted (LMS imports / single-version
        # exams where every leaf applies). The UI renders the rest as
        # not-applicable rather than gradable cells (ADR 0058).
        "applicable_question_ids": (sorted(applicable) if applicable is not None else None),
        "files": files,
        "question_regions": question_regions,
        # Packet-backed versions can offer the student-ink enhanced
        # scan render (per-view toggle) via the packet page endpoint.
        "packet_id": packet_id,
        "packet_page_count": packet_page_count,
        "page_selections": page_selections,
        "results": [
            {"question_id": q.pk, "status": statuses.get(q.pk)}
            for q in leaves.order_by("position", "id")
        ],
    }


def get_viewer_state(
    *, user: User, version: SubmissionVersion, question: Question
) -> dict[str, Any] | None:
    from apps.grading.models import ViewerState

    state = ViewerState.objects.filter(user=user, version=version, question=question).first()
    if state is None:
        return None
    return {
        "file_id": state.file_id,
        "page": state.page,
        "zoom": str(state.zoom),
        "anchor_x": str(state.anchor_x),
        "anchor_y": str(state.anchor_y),
    }


def save_viewer_state(
    *,
    user: User,
    version: SubmissionVersion,
    question: Question,
    file_id: int,
    page: int,
    zoom: Any,
    anchor_x: Any,
    anchor_y: Any,
) -> dict[str, Any]:
    """Upsert the caller's saved view for (version, question)."""
    from apps.grading.models import ViewerState

    submission_file = SubmissionFile.objects.filter(
        pk=file_id, version=version, status=SubmissionFile.Status.IMPORTED
    ).first()
    if submission_file is None:
        raise exceptions.ValidationError({"file_id": "File does not belong to this version."})
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        raise exceptions.ValidationError({"page": "Page must be a positive integer."})
    if submission_file.page_count is not None and page > submission_file.page_count:
        raise exceptions.ValidationError({"page": "Page is beyond the end of this file."})

    # Anchors are normalized page coordinates stored at 4dp — the shared
    # 2dp score-input rule does not apply to them.
    anchor_quantum = Decimal("0.0001")

    def _unit(value: Any, field: str) -> Decimal:
        d = _decimal_input(value, field, quantum=anchor_quantum)
        if d < ZERO or d > Decimal("1"):
            raise exceptions.ValidationError({field: "Must be between 0 and 1."})
        return d

    zoom_d = _decimal_input(zoom, "zoom")
    if zoom_d <= ZERO or zoom_d > Decimal("8"):
        raise exceptions.ValidationError({"zoom": "Zoom must be between 0 and 8."})
    state, _ = ViewerState.objects.update_or_create(
        user=user,
        version=version,
        question=question,
        defaults={
            "file": submission_file,
            "page": page,
            "zoom": zoom_d,
            "anchor_x": _unit(anchor_x, "anchor_x"),
            "anchor_y": _unit(anchor_y, "anchor_y"),
        },
    )
    return {
        "file_id": state.file_id,
        "page": state.page,
        "zoom": str(state.zoom),
        "anchor_x": str(state.anchor_x),
        "anchor_y": str(state.anchor_y),
    }


def get_file_rotation(*, user: User, file: SubmissionFile) -> int:
    from apps.grading.models import ViewerRotation

    row = ViewerRotation.objects.filter(user=user, file=file).first()
    return row.rotation if row else 0


def save_file_rotation(*, user: User, file: SubmissionFile, rotation: Any) -> int:
    """Set the caller's rotation preference for one file (0/90/180/270)."""
    from apps.grading.models import ViewerRotation

    if (
        isinstance(rotation, bool)
        or not isinstance(rotation, int)
        or rotation
        not in (
            0,
            90,
            180,
            270,
        )
    ):
        raise exceptions.ValidationError({"rotation": "Rotation must be one of 0, 90, 180, 270."})
    ViewerRotation.objects.update_or_create(user=user, file=file, defaults={"rotation": rotation})
    return rotation


def result_for_question(*, version: SubmissionVersion, question: Question) -> GradingResult | None:
    """Current grading result for (version, question), if any."""
    return GradingResult.objects.filter(version=version, question=question).first()


def comment_suggestions(
    *, course: Any, question: Question, limit: int = 10
) -> list[dict[str, Any]]:
    """SavedComment suggestions for a course+question (P07-02).

    Course-authorized: any member may reuse comments left on this
    question within the same course. Ordered by how many distinct
    submissions each comment was used on, then most recent use.
    """
    rows = SavedComment.objects.filter(course=course, question=question).order_by(
        "-usage_count", "-last_used_at", "-id"
    )[:limit]
    return [
        {
            "id": row.pk,
            "text": row.text,
            "usage_count": row.usage_count,
            "last_used_at": row.last_used_at.isoformat(),
        }
        for row in rows
    ]


# --- Exam grade release + learner grade documents (ADR 0070) ---------------


def exam_grade_release(*, assignment: Assignment) -> ExamGradeRelease | None:
    """The assignment's grade-release row, if staff have released it."""
    return ExamGradeRelease.objects.filter(assignment=assignment).first()


def is_exam_mapped_assignment(*, assignment: Assignment) -> bool:
    """Whether the assignment carries exam-grading signals.

    Mirrors the staff/learner ``isExamMapped`` predicate (template, ready
    scan batches, confirmed packets, outline, or grading results) and
    excludes code-project-mapped assignments. Used to keep the release
    control from marking plain LMS assignments as released.
    """
    from apps.exams.models import (
        BatchStatus,
        ExamPacket,
        ExamTemplate,
        PacketStatus,
        ScanBatch,
    )
    from apps.pdfassignments.models import PdfAssignment
    from apps.projects.models import CodeProject

    if CodeProject.objects.filter(assignment=assignment).exists():
        return False
    # PDF assignments (M7) reuse the grading pipeline but have no
    # learner grade-release surface — they are not exam-mapped.
    if PdfAssignment.objects.filter(assignment=assignment).exists():
        return False
    from apps.quizzes.models import Quiz

    # Quizzes (M8) grade through their own attempt/release flow and have
    # no exam-grading signals on the assignment.
    if Quiz.objects.filter(assignment=assignment).exists():
        return False
    return (
        ExamTemplate.objects.filter(assignment=assignment).exists()
        or ScanBatch.objects.filter(
            template__assignment=assignment, status=BatchStatus.READY
        ).exists()
        or ExamPacket.objects.filter(assignment=assignment, status=PacketStatus.CONFIRMED).exists()
        or Question.objects.filter(assignment=assignment).exists()
        or GradingResult.objects.filter(version__submission__assignment=assignment).exists()
    )


def release_exam_grades(*, assignment: Assignment, actor: User) -> ExamGradeRelease:
    """Permanently release this exam's grades to learners with matched work.

    Idempotent like ``projects.results.release_project``: a second call
    returns the existing row unchanged. Release never writes to the LMS
    and never un-releases.
    """
    release, created = ExamGradeRelease.objects.get_or_create(
        assignment=assignment,
        defaults={"released_at": timezone.now(), "released_by": actor},
    )
    if created:
        from apps.notifications import services as notification_services

        notification_services.exam_grades_released(assignment=assignment, actor=actor)
    return release


def exam_grade_release_document(*, assignment: Assignment) -> dict[str, Any]:
    """Staff-facing release state for one assignment."""
    release = exam_grade_release(assignment=assignment)
    return {
        "released": release is not None,
        "released_at": release.released_at.isoformat() if release else None,
        "released_by_email": (
            release.released_by.email if release and release.released_by else None
        ),
        # Whether this assignment kind supports learner grade release at
        # all (exam-mapped or PDF-assignment-mapped) — lets the review UI
        # hide the control for kinds without a release surface.
        "supported": is_exam_mapped_assignment(assignment=assignment),
        # ADR 0115: the PDF-assignment profile id when this assignment is
        # PDF-mapped, else null — staff surfaces route to the PDF
        # regrade queue with it.
        "pdf_id": None,
    }


def _pdf_profile_for_assignment(assignment: Assignment) -> "PdfAssignment | None":
    """The assignment's ``PdfAssignment`` profile, if it is PDF-mapped."""
    from apps.pdfassignments.models import PdfAssignment

    return PdfAssignment.objects.filter(assignment=assignment).select_related("course").first()


def supports_grade_release(*, assignment: Assignment) -> bool:
    """Whether learner grade release exists for this assignment kind.

    Exam-mapped assignments release through ``ExamGradeRelease``;
    PDF-mapped assignments through ``PdfAssignmentGradeRelease``
    (ADR 0115). Both share the assignment-scoped release endpoint.
    """
    return _pdf_profile_for_assignment(assignment) is not None or is_exam_mapped_assignment(
        assignment=assignment
    )


def grade_release_document(*, assignment: Assignment) -> dict[str, Any]:
    """Release state dispatching on assignment kind (exam vs PDF)."""
    pdf = _pdf_profile_for_assignment(assignment)
    if pdf is not None:
        from apps.pdfassignments import grades as pdf_grade_services

        return pdf_grade_services.pdf_grade_release_document(pdf=pdf)
    return exam_grade_release_document(assignment=assignment)


def release_grades(
    *, assignment: Assignment, actor: User
) -> "ExamGradeRelease | PdfAssignmentGradeRelease":
    """Release grades dispatching on assignment kind (exam vs PDF).

    Raises ``ValidationError`` for kinds without a release surface.
    """
    pdf = _pdf_profile_for_assignment(assignment)
    if pdf is not None:
        from apps.pdfassignments import grades as pdf_grade_services

        return pdf_grade_services.release_pdf_grades(pdf=pdf, actor=actor)
    if not is_exam_mapped_assignment(assignment=assignment):
        raise exceptions.ValidationError(
            {"detail": "Grades can only be released for exam-mapped or PDF assignments."}
        )
    return release_exam_grades(assignment=assignment, actor=actor)


def _learner_result_item(entry: RubricEntry) -> dict[str, Any]:
    return {
        "id": entry.pk,
        "title": entry.title,
        "description": entry.description,
        "points": str(entry.points) if entry.points is not None else None,
        "group": entry.parent.title if entry.parent is not None else None,
    }


def learner_exam_document(*, assignment: Assignment, enrollment: Enrollment) -> dict[str, Any]:
    """Released-grade document for one learner's exam (ADR 0070).

    Caller must have already verified the assignment's
    ``ExamGradeRelease`` exists and that the learner has active matched
    work — this function performs neither visibility check. The learner
    sees only their own active acknowledged submission version:
    per-leaf scores, the rubric entries selected for each, instructor
    comments, and the workspace fields needed to render their exam PDF.
    If no acknowledged active version remains — for example a sole
    replacement attempt awaiting staff acknowledgment — the document
    still has ``version: null``, no files, and every question ungraded.
    """
    course = assignment.course
    release = exam_grade_release(assignment=assignment)
    submission = Submission.objects.filter(assignment=assignment, enrollment=enrollment).first()
    # Only submitted work has a gradeable active version; excluded or
    # missing submissions expose no results or files to the learner.
    version = (
        active_version(submission)
        if submission is not None and submission.state == Submission.State.SUBMITTED
        else None
    )

    applicable = _exam_version_applicable_ids(version)
    leaves = [
        q
        for q in leaf_questions_in_outline_order(assignment.id)
        if applicable is None or q.pk in applicable
    ]
    results: dict[int, GradingResult] = {}
    if version is not None and leaves:
        results = {
            row.question_id: row
            for row in GradingResult.objects.filter(
                version=version, question__in=leaves
            ).prefetch_related("selected_items__parent")
        }
    # Phase 19 (ADR 0071): full regrade-request history per question on
    # the learner's own submission — status + resolution note per request.
    from apps.grading import regrade as regrade_services

    request_summaries = (
        regrade_services.learner_request_summaries(submission=submission)
        if submission is not None
        else {}
    )

    def _question_doc(question: Question) -> dict[str, Any]:
        result = results.get(question.pk)
        return {
            "id": question.pk,
            "title": question.title,
            "points": (
                str(question.points.quantize(POINT_QUANTUM))
                if question.points is not None
                else None
            ),
            "scoring_mode": question.scoring_mode,
            "regrade_requests": request_summaries.get(question.pk, []),
            "result": (
                None
                if result is None
                else {
                    "status": result.status,
                    "score": str(result.score.quantize(POINT_QUANTUM)),
                    "adjustment": str(result.adjustment.quantize(POINT_QUANTUM)),
                    "comment": result.comment,
                    "items": [_learner_result_item(entry) for entry in result.selected_items.all()],
                }
            ),
        }

    graded_scores = [
        results[q.pk].score
        for q in leaves
        if q.pk in results and results[q.pk].status == GradingResult.Status.GRADED
    ]
    total = str(sum(graded_scores, ZERO).quantize(POINT_QUANTUM)) if graded_scores else None
    # ``total`` sums only graded leaves; ``all_graded`` tells the client
    # whether it is the complete exam score or a partial one.
    all_graded = bool(leaves) and all(
        q.pk in results and results[q.pk].status == GradingResult.Status.GRADED for q in leaves
    )

    workspace = (
        version_workspace(version=version)
        if version is not None
        else {
            "applicable_question_ids": None,
            "files": [],
            "question_regions": {},
            "packet_id": None,
            "packet_page_count": None,
        }
    )
    window = regrade_windows.window_document(
        released_at=release.released_at if release else None,
        course=course,
        override_unlimited=assignment.regrade_request_window_unlimited,
        override_days=assignment.regrade_request_window_days,
    )
    return {
        "id": assignment.pk,
        "name": assignment.name,
        "points_possible": str(assignment.points_possible),
        "due_at": assignment.due_at,
        "time_zone": course.lms_time_zone,
        "released_at": release.released_at.isoformat() if release else None,
        "regrade_requests_enabled": window["regrade_requests_enabled"],
        "regrade_request_deadline": window["regrade_request_deadline"],
        "version": (
            None
            if version is None
            else {
                "id": version.pk,
                "attempt": version.attempt,
                "source_type": version.source_type,
            }
        ),
        "applicable_question_ids": workspace["applicable_question_ids"],
        "questions": [_question_doc(q) for q in leaves],
        "total": total,
        "all_graded": all_graded,
        "files": workspace["files"],
        "question_regions": workspace["question_regions"],
        "packet_id": workspace["packet_id"],
        "packet_page_count": workspace["packet_page_count"],
    }
