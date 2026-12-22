"""Blackboard Learn adapter tests using httpx.MockTransport (no network)."""

import json
import socket
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any, cast
from urllib.parse import urlparse

import httpx
import pytest
from django.test import override_settings

from apps.lms.adapter import (
    LMSAuthError,
    LMSNotFoundError,
    LMSProviderError,
    LMSRateLimitError,
)
from apps.lms.blackboard import BlackboardAdapter
from apps.lms.models import LmsConnection

ALLOWED = ["bb.test.edu"]
PUBLIC_IP = "93.184.216.34"
API = "/learn/api/public"


def _credentials() -> str:
    return json.dumps({"access_token": "bb-access", "refresh_token": "bb-refresh", "expires_at": 0})


def make_adapter(
    handler: Callable[[httpx.Request], httpx.Response], **kwargs: Any
) -> BlackboardAdapter:
    return BlackboardAdapter(
        connection_id="conn-1",
        base_url="https://bb.test.edu",
        credentials_json=kwargs.pop("credentials_json", _credentials()),
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def _public_getaddrinfo(host: str, port: Any, **kwargs: Any) -> list[Any]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, 443))]


@pytest.fixture(autouse=True)
def allowed_hosts(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr("apps.lms.canvas.socket.getaddrinfo", _public_getaddrinfo)
    with override_settings(LMS_ALLOWED_HOSTS=ALLOWED, DEMO_MODE=False):
        yield


def _envelope(items: list[Any], *, more: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {"results": items}
    if more:
        payload["paging"] = {"nextPage": "https://bb.test.edu/next"}
    return payload


def _user_me() -> dict[str, Any]:
    return {
        "id": "_1_1",
        "uuid": "u-1",
        "userName": "prof.one",
        "externalId": "EMP001",
        "name": {"givenName": "Ada", "familyName": "Lovelace"},
        "institutionRoleIds": [],
        "systemRoleIds": [],
        "availability": {"available": "Yes"},
    }


class TestSelfAndCourses:
    def test_get_self_maps_identity(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == f"{API}/v1/users/me"
            assert request.headers["Authorization"] == "Bearer bb-access"
            return httpx.Response(200, json=_user_me())

        self_ = make_adapter(handler).get_self()
        assert self_.provider == "blackboard"
        assert self_.provider_user_id == "_1_1"
        assert self_.name == "Ada Lovelace"

    def test_list_courses_filters_staff_roles_and_fetches_details(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path == f"{API}/v1/users/me/courses":
                return httpx.Response(
                    200,
                    json=_envelope(
                        [
                            {
                                "id": "m1",
                                "userId": "_1_1",
                                "courseId": "BIO101",
                                "courseRoleId": "Instructor",
                            },
                            {
                                "id": "m2",
                                "userId": "_1_1",
                                "courseId": "STU201",
                                "courseRoleId": "Student",
                            },
                            {
                                "id": "m3",
                                "userId": "_1_1",
                                "courseId": "TA301",
                                "courseRoleId": "TeachingAssistant",
                            },
                        ]
                    ),
                )
            if path == f"{API}/v2/courses/BIO101":
                return httpx.Response(
                    200, json={"id": "c1", "courseId": "BIO101", "name": "Biology 101"}
                )
            if path == f"{API}/v2/courses/TA301":
                return httpx.Response(
                    200, json={"id": "c2", "courseId": "TA301", "name": "TA Course"}
                )
            return httpx.Response(404)

        page = make_adapter(handler).list_courses()
        assert [c.provider_course_id for c in page.items] == ["BIO101", "TA301"]
        assert page.items[0].name == "Biology 101"
        assert page.items[0].course_code == "BIO101"
        assert page.next_page is None


class TestRoster:
    def test_list_roster_maps_roles_skips_disabled_and_dedupes(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == f"{API}/v1/courses/CRS1/users"
            assert request.url.params.get("expand") == "user"
            return httpx.Response(
                200,
                json=_envelope(
                    [
                        {
                            "id": "m1",
                            "userId": "_2_2",
                            "courseRoleId": "Instructor",
                            "user": {
                                "userName": "prof1",
                                "externalId": "EMP002",
                                "name": {"givenName": "Grace", "familyName": "Hopper"},
                            },
                        },
                        {
                            "id": "m2",
                            "userId": "_3_3",
                            "courseRoleId": "Student",
                            "user": {
                                "userName": "s3",
                                "externalId": "S0001",
                                "name": {"givenName": "Alan", "familyName": "Turing"},
                            },
                        },
                        {
                            "id": "m3",
                            "userId": "_4_4",
                            "courseRoleId": "Student",
                            "availability": {"available": "No"},
                            "user": {"userName": "gone"},
                        },
                        # Same user listed twice — staff role must win.
                        {
                            "id": "m4",
                            "userId": "_3_3",
                            "courseRoleId": "Grader",
                            "user": {"userName": "s3"},
                        },
                    ]
                ),
            )

        page = make_adapter(handler).list_roster("CRS1")
        roles = {u.provider_user_id: u.role for u in page.items}
        assert roles == {"_2_2": "instructor", "_3_3": "ta"}
        assert page.items[1].sis_user_id == "S0001"
        assert page.items[0].login_id == "prof1"
        assert page.items[0].name == "Grace Hopper"


class TestRosterObserverRoles:
    def test_list_roster_marks_observer_roles_independently(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == f"{API}/v1/courses/CRS1/users"
            return httpx.Response(
                200,
                json=_envelope(
                    [
                        {
                            "id": "m1",
                            "userId": "_5_5",
                            "courseRoleId": {"id": "custom-parent", "name": "Parent"},
                            "user": {"userName": "observer@example.com"},
                        },
                        {
                            "id": "m2",
                            "userId": "_6_6",
                            "courseRoleId": "Student",
                            "user": {"userName": "overlap@example.com"},
                        },
                        {
                            "id": "m3",
                            "userId": "_6_6",
                            "courseRoleId": {"id": "custom-mentor", "name": "Mentor"},
                            "user": {"userName": "overlap@example.com"},
                        },
                    ]
                ),
            )

        page = make_adapter(handler).list_roster("CRS1")
        by_id = {u.provider_user_id: u for u in page.items}
        assert by_id["_5_5"].role == "other"
        assert by_id["_5_5"].is_observer is True
        assert by_id["_6_6"].role == "student"
        assert by_id["_6_6"].is_observer is True


class TestAssignments:
    def test_list_assignments_maps_gradable_columns(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == f"{API}/v2/courses/CRS1/gradebook/columns"
            return httpx.Response(
                200,
                json=_envelope(
                    [
                        {
                            "id": "col-1",
                            "name": "Essay 1",
                            "displayName": "Essay 1 (graded)",
                            "score": {"possible": 100, "decimalPlaces": 2},
                            "grading": {"type": "Numeric", "due": "2025-10-01T23:59:00Z"},
                            "availability": {"available": "Yes"},
                        },
                        {
                            "id": "col-2",
                            "name": "Notes",
                            "displayName": "Instructor notes",
                            "score": {"possible": None},
                            "availability": {"available": "Yes"},
                        },
                        {
                            "id": "col-3",
                            "name": "Hidden",
                            "displayName": "Hidden column",
                            "score": {"possible": 50},
                            "availability": {"available": "No"},
                        },
                    ]
                ),
            )

        page = make_adapter(handler).list_assignments("CRS1")
        assert [a.provider_assignment_id for a in page.items] == ["col-1", "col-3"]
        essay = page.items[0]
        assert essay.name == "Essay 1 (graded)"
        assert essay.points_possible == Decimal("100")
        assert essay.published is True
        assert essay.due_at is not None and essay.due_at.year == 2025
        assert page.items[1].published is False


class TestSubmissions:
    def _handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == f"{API}/v2/courses/CRS1/gradebook/columns/col-1/attempts":
            return httpx.Response(
                200,
                json=_envelope(
                    [
                        {
                            "id": "att-1",
                            "userId": "_3_3",
                            "status": "Completed",
                            "score": 87.5,
                            "attemptDate": "2025-09-28T10:00:00Z",
                            "attemptReceipt": {"submissionDate": "2025-09-28T09:59:00Z"},
                            "exempt": False,
                        },
                        {
                            "id": "att-2",
                            "userId": "_5_5",
                            "status": "NeedsGrading",
                            "score": None,
                            "attemptDate": "2025-09-29T10:00:00Z",
                        },
                        {
                            "id": "att-3",
                            "userId": "_6_6",
                            "status": "InProgress",
                            "attemptDate": "2025-09-29T11:00:00Z",
                        },
                    ]
                ),
            )
        if path == f"{API}/v1/courses/CRS1/gradebook/attempts/att-1/files":
            return httpx.Response(
                200,
                json=_envelope(
                    [
                        {
                            "id": "f-1",
                            "name": "essay.pdf",
                            "contentType": "application/pdf",
                            "size": 1234,
                        }
                    ]
                ),
            )
        if path == f"{API}/v1/courses/CRS1/gradebook/attempts/att-2/files":
            return httpx.Response(200, json=_envelope([]))
        return httpx.Response(404)

    def test_list_submissions_maps_attempts_files_and_states(self) -> None:
        page = make_adapter(self._handler).list_submissions("CRS1", "col-1")
        # InProgress attempt is skipped entirely.
        assert [s.provider_submission_id for s in page.items] == ["att-1", "att-2"]
        first, second = page.items
        assert first.user_id == "_3_3"
        assert first.workflow_state == "graded"
        assert first.score == Decimal("87.5")
        assert first.attempt == 1
        assert first.submitted_at is not None and first.submitted_at.year == 2025
        assert first.files[0].provider_file_id == "att-1:f-1"
        assert first.files[0].filename == "essay.pdf"
        assert second.user_id == "_5_5"
        assert second.workflow_state == "submitted"
        assert second.score is None
        assert second.files == ()

    def test_attempt_numbers_increment_per_user(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/attempts"):
                return httpx.Response(
                    200,
                    json=_envelope(
                        [
                            {"id": "a1", "userId": "u1", "status": "Completed"},
                            {"id": "a2", "userId": "u1", "status": "Completed"},
                        ]
                    ),
                )
            if "/files" in path:
                return httpx.Response(200, json=_envelope([]))
            return httpx.Response(404)

        items = make_adapter(handler).list_submissions("CRS1", "col-1").items
        assert [s.attempt for s in items] == [1, 2]

    def test_non_attempt_statuses_are_skipped(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/attempts"):
                return httpx.Response(
                    200,
                    json=_envelope(
                        [
                            {"id": "a1", "userId": "u1", "status": "NotAttempted"},
                            {"id": "a2", "userId": "u2", "status": "MadeAvailable"},
                            {"id": "a3", "userId": "u3", "status": "Exempt", "exempt": True},
                            {"id": "a4", "userId": "u4", "status": "SomethingNew"},
                            {"id": "a5", "userId": "u5", "status": "InProgressAgain"},
                        ]
                    ),
                )
            if "/files" in request.url.path:
                return httpx.Response(200, json=_envelope([]))
            return httpx.Response(404)

        items = make_adapter(handler).list_submissions("CRS1", "col-1").items
        # Only the reopened (InProgressAgain) attempt imports.
        assert [s.provider_submission_id for s in items] == ["a5"]
        assert items[0].workflow_state == "submitted"

    def test_missing_files_endpoint_yields_empty_files(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/attempts"):
                return httpx.Response(
                    200,
                    json=_envelope([{"id": "a1", "userId": "u1", "status": "Completed"}]),
                )
            return httpx.Response(404)  # files endpoint absent on this Learn version

        items = make_adapter(handler).list_submissions("CRS1", "col-1").items
        assert len(items) == 1
        assert items[0].files == ()

    def test_pagination_uses_nextpage_offset(self) -> None:
        seen_offsets: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if "/users" in request.url.path:
                offset = request.url.params.get("offset", "0")
                seen_offsets.append(offset)
                # Server clamps limit to 2 and echoes the real next offset.
                paging = {
                    "offset": int(offset),
                    "limit": 2,
                    "nextPage": f"{API}/v1/courses/CRS1/users?limit=2&offset={int(offset) + 2}",
                }
                users = [
                    {
                        "userId": f"u{int(offset) + i}",
                        "courseRoleId": "Student",
                        "user": {"userName": f"u{int(offset) + i}"},
                    }
                    for i in range(2)
                ]
                return httpx.Response(200, json={"results": users, "paging": paging})
            return httpx.Response(404)

        adapter = make_adapter(handler)
        page = adapter.list_roster("CRS1")
        assert len(page.items) == 2
        assert page.next_page == 2
        page2 = adapter.list_roster("CRS1", page=page.next_page)
        assert len(page2.items) == 2
        assert seen_offsets == ["0", "2"]

    def test_get_file_downloads_with_bearer(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["auth"] = request.headers.get("Authorization")
            return httpx.Response(200, content=b"PDF-BYTES")

        data = make_adapter(handler).get_file("CRS1", "att-1:f-1")
        assert data == b"PDF-BYTES"
        assert seen["auth"] == "Bearer bb-access"
        assert urlparse(seen["url"]).path.endswith("/gradebook/attempts/att-1/files/f-1/download")

    def test_get_file_rejects_malformed_id(self) -> None:
        with pytest.raises(LMSProviderError, match="Malformed"):
            make_adapter(lambda r: httpx.Response(200)).get_file("CRS1", "no-colon")
        with pytest.raises(LMSProviderError, match="Malformed"):
            make_adapter(lambda r: httpx.Response(200)).get_file("CRS1", "a:../x")

    def test_get_file_follows_same_host_redirect(self) -> None:
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(str(request.url))
            if len(seen) == 1:
                return httpx.Response(
                    302,
                    headers={
                        "Location": (
                            f"{API}/v1/courses/CRS1/gradebook/attempts/att-1/files/f-1/download?x=1"
                        )
                    },
                )
            return httpx.Response(200, content=b"PDF")

        assert make_adapter(handler).get_file("CRS1", "att-1:f-1") == b"PDF"
        assert len(seen) == 2

    def test_get_file_rejects_offsite_redirect(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(302, headers={"Location": "https://evil.example.com/x"})

        with pytest.raises(LMSProviderError, match="redirected off"):
            make_adapter(handler).get_file("CRS1", "att-1:f-1")


class TestGrades:
    def test_update_grade_patches_column_user(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/users/_3_3"):
                seen["method"] = request.method
                seen["body"] = json.loads(request.content.decode())
                return httpx.Response(200, json={"id": "g1"})
            return httpx.Response(404)

        make_adapter(handler).update_grade(
            "CRS1", "col-1", "_3_3", Decimal("92.5"), comment="Nice work"
        )
        assert seen["method"] == "PATCH"
        assert seen["body"] == {"score": 92.5, "feedback": "Nice work"}

    def test_update_grade_without_comment(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/users/_3_3"):
                seen["body"] = json.loads(request.content.decode())
                return httpx.Response(200, json={})
            return httpx.Response(404)

        make_adapter(handler).update_grade("CRS1", "col-1", "_3_3", Decimal("70"))
        assert seen["body"] == {"score": 70.0}


class TestErrors:
    @pytest.mark.parametrize(
        "status,exc",
        [
            (401, LMSAuthError),
            (403, LMSAuthError),
            (404, LMSNotFoundError),
            (429, LMSRateLimitError),
            (500, LMSProviderError),
        ],
    )
    def test_error_mapping(self, status: int, exc: type) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(status)

        with pytest.raises(exc):
            make_adapter(handler).get_self()

    def test_proactive_refresh_on_expiry(self, monkeypatch: pytest.MonkeyPatch) -> None:
        credentials = json.dumps({"access_token": "old", "refresh_token": "r", "expires_at": 1})

        def fake_refresh(connection: LmsConnection) -> dict[str, Any]:
            return {
                "access_token": "new-access",
                "refresh_token": "r2",
                "expires_at": 4_000_000_000,
            }

        monkeypatch.setattr("apps.lms.blackboard.oauth.refresh_token_bundle", fake_refresh)
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.headers.get("Authorization", ""))
            return httpx.Response(200, json=_user_me())

        adapter = make_adapter(
            handler,
            credentials_json=credentials,
            connection=cast(LmsConnection, object()),
        )
        adapter.get_self()
        assert seen == ["Bearer new-access"]
