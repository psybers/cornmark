"""Late-submission windows and penalty calculation (ADR 0117).

Shared by the three learner-submission surfaces — code projects, PDF
assignments, and quizzes. Each profile stores ``allow_late_submissions``,
``late_cutoff_at``, and a validated ``late_penalty`` JSON document; this
module owns schema validation, the acceptance-window rule, and the
Decimal penalty math so all three apps behave identically.

Penalty timing is always measured from the *effective* due (per-scope
extension resolved by the caller) plus ``grace_minutes``. The penalty is
derived, never stored: callers pass the counting submission's
``submitted_at``, the earned and possible totals, and receive the
adjusted total alongside the breakdown used for display.
"""

from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from django.utils import timezone
from rest_framework import exceptions

POINT_QUANTUM = Decimal("0.01")
ZERO = Decimal("0")

# Policy vocabulary (stored canonically in ``late_penalty`` JSON).
PRESET_NONE = "none"
PRESET_LENIENT = "lenient"
PRESET_STANDARD = "standard"
PRESET_STRICT = "strict"
PRESET_FLAT = "flat"
PRESET_CUSTOM = "custom"

KIND_NONE = "none"
KIND_ONE_TIME = "one_time"
KIND_INCREASING = "increasing"
KIND_THRESHOLDS = "thresholds"

UNIT_PERCENT = "percent"
UNIT_POINTS = "points"

BASE_EARNED = "earned"
BASE_POSSIBLE = "possible"

MAX_GRACE_MINUTES = 10080  # one week
MAX_THRESHOLDS = 20
MAX_INTERVAL_HOURS = Decimal("8760")  # one year
MAX_AMOUNT = Decimal("999999.99")

# Canonical preset definitions. Percent presets accrue per begun 24-hour
# interval against the earned score, capped by ``max_penalty``.
_PRESETS: dict[str, dict[str, Any]] = {
    PRESET_NONE: {"preset": PRESET_NONE, "kind": KIND_NONE},
    PRESET_LENIENT: {
        "preset": PRESET_LENIENT,
        "kind": KIND_INCREASING,
        "unit": UNIT_PERCENT,
        "amount": "5.00",
        "percent_base": BASE_EARNED,
        "interval_hours": "24",
        "max_penalty": "25.00",
        "max_penalty_unit": UNIT_PERCENT,
        "grace_minutes": 0,
    },
    PRESET_STANDARD: {
        "preset": PRESET_STANDARD,
        "kind": KIND_INCREASING,
        "unit": UNIT_PERCENT,
        "amount": "10.00",
        "percent_base": BASE_EARNED,
        "interval_hours": "24",
        "max_penalty": "50.00",
        "max_penalty_unit": UNIT_PERCENT,
        "grace_minutes": 0,
    },
    PRESET_STRICT: {
        "preset": PRESET_STRICT,
        "kind": KIND_INCREASING,
        "unit": UNIT_PERCENT,
        "amount": "10.00",
        "percent_base": BASE_EARNED,
        "interval_hours": "24",
        "max_penalty": "100.00",
        "max_penalty_unit": UNIT_PERCENT,
        "grace_minutes": 0,
    },
    PRESET_FLAT: {
        "preset": PRESET_FLAT,
        "kind": KIND_ONE_TIME,
        "unit": UNIT_PERCENT,
        "amount": "10.00",
        "percent_base": BASE_EARNED,
        "max_penalty": None,
        "max_penalty_unit": None,
        "grace_minutes": 0,
    },
}

NONE_CONFIG: dict[str, Any] = dict(_PRESETS[PRESET_NONE])


def _decimal(value: Any, field: str) -> Decimal:
    """Parse a JSON number/decimal-string into Decimal (≤2dp inputs)."""
    if isinstance(value, bool) or value is None:
        raise exceptions.ValidationError({field: "Must be a decimal value."})
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise exceptions.ValidationError({field: "Must be a decimal value."}) from exc
    if not dec.is_finite():
        raise exceptions.ValidationError({field: "Must be a finite decimal."})
    exponent = dec.as_tuple().exponent
    if isinstance(exponent, int) and -exponent > 2:
        raise exceptions.ValidationError({field: "Allow at most two decimal places."})
    return dec


def _amount(value: Any, field: str, unit: str) -> str:
    dec = _decimal(value, field)
    if dec < 0 or dec > MAX_AMOUNT:
        raise exceptions.ValidationError({field: f"Must be between 0 and {MAX_AMOUNT}."})
    if unit == UNIT_PERCENT and dec > Decimal("100"):
        raise exceptions.ValidationError({field: "Percentage amounts cannot exceed 100."})
    return str(dec.quantize(POINT_QUANTUM))


def _clean_unit(value: Any, field: str = "unit") -> str:
    if value not in (UNIT_PERCENT, UNIT_POINTS):
        raise exceptions.ValidationError({field: "Must be 'percent' or 'points'."})
    return str(value)


def _clean_percent_base(value: Any) -> str:
    if value not in (BASE_EARNED, BASE_POSSIBLE):
        raise exceptions.ValidationError(
            {"percent_base": "Must be 'earned' or 'possible'."}
        )
    return str(value)


def _clean_thresholds(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list) or not value or len(value) > MAX_THRESHOLDS:
        raise exceptions.ValidationError(
            {"thresholds": f"Must be a list of 1 to {MAX_THRESHOLDS} thresholds."}
        )
    out: list[tuple[Decimal, Decimal]] = []
    for i, row in enumerate(value):
        if not isinstance(row, dict):
            raise exceptions.ValidationError({"thresholds": "Each threshold must be an object."})
        after = _decimal(row.get("after_hours"), f"thresholds[{i}].after_hours")
        if after <= 0 or after > MAX_INTERVAL_HOURS:
            raise exceptions.ValidationError(
                {f"thresholds[{i}].after_hours": f"Must be between 0 and {MAX_INTERVAL_HOURS}."}
            )
        amount = _decimal(row.get("amount"), f"thresholds[{i}].amount")
        if amount < 0 or amount > MAX_AMOUNT:
            raise exceptions.ValidationError(
                {f"thresholds[{i}].amount": f"Must be between 0 and {MAX_AMOUNT}."}
            )
        out.append((after, amount))
    out.sort(key=lambda pair: pair[0])
    if len({a for a, _m in out}) != len(out):
        raise exceptions.ValidationError({"thresholds": "Threshold times must be unique."})
    return [{"after_hours": str(a), "amount": str(m)} for a, m in out]


def clean_penalty_config(raw: Any) -> dict[str, Any]:
    """Validate and canonicalize a ``late_penalty`` payload.

    Named presets store their canonical definition (client-supplied
    fields are ignored for presets); ``custom`` requires the full
    configuration. Returns the canonical dict to persist.
    """
    if raw in (None, ""):
        return dict(NONE_CONFIG)
    if not isinstance(raw, dict):
        raise exceptions.ValidationError({"late_penalty": "Must be an object."})
    preset = raw.get("preset", PRESET_CUSTOM)
    if preset == PRESET_NONE:
        return dict(NONE_CONFIG)
    if preset in _PRESETS:
        return dict(_PRESETS[preset])
    if preset != PRESET_CUSTOM:
        raise exceptions.ValidationError({"late_penalty.preset": "Unknown penalty preset."})

    kind = raw.get("kind")
    if kind not in (KIND_ONE_TIME, KIND_INCREASING, KIND_THRESHOLDS):
        raise exceptions.ValidationError(
            {"late_penalty.kind": "Must be 'one_time', 'increasing', or 'thresholds'."}
        )
    unit = _clean_unit(raw.get("unit"))
    config: dict[str, Any] = {
        "preset": PRESET_CUSTOM,
        "kind": kind,
        "unit": unit,
        "amount": _amount(raw.get("amount", "0"), "late_penalty.amount", unit),
        "percent_base": (
            _clean_percent_base(raw.get("percent_base", BASE_EARNED))
            if unit == UNIT_PERCENT
            else None
        ),
        "max_penalty": None,
        "max_penalty_unit": None,
        "grace_minutes": 0,
    }
    if kind == KIND_INCREASING:
        interval = _decimal(raw.get("interval_hours"), "late_penalty.interval_hours")
        if interval <= 0 or interval > MAX_INTERVAL_HOURS:
            raise exceptions.ValidationError(
                {
                    "late_penalty.interval_hours": (
                        f"Must be between 0 and {MAX_INTERVAL_HOURS}."
                    )
                }
            )
        config["interval_hours"] = str(interval.quantize(POINT_QUANTUM))
    elif kind == KIND_THRESHOLDS:
        config["thresholds"] = _clean_thresholds(raw.get("thresholds"))
    else:
        config["thresholds"] = None
        config["interval_hours"] = None

    max_penalty = raw.get("max_penalty")
    if max_penalty not in (None, ""):
        max_unit = _clean_unit(raw.get("max_penalty_unit", unit), "late_penalty.max_penalty_unit")
        config["max_penalty"] = _amount(
            max_penalty, "late_penalty.max_penalty", max_unit
        )
        config["max_penalty_unit"] = max_unit

    grace = raw.get("grace_minutes", 0)
    if isinstance(grace, bool) or not isinstance(grace, int) or not 0 <= grace <= MAX_GRACE_MINUTES:
        raise exceptions.ValidationError(
            {"late_penalty.grace_minutes": f"Must be an integer between 0 and {MAX_GRACE_MINUTES}."}
        )
    config["grace_minutes"] = grace
    return config


def validate_late_settings(
    *,
    allow_late: bool,
    cutoff: Any,
    penalty: Any,
    effective_due: datetime | None,
    now: datetime | None = None,
) -> tuple[bool, datetime | None, dict[str, Any]]:
    """Validate the three late-submission fields together (ADR 0117).

    ``effective_due`` is the caller-resolved deadline (profile override
    else LMS cache, extension-free — extensions are per-learner and never
    gate the assignment-level setting). Returns normalized
    ``(allow_late, cutoff, penalty_config)``.
    """
    now = now or timezone.now()
    config = clean_penalty_config(penalty)
    if not allow_late:
        # Dormant values are preserved only when valid; a disabled policy
        # never blocks configuration writes.
        if cutoff is not None:
            try:
                cutoff = _parse_cutoff(cutoff)
            except exceptions.ValidationError:
                cutoff = None
        return False, cutoff, config
    if effective_due is None:
        raise exceptions.ValidationError(
            {"allow_late_submissions": "Late submissions require a due date."}
        )
    if cutoff in (None, ""):
        return True, None, config
    parsed = _parse_cutoff(cutoff)
    if parsed <= effective_due:
        raise exceptions.ValidationError(
            {"late_cutoff_at": "Must be later than the effective due date."}
        )
    if parsed <= now:
        raise exceptions.ValidationError({"late_cutoff_at": "Must be in the future."})
    return True, parsed, config


def _parse_cutoff(value: Any) -> datetime:
    if not isinstance(value, datetime):
        raise exceptions.ValidationError({"late_cutoff_at": "Must be a datetime."})
    return value


def acceptance_deadline(
    due_at: datetime | None, *, allow_late: bool, cutoff: datetime | None
) -> datetime | None:
    """Latest instant submissions are accepted; ``None`` = unbounded.

    With late submissions disabled this is exactly the effective due —
    callers' existing ``now > deadline`` checks keep their semantics.
    With late enabled and no cutoff the window is open-ended; a cutoff
    later than the due (validated at write) simply replaces it. An
    extension-resolved due later than the cutoff still wins via ``max``
    because on-time work is never "late".
    """
    if not allow_late:
        return due_at
    if cutoff is None:
        return None
    if due_at is None:
        return cutoff
    return max(due_at, cutoff)


def _to_points(
    amount: Decimal, unit: str, percent_base: str, earned: Decimal, possible: Decimal
) -> Decimal:
    if unit == UNIT_POINTS:
        return amount
    base = earned if percent_base == BASE_EARNED else possible
    return (amount / Decimal("100")) * base


def compute_penalty(
    *,
    policy: dict[str, Any] | None,
    submitted_at: datetime | None,
    due_at: datetime | None,
    earned: Decimal,
    possible: Decimal,
) -> dict[str, Any]:
    """Penalty breakdown for one counting submission (ADR 0117).

    ``late`` reports receipt after the effective due regardless of
    whether a penalty accrued; ``penalty``/``adjusted`` are quantized
    decimals-as-strings. ``earned`` is clamped into the result so
    ``adjusted = earned - penalty`` always holds with ``adjusted >= 0``.
    """
    earned = Decimal(earned).quantize(POINT_QUANTUM, rounding=ROUND_HALF_UP)
    possible = Decimal(possible).quantize(POINT_QUANTUM, rounding=ROUND_HALF_UP)
    late = due_at is not None and submitted_at is not None and submitted_at > due_at
    result: dict[str, Any] = {
        "late": late,
        "penalty": "0.00",
        "adjusted": str(earned),
        "earned": str(earned),
        "detail": None,
    }
    if not late or not policy or policy.get("kind") in (None, KIND_NONE):
        return result
    kind = policy["kind"]
    unit = policy.get("unit")
    percent_base = policy.get("percent_base") or BASE_EARNED
    grace = timedelta(minutes=int(policy.get("grace_minutes") or 0))
    # ``late`` is only true when both timestamps are set.
    assert due_at is not None and submitted_at is not None
    elapsed = submitted_at - (due_at + grace)
    if elapsed <= timedelta(0):
        return result

    if kind == KIND_ONE_TIME:
        raw = Decimal(policy["amount"])
        applied: dict[str, Any] = {"kind": kind}
    elif kind == KIND_INCREASING:
        interval = Decimal(policy["interval_hours"])
        hours = Decimal(str(elapsed.total_seconds())) / Decimal("3600")
        # Begun intervals: any partial interval counts as one.
        intervals = (hours / interval).to_integral_value(rounding="ROUND_CEILING")
        intervals = max(Decimal("1"), intervals)
        raw = Decimal(policy["amount"]) * intervals
        applied = {"kind": kind, "interval_hours": str(interval), "intervals": str(intervals)}
    else:  # KIND_THRESHOLDS — latest passed threshold's amount applies.
        elapsed_hours = Decimal(str(elapsed.total_seconds())) / Decimal("3600")
        amount = ZERO
        hit: dict[str, Any] | None = None
        for row in policy.get("thresholds") or []:
            if elapsed_hours >= Decimal(row["after_hours"]):
                amount = Decimal(row["amount"])
                hit = {"after_hours": row["after_hours"], "amount": row["amount"]}
        raw = amount
        applied = {"kind": kind, "threshold": hit}

    if unit is None:
        return result
    points = _to_points(raw, unit, percent_base, earned, possible)
    cap = policy.get("max_penalty")
    if cap not in (None, ""):
        cap_unit = policy.get("max_penalty_unit") or unit
        cap_points = _to_points(Decimal(cap), cap_unit, percent_base, earned, possible)
        points = min(points, cap_points)
    # The deduction can never exceed what was earned.
    penalty = min(points, earned).quantize(POINT_QUANTUM, rounding=ROUND_HALF_UP)
    if penalty <= ZERO:
        return result
    result["penalty"] = str(penalty)
    result["adjusted"] = str((earned - penalty).quantize(POINT_QUANTUM))
    result["detail"] = {
        **applied,
        "unit": unit,
        "percent_base": percent_base if unit == UNIT_PERCENT else None,
        "amount": policy.get("amount"),
        "grace_minutes": int(policy.get("grace_minutes") or 0),
        "late_by": elapsed.total_seconds(),
    }
    return result
