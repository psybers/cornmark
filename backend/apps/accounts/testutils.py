"""Shared helpers for learner-scope test fixtures (ADR 0038).

Learner access is granted by an approved ``CourseJoinRequest`` linking a
``StudentRegistration`` to a roster ``Enrollment``; these helpers build
that state directly without going through the API.
"""

from apps.accounts.models import CourseJoinRequest, StudentRegistration, User
from apps.lms.models import Enrollment


def approved_learner_link(
    *, user: User, enrollment: Enrollment, name: str = "Learner"
) -> StudentRegistration:
    """Create an approved registration + join request backing ``user``.

    Returns the ``StudentRegistration``; the approved
    ``CourseJoinRequest`` is available via ``registration.join_requests``.
    """
    registration = StudentRegistration.objects.create(
        email=user.email,
        name=name,
        password_hash="x",
        status=StudentRegistration.Status.APPROVED,
        user=user,
    )
    CourseJoinRequest.objects.create(
        registration=registration,
        course=enrollment.course,
        enrollment=enrollment,
        status=CourseJoinRequest.Status.APPROVED,
    )
    return registration
