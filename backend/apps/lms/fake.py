"""Deterministic offline LMS adapter (P01-03).

Serves the fixture dataset with no network access. The adapter is bound
to one connection at construction; course-scoped calls take an explicit
``course_id`` because provider external IDs are not globally unique
(PLAN.md). ``update_grade`` records payloads instead of writing so demo
mode can never contact a live LMS. Tests inject typed failures via
``fail_with``.

Cross-process fault injection (broker-integration tests): when the
``CORNMARK_FAKE_LMS_FAULTS`` environment variable names a JSON file, every
provider call re-reads it so a separate Celery worker can be driven
without sharing memory::

    {
      "delay_seconds": 0.0,          # sleep after each provider call is logged
      "log": "/path/calls.log",      # append one "METHOD args" line/call
      "errors": {"get_file:file-x": "not_found", "get_file": "provider"},
      "once":  {"list_submissions": "rate_limit"}
    }

``errors`` faults persist; ``once`` faults are consumed on first use.
Keys are ``"<method>"`` or ``"<method>:<arg>"`` — arg-scoped keys are
tried for each string argument in order, so ``get_file:file-x`` fails
only that file while ``get_file`` fails all of them. Kinds: ``auth``,
``rate_limit``, ``provider``, ``not_found``, ``too_large``.
"""

import contextlib
import json
import os
import time
from collections.abc import Sequence
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

from apps.lms import fixtures
from apps.lms.adapter import (
    LMSAmbiguousError,
    LMSAuthError,
    LMSFileTooLargeError,
    LMSNotFoundError,
    LMSProviderError,
    LMSRateLimitError,
    ProviderAssignment,
    ProviderCourse,
    ProviderPage,
    ProviderSelf,
    ProviderSubmission,
    ProviderUser,
)

_FAULT_KINDS: dict[str, type[Exception]] = {
    "auth": LMSAuthError,
    "rate_limit": LMSRateLimitError,
    "provider": LMSProviderError,
    "not_found": LMSNotFoundError,
    "uncertain": LMSAmbiguousError,
    "too_large": LMSFileTooLargeError,
}


def _faults_path() -> str | None:
    return os.environ.get("CORNMARK_FAKE_LMS_FAULTS") or None


def _paginate[T](items: Sequence[T], page: int | str, per_page: int) -> ProviderPage[T]:
    # The fake only produces integer pages; coerce defensively since the
    # adapter contract now also allows provider cursor strings.
    page_num = int(page)
    start = (page_num - 1) * per_page
    chunk = list(items[start : start + per_page])
    next_page = page_num + 1 if start + per_page < len(items) else None
    return ProviderPage(items=chunk, next_page=next_page)


def _read_faults() -> dict[str, Any] | None:
    """Load the fault file fresh on every call; None when unset/invalid."""
    path = _faults_path()
    if not path:
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _consume_once(faults: dict[str, Any], key: str) -> bool:
    """Remove a consumed ``once`` fault and persist the file."""
    once = faults.get("once")
    if not isinstance(once, dict) or key not in once:
        return False
    del once[key]
    path = _faults_path()
    if path:
        with contextlib.suppress(OSError):
            Path(path).write_text(json.dumps(faults), encoding="utf-8")
    return True


def _fault_for(faults: dict[str, Any], method: str, args: tuple[Any, ...]) -> str | None:
    """Resolve a fault kind for ``method``: arg-scoped keys first (each
    string arg in order), then the bare method key. ``once`` entries are
    consumed; ``errors`` entries persist."""
    candidates = [f"{method}:{arg}" for arg in args if isinstance(arg, str)] + [method]
    for group_name in ("once", "errors"):
        group = faults.get(group_name)
        if not isinstance(group, dict):
            continue
        for key in candidates:
            kind = group.get(key)
            if kind in _FAULT_KINDS and (group_name == "errors" or _consume_once(faults, key)):
                return str(kind)
    return None


def _raise_fault(kind: str) -> None:
    raise _FAULT_KINDS[kind](f"Injected fake-LMS fault: {kind}")


# Recorded grade writes persist per connection across adapter instances —
# ``adapter_for_connection`` builds a fresh adapter per call, but a real
# LMS remembers posted grades, so read-back (``list_submissions``) must
# see them for export reconciliation (ADR 0035). Tests reset via
# ``reset_grade_store``.
_GRADE_STORE: dict[str, list[dict[str, object]]] = {}


def reset_grade_store() -> None:
    """Clear all recorded fake grade writes (test isolation)."""
    _GRADE_STORE.clear()


class FakeLMSAdapter:
    """In-memory adapter over ``apps.lms.fixtures`` bound to a connection."""

    provider = fixtures.PROVIDER

    def __init__(self, connection_id: str = "fake-connection") -> None:
        self.connection_id = connection_id
        self._failure: Exception | None = None

    @property
    def grade_updates(self) -> list[dict[str, object]]:
        """Payloads recorded by ``update_grade`` for this connection."""
        return _GRADE_STORE.setdefault(self.connection_id, [])

    def fail_with(self, error: Exception) -> None:
        """Make the next provider call raise ``error`` (test hook)."""
        self._failure = error

    def _check_failure(self, method: str = "", *args: Any) -> None:
        if self._failure is not None:
            error, self._failure = self._failure, None
            raise error
        faults = _read_faults()
        if faults is None:
            return
        # Log on entry (before the delay) so observers see the call while
        # it is still in flight — tests use this to kill/cancel mid-call.
        log_path = faults.get("log")
        if log_path:
            try:
                with open(log_path, "a", encoding="utf-8") as fh:
                    fh.write(f"{method} {' '.join(str(a) for a in args)}\n")
            except OSError:
                pass
        delay = faults.get("delay_seconds")
        if delay:
            time.sleep(float(delay))
        fault_kind = _fault_for(faults, method, args)
        if fault_kind is not None:
            _raise_fault(fault_kind)

    def get_self(self) -> ProviderSelf:
        self._check_failure("get_self")
        return ProviderSelf(
            provider=self.provider,
            provider_user_id=fixtures.INSTRUCTOR_PROVIDER_ID,
            name="Ada Instructor",
        )

    def list_courses(self, page: int | str = 1, per_page: int = 50) -> ProviderPage[ProviderCourse]:
        self._check_failure("list_courses", page, per_page)
        return _paginate(list(fixtures.COURSES), page, per_page)

    def list_assignments(
        self, course_id: str, page: int | str = 1, per_page: int = 50
    ) -> ProviderPage[ProviderAssignment]:
        self._check_failure("list_assignments", course_id, page, per_page)
        items = [a for a in fixtures.ASSIGNMENTS if a.course_id == course_id]
        return _paginate(items, page, per_page)

    def list_roster(
        self, course_id: str, page: int | str = 1, per_page: int = 50
    ) -> ProviderPage[ProviderUser]:
        self._check_failure("list_roster", course_id, page, per_page)
        if course_id not in {c.provider_course_id for c in fixtures.COURSES}:
            return ProviderPage(items=[], next_page=None)
        if course_id in {fixtures.COURSE_ID, fixtures.COURSE3_ID}:
            users = list(fixtures.STAFF_PROVIDER_USERS) + list(fixtures.ROSTER)
        else:
            users = list(fixtures.STAFF_PROVIDER_USERS)
        return _paginate(users, page, per_page)

    def list_submissions(
        self, course_id: str, assignment_id: str, page: int | str = 1, per_page: int = 50
    ) -> ProviderPage[ProviderSubmission]:
        self._check_failure("list_submissions", course_id, assignment_id, page, per_page)
        items = [
            s
            for s in fixtures.SUBMISSIONS
            if s.course_id == course_id and s.assignment_id == assignment_id
        ]
        # Overlay recorded grade writes so read-back sees posted scores,
        # like a real LMS would (latest write per user wins).
        posted: dict[str, Decimal] = {}
        for update in self.grade_updates:
            if update["course_id"] == course_id and update["assignment_id"] == assignment_id:
                posted[str(update["user_id"])] = cast(Decimal, update["grade"])
        if posted:
            items = [
                replace(s, score=posted[s.user_id]) if s.user_id in posted else s for s in items
            ]
            # A real LMS creates a submission row on first grade write;
            # synthesize one for writes targeting assignments with no
            # fixture submissions (e.g. quiz-linked assignments) so
            # export reconciliation read-back works in demo mode.
            covered = {s.user_id for s in items}
            for user_id, grade in posted.items():
                if user_id not in covered:
                    items.append(
                        ProviderSubmission(
                            provider_submission_id=f"fake-sub-write-{user_id}",
                            course_id=course_id,
                            assignment_id=assignment_id,
                            user_id=user_id,
                            attempt=1,
                            workflow_state="graded",
                            submitted_at=None,
                            score=grade,
                        )
                    )
        return _paginate(items, page, per_page)

    def _course_file_ids(self, course_id: str) -> set[str]:
        return {
            f.provider_file_id
            for s in fixtures.SUBMISSIONS
            if s.course_id == course_id
            for f in s.files
        }

    def get_file(self, course_id: str, file_id: str, *, max_bytes: int | None = None) -> bytes:
        self._check_failure("get_file", course_id, file_id)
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
        self._check_failure("update_grade", course_id, assignment_id, user_id)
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
