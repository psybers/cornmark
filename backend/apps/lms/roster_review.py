"""Record compact evidence for staff review of provider roster changes."""

from typing import Any

from django.db import transaction

from apps.lms.models import Enrollment

ReviewChange = dict[str, str | None]

_REVIEW_FIELDS = frozenset({"name", "sis_user_id", "login_id", "state", "section"})


def _display_value(value: object) -> str | None:
    if value is None or value == "":
        return None
    return str(value)


def review_change(field: str, previous: object, current: object) -> ReviewChange | None:
    """Return one serializable old/new change, or None when unchanged.

    Blank and missing identifier/section values are equivalent in roster
    sync comparisons, so both serialize as ``null`` and the UI renders the
    missing-value text.
    """
    if field not in _REVIEW_FIELDS:
        raise ValueError(f"Unknown roster review field: {field}")
    previous_value = _display_value(previous)
    current_value = _display_value(current)
    if previous_value == current_value:
        return None
    return {"field": field, "previous": previous_value, "current": current_value}


def _coerce_existing(value: Any) -> list[ReviewChange]:
    """Keep only well-formed internally written change entries."""
    if not isinstance(value, list):
        return []
    entries: list[ReviewChange] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        field = item.get("field")
        if field not in _REVIEW_FIELDS:
            continue
        previous = item.get("previous")
        current = item.get("current")
        entries.append(
            {
                "field": str(field),
                "previous": previous if isinstance(previous, str) else None,
                "current": current if isinstance(current, str) else None,
            }
        )
    return entries


def update_enrollment_review_state(
    *,
    enrollment_id: int,
    updates: dict[str, Any],
    changes: list[ReviewChange],
) -> None:
    """Apply enrollment updates and append review evidence under a row lock.

    The append is read-modify-write because roster review entries accumulate
    until staff acknowledge them. Taking the enrollment row lock prevents two
    concurrent providers/sync paths from discarding each other's evidence.
    Callers already inside the roster-sync transaction use that transaction;
    launch/request paths get a short transaction here.
    """

    def apply() -> None:
        row = (
            Enrollment.objects.select_for_update()
            .only("pk", "review_changes")
            .get(pk=enrollment_id)
        )
        payload = dict(updates)
        if changes:
            payload["needs_review"] = True
            payload["review_changes"] = _coerce_existing(row.review_changes) + changes
        if payload:
            Enrollment.objects.filter(pk=enrollment_id).update(**payload)

    if transaction.get_connection().in_atomic_block:
        apply()
    else:
        with transaction.atomic():
            apply()


def append_review_changes_to_enrollments(
    *, enrollment_ids: list[int], changes: list[ReviewChange]
) -> None:
    """Append the same provider-observed identity change to enrollments."""
    if not changes:
        return
    for enrollment_id in enrollment_ids:
        update_enrollment_review_state(enrollment_id=enrollment_id, updates={}, changes=changes)
