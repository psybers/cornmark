"""Typed LMS adapter protocol and normalized data structures.

Every provider (Canvas, the offline fake) returns these normalized records;
callers never see provider-specific shapes (ARCHITECTURE.md LMS import,
PLAN.md adapter contract). IDs are provider-scoped strings — external IDs
are only unique within their provider/institution/course context.
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol


class LMSError(Exception):
    """Base class for typed provider failures."""


class LMSAuthError(LMSError):
    """Credentials rejected or revoked."""


class LMSNotFoundError(LMSError):
    """Requested provider object does not exist."""


class LMSRateLimitError(LMSError):
    """Provider throttled the request; callers should back off/retry.

    ``retry_after`` carries the provider's ``Retry-After`` guidance in
    seconds when it sent one; ``None`` means the caller falls back to
    its own backoff schedule.
    """

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class LMSFileTooLargeError(LMSError):
    """Download exceeded the caller-supplied byte cap (permanent failure)."""


class LMSProviderError(LMSError):
    """Unclassified provider failure."""


class LMSAmbiguousError(LMSProviderError):
    """Provider outcome cannot be determined (ADR 0035).

    Raised when a request may have been applied but the response was
    lost — timeouts, connection resets, and 5xx replies. Subclasses
    ``LMSProviderError`` so existing handlers still catch it; export
    code must treat it as ``uncertain`` and reconcile before any
    retry rather than assuming failure.
    """


# Persisted point fields are DecimalField(max_digits=8, decimal_places=2)
# (ADR 0014). Provider values with more fractional precision must be
# rejected at import with a per-item error, never silently rounded
# (ADR 0015).
MAX_POINT_DECIMAL_PLACES = 2


def ensure_point_precision(value: Decimal) -> Decimal:
    """Return ``value`` if it fits two decimal places, else raise.

    ``Decimal("10.0")`` and ``Decimal("10.00")`` pass; ``Decimal("10.005")``
    raises ``LMSProviderError`` so the caller can record a per-item
    rejection instead of corrupting the authoritative score.
    """
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -MAX_POINT_DECIMAL_PLACES:
        raise LMSProviderError(
            f"Provider point value {value} exceeds {MAX_POINT_DECIMAL_PLACES} decimal places."
        )
    return value


# Provider list endpoints paginate with a ``page`` parameter. Canvas
# historically used integer page numbers; some endpoints now return
# bookmark cursors (``page=bookmark:...``) in the Link header's ``next``
# URL, which must be passed back verbatim — requesting an integer page
# beyond the cursor's coverage is rejected with HTTP 400.
PageToken = int | str

# Normalized roster roles (PLAN.md adapter contract). Adapters map each
# provider's own role/enrollment-type vocabulary onto these values;
# callers never see provider-specific strings. ``instructor``/``ta``
# intentionally match ``courses.CourseMember.Role`` values so staff
# mapping is direct; ``student`` marks learners; ``other`` covers roles
# CornMark does not model as staff/learners (designers, observers, ...).
# Observer-type roles remain ``other`` for staff/learner inference but
# must additionally set ``is_observer`` so roster synchronization can
# provision explicitly targeted delegated read access (ADRs 0137/0143).
# Unrecognized roles must not set that flag.
ProviderRole = Literal["instructor", "ta", "student", "other"]


@dataclass(frozen=True)
class ProviderPage[T]:
    """One page of provider results.

    ``next_page`` is the page token to request next (integer page number
    or provider cursor string), or ``None`` when the result set is
    exhausted.
    """

    items: list[T]
    next_page: PageToken | None


@dataclass(frozen=True)
class ProviderUser:
    """A provider-side user (instructor, TA, or enrolled learner).

    One record per provider user per course roster listing. When a
    provider reports the same user under multiple enrollments/roles,
    adapters must collapse them deterministically — staff roles win
    over learner roles — because callers take the first match for a
    ``provider_user_id`` and ordering must not change the outcome.
    """

    provider_user_id: str
    name: str
    sis_user_id: str | None = None
    login_id: str | None = None
    role: ProviderRole = "other"
    # True only when the provider explicitly identifies an observer/
    # mentor/parent-style course role. This is independent of the coarse
    # staff/learner ``role`` collapse because a provider user may hold
    # both kinds of enrollment.
    is_observer: bool = False
    # Provider course-section labels for this user's enrollments
    # (ADR 0103): display-ready names where the provider resolves them,
    # raw ids otherwise. ``None`` means the provider does not report
    # section data at all (NRPS, D2L/Moodle/Blackboard roster calls) —
    # callers must leave any stored section untouched; an empty tuple
    # means the provider reports sections and this user has none.
    sections: tuple[str, ...] | None = None


@dataclass(frozen=True)
class ProviderCourse:
    provider_course_id: str
    name: str
    course_code: str | None = None
    # Provider course timezone (IANA name, e.g. Canvas ``time_zone``);
    # assignment dates are displayed by the provider in this zone.
    time_zone: str | None = None
    # Provider-supplied course description text (Canvas
    # ``public_description`` via ``include[]``); ``None`` when the
    # provider does not supply one.
    description: str | None = None
    # Raw provider term label (Canvas enrollment term ``name``, e.g.
    # "Fall 2025"); CornMark parses it into its own term/year settings —
    # providers do not share a term vocabulary.
    term_name: str | None = None


@dataclass(frozen=True)
class ProviderAssignment:
    provider_assignment_id: str
    course_id: str
    name: str
    points_possible: Decimal
    published: bool = True
    # Provider availability window (Canvas ``unlock_at``/``due_at``);
    # cached so project creation can prefill its open/due dates.
    unlock_at: datetime | None = None
    due_at: datetime | None = None


@dataclass(frozen=True)
class ProviderFile:
    """Metadata for a downloadable submission attachment."""

    provider_file_id: str
    filename: str
    content_type: str
    size_bytes: int
    attempt: int


@dataclass(frozen=True)
class ProviderSubmission:
    provider_submission_id: str
    course_id: str
    assignment_id: str
    user_id: str
    attempt: int
    workflow_state: str  # submitted | graded | pending | missing etc.
    submitted_at: datetime | None
    score: Decimal | None
    excused: bool = False
    files: tuple[ProviderFile, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class ProviderSelf:
    provider: str
    provider_user_id: str
    name: str


class LMSAdapter(Protocol):
    """The seam every LMS provider implements (PLAN.md adapter contract).

    Adapters are bound to one connection at construction
    (``connection_id``); every call is implicitly scoped to it. External
    IDs are only unique within their provider/institution context, so
    course-scoped resources take an explicit ``course_id`` and
    assignment-scoped resources take ``course_id`` + ``assignment_id``.
    """

    provider: str
    connection_id: str

    def get_self(self) -> ProviderSelf: ...

    def list_courses(
        self, page: PageToken = 1, per_page: int = 50
    ) -> ProviderPage[ProviderCourse]: ...

    def list_assignments(
        self, course_id: str, page: PageToken = 1, per_page: int = 50
    ) -> ProviderPage[ProviderAssignment]: ...

    def list_roster(
        self, course_id: str, page: PageToken = 1, per_page: int = 50
    ) -> ProviderPage[ProviderUser]: ...

    def list_submissions(
        self, course_id: str, assignment_id: str, page: PageToken = 1, per_page: int = 50
    ) -> ProviderPage[ProviderSubmission]: ...

    def get_file(self, course_id: str, file_id: str, *, max_bytes: int | None = None) -> bytes: ...

    def update_grade(
        self,
        course_id: str,
        assignment_id: str,
        user_id: str,
        grade: Decimal,
        comment: str | None = None,
    ) -> None:
        """Record/send a total-grade update.

        Implementations must never perform live writes in demo mode; the
        fake adapter records payloads for inspection instead.
        """
        ...
