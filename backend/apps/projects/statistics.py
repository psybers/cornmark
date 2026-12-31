"""Review statistics for code-project best-attempt selections."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from apps.projects import results
from apps.projects.models import CodeAttempt, CodeProject, ProjectVersion

TWO_PLACES = Decimal("0.01")
HISTOGRAM_BUCKETS = 10


def _q2(value: Decimal) -> str:
    return str(value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP))


def _decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return dec if dec.is_finite() else None


def distribution(values: list[Decimal]) -> dict[str, Any]:
    """count/mean/median/population-stddev/min/max over Decimal scores."""
    if not values:
        return {"count": 0, "mean": None, "median": None, "stddev": None, "min": None, "max": None}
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


def histogram(values: list[Decimal]) -> list[dict[str, Any]]:
    """Equal-width buckets over [min, max]; the last bucket is inclusive."""
    if not values:
        return []
    low, high = min(values), max(values)
    if low == high:
        return [{"lower": _q2(low), "upper": _q2(high), "count": len(values)}]
    width = (high - low) / Decimal(HISTOGRAM_BUCKETS)
    buckets: list[dict[str, Any]] = [
        {"lower": low + width * i, "upper": low + width * (i + 1), "count": 0}
        for i in range(HISTOGRAM_BUCKETS)
    ]
    for value in values:
        idx = min(int((value - low) / width), HISTOGRAM_BUCKETS - 1)
        buckets[idx]["count"] += 1
    return [
        {"lower": _q2(b["lower"]), "upper": _q2(b["upper"]), "count": b["count"]} for b in buckets
    ]


def review_statistics(
    *, project: CodeProject, version: ProjectVersion | None, students: list[dict[str, Any]]
) -> dict[str, Any]:
    """Review statistics over the selected-attempt population.

    Total-score distributions use complete selected rows only; incomplete,
    missing, and regrade-pending work never contributes a total there.
    Per-test and per-criterion distributions are independent of whole-row
    completion and appear once that item is graded across every selected
    row. The total is the export total — the late-adjusted total when a
    penalty applies.
    """

    def final_total(row: dict[str, Any]) -> Any:
        # ``Decimal("0")`` is falsy, so this must be explicit None
        # coalescing: a late penalty can legitimately adjust a positive
        # earned total to zero (PLAN.md decimal/scoring rules).
        adjusted = row.get("adjusted_total")
        return row.get("combined_total") if adjusted is None else adjusted

    complete = [s for s in students if s.get("state") == "complete" and final_total(s) is not None]
    final_totals = [dec for s in complete if (dec := _decimal(final_total(s))) is not None]
    automated_totals = [
        dec for s in complete if (dec := _decimal(s.get("automated_total"))) is not None
    ]
    manual_totals = [dec for s in complete if (dec := _decimal(s.get("manual_total"))) is not None]

    per_test: list[dict[str, Any]] = []
    per_criterion: list[dict[str, Any]] = []
    if version is not None:
        selected_rows = [s for s in students if s.get("selected_attempt_id") is not None]
        applicable_count = len(selected_rows)
        attempt_ids = {int(s["selected_attempt_id"]) for s in selected_rows}
        attempts = {
            a.pk: a
            for a in CodeAttempt.objects.filter(pk__in=attempt_ids).prefetch_related(
                "runs", "manual_scores"
            )
        }
        test_specs = list(results._version_tests(version).values())
        criteria = results._version_criteria(version)
        for spec in test_specs:
            ref = str(spec.get("id"))
            vals: list[Decimal] = []
            for row in selected_rows:
                attempt = attempts.get(int(row.get("selected_attempt_id") or 0))
                run = next(
                    (
                        r
                        for r in (attempt.runs.all() if attempt is not None else [])
                        if r.project_version_id == version.id and r.test_ref == ref
                    ),
                    None,
                )
                if run is not None:
                    vals.append(run.score)
            graded_count = len(vals)
            item_complete = applicable_count > 0 and graded_count == applicable_count
            per_test.append(
                {
                    "key": ref,
                    "name": str(spec.get("name") or "Test"),
                    "max_points": str(spec.get("points") or "0.00"),
                    "graded": graded_count,
                    "applicable": applicable_count,
                    "complete": item_complete,
                    **distribution(vals if item_complete else []),
                }
            )
        for criterion in criteria:
            key = str(criterion["stable_key"])
            vals = []
            for row in selected_rows:
                attempt = attempts.get(int(row.get("selected_attempt_id") or 0))
                score = next(
                    (
                        s
                        for s in (attempt.manual_scores.all() if attempt is not None else [])
                        if str(s.criterion_key) == key
                    ),
                    None,
                )
                if (
                    score is not None
                    and score.score is not None
                    and results._score_covers_criterion(score, criterion)
                ):
                    vals.append(score.score)
            graded_count = len(vals)
            item_complete = applicable_count > 0 and graded_count == applicable_count
            per_criterion.append(
                {
                    "key": key,
                    "name": str(criterion.get("name") or "Criterion"),
                    "max_points": str(criterion.get("max_points") or "0.00"),
                    "graded": graded_count,
                    "applicable": applicable_count,
                    "complete": item_complete,
                    **distribution(vals if item_complete else []),
                }
            )

    return {
        "complete_count": len(complete),
        "totals": distribution(final_totals),
        "automated_totals": distribution(automated_totals),
        "manual_totals": distribution(manual_totals),
        "per_test": per_test,
        "per_criterion": per_criterion,
        "histogram": histogram(final_totals),
    }
