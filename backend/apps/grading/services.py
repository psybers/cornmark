"""Authoritative leaf-score computation and transactional saves.

P06-01 owns the pure scoring math used by the score-preview API;
P06-02 adds the transactional result-save path: one current
``GradingResult`` per (submission version, question), optimistic
``expected_revision`` checks, atomic input/score/audit writes, explicit
draft/graded states, and the first-save ``grading_started_at``
configuration lock (ADR 0029). All inputs are bounded to two decimal
places and rejected rather than rounded; calculated values quantize
half-up to two decimals (PLAN.md §3 invariants 2-8).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from django.db import transaction
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assignments.models import OutlinePublication, Question, RubricEntry
from apps.assignments.services import MAX_POINTS, POINT_QUANTUM
from apps.grading.models import GradingResult, GradingResultEntry, GradingResultItem
from apps.lms.models import Assignment, SubmissionVersion
from config.exceptions import ConflictError

ZERO = Decimal("0")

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


def _decimal_input(value: Any, field_name: str) -> Decimal:
    """Validate a grader numeric input: decimal, finite, ≤2dp, in range."""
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
    if dec != dec.quantize(POINT_QUANTUM):
        raise exceptions.ValidationError({field_name: "Value allows at most two decimal places."})
    return dec.quantize(POINT_QUANTUM)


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
    status: Any = _UNSET,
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
        if (
            version.submission.assignment_id != assignment.pk
            or question.assignment_id != assignment.pk
        ):
            raise exceptions.ValidationError(
                {"detail": "Submission version and question must belong to this assignment."}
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
        eff_status = result.status if status is _UNSET and not create else status
        if status is _UNSET and create:
            eff_status = GradingResult.Status.DRAFT
        if eff_status not in GradingResult.Status.values:
            raise exceptions.ValidationError({"status": "Status must be 'draft' or 'graded'."})
        if not isinstance(eff_comment, str):
            raise exceptions.ValidationError({"comment": "Comment must be text."})

        computation = compute_score(
            question,
            selected_item_ids=eff_item_ids,
            manual_score=eff_manual,
            adjustment=eff_adjustment,
        )

        before = None if create else _result_snapshot(result)
        was_graded = result.status == GradingResult.Status.GRADED
        result.status = eff_status
        result.manual_score = (
            _decimal_input(eff_manual, "manual_score") if eff_manual is not None else None
        )
        result.adjustment = (
            ZERO if eff_adjustment is None else _decimal_input(eff_adjustment, "adjustment")
        )
        result.comment = eff_comment
        result.score = computation.score
        result.revision += 1
        result.last_grader = actor
        if create:
            result.first_grader = actor
        if eff_status == GradingResult.Status.GRADED and not was_graded:
            result.graded_at = timezone.now()
        elif eff_status == GradingResult.Status.DRAFT:
            result.graded_at = None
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

        if assignment.grading_started_at is None:
            assignment.grading_started_at = timezone.now()
            assignment.save(update_fields=["grading_started_at"])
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
    status: str = GradingResult.Status.DRAFT,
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
        status=status,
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
    status: Any = _UNSET,
) -> GradingResult:
    """Update a result under expected-revision CAS; 409 on stale revision."""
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
        status=status,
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
