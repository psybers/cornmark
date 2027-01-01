"""Job-kind handler registry (P02-02).

Domain issues register concrete kinds (roster sync, submission import,
export) here. Each handler performs one JobItem's bounded, idempotent
unit of work; the worker owns item status transitions, attempt
counting, cancellation checks, and progress. Handlers must not hold
database transactions across network calls and must be safe to re-run
after worker loss (at-least-once delivery).

Kinds may also register an ``item_keys`` resolver: ``create_job`` calls
it to expand the job into one JobItem per unit of work (e.g. one item
per assignment for submission import). Kinds without a resolver get a
single default ``main`` item.
"""

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from apps.courses.models import Course
    from apps.jobs.models import Job, JobItem
    from apps.lms.models import LmsConnection

# (job_item, job) -> None; raises on failure (error is sanitized/stored).
JobItemHandler = Callable[["JobItem", "Job"], None]
# (course, lms_connection) -> item keys; exactly one scope arg is set.
ItemKeyResolver = Callable[["Course | None", "LmsConnection | None"], Sequence[str]]
# (job, abandoned item keys, reason) -> None; invoked for pending items
# skipped without running — job cancellation or requester revocation —
# so domain records behind those items can reach a terminal state
# instead of being resurrected by a later job's resolver.
AbandonedItemsHook = Callable[["Job", Sequence[str], str], None]

# Course roles allowed to keep a course-scoped job authorized while it
# runs (checked between items by apps.jobs.tasks). Kinds whose contract
# grants course TAs the same privilege as instructors (answer grouping,
# contract §6) register both roles; the default stays instructor-only.
MemberRoles = tuple[str, ...]
DEFAULT_MEMBER_ROLES: MemberRoles = ("instructor",)

# Hard safety ceiling for kinds that opt in to intra-job item parallelism.
# The runner clamps registrations to this range so an operator setting can
# reduce resource use but cannot turn a job into an unbounded subprocess fanout.
MAX_ITEM_PARALLELISM = 8

_JOB_HANDLERS: dict[
    str,
    tuple[
        JobItemHandler,
        ItemKeyResolver | None,
        str,
        AbandonedItemsHook | None,
        MemberRoles,
        int,
    ],
] = {}


def register_job_kind(
    kind: str,
    handler: JobItemHandler,
    *,
    item_keys: ItemKeyResolver | None = None,
    queue: str = "sync",
    on_abandoned: AbandonedItemsHook | None = None,
    member_roles: MemberRoles = DEFAULT_MEMBER_ROLES,
    item_parallelism: int = 1,
) -> None:
    """Register (or replace, for tests) a job kind handler.

    ``queue`` selects the job-trigger queue the job's ``run_job`` delivery
    is published to (``sync`` default; CPU-bound work like OCR uses
    ``heavy`` so it cannot starve routine jobs, ADR 0017/0019). These
    queues are consumed by job-only workers in the reference deployment.
    ``on_abandoned`` runs once per skipped-without-running item batch
    with reason ``"cancelled"`` or ``"revoked"``.
    ``member_roles`` lists the course roles whose membership keeps a
    requester-authorized job running; anything else revokes it.
    ``item_parallelism`` is an explicit opt-in for independent items that
    may run concurrently inside one job delivery; kinds that rely on item
    ordering or external-write serialization must keep the default 1.
    """
    bounded_parallelism = max(1, min(int(item_parallelism), MAX_ITEM_PARALLELISM))
    _JOB_HANDLERS[kind] = (
        handler,
        item_keys,
        queue,
        on_abandoned,
        member_roles,
        bounded_parallelism,
    )


def unregister_job_kind(kind: str) -> None:
    _JOB_HANDLERS.pop(kind, None)


def registered_kinds() -> list[str]:
    return sorted(_JOB_HANDLERS)


def queue_for_kind(kind: str) -> str:
    """Return the Celery queue a kind's deliveries route to."""
    entry = _JOB_HANDLERS.get(kind)
    return entry[2] if entry is not None else "sync"


def get_handler(kind: str) -> JobItemHandler | None:
    entry = _JOB_HANDLERS.get(kind)
    return entry[0] if entry is not None else None


def get_member_roles(kind: str) -> MemberRoles:
    """Course roles allowed to keep a kind's requester-authorized job alive."""
    entry = _JOB_HANDLERS.get(kind)
    return entry[4] if entry is not None else DEFAULT_MEMBER_ROLES


def get_abandoned_hook(kind: str) -> AbandonedItemsHook | None:
    entry = _JOB_HANDLERS.get(kind)
    return entry[3] if entry is not None else None


def get_item_parallelism(kind: str) -> int:
    """Maximum independent items one delivery may execute concurrently."""
    entry = _JOB_HANDLERS.get(kind)
    return entry[5] if entry is not None else 1


def resolve_item_keys(
    kind: str,
    *,
    course: "Course | None",
    lms_connection: "LmsConnection | None",
) -> list[str] | None:
    """Return the JobItem keys for a new job of ``kind``, or None when the
    kind has no resolver (caller substitutes the single default item)."""
    entry = _JOB_HANDLERS.get(kind)
    if entry is None or entry[1] is None:
        return None
    return list(entry[1](course, lms_connection))


def _selftest_item(_item: "JobItem", _job: "Job") -> None:
    """No-op handler for the DEBUG-only ``jobs.selftest`` diagnostic kind."""


# A harmless diagnostic kind registered only in debug builds so the
# dispatch pipeline can be exercised end-to-end without domain data.
# It performs no external effects; items simply transition to succeeded.
from django.conf import settings as _dj_settings  # noqa: E402

if _dj_settings.DEBUG:
    register_job_kind("jobs.selftest", _selftest_item)
