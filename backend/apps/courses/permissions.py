"""Shared evaluation of course-scoped staff-action policies (ADR 0136)."""

from rest_framework import exceptions

from apps.courses.models import Course, CourseMember


def policy_allows_member(*, policy: str, membership: CourseMember) -> bool:
    """Whether ``membership`` may perform a policy-gated staff action."""
    if membership.role == CourseMember.Role.INSTRUCTOR:
        return True
    return policy == Course.StaffActionPolicy.ALL_STAFF and membership.role == CourseMember.Role.TA


def require_policy(
    *, course: Course, membership: CourseMember, policy_field: str, detail: str
) -> None:
    """Raise 403 unless the course's named policy permits this member."""
    policy = getattr(course, policy_field)
    if not policy_allows_member(policy=policy, membership=membership):
        raise exceptions.PermissionDenied(detail)


def can_release_grades(*, course: Course, membership: CourseMember) -> bool:
    return policy_allows_member(policy=course.grade_release_policy, membership=membership)


def can_export_grades(*, course: Course, membership: CourseMember) -> bool:
    return policy_allows_member(policy=course.grade_export_policy, membership=membership)


def can_manage_extensions(*, course: Course, membership: CourseMember) -> bool:
    return policy_allows_member(policy=course.extension_management_policy, membership=membership)


def can_update_roster(*, course: Course, membership: CourseMember) -> bool:
    return policy_allows_member(policy=course.roster_update_policy, membership=membership)


def require_grade_release(*, course: Course, membership: CourseMember) -> None:
    require_policy(
        course=course,
        membership=membership,
        policy_field="grade_release_policy",
        detail="Course settings allow only instructors to release grades.",
    )


def require_grade_export(*, course: Course, membership: CourseMember) -> None:
    require_policy(
        course=course,
        membership=membership,
        policy_field="grade_export_policy",
        detail="Course settings allow only instructors to export grades.",
    )


def require_extension_management(*, course: Course, membership: CourseMember) -> None:
    require_policy(
        course=course,
        membership=membership,
        policy_field="extension_management_policy",
        detail="Course settings allow only instructors to manage extensions.",
    )


def require_roster_update(*, course: Course, membership: CourseMember) -> None:
    require_policy(
        course=course,
        membership=membership,
        policy_field="roster_update_policy",
        detail="Course settings allow only instructors to update the learner roster.",
    )
