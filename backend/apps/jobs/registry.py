"""Job-kind handler registry (P02-02).

Domain issues register concrete kinds (roster sync, submission import,
export) here. Each handler performs one JobItem's bounded, idempotent
unit of work; the worker owns item status transitions, attempt
counting, cancellation checks, and progress. Handlers must not hold
database transactions across network calls and must be safe to re-run
after worker loss (at-least-once delivery).
"""

from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from apps.jobs.models import Job, JobItem

# (job_item, job) -> None; raises on failure (error is sanitized/stored).
JobItemHandler = Callable[["JobItem", "Job"], None]

_JOB_HANDLERS: dict[str, JobItemHandler] = {}


def register_job_kind(kind: str, handler: JobItemHandler) -> None:
    """Register (or replace, for tests) a job kind handler."""
    _JOB_HANDLERS[kind] = handler


def unregister_job_kind(kind: str) -> None:
    _JOB_HANDLERS.pop(kind, None)


def registered_kinds() -> list[str]:
    return sorted(_JOB_HANDLERS)


def get_handler(kind: str) -> JobItemHandler | None:
    return _JOB_HANDLERS.get(kind)


def _selftest_item(_item: "JobItem", _job: "Job") -> None:
    """No-op handler for the DEBUG-only ``jobs.selftest`` diagnostic kind."""


# A harmless diagnostic kind registered only in debug builds so the
# dispatch pipeline can be exercised end-to-end without domain data.
# It performs no external effects; items simply transition to succeeded.
from django.conf import settings as _dj_settings  # noqa: E402

if _dj_settings.DEBUG:
    register_job_kind("jobs.selftest", _selftest_item)
