"""D2L Brightspace adapter (Valence REST API, OAuth2 bearer tokens).

Implements the typed ``LMSAdapter`` protocol over the Brightspace
Learning Platform (lp) and Learning Environment (le) services. Brightspace
has no separate "assignments" entity — dropbox folders are the
assignment/submission unit, so ``list_assignments`` maps folders and
``list_submissions`` maps folder submissions.

Auth: the connection's ``credentials_encrypted`` holds a JSON token
bundle managed by ``apps.lms.oauth``. The adapter refreshes proactively
when ``expires_at`` passes and retries once on a 401; refresh-token
rotation is persisted through the ``connection`` row when available.

API versions are discovered at runtime from ``/d2l/api/{lp,le}/versions/``
(highest non-deprecated supported version) since Brightspace versions
move independently of the tenant.

Live D2L verification is pending tenant credentials; behavior is covered
by mocked-transport tests. Field names follow the Valence docs but tenant
configuration can hide fields (e.g. classlist ``Username``/``Email``), so
mapping is defensive.
"""

import json
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlparse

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
    _assert_public_destination,
    _bound_request,
    _bound_stream_request,
    _read_bounded,
    _retry_after_seconds,
    _validated_addresses,
    validate_base_url,
)
from apps.lms.models import LmsConnection

PROVIDER = "d2l"
_TIMEOUT = httpx.Timeout(15.0)
# lp/le versions older than this floor are refused by current tenants;
# runtime discovery picks the newest supported version anyway.
_FALLBACK_VERSIONS = {"lp": "1.58", "le": "1.92"}
# Refresh this far ahead of the recorded expiry so a long request batch
# does not straddle the boundary.
_EXPIRY_SKEW_SECONDS = 30
_ROLE_PRECEDENCE: dict[ProviderRole, int] = {
    "instructor": 3,
    "ta": 2,
    "student": 1,
    "other": 0,
}


def _is_observer_name(name: str | None) -> bool:
    lowered = (name or "").strip().lower()
    return any(word in lowered for word in ("observer", "parent", "guardian", "mentor"))


def _role_for_name(name: str | None) -> ProviderRole:
    """Map a D2L role display name onto a normalized ProviderRole.

    Role names are tenant-configurable, so this is a heuristic over the
    common defaults ("Instructor", "Teaching Assistant", "Learner");
    unrecognized roles map to ``other`` and are ignored downstream.
    """
    lowered = (name or "").strip().lower()
    if not lowered:
        return "other"
    if "assistant" in lowered or lowered in {"ta", "t.a."}:
        return "ta"
    if "instructor" in lowered or "teacher" in lowered or "professor" in lowered:
        return "instructor"
    if "student" in lowered or "learner" in lowered:
        return "student"
    return "other"


def _version_key(version: Any) -> tuple[int, ...] | None:
    try:
        return tuple(int(part) for part in str(version).split("."))
    except (ValueError, AttributeError):
        return None


def _pick_version(payload: Any) -> str | None:
    """Choose the newest supported version from a ``versions/`` response.

    ``GET /d2l/api/{product}/versions/`` returns a ``ProductVersions``
    object (``LatestVersion`` + ``SupportedVersions``); ``/d2l/api/versions/``
    returns an array of those. Both are handled.
    """
    entries: list[Any]
    if isinstance(payload, dict):
        entries = [payload]
    elif isinstance(payload, list):
        entries = payload
    else:
        return None
    best: tuple[tuple[int, ...], str] | None = None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        candidates = entry.get("SupportedVersions") or []
        if not candidates and entry.get("LatestVersion"):
            candidates = [entry["LatestVersion"]]
        for version in candidates:
            key = _version_key(version)
            if key is None:
                continue
            if best is None or key > best[0]:
                best = (key, str(version))
    return best[1] if best else None


class D2LAdapter:
    """Brightspace provider adapter bound to one connection."""

    provider = PROVIDER

    def __init__(
        self,
        connection_id: str,
        base_url: str,
        credentials_json: str,
        connection: LmsConnection | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        lp_version: str | None = None,
        le_version: str | None = None,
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
            raise LMSProviderError("D2L credential bundle is not valid JSON.") from exc
        if not isinstance(self._bundle, dict) or "access_token" not in self._bundle:
            raise LMSProviderError("D2L credential bundle is missing an access token.")
        self._client = httpx.Client(timeout=_TIMEOUT, follow_redirects=False, transport=transport)
        # Runtime-discovered API versions; tests may pin them.
        self._versions = {"lp": lp_version, "le": le_version}
        self._role_map: dict[str, ProviderRole] | None = None
        self._observer_role_ids: set[str] = set()
        self._folder_cache: dict[str, dict[str, Any]] = {}
        self._grade_cache: dict[tuple[str, str], dict[str, Decimal]] = {}

    def close(self) -> None:
        self._client.close()

    # -- auth ---------------------------------------------------------

    def _token(self) -> str:
        return str(self._bundle["access_token"])

    def _maybe_refresh(self) -> None:
        """Refresh proactively when the recorded expiry has passed."""
        expires_at = int(self._bundle.get("expires_at") or 0)
        if not expires_at or self._connection is None:
            return
        if timezone.now().timestamp() >= expires_at - _EXPIRY_SKEW_SECONDS:
            self._refresh()

    def _refresh(self) -> None:
        if self._connection is None:
            raise LMSAuthError("D2L access token expired; re-authorization required.")
        try:
            # Returns the full persisted bundle so expires_at/refresh_token
            # stay in sync — D2L rotates refresh tokens on every refresh.
            self._bundle = oauth.refresh_token_bundle(self._connection)
        except LMSAuthError:
            raise
        except Exception as exc:
            # Surface auth failures as auth errors; anything else is a
            # provider failure the caller may retry.
            raise LMSProviderError(f"D2L token refresh failed: {exc}") from exc

    # -- transport ----------------------------------------------------

    def _version(self, service: str) -> str:
        cached = self._versions.get(service)
        if cached:
            return cached
        response = self._raw_request(
            "GET", f"{self.base_url}/d2l/api/{service}/versions/", auth=False
        )
        version = _pick_version(response.json()) or _FALLBACK_VERSIONS[service]
        self._versions[service] = version
        return version

    def _raw_request(
        self, method: str, url: str, *, auth: bool = True, **kwargs: Any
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
            raise LMSAuthError(f"D2L rejected credentials ({response.status_code}).")
        if response.status_code == 404:
            raise LMSNotFoundError(f"D2L resource not found: {url}")
        if response.status_code == 429:
            raise LMSRateLimitError(
                "D2L rate limit exceeded.", retry_after=_retry_after_seconds(response)
            )
        if response.status_code >= 500:
            raise LMSAmbiguousError(f"D2L error {response.status_code} on {url}.")
        if response.status_code >= 400:
            raise LMSProviderError(f"D2L error {response.status_code} on {url}.")
        return response

    def _request(
        self,
        method: str,
        service: str,
        path: str,
        *,
        retry_auth: bool = True,
        **kwargs: Any,
    ) -> httpx.Response:
        """Versioned API request with refresh-on-401 retry."""
        self._maybe_refresh()
        url = f"{self.base_url}/d2l/api/{service}/{self._version(service)}/{path}"
        try:
            return self._raw_request(method, url, **kwargs)
        except LMSAuthError:
            if not retry_auth or self._connection is None:
                raise
            # Token may have been revoked/expired server-side; rotate and
            # retry exactly once — never loop on persistent auth failures.
            self._refresh()
            return self._raw_request(method, url, **kwargs)

    def _api_url(self, service: str, path: str) -> str:
        return f"{self.base_url}/d2l/api/{service}/{self._version(service)}/{path}"

    def _next_url(self, url: Any) -> str | None:
        """Validate an ObjectListPage ``Next`` URL before following it.

        The URL is provider-supplied: it must stay on the tenant host
        over https and point back into the Valence API tree.
        """
        if not url:
            return None
        parsed = urlparse(str(url))
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or host != self._host:
            raise LMSProviderError("D2L paging URL points off the tenant host.")
        if not parsed.path.startswith("/d2l/api/"):
            raise LMSProviderError("D2L paging URL leaves the API tree.")
        return str(url)

    def _get_json(self, url: str, params: dict[str, Any] | None) -> Any:
        """GET ``url`` with refresh-on-401 retry; returns parsed JSON."""
        self._maybe_refresh()
        try:
            return self._raw_request("GET", url, params=params).json()
        except LMSAuthError:
            if self._connection is None:
                raise
            self._refresh()
            return self._raw_request("GET", url, params=params).json()

    def _paginate(
        self,
        service: str,
        path: str,
        page: PageToken,
        params: dict[str, Any] | None = None,
    ) -> tuple[list[dict[str, Any]], PageToken | None]:
        """Fetch one page; returns (items, next page token).

        Brightspace has two paging wrappers: ``PagedResultSet``
        (``Items`` + ``PagingInfo.Bookmark``, continued via ``?bookmark=``)
        and ``ObjectListPage`` (``Objects`` + ``Next`` absolute URL,
        fetched verbatim). The shape is auto-detected; a ``page`` token
        that is an absolute URL is an ObjectListPage continuation and
        its embedded query is used as-is.
        """
        if isinstance(page, str) and page.startswith("http"):
            url = self._next_url(page)
            assert url is not None
            data = self._get_json(url, None)
        else:
            query: dict[str, Any] = dict(params or {})
            if isinstance(page, str) and page:
                query["bookmark"] = page
            data = self._get_json(self._api_url(service, path), query)
        if isinstance(data, dict):
            objects = data.get("Objects")
            if isinstance(objects, list):
                return (
                    [i for i in objects if isinstance(i, dict)],
                    self._next_url(data.get("Next")),
                )
            items = data.get("Items")
            if isinstance(items, list):
                paging = data.get("PagingInfo")
                if isinstance(paging, dict) and paging.get("HasMoreItems"):
                    bookmark = paging.get("Bookmark")
                    if bookmark:
                        return [i for i in items if isinstance(i, dict)], str(bookmark)
                return [i for i in items if isinstance(i, dict)], None
            return [], None
        if isinstance(data, list):
            # Unpaged array endpoints (dropbox folders, roles).
            return [i for i in data if isinstance(i, dict)], None
        return [], None

    # -- adapter contract ----------------------------------------------

    def get_self(self) -> ProviderSelf:
        data = self._request("GET", "lp", "users/whoami").json()
        first = str(data.get("FirstName") or "")
        last = str(data.get("LastName") or "")
        name = f"{first} {last}".strip() or str(data.get("UniqueName") or "")
        return ProviderSelf(
            provider=self.provider,
            provider_user_id=str(data.get("Identifier") or ""),
            name=name,
        )

    def list_courses(self, page: PageToken = 1, per_page: int = 50) -> ProviderPage[ProviderCourse]:
        items, next_bookmark = self._paginate(
            "lp",
            "enrollments/myenrollments/",
            page,
            {"orgUnitTypeId": "3"},  # 3 = Course Offering
        )
        courses: list[ProviderCourse] = []
        for raw in items:
            unit = raw.get("OrgUnit") or {}
            access = raw.get("Access") or {}
            if access.get("IsActive") is False:
                continue
            unit_id = unit.get("Id")
            if unit_id is None:
                continue
            courses.append(
                ProviderCourse(
                    provider_course_id=str(unit_id),
                    name=str(unit.get("Name") or ""),
                    course_code=unit.get("Code"),
                )
            )
        return ProviderPage(items=courses, next_page=next_bookmark)

    def list_assignments(
        self, course_id: str, page: PageToken = 1, per_page: int = 50
    ) -> ProviderPage[ProviderAssignment]:
        # Dropbox folders are unpaged — a single array for the org unit.
        if page not in (1, "1"):
            return ProviderPage(items=[], next_page=None)
        response = self._request("GET", "le", f"{course_id}/dropbox/folders/")
        raws = response.json()
        if not isinstance(raws, list):
            return ProviderPage(items=[], next_page=None)
        assignments = [
            ProviderAssignment(
                provider_assignment_id=str(raw["Id"]),
                course_id=course_id,
                name=str(raw.get("Name") or ""),
                points_possible=ensure_point_precision(
                    _decimal((raw.get("Assessment") or {}).get("ScoreDenominator"))
                ),
                published=not bool(raw.get("IsHidden", False)),
                unlock_at=_availability_start(raw.get("Availability")),
                due_at=_datetime(raw.get("DueDate")),
            )
            for raw in raws
            if isinstance(raw, dict) and raw.get("Id") is not None
        ]
        return ProviderPage(items=assignments, next_page=None)

    def list_roster(
        self, course_id: str, page: PageToken = 1, per_page: int = 50
    ) -> ProviderPage[ProviderUser]:
        items, next_bookmark = self._paginate("le", f"{course_id}/classlist/paged/", page)
        role_map = self._roles()
        by_user: dict[str, ProviderUser] = {}
        for raw in items:
            if raw.get("IsActive") is False:
                continue
            user_id = raw.get("Identifier")
            if user_id is None:
                continue
            role_id = raw.get("RoleId")
            role = (role_map.get(str(role_id)) if role_id is not None else None) or _role_for_name(
                raw.get("ClasslistRoleDisplayName")
            )
            observer = _is_observer_name(raw.get("ClasslistRoleDisplayName")) or (
                role_id is not None and str(role_id) in self._observer_role_ids
            )
            user = ProviderUser(
                provider_user_id=str(user_id),
                name=str(raw.get("DisplayName") or ""),
                sis_user_id=raw.get("OrgDefinedId") or None,
                login_id=raw.get("Username") or None,
                role=role,
                is_observer=observer,
            )
            existing = by_user.get(user.provider_user_id)
            if existing is None or _ROLE_PRECEDENCE[role] > _ROLE_PRECEDENCE[existing.role]:
                by_user[user.provider_user_id] = ProviderUser(
                    provider_user_id=user.provider_user_id,
                    name=user.name or (existing.name if existing else ""),
                    sis_user_id=user.sis_user_id or (existing.sis_user_id if existing else None),
                    login_id=user.login_id or (existing.login_id if existing else None),
                    role=user.role,
                    is_observer=user.is_observer or (existing.is_observer if existing else False),
                )
            elif observer and not existing.is_observer:
                by_user[user.provider_user_id] = ProviderUser(
                    provider_user_id=existing.provider_user_id,
                    name=existing.name,
                    sis_user_id=existing.sis_user_id,
                    login_id=existing.login_id,
                    role=existing.role,
                    is_observer=True,
                )
        return ProviderPage(items=list(by_user.values()), next_page=next_bookmark)

    def _roles(self) -> dict[str, ProviderRole]:
        """Map D2L role IDs to normalized roles via the roles service.

        RoleIds are tenant-configurable, so they are resolved by display
        name rather than hardcoded. Cached per adapter instance.
        """
        if self._role_map is not None:
            return self._role_map
        self._role_map = {}
        try:
            response = self._request("GET", "lp", "roles/")
            raws = response.json()
        except LMSProviderError:
            raws = []
        if isinstance(raws, list):
            for raw in raws:
                if isinstance(raw, dict) and raw.get("Id") is not None:
                    role_id = str(raw["Id"])
                    name = raw.get("Name") or raw.get("DisplayName")
                    self._role_map[role_id] = _role_for_name(name)
                    if _is_observer_name(name):
                        self._observer_role_ids.add(role_id)
        return self._role_map

    def list_submissions(
        self, course_id: str, assignment_id: str, page: PageToken = 1, per_page: int = 50
    ) -> ProviderPage[ProviderSubmission]:
        items, next_bookmark = self._paginate(
            "le",
            f"{course_id}/dropbox/folders/{assignment_id}/submissions/paged/",
            page,
        )
        grade_object_id = self._grade_item_id(course_id, assignment_id)
        grade_scores = self._grade_scores(course_id, grade_object_id) if grade_object_id else {}
        submissions: list[ProviderSubmission] = []
        for raw in items:
            user_id = (raw.get("Entity") or {}).get("EntityId") or raw.get("EntityId")
            if user_id is None:
                continue
            submissions.append(
                self._submission_from(course_id, assignment_id, raw, str(user_id), grade_scores)
            )
        return ProviderPage(items=submissions, next_page=next_bookmark)

    def _submission_from(
        self,
        course_id: str,
        folder_id: str,
        entity_dropbox: dict[str, Any],
        user_id: str,
        grade_scores: dict[str, Decimal],
    ) -> ProviderSubmission:
        """Map one ``EntityDropbox`` page object to a ProviderSubmission.

        The paged submissions endpoint returns whole ``EntityDropbox``
        blocks: ``Entity.EntityId`` identifies the student and
        ``Submissions[]`` carries per-attempt file metadata and feedback.
        KeepAll folders return every attempt; the most recent
        ``SubmissionDate`` wins.
        """
        entries = entity_dropbox.get("Submissions")
        if not isinstance(entries, list):
            entries = []
        chosen: dict[str, Any] | None = None
        chosen_date = datetime.min.replace(tzinfo=UTC)
        attempt = 1
        for index, entry in enumerate(entries, start=1):
            if not isinstance(entry, dict):
                continue
            entry_date = _datetime(entry.get("SubmissionDate")) or datetime.min.replace(tzinfo=UTC)
            if chosen is None or entry_date >= chosen_date:
                chosen = entry
                chosen_date = entry_date
                attempt = index
        files: tuple[ProviderFile, ...] = ()
        submission_id = ""
        feedback: dict[str, Any] = {}
        if chosen is not None:
            submission_id = str(chosen.get("Id") or "")
            raw_feedback = chosen.get("Feedback")
            feedback = raw_feedback if isinstance(raw_feedback, dict) else {}
            raw_files = chosen.get("Files")
            if isinstance(raw_files, list):
                files = tuple(
                    ProviderFile(
                        provider_file_id=(f"{folder_id}/{submission_id}/{f['FileId']}"),
                        filename=str(f.get("FileName") or "file"),
                        content_type="application/octet-stream",
                        size_bytes=_int(f.get("Size")),
                        attempt=attempt,
                    )
                    for f in raw_files
                    if isinstance(f, dict) and f.get("FileId") is not None
                )
        score = _decimal_or_none(feedback.get("Score"))
        if score is None:
            score = grade_scores.get(user_id)
        is_graded = bool(feedback.get("IsGraded"))
        return ProviderSubmission(
            provider_submission_id=submission_id or user_id,
            course_id=course_id,
            assignment_id=folder_id,
            user_id=user_id,
            attempt=attempt,
            workflow_state="graded" if is_graded else "submitted",
            submitted_at=_datetime((chosen or {}).get("SubmissionDate")),
            score=score,
            files=files,
        )

    def _folder(self, course_id: str, folder_id: str) -> dict[str, Any] | None:
        """Fetch one dropbox folder, cached per adapter instance."""
        key = f"{course_id}/{folder_id}"
        if key in self._folder_cache:
            return self._folder_cache[key]
        try:
            data = self._request("GET", "le", f"{course_id}/dropbox/folders/{folder_id}").json()
        except LMSNotFoundError:
            data = None
        folder = data if isinstance(data, dict) else None
        self._folder_cache[key] = folder or {}
        return folder

    def _grade_item_id(self, course_id: str, folder_id: str) -> str | None:
        """Resolve a dropbox folder to its linked grade object id."""
        folder = self._folder(course_id, folder_id)
        if not folder:
            return None
        grade_item = folder.get("GradeItemId")
        return str(grade_item) if grade_item is not None else None

    def _grade_scores(self, course_id: str, grade_object_id: str) -> dict[str, Decimal]:
        """Bulk grade values for one grade object in an org unit.

        Returns ``{user_id: points}``; empty on unsupported/failed reads —
        scores are display metadata and must not fail a submissions page.
        Auth errors still propagate.
        """
        key = (course_id, grade_object_id)
        if key in self._grade_cache:
            return self._grade_cache[key]
        scores: dict[str, Decimal] = {}
        page: PageToken = 1
        try:
            while True:
                items, next_page = self._paginate(
                    "le",
                    f"{course_id}/grades/values/",
                    page,
                    {"gradeObjectTypeId": "1"},  # Numeric
                )
                for raw in items:
                    if str(raw.get("GradeObjectIdentifier") or "") != grade_object_id:
                        continue
                    user_id = raw.get("UserId")
                    if user_id is None:
                        continue
                    value = raw.get("PointsNumerator")
                    score = _decimal_or_none(value)
                    if score is None:
                        continue
                    scores[str(user_id)] = score
                if next_page is None:
                    break
                page = next_page
        except (LMSProviderError, LMSNotFoundError):
            scores = {}
        self._grade_cache[key] = scores
        return scores

    def get_file(self, course_id: str, file_id: str, *, max_bytes: int | None = None) -> bytes:
        """Download a submission file.

        ``file_id`` is the composite ``folderId/submissionId/fileId``
        emitted by ``list_submissions``. Downloads are authenticated API
        calls on the tenant host (no pre-authenticated redirect dance).
        """
        parts = file_id.split("/")
        if len(parts) != 3 or not all(parts):
            raise LMSNotFoundError(f"Malformed D2L file id '{file_id}'.")
        folder_id, submission_id, provider_file_id = parts
        url = (
            f"{self.base_url}/d2l/api/le/{self._version('le')}/{course_id}"
            f"/dropbox/folders/{folder_id}/submissions/{submission_id}"
            f"/files/{provider_file_id}"
        )
        self._maybe_refresh()
        client = httpx.Client(timeout=_TIMEOUT, follow_redirects=False, transport=self._transport)
        try:
            # Stream downloads bypass ``_raw_request`` (no JSON body map), so
            # the refresh-on-401 retry is done manually — exactly once.
            for attempt in range(2):
                response = _bound_stream_request(
                    client,
                    "GET",
                    url,
                    self._host,
                    self._addresses,
                    headers={"Authorization": f"Bearer {self._token()}"},
                )
                if response.status_code == 401 and attempt == 0 and self._connection is not None:
                    response.close()
                    self._refresh()
                    continue
                break
            try:
                if response.status_code in (401, 403):
                    raise LMSAuthError(f"D2L rejected credentials ({response.status_code}).")
                if response.status_code == 404:
                    raise LMSNotFoundError(f"D2L file not found: {file_id}")
                if response.status_code == 429:
                    raise LMSRateLimitError(
                        "D2L rate limit exceeded.",
                        retry_after=_retry_after_seconds(response),
                    )
                if response.status_code >= 400:
                    raise LMSProviderError(f"D2L file download error {response.status_code}.")
                try:
                    return _read_bounded(response, max_bytes)
                except httpx.HTTPError as exc:
                    raise LMSProviderError(f"D2L file download interrupted: {exc}") from exc
            finally:
                response.close()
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
        """Write a grade to the folder's linked grade object.

        Refused entirely in demo mode (same rule as Canvas). Grade values
        are last-write-wins with no optimistic concurrency in the API.
        """
        if settings.DEMO_MODE:
            raise LMSProviderError("Live LMS writes are disabled in demo mode.")
        grade_object_id = self._grade_item_id(course_id, assignment_id)
        if grade_object_id is None:
            raise LMSProviderError(
                "D2L dropbox folder has no linked grade item; cannot write a grade."
            )
        # RichText fields are required on write; always send both so a
        # grade-only update never carries a stale comment.
        body: dict[str, Any] = {
            "GradeObjectType": 1,  # Numeric
            "PointsNumerator": float(grade),
            "Comments": {"Content": comment or "", "Type": "Text"},
            "PrivateComments": {"Content": "", "Type": "Text"},
        }
        self._request(
            "PUT",
            "le",
            f"{course_id}/grades/{grade_object_id}/values/{user_id}",
            json=body,
        )


def _datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _availability_start(availability: Any) -> datetime | None:
    """Extract a folder's availability start as ``unlock_at``.

    ``Availability.StartDate`` is only meaningful when the folder has a
    date-based start restriction; a missing/``None`` type means the
    folder is always open.
    """
    if not isinstance(availability, dict):
        return None
    start_type = availability.get("StartDateAvailabilityType")
    if start_type in (None, "", "None"):
        return None
    return _datetime(availability.get("StartDate"))


def _int(value: Any) -> int:
    """Defensive int coercion for provider-supplied numbers."""
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return 0


def _decimal_or_none(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _decimal(value: Any) -> Decimal:
    if value is None:
        return Decimal("0")
    try:
        return Decimal(str(value))
    except InvalidOperation as exc:
        raise LMSProviderError(f"Invalid decimal from D2L: {value!r}") from exc
