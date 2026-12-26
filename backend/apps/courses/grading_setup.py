"""Shared grading-setup authoring permission policy.

The course value is the default. An assignment may override it; a null
assignment value means the course default applies live. The policy covers
outline/rubric authoring, not unrelated operational settings or grading
actions. Quiz question and code-project authoring are out of scope: those
workflows already grant staff-wide authoring by design (ADRs 0076/0055),
so a restrictive default would strip existing TA rights.
"""

from typing import TYPE_CHECKING

from rest_framework import exceptions

if TYPE_CHECKING:
    from apps.courses.models import Course, CourseMember
    from apps.lms.models import Assignment

INSTRUCTORS_ONLY = "instructors_only"
ALL_STAFF = "all_staff"

POLICY_CHOICES = (
    (INSTRUCTORS_ONLY, "Instructors only"),
    (ALL_STAFF, "All staff"),
)


def effective_policy(*, course: "Course", assignment: "Assignment") -> str:
    """Effective assignment policy: assignment override or live course default."""
    return assignment.grading_setup_edit_policy or course.grading_setup_edit_policy


def can_edit_grading_setup(
    *, membership: "CourseMember", course: "Course", assignment: "Assignment"
) -> bool:
    """Whether this staff member may author the assignment's grading setup."""
    if membership.role == membership.Role.INSTRUCTOR:
        return True
    return (
        membership.role == membership.Role.TA
        and effective_policy(course=course, assignment=assignment) == ALL_STAFF
    )


def require_grading_setup_editor(
    *, membership: "CourseMember", course: "Course", assignment: "Assignment"
) -> None:
    """Raise 403 when the current policy does not allow this staff member."""
    if not can_edit_grading_setup(membership=membership, course=course, assignment=assignment):
        raise exceptions.PermissionDenied(
            "The current grading-setup policy allows only course instructors "
            "to edit outlines and rubrics."
        )


def can_edit_local_max_points(
    *, membership: "CourseMember", course: "Course", assignment: "Assignment"
) -> bool:
    """Whether this staff member may edit an unlinked assignment maximum.

    Quiz and code-project configuration is deliberately staff-wide, so their
    maximum follows that boundary. Scanned exams and PDF assignments use the
    shared outline/rubric pipeline, so their maximum follows grading setup.
    """
    if membership.role not in (membership.Role.INSTRUCTOR, membership.Role.TA):
        return False
    if hasattr(assignment, "quiz") or hasattr(assignment, "code_project"):
        return True
    return can_edit_grading_setup(membership=membership, course=course, assignment=assignment)


def require_local_max_points_editor(
    *, membership: "CourseMember", course: "Course", assignment: "Assignment"
) -> None:
    """Raise 403 when this staff member may not edit local maximum points."""
    if not can_edit_local_max_points(membership=membership, course=course, assignment=assignment):
        raise exceptions.PermissionDenied(
            "The current permissions do not allow you to change assignment max points."
        )
