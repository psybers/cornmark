"""Deterministic offline LMS adapter (P01-03).

Serves the fixture dataset with no network access. Pagination mirrors the
provider contract; ``update_grade`` records payloads instead of writing so
demo mode can never contact a live LMS. Tests can inject typed failures
via ``fail_with``.
"""

from collections.abc import Sequence

from apps.lms import fixtures
from apps.lms.adapter import (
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
    """In-memory adapter over ``apps.lms.fixtures``."""

    provider = fixtures.PROVIDER

    def __init__(self) -> None:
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
        if course_id != fixtures.COURSE_ID:
            return ProviderPage(items=[], next_page=None)
        users = list(fixtures.STAFF_PROVIDER_USERS) + list(fixtures.ROSTER)
        return _paginate(users, page, per_page)

    def list_submissions(
        self, assignment_id: str, page: int = 1, per_page: int = 50
    ) -> ProviderPage[ProviderSubmission]:
        self._check_failure()
        items = [s for s in fixtures.SUBMISSIONS if s.assignment_id == assignment_id]
        return _paginate(items, page, per_page)

    def get_file(self, file_id: str) -> bytes:
        self._check_failure()
        try:
            return fixtures.PDF_FILES[file_id]
        except KeyError:
            raise LMSNotFoundError(f"Unknown file: {file_id}") from None

    def update_grade(
        self,
        assignment_id: str,
        user_id: str,
        grade: float,
        comment: str | None = None,
    ) -> None:
        """Record the payload; never contacts a live LMS."""
        self._check_failure()
        self.grade_updates.append(
            {
                "assignment_id": assignment_id,
                "user_id": user_id,
                "grade": grade,
                "comment": comment,
            }
        )
