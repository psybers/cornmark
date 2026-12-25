"""Job lifecycle services (P02-02).

Creation is idempotent per (kind, course) while a job is active;
dispatch is published only after the creating transaction commits and
``dispatch_pending`` remains the durable intent the sweeper recovers.
Cancellation is cooperative: the API flips status and workers check
between JobItems.
"""

import logging
import re
from typing import TYPE_CHECKING
from urllib.parse import urlsplit, urlunsplit

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses.models import Course
from apps.jobs.models import Job, JobItem
from apps.jobs.registry import registered_kinds, resolve_item_keys
from config.exceptions import ConflictError

if TYPE_CHECKING:
    from apps.lms.models import LmsConnection

logger = logging.getLogger(__name__)

MAX_ERROR_LEN = 500

_URL_RE = re.compile(r"https?://[^\s\"'<>]+")
# Authorization schemes carry multi-word values ("Bearer <token>") that a
# single-token key/value pattern would only half-redact.
_AUTH_SCHEME_RE = re.compile(r"(?i)\b(?:bearer|basic)\s+[^\s\"'&,;}]+")
# key=value / "key": "value" pairs whose names look credential-bearing.
_SECRET_RE = re.compile(
    r"(?i)([\"']?(?:token|secret|password|passwd|api[_-]?key|access[_-]?key|"
    r"signature|sig|credential|authorization|session)[\"']?\s*[=:]\s*[\"']?)"
    r"[^\s\"'&,;}]+"
)


def _safe_url(match: re.Match[str]) -> str:
    """Keep scheme/host/path for debugging; drop query, fragment, and
    user-info — all places credential material can live in a URL."""
    parts = urlsplit(match.group(0))
    netloc = parts.netloc.rsplit("@", 1)[-1]  # strip user:pass@
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def sanitize_text(text: str) -> str:
    """Redact credential-bearing material from arbitrary text.

    Same redaction rules as :func:`sanitize_error` without the exception
    wrapper or length cap — callers bound the result themselves. Used
    where the raw message (not an exception) must be stored, e.g. runner
    error payloads.
    """
    text = _URL_RE.sub(_safe_url, text)
    text = _AUTH_SCHEME_RE.sub("<redacted>", text)
    return _SECRET_RE.sub(r"\1<redacted>", text)


def sanitize_error(exc: BaseException) -> str:
    """Return a safe, storable error string for a failed work unit.

    Raw exception text can carry secrets (tokens, signed/credential URLs,
    provider payloads) and these errors are persisted and returned by the
    API, so messages are redacted rather than trusted: URL query strings
    are stripped and credential-looking key/value pairs are masked. Only
    the exception class name plus the redacted, truncated message is
    kept — callers must not rely on provider text for diagnosis.
    """
    return f"{type(exc).__name__}: {sanitize_text(str(exc))[:MAX_ERROR_LEN]}"


def create_job(
    *,
    kind: str,
    actor: User | None,
    course: Course | None = None,
    lms_connection: "LmsConnection | None" = None,
    dedup_suffix: str | None = None,
    item_keys: list[str] | None = None,
) -> tuple[Job, bool]:
    """Create a job (or return the active duplicate). Returns (job, created).

    Exactly one scope is required: ``course`` for course-scoped work or
    ``lms_connection`` for connection-scoped work (e.g. provider course
    discovery). ``lms.*`` course kinds additionally require the course
    to be linked to an LMS connection.
    """
    if kind not in registered_kinds():
        raise exceptions.ValidationError({"kind": "Unknown job kind."})
    if (course is None) == (lms_connection is None):
        raise exceptions.ValidationError(
            {"kind": "Exactly one of course or lms_connection scope is required."}
        )
    if (
        kind.startswith("lms.")
        and course is not None
        and not (course.lms_connection_id and course.external_course_id)
    ):
        raise exceptions.ValidationError(
            {"kind": "This course is not linked to an LMS connection."}
        )
    if course is not None:
        scope = f"course:{course.pk}"
    else:
        assert lms_connection is not None
        scope = f"conn:{lms_connection.pk}"
    dedup_key = f"{kind}:{scope}"
    if dedup_suffix:
        if len(dedup_suffix) > 120 or any(ord(c) < 32 for c in dedup_suffix):
            raise exceptions.ValidationError({"kind": "Invalid job deduplication suffix."})
        dedup_key = f"{dedup_key}:{dedup_suffix}"
    # Expand the job into its work items in the same transaction as the
    # Job row: a worker can only see the job after commit, so items are
    # guaranteed to exist before dispatch. Kinds without a resolver get
    # one default item; a resolver may legitimately return zero items
    # (e.g. no synced assignments), which finishes as a no-op success.
    # Domain services creating jobs with externally selected units may
    # supply explicit keys instead of using the registered resolver.
    resolved = (
        item_keys
        if item_keys is not None
        else resolve_item_keys(kind, course=course, lms_connection=lms_connection)
    )
    item_keys = resolved if resolved is not None else ["main"]
    try:
        with transaction.atomic():
            job = Job.objects.create(
                course=course,
                lms_connection=lms_connection,
                kind=kind,
                dedup_key=dedup_key,
                requested_by=actor,
                total_items=len(item_keys),
            )
            for position, key in enumerate(item_keys):
                JobItem.objects.create(job=job, key=key, position=position)
    except IntegrityError:
        existing = (
            Job.objects.filter(dedup_key=dedup_key, status__in=Job.ACTIVE_STATUSES)
            .order_by("-created_at")
            .first()
        )
        if existing is not None:
            return existing, False
        raise
    transaction.on_commit(lambda: _publish(job.pk))
    return job, True


def _publish(job_id: int) -> None:
    """Best-effort publish; failure leaves dispatch_pending for the sweeper."""
    from apps.jobs.registry import queue_for_kind
    from apps.jobs.tasks import dispatch_job

    try:
        kind = Job.objects.filter(pk=job_id).values_list("kind", flat=True).first()
        dispatch_job(int(job_id), queue_for_kind(kind or ""))
    except Exception:
        logger.exception("Job %s dispatch publish failed; sweeper will retry", job_id)


def request_cancel(job: Job) -> Job:
    """Mark a non-terminal job cancelled; workers stop between items."""
    updated = Job.objects.filter(pk=job.pk, status__in=Job.ACTIVE_STATUSES).update(
        status=Job.Status.CANCELLED, finished_at=timezone.now()
    )
    if not updated:
        raise ConflictError("This job has already finished.")
    job.refresh_from_db()
    return job
