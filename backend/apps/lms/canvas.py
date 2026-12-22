"""Canvas LMS adapter (P02-01).

Implements the typed ``LMSAdapter`` protocol over the Canvas REST API
using httpx. All calls are scoped to the connection's ``base_url`` and an
approved-host allowlist (``settings.LMS_ALLOWED_HOSTS``); file downloads
are fetched without the Authorization header (Canvas download URLs are
pre-authenticated) and every redirect target is re-validated.

Live Canvas verification is pending credentials (PLAN.md leaves the live
read smoke optional); behavior is covered by mocked-transport tests.
"""

import ipaddress
import math
import socket
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import parse_qs, urlparse, urlunparse

import httpx
from django.conf import settings

from apps.lms.adapter import (
    LMSAmbiguousError,
    LMSAuthError,
    LMSError,
    LMSFileTooLargeError,
    LMSNotFoundError,
    LMSProviderError,
    LMSRateLimitError,
    ProviderAssignment,
    ProviderCourse,
    ProviderFile,
    ProviderPage,
    ProviderRole,
    ProviderSelf,
    ProviderSubmission,
    ProviderUser,
    ensure_point_precision,
)

PROVIDER = "canvas"
_API_PREFIX = "/api/v1"
_TIMEOUT = httpx.Timeout(15.0)
_MAX_DOWNLOAD_REDIRECTS = 3
_ENROLLMENT_TYPES = (
    "StudentEnrollment",
    "TeacherEnrollment",
    "TaEnrollment",
    "ObserverEnrollment",
)
_ENROLLMENT_ROLES: dict[str, ProviderRole] = {
    "StudentEnrollment": "student",
    "TeacherEnrollment": "instructor",
    "TaEnrollment": "ta",
}
# Deterministic collapse order for users holding multiple enrollments:
# staff roles outrank learner roles, which outrank unmodeled roles.
_ROLE_PRECEDENCE: dict[ProviderRole, int] = {
    "instructor": 3,
    "ta": 2,
    "student": 1,
    "other": 0,
}


def _approved_hosts() -> set[str]:
    return {h.lower() for h in settings.LMS_ALLOWED_HOSTS}


def _resolve_addresses(host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Resolve ``host`` to IP addresses; fail closed on resolution errors."""
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise LMSProviderError(f"Cannot resolve LMS host '{host}'.") from exc
    addresses = []
    for info in infos:
        try:
            addresses.append(ipaddress.ip_address(info[4][0]))
        except ValueError:
            continue
    if not addresses:
        raise LMSProviderError(f"Cannot resolve LMS host '{host}'.")
    return list(dict.fromkeys(addresses))


def _assert_public_addresses(
    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address], host: str
) -> None:
    """Reject non-public destinations (PLAN.md §network egress rules).

    Blocks loopback, private, link-local, multicast, reserved, and
    unspecified addresses — whether given as an IP literal or reached
    through a hostname that resolves to one (e.g. cloud metadata
    endpoints).
    """
    for addr in addresses:
        if (
            addr.is_unspecified
            or addr.is_loopback
            or addr.is_private
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
        ):
            raise LMSProviderError(
                f"Refusing LMS destination '{host}': resolves to a non-public address."
            )


def _validated_addresses(host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Resolve ``host`` and return its addresses after the public-IP check.

    These are the exact addresses requests are bound to, closing the
        DNS-rebinding window between validation and connect.
    """
    try:
        addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [
            ipaddress.ip_address(host)
        ]
    except ValueError:
        addresses = _resolve_addresses(host)
    _assert_public_addresses(addresses, host)
    return addresses


def _assert_public_destination(host: str) -> None:
    """Resolve ``host`` and reject it if any address is non-public.

    Fails closed when the name cannot be resolved.
    """
    _validated_addresses(host)


def validate_base_url(base_url: str) -> str:
    """Return a normalized Canvas base URL or raise LMSProviderError.

    Requires https, a host present in ``CORNMARK_LMS_ALLOWED_HOSTS``, and
    a destination that resolves only to public addresses.
    """
    parsed = urlparse(base_url.strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        raise LMSProviderError("Canvas base URL must be an https URL.")
    if host not in _approved_hosts():
        raise LMSProviderError(f"Canvas host '{host}' is not in the approved LMS hosts.")
    _assert_public_destination(host)
    return f"https://{host}"


def _validated_download_target(
    url: str,
) -> tuple[str, list[ipaddress.IPv4Address | ipaddress.IPv6Address]]:
    """Validate a provider-supplied download URL; return (host, addresses)."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in _approved_hosts():
        raise LMSProviderError(f"Refusing download from unapproved URL host '{host}'.")
    return host, _validated_addresses(host)


def _ip_literal(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
    text = str(addr)
    return f"[{text}]" if ":" in text else text


def _rebind_url(url: str, addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
    """Rewrite ``url`` to dial ``addr`` directly, preserving port/path."""
    parsed = urlparse(url)
    netloc = _ip_literal(addr)
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    return urlunparse(parsed._replace(netloc=netloc))


def _bound_request(
    client: httpx.Client,
    method: str,
    url: str,
    host: str,
    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address],
    **kwargs: Any,
) -> httpx.Response:
    """Send a request bound to a pre-validated IP address.

    The TCP/TLS connection goes to the validated address literal (no
    second DNS resolution), while the ``Host`` header and TLS SNI still
    carry the original hostname so certificates verify normally. Tries
    each validated address in turn on transport errors.
    """
    headers = dict(kwargs.pop("headers", None) or {})
    headers["Host"] = host
    extensions = dict(kwargs.pop("extensions", None) or {})
    extensions["sni_hostname"] = host
    last_exc: httpx.HTTPError | None = None
    for addr in addresses:
        try:
            return client.request(
                method,
                _rebind_url(url, addr),
                headers=headers,
                extensions=extensions,
                **kwargs,
            )
        except httpx.HTTPError as exc:
            last_exc = exc
    # Transport-level failure: the request may have reached Canvas, so
    # the outcome is ambiguous (ADR 0035) — never assume it failed.
    raise LMSAmbiguousError(f"Canvas request failed: {last_exc}") from last_exc


def _bound_stream_request(
    client: httpx.Client,
    method: str,
    url: str,
    host: str,
    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address],
    **kwargs: Any,
) -> httpx.Response:
    """Like ``_bound_request`` but returns an unread streaming response.

    The caller must close the response; the body is not buffered, so
    ``iter_bytes``/``read`` control how much is held in memory.
    """
    headers = dict(kwargs.pop("headers", None) or {})
    headers["Host"] = host
    extensions = dict(kwargs.pop("extensions", None) or {})
    extensions["sni_hostname"] = host
    last_exc: httpx.HTTPError | None = None
    for addr in addresses:
        request = client.build_request(
            method, _rebind_url(url, addr), headers=headers, extensions=extensions, **kwargs
        )
        try:
            return client.send(request, stream=True, follow_redirects=False)
        except httpx.HTTPError as exc:
            last_exc = exc
    raise LMSAmbiguousError(f"Canvas request failed: {last_exc}") from last_exc


def _read_bounded(response: httpx.Response, max_bytes: int | None) -> bytes:
    """Read a streaming response with a hard byte cap.

    A declared ``Content-Length`` over the cap fails before any body
    bytes are read; otherwise chunks are accumulated only up to the cap
    so an oversized or lying response is aborted mid-stream instead of
    buffered whole.
    """
    if max_bytes is None:
        return response.read()
    declared = response.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > max_bytes:
                raise LMSFileTooLargeError(f"Download exceeds the {max_bytes}-byte limit.")
        except ValueError:
            pass
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise LMSFileTooLargeError(f"Download exceeds the {max_bytes}-byte limit.")
        chunks.append(chunk)
    return b"".join(chunks)


def _next_page_from_link(link_header: str | None) -> int | str | None:
    """Extract the next page token from a Canvas Link header.

    Canvas encodes the target in the ``page`` query parameter of the
    link URL — an integer (``page=2``) on classic endpoints or an
    opaque bookmark cursor (``page=bookmark:...``) on endpoints that
    migrated to cursor pagination — not as a header parameter, so it
    must be parsed out of the URL and passed back verbatim.
    """
    if not link_header:
        return None
    for part in link_header.split(","):
        if 'rel="next"' not in part:
            continue
        start = part.find("<")
        end = part.find(">", start + 1)
        if start == -1 or end == -1:
            continue
        pages = parse_qs(urlparse(part[start + 1 : end]).query).get("page")
        if pages:
            token = pages[0]
            try:
                return int(token)
            except ValueError:
                return token
    return None


class CanvasAdapter:
    """Canvas provider adapter bound to one connection."""

    provider = PROVIDER

    def __init__(
        self,
        connection_id: str,
        base_url: str,
        token: str,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.connection_id = connection_id
        self.base_url = validate_base_url(base_url)
        # Bind every request to the addresses validated above so DNS
        # cannot change between validation and connect (rebinding).
        self._host = (urlparse(self.base_url).hostname or "").lower()
        self._addresses = _validated_addresses(self._host)
        self._transport = transport
        self._client = httpx.Client(
            headers={"Authorization": f"Bearer {token}"},
            timeout=_TIMEOUT,
            follow_redirects=False,
            transport=transport,
        )
        # file provider id -> pre-authenticated download URL, populated by
        # list_submissions and consumed by get_file.
        self._file_urls: dict[str, str] = {}
        # course_id -> {section_id: display name} for roster section
        # labels (ADR 0103); fetched lazily on first list_roster call.
        self._section_names: dict[str, dict[str, str]] = {}

    def close(self) -> None:
        self._client.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        url = f"{self.base_url}{_API_PREFIX}{path}"
        response = _bound_request(self._client, method, url, self._host, self._addresses, **kwargs)
        if response.status_code in (401, 403):
            raise LMSAuthError(f"Canvas rejected credentials ({response.status_code}).")
        if response.status_code == 404:
            raise LMSNotFoundError(f"Canvas resource not found: {path}")
        if response.status_code == 429:
            raise LMSRateLimitError(
                "Canvas rate limit exceeded.", retry_after=_retry_after_seconds(response)
            )
        if response.status_code >= 500:
            # The write may have been applied before the failure.
            raise LMSAmbiguousError(f"Canvas error {response.status_code} on {path}.")
        if response.status_code >= 400:
            raise LMSProviderError(f"Canvas error {response.status_code} on {path}.")
        return response

    def _paginate[T](
        self,
        path: str,
        page: int | str,
        per_page: int,
        params: dict[str, Any] | list[tuple[str, str]],
        map_items: Callable[[list[dict[str, Any]]], list[T]],
    ) -> ProviderPage[T]:
        # List params preserve repeated keys (e.g. ``type[]=A&type[]=B``);
        # some Canvas instances reject indexed ``type[]0=`` forms with a 500.
        query: dict[str, Any] | list[tuple[str, Any]] = (
            {"page": page, "per_page": per_page, **params}
            if isinstance(params, dict)
            else [("page", page), ("per_page", per_page), *params]
        )
        response = self._request("GET", path, params=query)
        raw_items = response.json()
        items = map_items(raw_items)
        link_header = response.headers.get("Link")
        next_page = _next_page_from_link(link_header)
        # Full-page heuristic applies only when Canvas sent no Link
        # header at all: a present header is authoritative (bookmark
        # endpoints always send one, and guessing an integer page there
        # is rejected with HTTP 400), and a cursor cannot be incremented.
        if (
            next_page is None
            and link_header is None
            and isinstance(page, int)
            and len(items) == per_page
        ):
            next_page = page + 1
        return ProviderPage(items=items, next_page=next_page)

    def get_self(self) -> ProviderSelf:
        data = self._request("GET", "/users/self").json()
        return ProviderSelf(
            provider=self.provider,
            provider_user_id=str(data["id"]),
            name=str(data.get("name", "")),
        )

    def list_courses(self, page: int | str = 1, per_page: int = 50) -> ProviderPage[ProviderCourse]:
        # ``include[]`` pulls the enrollment term object and public
        # description into each course row — the defaults shown on the
        # course settings page before any instructor override.
        return self._paginate(
            "/courses",
            page,
            per_page,
            [("include[]", "term"), ("include[]", "public_description")],
            lambda raws: [
                ProviderCourse(
                    provider_course_id=str(raw["id"]),
                    name=str(raw.get("name", "")),
                    course_code=raw.get("course_code"),
                    time_zone=raw.get("time_zone") or None,
                    description=raw.get("public_description") or None,
                    term_name=_course_term_name(raw.get("term")),
                )
                for raw in raws
            ],
        )

    def list_assignments(
        self, course_id: str, page: int | str = 1, per_page: int = 50
    ) -> ProviderPage[ProviderAssignment]:
        return self._paginate(
            f"/courses/{course_id}/assignments",
            page,
            per_page,
            {},
            lambda raws: [
                ProviderAssignment(
                    provider_assignment_id=str(raw["id"]),
                    course_id=course_id,
                    name=str(raw.get("name", "")),
                    points_possible=ensure_point_precision(_decimal(raw.get("points_possible"))),
                    published=bool(raw.get("published", True)),
                    unlock_at=_datetime(raw.get("unlock_at")),
                    due_at=_datetime(raw.get("due_at")),
                )
                for raw in raws
            ],
        )

    def _course_section_names(self, course_id: str) -> dict[str, str]:
        """Map Canvas section ids to display names for a course.

        Fetched once per adapter instance and cached; any non-auth
        provider failure (including rate limits and 404s) degrades
        roster section labels to raw ids rather than failing the whole
        roster sync. Auth errors propagate so the connection can be
        marked revoked.
        """
        cached = self._section_names.get(course_id)
        if cached is not None:
            return cached
        names: dict[str, str] = {}
        page: int | str = 1
        try:
            while True:
                result = self._paginate(
                    f"/courses/{course_id}/sections",
                    page,
                    100,
                    {},
                    lambda raws: [
                        (str(raw["id"]), str(raw.get("name") or raw["id"]))
                        for raw in raws
                        if raw.get("id") is not None
                    ],
                )
                names.update(result.items)
                if result.next_page is None:
                    break
                page = result.next_page
        except LMSAuthError:
            raise
        except LMSError:
            names = {}
        self._section_names[course_id] = names
        return names

    def list_roster(
        self, course_id: str, page: int | str = 1, per_page: int = 50
    ) -> ProviderPage[ProviderUser]:
        params: list[tuple[str, str]] = [
            ("state[]", "active"),
            *(("type[]", t) for t in _ENROLLMENT_TYPES),
        ]
        section_names = self._course_section_names(course_id)
        # Sections accumulate per user across all of their enrollment
        # rows (a student can hold enrollments in multiple sections);
        # role collapse stays separate.
        sections_by_user: dict[str, list[str]] = {}

        def _section_label(raw: dict[str, Any]) -> str | None:
            section_id = raw.get("course_section_id")
            if section_id is None:
                return None
            sid = str(section_id)
            return section_names.get(sid, sid)[:255]

        def map_items(raws: list[dict[str, Any]]) -> list[ProviderUser]:
            # One user can hold several enrollments (e.g. teacher +
            # student, or multiple sections); collapse deterministically —
            # staff roles win — per the ProviderUser contract.
            by_user: dict[str, ProviderUser] = {}
            for raw in raws:
                embedded = raw.get("user") or {}
                user_id = str(raw.get("user_id") or embedded.get("id") or "")
                if not user_id:
                    continue
                label = _section_label(raw)
                if label is not None:
                    seen = sections_by_user.setdefault(user_id, [])
                    if label not in seen:
                        seen.append(label)
                enrollment_type = str(raw.get("type"))
                role = _ENROLLMENT_ROLES.get(enrollment_type, "other")
                is_observer = enrollment_type == "ObserverEnrollment"
                existing = by_user.get(user_id)
                if existing is not None:
                    if _ROLE_PRECEDENCE[role] <= _ROLE_PRECEDENCE[existing.role]:
                        if is_observer and not existing.is_observer:
                            by_user[user_id] = replace(existing, is_observer=True)
                        continue
                    by_user[user_id] = ProviderUser(
                        provider_user_id=user_id,
                        name=existing.name
                        or str(embedded.get("name") or embedded.get("sortable_name") or ""),
                        sis_user_id=existing.sis_user_id or raw.get("sis_user_id"),
                        login_id=existing.login_id or embedded.get("login_id"),
                        role=role,
                        is_observer=is_observer or existing.is_observer,
                    )
                    continue
                by_user[user_id] = ProviderUser(
                    provider_user_id=user_id,
                    name=str(embedded.get("name") or embedded.get("sortable_name") or ""),
                    sis_user_id=raw.get("sis_user_id"),
                    login_id=embedded.get("login_id"),
                    role=role,
                    is_observer=is_observer,
                )
            return list(by_user.values())

        result = self._paginate(
            f"/courses/{course_id}/enrollments", page, per_page, params, map_items
        )
        # Canvas always reports sections (possibly empty per user), so
        # every emitted ProviderUser carries a tuple — never None.
        return ProviderPage(
            items=[
                ProviderUser(
                    provider_user_id=u.provider_user_id,
                    name=u.name,
                    sis_user_id=u.sis_user_id,
                    login_id=u.login_id,
                    role=u.role,
                    is_observer=u.is_observer,
                    sections=tuple(sections_by_user.get(u.provider_user_id, ())),
                )
                for u in result.items
            ],
            next_page=result.next_page,
        )

    def list_submissions(
        self, course_id: str, assignment_id: str, page: int | str = 1, per_page: int = 50
    ) -> ProviderPage[ProviderSubmission]:
        def map_items(raws: list[dict[str, Any]]) -> list[ProviderSubmission]:
            items: list[ProviderSubmission] = []
            for raw in raws:
                attempt = int(raw.get("attempt") or 1)
                files = tuple(
                    _provider_file(str(f.get("id")), f, attempt=attempt)
                    for f in (raw.get("submissions") or [])
                    if f.get("id") is not None
                )
                for f in raw.get("submissions") or []:
                    if f.get("id") is not None and f.get("url"):
                        self._file_urls[str(f["id"])] = str(f["url"])
                items.append(
                    ProviderSubmission(
                        provider_submission_id=str(raw.get("id") or raw.get("user_id")),
                        course_id=course_id,
                        assignment_id=assignment_id,
                        user_id=str(raw["user_id"]),
                        attempt=attempt,
                        workflow_state=str(raw.get("workflow_state", "submitted")),
                        submitted_at=_datetime(raw.get("submitted_at")),
                        score=_decimal_or_none(raw.get("score")),
                        excused=bool(raw.get("excused", False)),
                        files=files,
                    )
                )
            return items

        return self._paginate(
            f"/courses/{course_id}/assignments/{assignment_id}/submissions",
            page,
            per_page,
            {},
            map_items,
        )

    def get_file(self, course_id: str, file_id: str, *, max_bytes: int | None = None) -> bytes:
        url = self._file_urls.get(file_id)
        if url is None:
            raise LMSNotFoundError(f"Unknown file '{file_id}'; call list_submissions first.")
        host, addresses = _validated_download_target(url)
        current_url = url
        # Download without the Authorization header: Canvas file URLs are
        # pre-authenticated and credentials must not leak to redirect
        # targets. Every hop is re-validated and IP-bound like API calls.
        # The body streams through _read_bounded so max_bytes is enforced
        # while downloading, not after buffering the whole file.
        client = httpx.Client(timeout=_TIMEOUT, follow_redirects=False, transport=self._transport)
        try:
            for _ in range(_MAX_DOWNLOAD_REDIRECTS + 1):
                response = _bound_stream_request(client, "GET", current_url, host, addresses)
                try:
                    if response.is_redirect:
                        location = response.headers.get("Location", "")
                        host, addresses = _validated_download_target(location)
                        current_url = location
                        continue
                    if response.status_code == 404:
                        raise LMSNotFoundError(f"Canvas file not found: {file_id}")
                    if response.status_code >= 400:
                        raise LMSProviderError(
                            f"Canvas file download error {response.status_code}."
                        )
                    try:
                        return _read_bounded(response, max_bytes)
                    except httpx.HTTPError as exc:
                        # Mid-stream transport/read failures surface as raw
                        # httpx errors; normalize so callers see a retryable
                        # LMSProviderError instead of an unhandled exception.
                        raise LMSProviderError(f"Canvas file download interrupted: {exc}") from exc
                finally:
                    response.close()
            raise LMSProviderError("Too many redirects downloading Canvas file.")
        finally:
            client.close()

    def update_grade(
        self,
        course_id: str,
        assignment_id: str,
        user_id: str,
        grade: Decimal,
        comment: str | None = None,
    ) -> None:
        """Write a grade to Canvas. Refused entirely in demo mode."""
        if settings.DEMO_MODE:
            raise LMSProviderError("Live LMS writes are disabled in demo mode.")
        submission: dict[str, Any] = {"posted_grade": str(grade)}
        if comment is not None:
            submission["comment"] = {"text_comment": comment}
        self._request(
            "PUT",
            f"/courses/{course_id}/assignments/{assignment_id}/submissions/{user_id}",
            json={"submission": submission},
        )


def _retry_after_seconds(response: httpx.Response) -> float | None:
    """Parse a ``Retry-After`` header into seconds (RFC 9110).

    Accepts delta-seconds and HTTP-dates; anything missing, malformed,
    or already past yields ``None`` so callers use their own backoff.
    """
    raw = response.headers.get("Retry-After")
    if not raw:
        return None
    raw = raw.strip()
    try:
        seconds = float(raw)
    except ValueError:
        seconds = -1.0
    if math.isfinite(seconds) and seconds >= 0:
        return seconds
    try:
        when = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    delta = (when - datetime.now(UTC)).total_seconds()
    return delta if delta > 0 else None


def _course_term_name(term: Any) -> str | None:
    """Extract the enrollment term's display name from a course payload.

    ``include[]=term`` embeds ``{"id", "name", "start_at", "end_at"}``;
    anything unexpected yields ``None`` rather than failing the sync.
    """
    if not isinstance(term, dict):
        return None
    name = term.get("name")
    return str(name) if name else None


def _decimal(value: Any) -> Decimal:
    if value is None:
        return Decimal("0")
    try:
        return Decimal(str(value))
    except InvalidOperation as exc:
        raise LMSProviderError(f"Invalid decimal from Canvas: {value!r}") from exc


def _decimal_or_none(value: Any) -> Decimal | None:
    if value is None:
        return None
    return _decimal(value)


def _datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _provider_file(file_id: str, raw: dict[str, Any], *, attempt: int) -> ProviderFile:
    return ProviderFile(
        provider_file_id=file_id,
        filename=str(raw.get("filename") or raw.get("display_name") or "file"),
        content_type=str(raw.get("content-type") or "application/octet-stream"),
        size_bytes=int(raw.get("size") or 0),
        attempt=attempt,
    )
