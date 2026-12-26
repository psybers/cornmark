"""Local maximum-point validation and updates for CornMark-native assignments.

Provider-linked assignments keep ``points_possible`` owned by LMS sync. An
unlinked (``lms_linked=False``) row has no provider owner, so course staff
edit the same authoritative decimal locally. Updates re-check the link state
under the assignment row lock because an LTI bind may be in progress. Because
rescaling existing work is deferred, local edits close once quiz/project
attempts or outline grading exist.
"""

from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import transaction
from rest_framework import exceptions

from apps.lms.adapter import LMSProviderError, ensure_point_precision
from apps.lms.models import Assignment

POINT_QUANTUM = Decimal("0.01")
MAX_POINTS = Decimal("999999.99")


def validate_local_points_possible(value: Any) -> Decimal:
    """Validate a positive two-decimal maximum for an unlinked assignment."""
    field = "points_possible"
    if isinstance(value, bool):
        raise exceptions.ValidationError({field: "Maximum points must be a decimal number."})
    if isinstance(value, (int, float)):
        value = Decimal(str(value))
    elif isinstance(value, str):
        try:
            value = Decimal(value)
        except InvalidOperation:
            raise exceptions.ValidationError(
                {field: "Maximum points must be a decimal number."}
            ) from None
    if not isinstance(value, Decimal) or not value.is_finite():
        raise exceptions.ValidationError({field: "Maximum points must be a decimal number."})
    if value <= 0:
        raise exceptions.ValidationError({field: "Maximum points must be greater than zero."})
    try:
        ensure_point_precision(value)
    except LMSProviderError:
        raise exceptions.ValidationError(
            {field: "Maximum points allow at most two decimal places."}
        ) from None
    try:
        quantized = value.quantize(POINT_QUANTUM)
    except InvalidOperation:
        raise exceptions.ValidationError(
            {field: "Maximum points must be a decimal number."}
        ) from None
    if quantized > MAX_POINTS:
        raise exceptions.ValidationError({field: "Maximum points exceed the supported maximum."})
    return quantized


def update_unlinked_assignment_points_possible(
    *, assignment: Assignment, points_possible: Any
) -> Assignment:
    """Update maximum points only while the assignment has no LMS owner.

    The link-state check is repeated under the row lock so a concurrent LTI
    bind cannot be overwritten by a stale unlinked-settings request. Quiz and
    project callers serialize on their profile row before this assignment
    lock; the generic assignment settings path does the same when a profile
    is present, keeping the learner-work check serialized with intake.
    """
    validated = validate_local_points_possible(points_possible)
    with transaction.atomic():
        locked = Assignment.objects.select_for_update().get(pk=assignment.pk)
        if locked.lms_linked:
            raise exceptions.ValidationError(
                {"points_possible": "Maximum points are managed by the linked LMS."}
            )
        quiz = getattr(locked, "quiz", None)
        project = getattr(locked, "code_project", None)
        learner_work_exists = (
            locked.grading_started_at is not None
            or (quiz is not None and quiz.attempts.exists())
            or (project is not None and project.attempts.exists())
        )
        if learner_work_exists:
            raise exceptions.ValidationError(
                {"points_possible": "Maximum points cannot be changed after learner work exists."}
            )
        locked.points_possible = validated
        locked.save(update_fields=["points_possible"])
        return locked
