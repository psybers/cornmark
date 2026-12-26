"""Local maximum-point validation/update tests."""

from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework import exceptions

from apps.courses.models import Course
from apps.lms.assignment_points import (
    update_unlinked_assignment_points_possible,
    validate_local_points_possible,
)
from apps.lms.models import Assignment


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="cm-local-points-test",
        name="Local assignment",
        points_possible=Decimal("10.00"),
        lms_linked=False,
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("12", Decimal("12.00")),
        ("12.5", Decimal("12.50")),
        (Decimal("999999.99"), Decimal("999999.99")),
    ],
)
def test_validate_local_points_possible_accepts_positive_two_decimal_values(
    raw: object, expected: Decimal
) -> None:
    assert validate_local_points_possible(raw) == expected


@pytest.mark.parametrize("raw", ["", "abc", "0", "-1", "1.234", "1000000", None, True])
def test_validate_local_points_possible_rejects_invalid_values(raw: object) -> None:
    with pytest.raises(exceptions.ValidationError):
        validate_local_points_possible(raw)


@pytest.mark.django_db
def test_update_unlinked_assignment_points_possible(assignment: Assignment) -> None:
    updated = update_unlinked_assignment_points_possible(
        assignment=assignment, points_possible="12.5"
    )
    assert updated.points_possible == Decimal("12.50")
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("12.50")


@pytest.mark.django_db
def test_update_points_possible_rejects_linked_assignment(assignment: Assignment) -> None:
    assignment.lms_linked = True
    assignment.save(update_fields=["lms_linked"])

    with pytest.raises(exceptions.ValidationError) as excinfo:
        update_unlinked_assignment_points_possible(assignment=assignment, points_possible="12.50")

    assert "points_possible" in excinfo.value.detail
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("10.00")


@pytest.mark.django_db
def test_update_points_possible_rejects_after_grading_started(assignment: Assignment) -> None:
    assignment.grading_started_at = timezone.now()
    assignment.save(update_fields=["grading_started_at"])

    with pytest.raises(exceptions.ValidationError) as excinfo:
        update_unlinked_assignment_points_possible(assignment=assignment, points_possible="12.50")

    assert "points_possible" in excinfo.value.detail
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("10.00")
