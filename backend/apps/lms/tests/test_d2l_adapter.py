"""D2L Brightspace adapter tests using httpx.MockTransport (no network)."""

import json
import socket
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any, cast

import httpx
import pytest
from django.test import override_settings

from apps.lms.adapter import (
    LMSAuthError,
    LMSNotFoundError,
    LMSProviderError,
    LMSRateLimitError,
)
from apps.lms.d2l import D2LAdapter
from apps.lms.models import LmsConnection

ALLOWED = ["d2l.test.edu"]
LP = "1.58"
LE = "1.92"
PUBLIC_IP = "93.184.216.34"


def _credentials() -> str:
    return json.dumps(
        {"access_token": "d2l-access", "refresh_token": "d2l-refresh", "expires_at": 0}
    )


def make_adapter(handler: Callable[[httpx.Request], httpx.Response], **kwargs: Any) -> D2LAdapter:
    kwargs.setdefault("lp_version", LP)
    kwargs.setdefault("le_version", LE)
    return D2LAdapter(
        connection_id="conn-1",
        base_url="https://d2l.test.edu",
        credentials_json=kwargs.pop("credentials_json", _credentials()),
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def _expiring_adapter(
    handler: Callable[[httpx.Request], httpx.Response],
    expires_at: int,
    monkeypatch: pytest.MonkeyPatch,
) -> D2LAdapter:
    """Adapter bound to a sentinel connection with a controllable bundle."""
    credentials = json.dumps(
        {"access_token": "old-access", "refresh_token": "old-refresh", "expires_at": expires_at}
    )

    def fake_refresh(connection: LmsConnection) -> dict[str, Any]:
        return {
            "access_token": "new-access",
            "refresh_token": "new-refresh",
            "expires_at": 4_000_000_000,
        }

    monkeypatch.setattr("apps.lms.d2l.oauth.refresh_token_bundle", fake_refresh)
    return make_adapter(
        handler,
        credentials_json=credentials,
        connection=cast(LmsConnection, object()),
    )


def _public_getaddrinfo(host: str, port: Any, **kwargs: Any) -> list[Any]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, 443))]


@pytest.fixture(autouse=True)
def allowed_hosts(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # Same DNS stub as the Canvas tests: requests are IP-bound to this
    # public address while Host/SNI keep the tenant hostname.
    monkeypatch.setattr("apps.lms.canvas.socket.getaddrinfo", _public_getaddrinfo)
    with override_settings(LMS_ALLOWED_HOSTS=ALLOWED, DEMO_MODE=False):
        yield


def _path(request: httpx.Request) -> str:
    return request.url.path


class TestVersionDiscovery:
    def test_versions_endpoint_productversions_dict(self) -> None:
        """``/d2l/api/{service}/versions/`` returns a ProductVersions object."""
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(_path(request))
            if request.url.path.endswith("/versions/"):
                return httpx.Response(
                    200,
                    json={
                        "ProductCode": "lp",
                        "LatestVersion": "1.99",
                        "SupportedVersions": ["1.55", "1.77", "1.99"],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "Identifier": "42",
                    "FirstName": "Ada",
                    "LastName": "Lovelace",
                },
            )

        # No pinned versions — discovery must hit the versions endpoint.
        adapter = D2LAdapter(
            connection_id="conn-1",
            base_url="https://d2l.test.edu",
            credentials_json=_credentials(),
            transport=httpx.MockTransport(handler),
        )
        adapter.get_self()
        assert f"/d2l/api/lp/{LP}/users/whoami" not in seen
        assert "/d2l/api/lp/1.99/users/whoami" in seen

    def test_versions_list_shape_still_supported(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/versions/"):
                return httpx.Response(
                    200,
                    json=[
                        {
                            "ProductCode": "lp",
                            "LatestVersion": "1.60",
                            "SupportedVersions": ["1.55", "1.60"],
                        }
                    ],
                )
            return httpx.Response(200, json={"Identifier": "1"})

        adapter = D2LAdapter(
            connection_id="conn-1",
            base_url="https://d2l.test.edu",
            credentials_json=_credentials(),
            transport=httpx.MockTransport(handler),
        )
        adapter.get_self()
        assert adapter._versions["lp"] == "1.60"


class TestSelfAndCourses:
    def test_get_self_maps_identity_and_sends_bearer(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.headers["Authorization"] == "Bearer d2l-access"
            assert _path(request) == f"/d2l/api/lp/{LP}/users/whoami"
            return httpx.Response(
                200,
                json={
                    "Identifier": "42",
                    "FirstName": "Ada",
                    "LastName": "Lovelace",
                    "UniqueName": "alovelace",
                },
            )

        self_ = make_adapter(handler).get_self()
        assert self_.provider == "d2l"
        assert self_.provider_user_id == "42"
        assert self_.name == "Ada Lovelace"

    def test_list_courses_maps_org_units_and_skips_inactive(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert "orgUnitTypeId=3" in str(request.url)
            return httpx.Response(
                200,
                json={
                    "PagingInfo": {"HasMoreItems": False},
                    "Items": [
                        {
                            "OrgUnit": {
                                "Id": 101,
                                "Name": "BIO101",
                                "Code": "BIO101-FALL",
                                "Type": {"Id": 3},
                            },
                            "Access": {"IsActive": True},
                        },
                        {
                            "OrgUnit": {"Id": 102, "Name": "Old", "Code": "OLD"},
                            "Access": {"IsActive": False},
                        },
                    ],
                },
            )

        page = make_adapter(handler).list_courses()
        assert [c.provider_course_id for c in page.items] == ["101"]
        assert page.items[0].name == "BIO101"
        assert page.items[0].course_code == "BIO101-FALL"
        assert page.next_page is None

    def test_list_courses_follows_bookmark(self) -> None:
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            if "bookmark=" in str(request.url):
                return httpx.Response(
                    200,
                    json={
                        "PagingInfo": {"HasMoreItems": False},
                        "Items": [
                            {
                                "OrgUnit": {"Id": 202, "Name": "CHEM"},
                                "Access": {"IsActive": True},
                            }
                        ],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "PagingInfo": {"Bookmark": "bm-2", "HasMoreItems": True},
                    "Items": [
                        {
                            "OrgUnit": {"Id": 201, "Name": "MATH"},
                            "Access": {"IsActive": True},
                        }
                    ],
                },
            )

        adapter = make_adapter(handler)
        first = adapter.list_courses()
        assert first.next_page == "bm-2"
        second = adapter.list_courses(page=first.next_page or 1)
        assert [c.provider_course_id for c in second.items] == ["202"]
        assert "bookmark=bm-2" in calls[1]


class TestAssignments:
    def test_list_assignments_maps_dropbox_folders(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert _path(request) == f"/d2l/api/le/{LE}/555/dropbox/folders/"
            return httpx.Response(
                200,
                json=[
                    {
                        "Id": 7,
                        "Name": "Essay 1",
                        "IsHidden": False,
                        "DueDate": "2025-10-01T23:59:00.000Z",
                        "Assessment": {"ScoreDenominator": 100},
                        "Availability": {
                            "StartDate": "2025-09-01T00:00:00.000Z",
                            "StartDateAvailabilityType": "Visible",
                        },
                    },
                    {
                        "Id": 8,
                        "Name": "Hidden draft",
                        "IsHidden": True,
                        "Assessment": {"ScoreDenominator": None},
                    },
                ],
            )

        page = make_adapter(handler).list_assignments("555")
        assert len(page.items) == 2
        essay = page.items[0]
        assert essay.provider_assignment_id == "7"
        assert essay.points_possible == Decimal("100")
        assert essay.published is True
        assert essay.due_at is not None and essay.due_at.year == 2025
        assert essay.unlock_at is not None
        hidden = page.items[1]
        assert hidden.published is False
        assert hidden.points_possible == Decimal("0")
        assert hidden.unlock_at is None


class TestRoster:
    def test_list_roster_maps_roles_and_dedupes(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            path = _path(request)
            if path.endswith("/roles/"):
                return httpx.Response(
                    200,
                    json=[
                        {"Id": 110, "Name": "Instructor"},
                        {"Id": 599, "Name": "Teaching Assistant"},
                        {"Id": 669, "Name": "Learner"},
                    ],
                )
            return httpx.Response(
                200,
                json={
                    "PagingInfo": {"HasMoreItems": False},
                    "Items": [
                        {
                            "Identifier": "11",
                            "DisplayName": "Prof One",
                            "Username": "prof1",
                            "OrgDefinedId": "EMP1",
                            "RoleId": 110,
                            "IsActive": True,
                        },
                        {
                            "Identifier": "22",
                            "DisplayName": "TA Two",
                            "RoleId": 599,
                            "IsActive": True,
                        },
                        {
                            "Identifier": "33",
                            "DisplayName": "Stud Three",
                            "OrgDefinedId": "S0001",
                            "RoleId": 669,
                            "IsActive": True,
                        },
                        {
                            "Identifier": "44",
                            "DisplayName": "Inactive",
                            "RoleId": 669,
                            "IsActive": False,
                        },
                    ],
                },
            )

        page = make_adapter(handler).list_roster("555")
        roles = {u.provider_user_id: u.role for u in page.items}
        assert roles == {"11": "instructor", "22": "ta", "33": "student"}
        assert page.items[2].sis_user_id == "S0001"
        assert page.items[0].login_id == "prof1"

    def test_list_roster_marks_observer_role_ids_independently(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if _path(request).endswith("/roles/"):
                return httpx.Response(
                    200,
                    json=[
                        {"Id": 669, "Name": "Learner"},
                        {"Id": 700, "Name": "Parent"},
                    ],
                )
            return httpx.Response(
                200,
                json={
                    "PagingInfo": {"HasMoreItems": False},
                    "Items": [
                        {
                            "Identifier": "55",
                            "DisplayName": "Sam Observer",
                            "Username": "observer@example.com",
                            "RoleId": 700,
                            "IsActive": True,
                        },
                        {
                            "Identifier": "66",
                            "DisplayName": "Overlap Person",
                            "RoleId": 669,
                            "IsActive": True,
                        },
                        {
                            "Identifier": "66",
                            "DisplayName": "Overlap Person",
                            "RoleId": 700,
                            "IsActive": True,
                        },
                    ],
                },
            )

        page = make_adapter(handler).list_roster("555")
        by_id = {u.provider_user_id: u for u in page.items}
        assert by_id["55"].role == "other"
        assert by_id["55"].is_observer is True
        assert by_id["66"].role == "student"
        assert by_id["66"].is_observer is True

    def test_list_roster_falls_back_to_role_name(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if _path(request).endswith("/roles/"):
                return httpx.Response(500)
            return httpx.Response(
                200,
                json={
                    "PagingInfo": {"HasMoreItems": False},
                    "Items": [
                        {
                            "Identifier": "55",
                            "DisplayName": "Name Only",
                            "ClasslistRoleDisplayName": "Online Instructor",
                            "IsActive": True,
                        }
                    ],
                },
            )

        page = make_adapter(handler).list_roster("555")
        assert page.items[0].role == "instructor"


class TestSubmissions:
    def _submissions_handler(
        self, request: httpx.Request, recorded: dict[str, Any] | None = None
    ) -> httpx.Response:
        path = _path(request)
        # submissions/paged returns an ObjectListPage of EntityDropbox
        # blocks (``Objects`` + ``Next``), not a PagedResultSet.
        if path.endswith("/submissions/paged/"):
            return httpx.Response(
                200,
                json={
                    "Objects": [
                        {
                            "Entity": {
                                "EntityId": "501",
                                "DisplayName": "Stud One",
                            },
                            "Submissions": [
                                {
                                    "Id": 9001,
                                    "SubmissionDate": "2025-09-15T10:00:00.000Z",
                                    "Files": [
                                        {
                                            "FileId": 77,
                                            "FileName": "essay.pdf",
                                            "FileType": "Application/Pdf",
                                            "Size": 1234,
                                        }
                                    ],
                                    "Feedback": {"IsGraded": True, "Score": 88},
                                }
                            ],
                        },
                        {
                            "Entity": {
                                "EntityId": "502",
                                "DisplayName": "Stud Two",
                            },
                            "Submissions": [],
                        },
                    ],
                    "Next": None,
                },
            )
        if "/dropbox/folders/7" in path and path.endswith("/7"):
            return httpx.Response(200, json={"Id": 7, "GradeItemId": 88})
        if "/grades/values/" in path:
            # grades/values is also an ObjectListPage.
            return httpx.Response(
                200,
                json={
                    "Objects": [
                        {
                            "UserId": 501,
                            "GradeObjectIdentifier": "88",
                            "PointsNumerator": 87.5,
                        },
                        {
                            "UserId": 502,
                            "GradeObjectIdentifier": "88",
                            "PointsNumerator": 10,
                        },
                    ],
                    "Next": None,
                },
            )
        return httpx.Response(404)

    def test_list_submissions_maps_files_scores_and_states(self) -> None:
        page = make_adapter(self._submissions_handler).list_submissions("555", "7")
        assert len(page.items) == 2
        first, second = page.items
        assert first.user_id == "501"
        assert first.workflow_state == "graded"
        assert first.score == Decimal("88")
        assert first.attempt == 1
        assert first.files[0].filename == "essay.pdf"
        assert first.files[0].provider_file_id == "7/9001/77"
        assert first.submitted_at is not None
        # Empty Submissions degrades to a fileless submission, not a failure.
        assert second.user_id == "502"
        assert second.workflow_state == "submitted"
        assert second.score == Decimal("10")
        assert second.files == ()

    def test_list_submissions_picks_latest_attempt(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            path = _path(request)
            if path.endswith("/submissions/paged/"):
                return httpx.Response(
                    200,
                    json={
                        "Objects": [
                            {
                                "Entity": {"EntityId": "501"},
                                "Submissions": [
                                    {
                                        "Id": 1,
                                        "SubmissionDate": "2025-09-10T10:00:00.000Z",
                                        "Files": [{"FileId": 10, "FileName": "v1.pdf", "Size": 1}],
                                    },
                                    {
                                        "Id": 2,
                                        "SubmissionDate": "2025-09-12T10:00:00.000Z",
                                        "Files": [{"FileId": 20, "FileName": "v2.pdf", "Size": 2}],
                                        "Feedback": {"IsGraded": True, "Score": 5},
                                    },
                                ],
                            }
                        ],
                        "Next": None,
                    },
                )
            if path.endswith("/dropbox/folders/7"):
                return httpx.Response(200, json={"Id": 7, "GradeItemId": None})
            return httpx.Response(404)

        page = make_adapter(handler).list_submissions("555", "7")
        submission = page.items[0]
        assert submission.attempt == 2
        assert submission.files[0].provider_file_id == "7/2/20"
        assert submission.files[0].attempt == 2
        assert submission.score == Decimal("5")

    def test_list_submissions_follows_next_url(self) -> None:
        calls: list[str] = []
        next_url = (
            "https://d2l.test.edu/d2l/api/le/1.92/555/dropbox/folders/7/submissions/paged/?page=2"
        )

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            if "page=2" in str(request.url):
                return httpx.Response(
                    200,
                    json={
                        "Objects": [{"Entity": {"EntityId": "503"}, "Submissions": []}],
                        "Next": None,
                    },
                )
            if _path(request).endswith("/submissions/paged/"):
                return httpx.Response(
                    200,
                    json={
                        "Objects": [{"Entity": {"EntityId": "501"}, "Submissions": []}],
                        "Next": next_url,
                    },
                )
            if _path(request).endswith("/dropbox/folders/7"):
                return httpx.Response(200, json={"Id": 7, "GradeItemId": None})
            return httpx.Response(404)

        adapter = make_adapter(handler)
        first = adapter.list_submissions("555", "7")
        assert first.next_page == next_url
        second = adapter.list_submissions("555", "7", page=first.next_page)
        assert [s.user_id for s in second.items] == ["503"]
        assert "page=2" in calls[-1]

    def test_list_submissions_rejects_offhost_next_url(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if _path(request).endswith("/submissions/paged/"):
                return httpx.Response(
                    200,
                    json={
                        "Objects": [],
                        "Next": "https://evil.example.com/d2l/api/le/1.92/x",
                    },
                )
            return httpx.Response(404)

        with pytest.raises(LMSProviderError, match="off the tenant host"):
            make_adapter(handler).list_submissions("555", "7")

    def test_get_file_downloads_with_auth(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["auth"] = request.headers.get("Authorization")
            seen["path"] = _path(request)
            return httpx.Response(200, content=b"PDF-BYTES")

        data = make_adapter(handler).get_file("555", "7/9001/77")
        assert data == b"PDF-BYTES"
        assert seen["auth"] == "Bearer d2l-access"
        assert seen["path"].endswith(
            f"/d2l/api/le/{LE}/555/dropbox/folders/7/submissions/9001/files/77"
        )

    def test_get_file_rejects_malformed_id(self) -> None:
        with pytest.raises(LMSNotFoundError):
            make_adapter(lambda r: httpx.Response(200)).get_file("555", "bogus")

    def test_get_file_retries_once_after_refresh(self, monkeypatch: pytest.MonkeyPatch) -> None:
        auth_headers: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            auth_headers.append(request.headers["Authorization"])
            if len(auth_headers) == 1:
                return httpx.Response(401)
            return httpx.Response(200, content=b"PDF-BYTES")

        adapter = _expiring_adapter(handler, expires_at=4_000_000_000, monkeypatch=monkeypatch)
        data = adapter.get_file("555", "7/9001/77")
        assert data == b"PDF-BYTES"
        assert auth_headers == ["Bearer old-access", "Bearer new-access"]

    def test_expired_bundle_refresh_replaces_whole_bundle(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Proactive refresh swaps in the persisted bundle (new expires_at)."""

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.headers["Authorization"] == "Bearer new-access"
            return httpx.Response(200, json={"Identifier": "42"})

        adapter = _expiring_adapter(handler, expires_at=1, monkeypatch=monkeypatch)
        adapter.get_self()
        assert adapter._bundle["access_token"] == "new-access"
        assert adapter._bundle["expires_at"] == 4_000_000_000


class TestGrades:
    def test_update_grade_puts_numeric_value(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            path = _path(request)
            if path.endswith("/dropbox/folders/7"):
                return httpx.Response(200, json={"Id": 7, "GradeItemId": 88})
            if "/grades/88/values/501" in path:
                seen["method"] = request.method
                seen["body"] = json.loads(request.content)
                return httpx.Response(200, json={})
            return httpx.Response(404)

        make_adapter(handler).update_grade("555", "7", "501", Decimal("92.5"), comment="Nice work")
        assert seen["method"] == "PUT"
        assert seen["body"]["GradeObjectType"] == 1
        assert seen["body"]["PointsNumerator"] == 92.5
        assert seen["body"]["Comments"] == {"Content": "Nice work", "Type": "Text"}
        assert seen["body"]["PrivateComments"] == {"Content": "", "Type": "Text"}

    def test_update_grade_without_comment_sends_empty_richtext(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            path = _path(request)
            if path.endswith("/dropbox/folders/7"):
                return httpx.Response(200, json={"Id": 7, "GradeItemId": 88})
            if "/grades/88/values/501" in path:
                seen["body"] = json.loads(request.content)
                return httpx.Response(200, json={})
            return httpx.Response(404)

        make_adapter(handler).update_grade("555", "7", "501", Decimal("70"))
        assert seen["body"]["Comments"] == {"Content": "", "Type": "Text"}
        assert seen["body"]["PrivateComments"] == {"Content": "", "Type": "Text"}

    def test_update_grade_requires_linked_grade_item(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if _path(request).endswith("/dropbox/folders/7"):
                return httpx.Response(200, json={"Id": 7, "GradeItemId": None})
            return httpx.Response(404)

        with pytest.raises(LMSProviderError, match="no linked grade item"):
            make_adapter(handler).update_grade("555", "7", "501", Decimal("1"))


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
