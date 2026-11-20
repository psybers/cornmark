"""Authoritative leaf-score computation (P06-01, PLAN.md §3 invariants 4-7).

Pure scoring: given a leaf question's rubric configuration and grader
inputs (selected rubric item ids, optional manual score, signed
adjustment), compute the server-authoritative Decimal score. All inputs
are bounded to two decimal places and rejected rather than rounded;
calculated values are quantized half-up to two decimals. Persistence,
expected-revision checks, audit writes, and the first-save
configuration lock are P06-02 scope — this module owns math and input
validation only, and is also used by the score-preview API.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from rest_framework import exceptions

from apps.assignments.models import Question, RubricEntry
from apps.assignments.services import MAX_POINTS, POINT_QUANTUM

ZERO = Decimal("0")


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
