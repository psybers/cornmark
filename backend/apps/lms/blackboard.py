"""Blackboard Learn adapter (REST API, OAuth2 bearer tokens).

Implements the typed ``LMSAdapter`` protocol over the Learn REST API
(``{instance}/learn/api/public/v{1,2}/``). Gradebook columns are the
assignment unit — ``v2/gradebook/columns`` lists them and
``v2/gradebook/columns/{id}/attempts`` lists submissions; files come
from the ``v1/gradebook/attempts/{id}/files`` endpoints.

Auth: the connection's ``credentials_encrypted`` holds a JSON token
bundle managed by ``apps.lms.oauth`` (authorization-code flow with the
``offline`` scope, so refresh tokens exist). The adapter refreshes
proactively when ``expires_at`` passes and retries once on a 401;
rotation is persisted through the ``connection`` row when available.

Live Blackboard verification is pending tenant credentials; behavior
is covered by mocked-transport tests. Blackboard has no published
stable error schema, so error mapping is defensive and endpoint
availability varies by Learn version — v1/v2 paths are pinned here
and should be re-checked against the target instance.
"""

import json
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
from django.conf import settings
from django.utils import timezone

from apps.lms import oauth
from apps.lms.adapter import (
    LMSAmbiguousError,
    LMSAuthError,
    LMSNotFoundError,
    LMSProviderError,
    LMSRateLimitError,
    PageToken,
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
from apps.lms.canvas import (
    _approved_hosts,
    _assert_public_destination,
    _bound_request,
    _bound_stream_request,
    _read_bounded,
    _retry_after_seconds,
    _validated_addresses,
)
from apps.lms.models import LmsConnection

PROVIDER = "blackboard"
_API = "/learn/api/public"
# Gradebook columns/attempts live on v2; users/courses/files on v1.
_V_USERS = "1"
_V_COURSES = "2"
_V_GRADEBOOK = "2"
_TIMEOUT = httpx.Timeout(15.0)
_MAX_DOWNLOAD_REDIRECTS = 3
_PAGE_LIMIT = 200  # Blackboard's practical max page size
# Refresh this far ahead of the recorded expiry.
_EXPIRY_SKEW_SECONDS = 30
_ROLE_PRECEDENCE: dict[ProviderRole, int] = {
    "instructor": 3,
    "ta": 2,
    "student": 1,
    "other": 0,
}
# Blackboard courseRoleId values → normalized provider roles.
_ROLE_MAP: dict[str, ProviderRole] = {
    "Instructor": "instructor",
    "TeachingAssistant": "ta",
    "Grader": "ta",
    "Student": "student",
}
# Membership roles that make a course appear in list_courses — mirrors
# "courses I teach" rather than every enrollment.
_STAFF_COURSE_ROLES = {"Instructor", "TeachingAssistant", "Grader"}
# Attempt statuses that represent real submissions. ``InProgress`` is an
# opened-but-unsubmitted draft; ``NotAttempted``/``MadeAvailable`` are
# placeholders; ``Exempt`` is handled via the ``exempt`` flag. Anything
# unrecognized is skipped rather than imported as submitted work.
_ATTEMPT_STATES = {"Completed", "NeedsGrading", "NeedsGradingAgain", "InProgressAgain"}


def validate_base_url(base_url: str) -> str:
    """Return a normalized Blackboard base URL or raise LMSProviderError.

    Same egress policy as Canvas: https, host in
    ``CORNMARK_LMS_ALLOWED_HOSTS``, public addresses only. The instance
    origin is stored — the adapter appends ``/learn/api/public``.
    """
    parsed = urlparse(base_url.strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        raise LMSProviderError("Blackboard base URL must be an https URL.")
    if host not in _approved_hosts():
        raise LMSProviderError(f"Blackboard host '{host}' is not in the approved LMS hosts.")
    _assert_public_destination(host)
    return f"https://{host}"


def _parse_dt(value: Any) -> datetime | None:
    """ISO-8601 string → aware datetime; ``None``/garbage → ``None``."""
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _decimal_or_none(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _course_role(raw: Any) -> ProviderRole:
    if isinstance(raw, str):
        return _ROLE_MAP.get(raw, "other")
    if isinstance(raw, dict):
        return _ROLE_MAP.get(str(raw.get("id") or raw.get("name") or ""), "other")
    return "other"


class BlackboardAdapter:
    """Blackboard Learn provider adapter bound to one connection."""

    provider = PROVIDER
    # ``get_file`` builds download URLs from the composite provider file
    # id, so sync need not re-page submissions to populate a URL map.
    requires_file_prefetch = False

    def __init__(
        self,
        connection_id: str,
        base_url: str,
        credentials_json: str,
        connection: LmsConnection | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.connection_id = connection_id
        self.base_url = validate_base_url(base_url)
        self._host = self.base_url.removeprefix("https://")
        self._addresses = _validated_addresses(self._host)
        self._transport = transport
        self._connection = connection
        try:
            self._bundle = json.loads(credentials_json)
        except json.JSONDecodeError as exc:
            raise LMSProviderError("Blackboard credential bundle is not valid JSON.") from exc
        if not isinstance(self._bundle, dict) or "access_token" not in self._bundle:
            raise LMSProviderError("Blackboard credential bundle is missing an access token.")
        self._client = httpx.Client(timeout=_TIMEOUT, follow_redirects=False, transport=transport)
        self._course_cache: dict[str, ProviderCourse] = {}
        # (course_id, column_id, user_id) -> attempts seen, for numbering.
        self._attempt_seq: dict[tuple[str, str, str], int] = {}

    def close(self) -> None:
        self._client.close()

    # -- auth ---------------------------------------------------------

    def _token(self) -> str:
        return str(self._bundle["access_token"])

    def _maybe_refresh(self) -> None:
        expires_at = int(self._bundle.get("expires_at") or 0)
        if not expires_at or self._connection is None:
            return
        if timezone.now().timestamp() >= expires_at - _EXPIRY_SKEW_SECONDS:
            self._refresh()

    def _refresh(self) -> None:
        if self._connection is None:
            raise LMSAuthError("Blackboard access token expired; re-authorization required.")
        try:
            self._bundle = oauth.refresh_token_bundle(self._connection)
        except LMSAuthError:
            raise
        except Exception as exc:
            raise LMSProviderError(f"Blackboard token refresh failed: {exc}") from exc

    # -- transport ----------------------------------------------------

    def _url(self, version: str, path: str) -> str:
        return f"{self.base_url}{_API}/v{version}{path}"

    def _raw_request(
        self,
        method: str,
        url: str,
        *,
        auth: bool = True,
        **kwargs: Any,
    ) -> httpx.Response:
        """Bound, host-validated request to an absolute URL."""
        _assert_public_destination(self._host)
        headers = dict(kwargs.pop("headers", None) or {})
        if auth:
            headers["Authorization"] = f"Bearer {self._token()}"
        response = _bound_request(
            self._client,
            method,
            url,
            self._host,
            self._addresses,
            headers=headers,
            **kwargs,
        )
        if response.status_code in (401, 403):
            raise LMSAuthError(f"Blackboard rejected credentials ({response.status_code}).")
        if response.status_code == 404:
            raise LMSNotFoundError(f"Blackboard resource not found: {url}")
        if response.status_code == 429:
            raise LMSRateLimitError(
                "Blackboard rate limit exceeded.", retry_after=_retry_after_seconds(response)
            )
        if response.status_code >= 500:
            raise LMSAmbiguousError(f"Blackboard error {response.status_code} on {url}.")
        if response.status_code >= 400:
            raise LMSProviderError(f"Blackboard error {response.status_code} on {url}.")
        return response

    def _request(
        self,
        method: str,
        version: str,
        path: str,
        *,
        retry_auth: bool = True,
        **kwargs: Any,
    ) -> httpx.Response:
        """Versioned API request with refresh-on-401 retry."""
        self._maybe_refresh()
        url = self._url(version, path)
        try:
            return self._raw_request(method, url, **kwargs)
        except LMSAuthError:
            if not retry_auth or self._connection is None:
                raise
            self._refresh()
            return self._raw_request(method, url, **kwargs)

    def _get_json(self, version: str, path: str, params: dict[str, Any] | None) -> Any:
        return self._request("GET", version, path, params=params).json()

    @staticmethod
    def _results(data: Any) -> list[dict[str, Any]]:
        """Unwrap Blackboard's ``{"results": [...], "paging": {...}}`` envelope."""
        if isinstance(data, dict):
            items = data.get("results")
            if isinstance(items, list):
                return [i for i in items if isinstance(i, dict)]
            # Some endpoints return a bare list or single object.
            return []
        if isinstance(data, list):
            return [i for i in data if isinstance(i, dict)]
        return []

    @staticmethod
    def _has_more(data: Any) -> bool:
        if not isinstance(data, dict):
            return False
        paging = data.get("paging")
        return bool(isinstance(paging, dict) and paging.get("nextPage"))

    @staticmethod
    def _next_offset(data: Any, fallback: int) -> int | None:
        """Next page offset, derived from the paging envelope.

        Blackboard may clamp ``limit`` below the requested page size, so
        the next offset comes from ``paging.nextPage``'s ``offset`` query
        param (or ``paging.offset + paging.limit``) rather than assuming
        the requested limit was honored. ``None`` means no next page.
        """
        if not BlackboardAdapter._has_more(data):
            return None
        paging = data.get("paging") if isinstance(data, dict) else None
        next_page = paging.get("nextPage") if isinstance(paging, dict) else None
        if isinstance(next_page, str):
            offsets = parse_qs(urlparse(next_page).query).get("offset")
            if offsets and offsets[0].isdigit():
                return int(offsets[0])
        if isinstance(paging, dict):
            offset, limit = paging.get("offset"), paging.get("limit")
            if isinstance(offset, int) and isinstance(limit, int) and limit > 0:
                return offset + limit
        return fallback + _PAGE_LIMIT

    def _paginate(
        self,
        version: str,
        path: str,
        page: PageToken,
        params: dict[str, Any] | None = None,
    ) -> tuple[list[dict[str, Any]], PageToken | None]:
        """Fetch one limit/offset page; page token is the raw offset.

        ``page`` of ``1``/``"1"`` is the first-page sentinel and maps to
        offset 0 (same convention as Moodle); subsequent tokens are the
        offsets this method emits. ``per_page`` is not honored — the API's
        page size is fixed at ``_PAGE_LIMIT``.
        """
        try:
            offset = 0 if page in (1, "1") else int(str(page))
        except (TypeError, ValueError):
            offset = 0
        query: dict[str, Any] = dict(params or {})
        query["limit"] = _PAGE_LIMIT
        query["offset"] = offset
        data = self._get_json(version, path, query)
        items = self._results(data)
        return items, self._next_offset(data, offset)

    # -- adapter contract ----------------------------------------------

    def get_self(self) -> ProviderSelf:
        data = self._request("GET", _V_USERS, "/users/me").json()
        name_obj = data.get("name") if isinstance(data, dict) else None
        name = ""
        if isinstance(name_obj, dict):
            name = " ".join(
                part for part in (name_obj.get("givenName"), name_obj.get("familyName")) if part
            ).strip()
        if not name and isinstance(data, dict):
            name = str(data.get("userName") or "")
        return ProviderSelf(
            provider=self.provider,
            provider_user_id=str(data.get("id") or ""),
            name=name,
        )

    def list_courses(self, page: PageToken = 1, per_page: int = 50) -> ProviderPage[ProviderCourse]:
        items, next_page = self._paginate(_V_USERS, "/users/me/courses", page)
        courses: list[ProviderCourse] = []
        for raw in items:
            role_id = str(raw.get("courseRoleId") or "")
            if role_id not in _STAFF_COURSE_ROLES:
                continue
            course_id = raw.get("courseId")
            if course_id is None:
                continue
            course = self._course_details(str(course_id), raw)
            if course is not None:
                courses.append(course)
        return ProviderPage(items=courses, next_page=next_page)

    def _course_details(self, course_id: str, membership: dict[str, Any]) -> ProviderCourse | None:
        """Resolve a course's display fields, cached per adapter."""
        if course_id in self._course_cache:
            return self._course_cache[course_id]
        embedded = membership.get("course")
        raw = embedded if isinstance(embedded, dict) else {}
        name = raw.get("name") or raw.get("courseId") or membership.get("courseName")
        if not name:
            try:
                data = self._request("GET", _V_COURSES, f"/courses/{course_id}").json()
                if isinstance(data, dict):
                    name = data.get("name") or data.get("courseId")
                    detail = {k: data[k] for k in ("name", "courseId", "uuid") if data.get(k)}
                    raw = {**raw, **detail}
            except LMSProviderError:
                name = None
        if not name:
            return None
        course = ProviderCourse(
            provider_course_id=course_id,
            name=str(name),
            course_code=raw.get("courseId") if raw.get("courseId") != name else None,
        )
        self._course_cache[course_id] = course
        return course

    def list_roster(
        self, course_id: str, page: PageToken = 1, per_page: int = 50
    ) -> ProviderPage[ProviderUser]:
        items, next_page = self._paginate(
            _V_USERS,
            f"/courses/{course_id}/users",
            page,
            {"expand": "user"},
        )
        by_user: dict[str, ProviderUser] = {}
        for raw in items:
            availability = raw.get("availability")
            if isinstance(availability, dict) and availability.get("available") == "No":
                continue
            user_id = raw.get("userId")
            if user_id is None:
                continue
            embedded_user = raw.get("user")
            user: dict[str, Any] = embedded_user if isinstance(embedded_user, dict) else {}
            name_raw = user.get("name")
            name_obj: dict[str, Any] = name_raw if isinstance(name_raw, dict) else {}
            name = " ".join(
                part for part in (name_obj.get("givenName"), name_obj.get("familyName")) if part
            ).strip()
            role_value = raw.get("courseRoleId") or raw.get("courseRole")
            role = _course_role(role_value)
            role_text = str(
                role_value.get("id") or role_value.get("name") or ""
                if isinstance(role_value, dict)
                else role_value or ""
            ).lower()
            observer = "observer" in role_text or "parent" in role_text or "mentor" in role_text
            record = ProviderUser(
                provider_user_id=str(user_id),
                name=name or str(user.get("userName") or ""),
                sis_user_id=user.get("externalId") or None,
                login_id=user.get("userName") or None,
                role=role,
                is_observer=observer,
            )
            existing = by_user.get(record.provider_user_id)
            if existing is None:
                by_user[record.provider_user_id] = record
                continue
            # Higher-precedence role wins; backfill metadata the winner
            # lacks from the loser (e.g. externalId may ride on only one
            # of a user's multiple enrollments, in either order).
            winner, loser = (
                (record, existing)
                if _ROLE_PRECEDENCE[role] > _ROLE_PRECEDENCE[existing.role]
                else (existing, record)
            )
            by_user[record.provider_user_id] = ProviderUser(
                provider_user_id=winner.provider_user_id,
                name=winner.name or loser.name,
                sis_user_id=winner.sis_user_id or loser.sis_user_id,
                login_id=winner.login_id or loser.login_id,
                role=winner.role,
                is_observer=winner.is_observer or loser.is_observer,
            )
        return ProviderPage(items=list(by_user.values()), next_page=next_page)

    def list_assignments(
        self, course_id: str, page: PageToken = 1, per_page: int = 50
    ) -> ProviderPage[ProviderAssignment]:
        items, next_page = self._paginate(
            _V_GRADEBOOK, f"/courses/{course_id}/gradebook/columns", page
        )
        assignments: list[ProviderAssignment] = []
        for raw in items:
            score_raw = raw.get("score")
            score: dict[str, Any] = score_raw if isinstance(score_raw, dict) else {}
            possible = _decimal_or_none(score.get("possible"))
            if possible is None:
                # Columns without a score aren't gradable assignments.
                continue
            availability = raw.get("availability")
            published = not (
                isinstance(availability, dict) and availability.get("available") == "No"
            )
            grading_raw = raw.get("grading")
            grading: dict[str, Any] = grading_raw if isinstance(grading_raw, dict) else {}
            assignments.append(
                ProviderAssignment(
                    provider_assignment_id=str(raw["id"]),
                    course_id=course_id,
                    name=str(raw.get("displayName") or raw.get("name") or ""),
                    points_possible=ensure_point_precision(possible),
                    published=published,
                    due_at=_parse_dt(grading.get("due")),
                )
            )
        return ProviderPage(items=assignments, next_page=next_page)

    def list_submissions(
        self, course_id: str, assignment_id: str, page: PageToken = 1, per_page: int = 50
    ) -> ProviderPage[ProviderSubmission]:
        items, next_page = self._paginate(
            _V_GRADEBOOK,
            f"/courses/{course_id}/gradebook/columns/{assignment_id}/attempts",
            page,
        )
        # Attempt numbering must be stable across syncs: order by the
        # attempt timestamps/id rather than trusting response order.
        items = sorted(
            items,
            key=lambda raw: (
                str(raw.get("attemptDate") or raw.get("created") or ""),
                str(raw.get("id") or ""),
            ),
        )
        submissions: list[ProviderSubmission] = []
        for raw in items:
            status = str(raw.get("status") or "")
            if status not in _ATTEMPT_STATES:
                continue  # drafts, placeholders, exempt, unknown states
            user_id = raw.get("userId")
            attempt_id = raw.get("id")
            if user_id is None or attempt_id is None:
                continue
            user_key = str(user_id)
            seq_key = (course_id, assignment_id, user_key)
            attempt_no = self._attempt_seq.get(seq_key, 0) + 1
            self._attempt_seq[seq_key] = attempt_no
            receipt_raw = raw.get("attemptReceipt")
            receipt: dict[str, Any] = receipt_raw if isinstance(receipt_raw, dict) else {}
            files = self._attempt_files(course_id, str(attempt_id), attempt_no)
            submissions.append(
                ProviderSubmission(
                    provider_submission_id=str(attempt_id),
                    course_id=course_id,
                    assignment_id=assignment_id,
                    user_id=user_key,
                    attempt=attempt_no,
                    workflow_state="graded" if status == "Completed" else "submitted",
                    submitted_at=_parse_dt(
                        receipt.get("submissionDate")
                        or raw.get("attemptDate")
                        or raw.get("created")
                    ),
                    score=_decimal_or_none(raw.get("score")),
                    excused=bool(raw.get("exempt")),
                    files=tuple(files),
                )
            )
        return ProviderPage(items=submissions, next_page=next_page)

    def _attempt_files(
        self, course_id: str, attempt_id: str, attempt_no: int
    ) -> list[ProviderFile]:
        """File metadata for one attempt (paginated, usually a single page).

        A missing files endpoint (404 — absent on some Learn versions)
        yields no files rather than failing the whole submissions page;
        transient errors still propagate so the sync job can retry.
        """
        files: list[ProviderFile] = []
        page: PageToken = 1
        for _ in range(50):  # bound pathological nextPage loops
            try:
                items, next_page = self._paginate(
                    _V_USERS,
                    f"/courses/{course_id}/gradebook/attempts/{attempt_id}/files",
                    page,
                )
            except LMSNotFoundError:
                return files
            for raw in items:
                file_id = raw.get("id")
                if file_id is None:
                    continue
                files.append(
                    ProviderFile(
                        # Composite key — attempt and file ids are both
                        # needed to build the download URL.
                        provider_file_id=f"{attempt_id}:{file_id}",
                        filename=str(raw.get("name") or "file"),
                        content_type=str(raw.get("contentType") or "application/octet-stream"),
                        size_bytes=int(raw.get("size") or 0),
                        attempt=attempt_no,
                    )
                )
            if next_page is None:
                return files
            page = next_page
        return files

    def get_file(self, course_id: str, file_id: str, *, max_bytes: int | None = None) -> bytes:
        """Download an attempt file.

        ``file_id`` is the ``<attempt_id>:<file_id>`` composite emitted by
        ``list_submissions``; the download endpoint is a binary GET under
        the attempt's files resource.
        """
        attempt_id, _, file_part = file_id.partition(":")
        if (
            not attempt_id
            or not file_part
            or "/" in attempt_id
            or "/" in file_part
            or ".." in attempt_id
            or ".." in file_part
        ):
            raise LMSProviderError("Malformed Blackboard file id.")
        url = self._url(
            _V_USERS,
            f"/courses/{course_id}/gradebook/attempts/{attempt_id}/files/{file_part}/download",
        )
        client = httpx.Client(timeout=_TIMEOUT, follow_redirects=False, transport=self._transport)
        try:
            for _attempt in range(2):
                try:
                    return self._download(client, url, self._addresses, file_id, max_bytes)
                except LMSAuthError:
                    if _attempt or self._connection is None:
                        raise
                    # Token may have been revoked server-side; rotate
                    # once and retry — never loop on persistent failures.
                    self._refresh()
            raise LMSProviderError("Blackboard file download failed.")
        finally:
            client.close()

    def _download(
        self,
        client: httpx.Client,
        url: str,
        addresses: list[Any],
        file_id: str,
        max_bytes: int | None,
    ) -> bytes:
        current_url = url
        for _ in range(_MAX_DOWNLOAD_REDIRECTS + 1):
            response = _bound_stream_request(
                client,
                "GET",
                current_url,
                self._host,
                addresses,
                headers={"Authorization": f"Bearer {self._token()}"},
            )
            try:
                if response.is_redirect:
                    location = response.headers.get("Location", "")
                    # Location may be relative; resolve against the
                    # current URL, then re-validate host + API prefix
                    # before the next hop (Bearer token follows only
                    # same-host /learn/api/ destinations).
                    target = urlparse(
                        location if "://" in location else f"{self.base_url}{location}"
                    )
                    if (
                        target.scheme != "https"
                        or (target.hostname or "").lower() != self._host
                        or not target.path.startswith(_API + "/")
                    ):
                        raise LMSProviderError(
                            "Blackboard file download redirected off the instance."
                        )
                    current_url = f"{target.scheme}://{target.netloc}{target.path}"
                    if target.query:
                        current_url += f"?{target.query}"
                    addresses = _validated_addresses(self._host)
                    continue
                if response.status_code in (401, 403):
                    raise LMSAuthError(f"Blackboard rejected credentials ({response.status_code}).")
                if response.status_code == 404:
                    raise LMSNotFoundError(f"Blackboard file not found: {file_id}")
                if response.status_code == 429:
                    raise LMSRateLimitError(
                        "Blackboard rate limit exceeded.",
                        retry_after=_retry_after_seconds(response),
                    )
                if response.status_code >= 400:
                    raise LMSProviderError(
                        f"Blackboard file download error {response.status_code}."
                    )
                try:
                    return _read_bounded(response, max_bytes)
                except httpx.HTTPError as exc:
                    raise LMSProviderError(f"Blackboard file download interrupted: {exc}") from exc
            finally:
                response.close()
        raise LMSProviderError("Too many redirects downloading Blackboard file.")

    def update_grade(
        self,
        course_id: str,
        assignment_id: str,
        user_id: str,
        grade: Decimal,
        comment: str | None = None,
    ) -> None:
        """Write a grade via the column-user override PATCH.

        ``PATCH /v1/courses/{id}/gradebook/columns/{columnId}/users/{userId}``
        upserts the grade override for the column's main grade item —
        ``assignment_id`` is the gradebook column id. ``feedback`` carries
        the optional comment. This writes an *override* grade, not an
        attempt grade (Blackboard distinguishes them); suitable for
        totals export. Refused in demo mode.
        """
        if settings.DEMO_MODE:
            raise LMSProviderError("Live LMS writes are disabled in demo mode.")
        body: dict[str, Any] = {"score": float(grade)}
        if comment is not None:
            body["feedback"] = comment
        self._request(
            "PATCH",
            _V_USERS,
            f"/courses/{course_id}/gradebook/columns/{assignment_id}/users/{user_id}",
            json=body,
        )
