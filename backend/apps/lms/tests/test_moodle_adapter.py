"""Moodle adapter tests using httpx.MockTransport (no network)."""

import socket
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlparse

import httpx
import pytest
from django.test import override_settings

from apps.lms.adapter import (
    LMSAuthError,
    LMSNotFoundError,
    LMSProviderError,
    LMSRateLimitError,
)
from apps.lms.moodle import MoodleAdapter

ALLOWED = ["moodle.test.edu"]
PUBLIC_IP = "93.184.216.34"
WS = "/webservice/rest/server.php"


def _credentials() -> str:
    return "moodle-ws-token"


def make_adapter(
    handler: Callable[[httpx.Request], httpx.Response], **kwargs: Any
) -> MoodleAdapter:
    return MoodleAdapter(
        connection_id="conn-1",
        base_url="https://moodle.test.edu",
        token=_credentials(),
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


def _params(request: httpx.Request) -> dict[str, str]:
    """Decoded form params from a POST body (keys keep bracket syntax)."""
    return dict(parse_qsl(request.content.decode()))


def _wsfunction(request: httpx.Request) -> str:
    return _params(request).get("wsfunction", "")


def _param(request: httpx.Request, name: str) -> str | None:
    return _params(request).get(name)


def _params_from_body(body: str) -> dict[str, str]:
    return dict(parse_qsl(body))


def _site_info() -> dict[str, Any]:
    return {
        "sitename": "Test Moodle",
        "username": "prof1",
        "firstname": "Ada",
        "lastname": "Lovelace",
        "fullname": "Ada Lovelace",
        "userid": 17,
        "siteurl": "https://moodle.test.edu",
        "functions": [],
    }


class TestSelfAndCourses:
    def test_get_self_maps_identity(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == WS
            assert _param(request, "wstoken") == "moodle-ws-token"
            assert _param(request, "moodlewsrestformat") == "json"
            assert _wsfunction(request) == "core_webservice_get_site_info"
            return httpx.Response(200, json=_site_info())

        self_ = make_adapter(handler).get_self()
        assert self_.provider == "moodle"
        assert self_.provider_user_id == "17"
        assert self_.name == "Ada Lovelace"

    def test_list_courses_maps_enrolled_courses(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if _wsfunction(request) == "core_webservice_get_site_info":
                return httpx.Response(200, json=_site_info())
            if _wsfunction(request) == "core_enrol_get_users_courses":
                assert _param(request, "userid") == "17"
                return httpx.Response(
                    200,
                    json=[
                        {
                            "id": 5,
                            "shortname": "BIO101",
                            "fullname": "Biology 101",
                            "displayname": "Biology 101 (2025)",
                            "summary": "<p>Intro</p>",
                            "visible": 1,
                        },
                        {
                            "id": 6,
                            "shortname": "HID",
                            "fullname": "Hidden",
                            "visible": 0,
                        },
                    ],
                )
            return httpx.Response(404)

        page = make_adapter(handler).list_courses()
        assert [c.provider_course_id for c in page.items] == ["5"]
        assert page.items[0].name == "Biology 101 (2025)"
        assert page.items[0].course_code == "BIO101"
        assert page.items[0].description == "<p>Intro</p>"
        assert page.next_page is None


class TestAssignments:
    def _handler(self, request: httpx.Request) -> httpx.Response:
        fn = _wsfunction(request)
        if fn == "core_webservice_get_site_info":
            return httpx.Response(200, json=_site_info())
        if fn == "core_course_get_contents":
            return httpx.Response(
                200,
                json=[
                    {
                        "modules": [
                            {"id": 101, "modname": "assign", "visible": 1, "uservisible": 1},
                            {"id": 102, "modname": "assign", "visible": 0, "uservisible": 0},
                        ]
                    }
                ],
            )
        if fn == "gradereport_user_get_grade_items":
            return httpx.Response(
                200,
                json={
                    "usergrades": [
                        {
                            "courseid": 5,
                            "userid": 17,
                            "gradeitems": [
                                {
                                    "id": 900,
                                    "itemname": "Essay 1",
                                    "itemmodule": "assign",
                                    "iteminstance": 31,
                                    "grademax": 100,
                                },
                                {
                                    "id": 901,
                                    "itemname": "Quiz",
                                    "itemmodule": "quiz",
                                    "iteminstance": 50,
                                    "grademax": 20,
                                },
                            ],
                        }
                    ],
                    "warnings": [],
                },
            )
        if fn == "mod_assign_get_assignments":
            assert _param(request, "courseids[0]") == "5"
            return httpx.Response(
                200,
                json={
                    "courses": [
                        {
                            "id": 5,
                            "assignments": [
                                {
                                    "id": 31,
                                    "cmid": 101,
                                    "course": 5,
                                    "name": "Essay 1",
                                    "duedate": 1759276800,  # 2025-10-01
                                    "allowsubmissionsfromdate": 1756684800,
                                },
                                {
                                    "id": 32,
                                    "cmid": 102,
                                    "course": 5,
                                    "name": "Hidden draft",
                                    "duedate": 0,
                                },
                            ],
                        }
                    ],
                    "warnings": [],
                },
            )
        return httpx.Response(404)

    def test_list_assignments_maps_instances_visibility_and_points(self) -> None:
        page = make_adapter(self._handler).list_assignments("5")
        assert len(page.items) == 2
        essay, hidden = page.items
        assert essay.provider_assignment_id == "31"
        assert essay.points_possible == Decimal("100")
        assert essay.published is True
        assert essay.due_at is not None and essay.due_at.year == 2025
        assert essay.unlock_at is not None
        assert hidden.provider_assignment_id == "32"
        assert hidden.published is False
        assert hidden.points_possible == Decimal("0")
        assert hidden.due_at is None


class TestRoster:
    def test_list_roster_maps_roles_skips_suspended_and_pages(self) -> None:
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if _wsfunction(request) == "core_enrol_get_enrolled_users":
                calls.append(request.content.decode())
                return httpx.Response(
                    200,
                    json=[
                        {
                            "id": 11,
                            "username": "prof1",
                            "fullname": "Prof One",
                            "idnumber": "EMP1",
                            "suspended": 0,
                            "roles": [{"shortname": "editingteacher", "name": "Teacher"}],
                        },
                        {
                            "id": 22,
                            "username": "ta2",
                            "fullname": "TA Two",
                            "suspended": 0,
                            "roles": [{"shortname": "non-editingteacher"}],
                        },
                        {
                            "id": 33,
                            "username": "s3",
                            "fullname": "Stud Three",
                            "idnumber": "S0001",
                            "suspended": 0,
                            "roles": [{"shortname": "student"}],
                        },
                        {
                            "id": 44,
                            "username": "gone",
                            "fullname": "Suspended",
                            "suspended": 1,
                            "roles": [{"shortname": "student"}],
                        },
                    ],
                )
            return httpx.Response(404)

        page = make_adapter(handler).list_roster("5")
        roles = {u.provider_user_id: u.role for u in page.items}
        assert roles == {"11": "instructor", "22": "ta", "33": "student"}
        assert page.items[2].sis_user_id == "S0001"
        assert page.items[0].login_id == "prof1"
        assert "limitnumber" in calls[0]
        assert page.next_page is None  # short page → exhausted

    def test_list_roster_marks_observer_roles_independently(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if _wsfunction(request) == "core_enrol_get_enrolled_users":
                return httpx.Response(
                    200,
                    json=[
                        {
                            "id": 55,
                            "username": "observer@example.com",
                            "fullname": "Sam Observer",
                            "suspended": 0,
                            "roles": [{"shortname": "parent"}],
                        },
                        {
                            "id": 66,
                            "username": "overlap@example.com",
                            "fullname": "Overlap Person",
                            "suspended": 0,
                            "roles": [{"shortname": "student"}, {"shortname": "mentor"}],
                        },
                    ],
                )
            return httpx.Response(404)

        page = make_adapter(handler).list_roster("5")
        by_id = {u.provider_user_id: u for u in page.items}
        assert by_id["55"].role == "other"
        assert by_id["55"].is_observer is True
        assert by_id["66"].role == "student"
        assert by_id["66"].is_observer is True

    def test_list_roster_second_page_uses_offset(self) -> None:
        offsets: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if _wsfunction(request) == "core_enrol_get_enrolled_users":
                params = _params(request)
                offsets.append(params.get("options[1][value]", ""))
                # First page (offset 0): full page → next token; second: empty.
                if offsets[-1] == "0":
                    return httpx.Response(
                        200, json=[{"id": i, "fullname": f"U{i}", "roles": []} for i in range(200)]
                    )
                return httpx.Response(200, json=[])
            return httpx.Response(404)

        adapter = make_adapter(handler)
        first = adapter.list_roster("5")
        assert first.next_page == 200
        second = adapter.list_roster("5", page=first.next_page)
        assert second.items == []
        assert second.next_page is None
        assert offsets[-1] == "200"


class TestSubmissions:
    def _handler(self, request: httpx.Request) -> httpx.Response:
        fn = _wsfunction(request)
        if fn == "mod_assign_get_submissions":
            assert _param(request, "assignmentids[0]") == "31"
            return httpx.Response(
                200,
                json={
                    "assignments": [
                        {
                            "assignmentid": 31,
                            "submissions": [
                                {
                                    "id": 9001,
                                    "userid": 33,
                                    "attemptnumber": 0,
                                    "timemodified": 1758000000,
                                    "status": "submitted",
                                    "gradingstatus": "graded",
                                    "plugins": [
                                        {
                                            "type": "file",
                                            "fileareas": [
                                                {
                                                    "area": "submission_files",
                                                    "files": [
                                                        {
                                                            "filename": "essay.pdf",
                                                            "filesize": 1234,
                                                            "mimetype": "application/pdf",
                                                            "fileurl": "https://moodle.test.edu/webservice/pluginfile.php/1/assignsubmission_file/submission_files/9001/essay.pdf",
                                                        }
                                                    ],
                                                }
                                            ],
                                        }
                                    ],
                                },
                                {
                                    "id": 9002,
                                    "userid": 34,
                                    "attemptnumber": 1,
                                    "timemodified": 1758000100,
                                    "status": "submitted",
                                    "gradingstatus": "notgraded",
                                    "plugins": [],
                                },
                            ],
                        }
                    ],
                    "warnings": [],
                },
            )
        if fn == "mod_assign_get_grades":
            return httpx.Response(
                200,
                json={
                    "assignments": [
                        {
                            "assignmentid": 31,
                            "grades": [
                                {
                                    "id": 1,
                                    "assignment": 31,
                                    "userid": 33,
                                    "grade": "87.5",
                                },
                                {"id": 2, "assignment": 31, "userid": 34, "grade": "10"},
                            ],
                        }
                    ],
                    "warnings": [],
                },
            )
        return httpx.Response(404)

    def test_list_submissions_maps_files_scores_and_states(self) -> None:
        page = make_adapter(self._handler).list_submissions("5", "31")
        assert len(page.items) == 2
        first, second = page.items
        assert first.user_id == "33"
        assert first.workflow_state == "graded"
        assert first.score == Decimal("87.5")
        assert first.attempt == 1
        assert first.files[0].filename == "essay.pdf"
        # Synthetic key — the URL lives in the adapter's _file_urls map
        # (SubmissionFile.provider_file_id is capped at 255 chars).
        assert first.files[0].provider_file_id == "9001:1:0"
        assert first.submitted_at is not None
        assert second.user_id == "34"
        assert second.workflow_state == "submitted"
        assert second.score == Decimal("10")
        assert second.attempt == 2  # attemptnumber is 0-based
        assert second.files == ()

    def test_list_submissions_skips_unsubmitted_and_marks_excused(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            fn = _wsfunction(request)
            if fn == "mod_assign_get_submissions":
                return httpx.Response(
                    200,
                    json={
                        "assignments": [
                            {
                                "assignmentid": 31,
                                "submissions": [
                                    {
                                        "id": 1,
                                        "userid": 1,
                                        "status": "draft",
                                        "gradingstatus": "notgraded",
                                    },
                                    {
                                        "id": 2,
                                        "userid": 2,
                                        "status": "new",
                                        "gradingstatus": "notgraded",
                                    },
                                    {
                                        "id": 3,
                                        "userid": 3,
                                        "status": "submitted",
                                        "gradingstatus": "removed",
                                    },
                                    {
                                        "id": 4,
                                        "userid": 4,
                                        "status": "reopened",
                                        "gradingstatus": "notgraded",
                                    },
                                ],
                            }
                        ]
                    },
                )
            if fn == "mod_assign_get_grades":
                return httpx.Response(200, json={"assignments": []})
            return httpx.Response(404)

        items = make_adapter(handler).list_submissions("5", "31").items
        # draft/new rows never become submissions; reopened does.
        assert [i.user_id for i in items] == ["3", "4"]
        assert items[0].excused is True
        assert items[1].excused is False

    def test_get_file_appends_token_param(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            return httpx.Response(200, content=b"PDF-BYTES")

        file_url = (
            "https://moodle.test.edu/webservice/pluginfile.php/1/"
            "assignsubmission_file/submission_files/9001/essay.pdf"
        )
        data = make_adapter(handler).get_file("5", file_url)
        assert data == b"PDF-BYTES"
        query = parse_qs(urlparse(seen["url"]).query)
        assert query["token"] == ["moodle-ws-token"]
        assert urlparse(seen["url"]).path.endswith("/essay.pdf")

    def test_get_file_resolves_synthetic_id_after_list_submissions(self) -> None:
        """list_submissions → get_file round-trip via the file_urls map."""
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            fn = _wsfunction(request)
            if fn == "mod_assign_get_submissions":
                return httpx.Response(
                    200,
                    json={
                        "assignments": [
                            {
                                "assignmentid": 31,
                                "submissions": [
                                    {
                                        "id": 9001,
                                        "userid": 33,
                                        "attemptnumber": 0,
                                        "timemodified": 1758000000,
                                        "status": "submitted",
                                        "plugins": [
                                            {
                                                "type": "file",
                                                "fileareas": [
                                                    {
                                                        "area": "submission_files",
                                                        "files": [
                                                            {
                                                                "filename": "essay.pdf",
                                                                "fileurl": (
                                                                    "https://moodle.test.edu/webservice/"
                                                                    "pluginfile.php/1/x/f.pdf"
                                                                ),
                                                            }
                                                        ],
                                                    }
                                                ],
                                            }
                                        ],
                                    }
                                ],
                            }
                        ]
                    },
                )
            if fn == "mod_assign_get_grades":
                return httpx.Response(200, json={"assignments": []})
            # pluginfile download — not a wsfunction call
            seen["url"] = str(request.url)
            return httpx.Response(200, content=b"PDF")

        adapter = make_adapter(handler)
        page = adapter.list_submissions("5", "31")
        file_key = page.items[0].files[0].provider_file_id
        assert file_key == "9001:1:0"
        assert adapter.get_file("5", file_key) == b"PDF"
        assert urlparse(seen["url"]).path.endswith("/f.pdf")

    def test_get_file_follows_relative_redirect(self) -> None:
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(str(request.url))
            if len(seen) == 1:
                return httpx.Response(
                    302, headers={"Location": "/webservice/pluginfile.php/1/x/f.pdf?x=1"}
                )
            return httpx.Response(200, content=b"PDF")

        file_url = "https://moodle.test.edu/webservice/pluginfile.php/1/x/orig.pdf"
        assert make_adapter(handler).get_file("5", file_url) == b"PDF"
        assert urlparse(seen[1]).path.endswith("/f.pdf")

    def test_get_file_rejects_offsite_url(self) -> None:
        with pytest.raises(LMSProviderError, match="off the site host"):
            make_adapter(lambda r: httpx.Response(200)).get_file(
                "5", "https://evil.example.com/webservice/pluginfile.php/1/x/f.pdf"
            )

    def test_get_file_rejects_non_pluginfile_path(self) -> None:
        with pytest.raises(LMSProviderError, match="pluginfile"):
            make_adapter(lambda r: httpx.Response(200)).get_file(
                "5", "https://moodle.test.edu/admin/tool/x.php"
            )


class TestGrades:
    def test_update_grade_posts_grade_item(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            fn = _wsfunction(request)
            if fn == "core_grades_update_grades":
                seen["body"] = request.content.decode()
                # Moodle REST returns a bare status flag, not a wrapper.
                return httpx.Response(200, json=0)
            return httpx.Response(404)

        make_adapter(handler).update_grade("5", "31", "33", Decimal("92.5"), comment="Nice work")
        params = _params_from_body(seen["body"])
        assert params["component"] == "mod_assign"
        assert params["activityid"] == "31"
        assert params["itemnumber"] == "0"
        assert params["grades[0][studentid]"] == "33"
        assert params["grades[0][grade]"] == "92.5"
        assert params["grades[0][str_feedback]"] == "Nice work"

    def test_update_grade_without_comment(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            if _wsfunction(request) == "core_grades_update_grades":
                seen["body"] = request.content.decode()
                return httpx.Response(200, json=0)
            return httpx.Response(404)

        make_adapter(handler).update_grade("5", "31", "33", Decimal("70"))
        assert "grades[0][str_feedback]" not in _params_from_body(seen["body"])

    def test_update_grade_rejects_nonzero_status(self) -> None:
        """A bare nonzero status means the write failed — must raise."""

        def handler(request: httpx.Request) -> httpx.Response:
            if _wsfunction(request) == "core_grades_update_grades":
                return httpx.Response(200, json=1)
            return httpx.Response(404)

        with pytest.raises(LMSProviderError, match="rejected"):
            make_adapter(handler).update_grade("5", "31", "33", Decimal("70"))

    def test_update_grade_accepts_dict_status_wrapper(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if _wsfunction(request) == "core_grades_update_grades":
                return httpx.Response(200, json={"status": 0})
            return httpx.Response(404)

        make_adapter(handler).update_grade("5", "31", "33", Decimal("70"))


class TestErrors:
    def test_exception_payload_maps_auth(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "exception": "moodle_exception",
                    "errorcode": "invalidtoken",
                    "message": "Invalid token",
                },
            )

        with pytest.raises(LMSAuthError):
            make_adapter(handler).get_self()

    def test_exception_payload_maps_provider_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "exception": "moodle_exception",
                    "errorcode": "invalidparameter",
                    "message": "courseid is required",
                },
            )

        with pytest.raises(LMSProviderError, match="invalidparameter"):
            make_adapter(handler).list_courses()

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
