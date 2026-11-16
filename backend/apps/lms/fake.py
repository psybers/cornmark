"""Deterministic offline LMS adapter (P01-03).

Serves the fixture dataset with no network access. The adapter is bound
to one connection at construction; course-scoped calls take an explicit
``course_id`` because provider external IDs are not globally unique
(PLAN.md). ``update_grade`` records payloads instead of writing so demo
mode can never contact a live LMS. Tests inject typed failures via
``fail_with``.
"""

from collections.abc import Sequence
from decimal import Decimal

from apps.lms import fixtures
from apps.lms.adapter import (
    LMSFileTooLargeError,
    LMSNotFoundError,
    ProviderAssignment,
    ProviderCourse,
    ProviderPage,
    ProviderSelf,
    ProviderSubmission,
    ProviderUser,
)


def _paginate[T](items: Sequence[T], page: int, per_page: int) -> ProviderPage[T]:
    start = (page - 1) * per_page
    chunk = list(items[start : start + per_page])
    next_page = page + 1 if start + per_page < len(items) else None
    return ProviderPage(items=chunk, next_page=next_page)


class FakeLMSAdapter:
    """In-memory adapter over ``apps.lms.fixtures`` bound to a connection."""

    provider = fixtures.PROVIDER

    def __init__(self, connection_id: str = "fake-connection") -> None:
        self.connection_id = connection_id
        self.grade_updates: list[dict[str, object]] = []
        self._failure: Exception | None = None

    def fail_with(self, error: Exception) -> None:
        """Make the next provider call raise ``error`` (test hook)."""
        self._failure = error

    def _check_failure(self) -> None:
        if self._failure is not None:
            error, self._failure = self._failure, None
            raise error

    def get_self(self) -> ProviderSelf:
        self._check_failure()
        return ProviderSelf(
            provider=self.provider,
            provider_user_id=fixtures.INSTRUCTOR_PROVIDER_ID,
            name="Ada Instructor",
        )

    def list_courses(self, page: int = 1, per_page: int = 50) -> ProviderPage[ProviderCourse]:
        self._check_failure()
        return _paginate(list(fixtures.COURSES), page, per_page)

    def list_assignments(
        self, course_id: str, page: int = 1, per_page: int = 50
    ) -> ProviderPage[ProviderAssignment]:
        self._check_failure()
        items = [a for a in fixtures.ASSIGNMENTS if a.course_id == course_id]
        return _paginate(items, page, per_page)

    def list_roster(
        self, course_id: str, page: int = 1, per_page: int = 50
    ) -> ProviderPage[ProviderUser]:
        self._check_failure()
        if course_id not in {c.provider_course_id for c in fixtures.COURSES}:
            return ProviderPage(items=[], next_page=None)
        if course_id == fixtures.COURSE_ID:
            users = list(fixtures.STAFF_PROVIDER_USERS) + list(fixtures.ROSTER)
        else:
            users = list(fixtures.STAFF_PROVIDER_USERS)
        return _paginate(users, page, per_page)

    def list_submissions(
        self, course_id: str, assignment_id: str, page: int = 1, per_page: int = 50
    ) -> ProviderPage[ProviderSubmission]:
        self._check_failure()
        items = [
            s
            for s in fixtures.SUBMISSIONS
            if s.course_id == course_id and s.assignment_id == assignment_id
        ]
        return _paginate(items, page, per_page)

    def _course_file_ids(self, course_id: str) -> set[str]:
        return {
            f.provider_file_id
            for s in fixtures.SUBMISSIONS
            if s.course_id == course_id
            for f in s.files
        }

    def get_file(self, course_id: str, file_id: str, *, max_bytes: int | None = None) -> bytes:
        self._check_failure()
        if file_id not in self._course_file_ids(course_id):
            raise LMSNotFoundError(f"Unknown file: {file_id}")
        data = fixtures.PDF_FILES[file_id]
        if max_bytes is not None and len(data) > max_bytes:
            raise LMSFileTooLargeError(f"File exceeds the {max_bytes}-byte limit.")
        return data

    def update_grade(
        self,
        course_id: str,
        assignment_id: str,
        user_id: str,
        grade: Decimal,
        comment: str | None = None,
    ) -> None:
        """Record the payload; never contacts a live LMS."""
        self._check_failure()
        known = any(
            a.course_id == course_id and a.provider_assignment_id == assignment_id
            for a in fixtures.ASSIGNMENTS
        )
        if not known:
            raise LMSNotFoundError(f"Unknown assignment {assignment_id} in course {course_id}")
        self.grade_updates.append(
            {
                "connection_id": self.connection_id,
                "course_id": course_id,
                "assignment_id": assignment_id,
                "user_id": user_id,
                "grade": grade,
                "comment": comment,
            }
        )
