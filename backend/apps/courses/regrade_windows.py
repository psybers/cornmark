"""Regrade-request window policy (course default + per-assessment override).

The window is expressed in whole days counted from the grade-release
date. ``0`` disables new learner requests; an explicit unlimited flag
removes the deadline. Per-assessment overrides inherit the course
default live while unset (``days=None`` and ``unlimited=False``).
"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone
from rest_framework import exceptions

DEFAULT_REGRADE_WINDOW_DAYS = 14


@dataclass(frozen=True)
class RegradeWindowPolicy:
    """Resolved request-window rule for one released assessment."""

    kind: str  # "limited" | "disabled" | "unlimited"
    days: int | None


def validate_regrade_window_days(value: Any, *, field: str) -> int | None:
    """Validate a whole-day window value; ``None`` means inherit/default."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise exceptions.ValidationError({field: "Must be a non-negative whole number of days."})
    return value


def _course_days(course: Any) -> int:
    days = getattr(course, "regrade_request_window_days", DEFAULT_REGRADE_WINDOW_DAYS)
    return DEFAULT_REGRADE_WINDOW_DAYS if days is None else int(days)


def effective_policy(
    *,
    course: Any,
    override_unlimited: bool = False,
    override_days: int | None = None,
) -> RegradeWindowPolicy:
    """Resolve the effective window for an assessment.

    ``override_unlimited`` wins over ``override_days`` so an unlimited
    assessment can retain its configured day count for later reuse.
    """
    if override_unlimited:
        return RegradeWindowPolicy(kind="unlimited", days=None)
    if override_days is not None:
        return RegradeWindowPolicy(
            kind="disabled" if override_days == 0 else "limited", days=override_days
        )
    if bool(getattr(course, "regrade_request_window_unlimited", False)):
        return RegradeWindowPolicy(kind="unlimited", days=None)
    days = _course_days(course)
    return RegradeWindowPolicy(kind="disabled" if days == 0 else "limited", days=days)


def _course_tz(course: Any) -> ZoneInfo:
    name = getattr(course, "lms_time_zone", None)
    if not name:
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def request_deadline(*, released_at: datetime, course: Any, days: int) -> datetime:
    """End of the ``days``-after-release local day in the course zone.

    ``released_at`` is converted to ``Course.lms_time_zone`` (UTC when
    unset/invalid); the deadline is 23:59:59.999999 on the local date
    ``days`` after the release date.
    """
    tz = _course_tz(course)
    local_release = released_at.astimezone(tz)
    deadline_date = local_release.date() + timedelta(days=days)
    return datetime.combine(deadline_date, time(23, 59, 59, 999999), tzinfo=tz)


def window_document(
    *,
    released_at: datetime | None,
    course: Any,
    override_unlimited: bool = False,
    override_days: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Learner-facing window state for a released assessment.

    ``regrade_requests_enabled`` is evaluated at call time; the deadline
    is the absolute instant (ISO) or ``None`` for unlimited/disabled.
    """
    if released_at is None:
        return {"regrade_requests_enabled": False, "regrade_request_deadline": None}
    policy = effective_policy(
        course=course, override_unlimited=override_unlimited, override_days=override_days
    )
    if policy.kind == "unlimited":
        return {"regrade_requests_enabled": True, "regrade_request_deadline": None}
    if policy.kind == "disabled" or policy.days is None:
        return {"regrade_requests_enabled": False, "regrade_request_deadline": None}
    deadline = request_deadline(released_at=released_at, course=course, days=policy.days)
    moment = now if now is not None else timezone.now()
    return {
        "regrade_requests_enabled": moment <= deadline,
        "regrade_request_deadline": deadline.isoformat(),
    }


def assert_request_window_open(
    *,
    released_at: datetime,
    course: Any,
    override_unlimited: bool = False,
    override_days: int | None = None,
    now: datetime | None = None,
) -> None:
    """Raise a 400 when the effective window blocks new requests."""
    policy = effective_policy(
        course=course, override_unlimited=override_unlimited, override_days=override_days
    )
    if policy.kind == "unlimited":
        return
    if policy.kind == "disabled" or policy.days is None:
        raise exceptions.ValidationError(
            {"detail": "Regrade requests are not accepted for this assessment."}
        )
    deadline = request_deadline(released_at=released_at, course=course, days=policy.days)
    moment = now if now is not None else timezone.now()
    if moment > deadline:
        raise exceptions.ValidationError(
            {"detail": "The regrade request window for this assessment has closed."}
        )


def window_fields(*, obj: Any) -> dict[str, Any]:
    """Configured override fields for staff documents/serializers."""
    return {
        "regrade_request_window_days": getattr(obj, "regrade_request_window_days", None),
        "regrade_request_window_unlimited": bool(
            getattr(obj, "regrade_request_window_unlimited", False)
        ),
    }
