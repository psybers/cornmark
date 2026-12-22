"""Canvas adapter tests using httpx.MockTransport (no network)."""

import ipaddress
import json
import socket
from collections.abc import Callable, Iterator
from datetime import UTC
from decimal import Decimal
from typing import Any

import httpx
import pytest
from django.test import override_settings

from apps.lms.adapter import (
    LMSAuthError,
    LMSFileTooLargeError,
    LMSNotFoundError,
    LMSProviderError,
    LMSRateLimitError,
    ensure_point_precision,
)
from apps.lms.canvas import CanvasAdapter, validate_base_url

ALLOWED = ["canvas.test.edu", "cdn.test.edu"]


def make_adapter(
    handler: Callable[[httpx.Request], httpx.Response], **kwargs: Any
) -> CanvasAdapter:
    return CanvasAdapter(
        connection_id="conn-1",
        base_url="https://canvas.test.edu",
        token="secret-token",
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


PUBLIC_IP = "93.184.216.34"


def _public_getaddrinfo(host: str, port: Any, **kwargs: Any) -> list[Any]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, 443))]


@pytest.fixture(autouse=True)
def allowed_hosts(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # Test hostnames do not resolve; stub DNS to a public address by
    # default so the real _resolve_addresses/_assert_public_destination
    # code runs. Individual tests may patch _resolve_addresses directly.
    monkeypatch.setattr("apps.lms.canvas.socket.getaddrinfo", _public_getaddrinfo)
    with override_settings(LMS_ALLOWED_HOSTS=ALLOWED, DEMO_MODE=False):
        yield


class TestBaseUrlValidation:
    def test_approved_https_host_normalizes(self) -> None:
        assert validate_base_url("https://canvas.test.edu/") == "https://canvas.test.edu"

    def test_rejects_http(self) -> None:
        with pytest.raises(LMSProviderError):
            validate_base_url("http://canvas.test.edu")

    def test_rejects_unapproved_host(self) -> None:
        with pytest.raises(LMSProviderError):
            validate_base_url("https://evil.example.com")

    def test_rejects_empty(self) -> None:
        with pytest.raises(LMSProviderError):
            validate_base_url("not a url")


class TestPublicDestination:
    """PLAN.md: private/loopback/link-local destinations are blocked,
    including hostnames that resolve to them."""

    @pytest.mark.parametrize(
        "ip",
        ["10.0.0.5", "192.168.1.1", "127.0.0.1", "169.254.169.254", "::1", "0.0.0.0"],
    )
    def test_ip_literal_non_public_rejected(self, ip: str, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("apps.lms.canvas._approved_hosts", lambda: {ip, "canvas.test.edu"})
        url = f"https://[{ip}]" if ":" in ip else f"https://{ip}"
        with pytest.raises(LMSProviderError, match="non-public"):
            validate_base_url(url)

    @pytest.mark.parametrize(
        "ip",
        ["10.1.2.3", "192.168.0.9", "127.0.0.1", "169.254.169.254"],
    )
    def test_hostname_resolving_private_rejected(
        self, ip: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "apps.lms.canvas._resolve_addresses",
            lambda host: [ipaddress.ip_address(ip)],
        )
        with pytest.raises(LMSProviderError, match="non-public"):
            validate_base_url("https://canvas.test.edu")

    def test_hostname_mixed_resolution_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "apps.lms.canvas._resolve_addresses",
            lambda host: [ipaddress.ip_address(PUBLIC_IP), ipaddress.ip_address("10.0.0.1")],
        )
        with pytest.raises(LMSProviderError, match="non-public"):
            validate_base_url("https://canvas.test.edu")

    def test_unresolvable_host_fails_closed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _boom(host: str, port: int, proto: int) -> list[Any]:
            raise socket.gaierror("no such host")

        monkeypatch.setattr("apps.lms.canvas.socket.getaddrinfo", _boom)
        from apps.lms.canvas import _resolve_addresses

        with pytest.raises(LMSProviderError, match="Cannot resolve"):
            _resolve_addresses("canvas.test.edu")

    def test_download_url_resolving_private_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _resolve(host: str) -> list[Any]:
            if host == "cdn.test.edu":
                return [ipaddress.ip_address("169.254.169.254")]
            return [ipaddress.ip_address(PUBLIC_IP)]

        monkeypatch.setattr("apps.lms.canvas._resolve_addresses", _resolve)

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 1,
                        "user_id": 2,
                        "submissions": [
                            {
                                "id": 9,
                                "url": "https://cdn.test.edu/files/9",
                            }
                        ],
                    }
                ],
            )

        adapter = make_adapter(handler)
        adapter.list_submissions("c", "a")
        with pytest.raises(LMSProviderError, match="non-public"):
            adapter.get_file("c", "9")


class TestRequests:
    def test_get_self_maps_identity_and_sends_bearer(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["auth"] = request.headers.get("authorization")
            return httpx.Response(200, json={"id": 42, "name": "Ada Instructor"})

        adapter = make_adapter(handler)
        self_ = adapter.get_self()
        assert self_.provider_user_id == "42"
        assert self_.name == "Ada Instructor"
        assert seen["auth"] == "Bearer secret-token"

    def test_requests_bind_to_validated_ip_preserving_host_and_sni(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url_host"] = request.url.host
            seen["host_header"] = request.headers.get("host")
            seen["sni"] = request.extensions.get("sni_hostname")
            return httpx.Response(200, json={"id": 1, "name": "X"})

        adapter = make_adapter(handler)
        adapter.get_self()
        # TCP goes to the validated IP literal; Host header and TLS SNI
        # still carry the original hostname.
        assert seen["url_host"] == PUBLIC_IP
        assert seen["host_header"] == "canvas.test.edu"
        assert seen["sni"] == "canvas.test.edu"

    @pytest.mark.parametrize(
        ("status", "exc"),
        [
            (401, LMSAuthError),
            (403, LMSAuthError),
            (404, LMSNotFoundError),
            (429, LMSRateLimitError),
            (500, LMSProviderError),
        ],
    )
    def test_error_mapping(self, status: int, exc: type) -> None:
        adapter = make_adapter(lambda r: httpx.Response(status, json={}))
        with pytest.raises(exc):
            adapter.get_self()

    def test_rate_limit_surfaces_retry_after_seconds(self) -> None:
        adapter = make_adapter(
            lambda r: httpx.Response(429, headers={"Retry-After": "17"}, json={})
        )
        with pytest.raises(LMSRateLimitError) as exc_info:
            adapter.get_self()
        assert exc_info.value.retry_after == 17.0

    def test_rate_limit_surfaces_retry_after_http_date(self) -> None:
        from datetime import datetime, timedelta
        from email.utils import format_datetime

        when = datetime.now(UTC) + timedelta(seconds=45)
        adapter = make_adapter(
            lambda r: httpx.Response(
                429, headers={"Retry-After": format_datetime(when, usegmt=True)}, json={}
            )
        )
        with pytest.raises(LMSRateLimitError) as exc_info:
            adapter.get_self()
        assert exc_info.value.retry_after is not None
        assert 40 < exc_info.value.retry_after <= 45

    def test_rate_limit_without_retry_after_is_none(self) -> None:
        adapter = make_adapter(lambda r: httpx.Response(429, json={}))
        with pytest.raises(LMSRateLimitError) as exc_info:
            adapter.get_self()
        assert exc_info.value.retry_after is None

    def test_rate_limit_malformed_retry_after_is_none(self) -> None:
        adapter = make_adapter(
            lambda r: httpx.Response(429, headers={"Retry-After": "not-a-date"}, json={})
        )
        with pytest.raises(LMSRateLimitError) as exc_info:
            adapter.get_self()
        assert exc_info.value.retry_after is None

    def test_list_courses_maps_fields(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json=[
                    {"id": 7, "name": "Biology 101", "course_code": "BIO101"},
                    {"id": 8, "name": "No Code"},
                ],
            )

        page = make_adapter(handler).list_courses(per_page=50)
        assert [c.provider_course_id for c in page.items] == ["7", "8"]
        assert page.items[0].course_code == "BIO101"
        assert page.next_page is None

    def test_list_courses_requests_term_and_description_includes(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 7,
                        "name": "Biology 101",
                        "public_description": "Public course description.",
                        "term": {"id": 3, "name": "Fall 2025", "start_at": None},
                    },
                    {"id": 8, "name": "No extras", "term": None},
                ],
            )

        page = make_adapter(handler).list_courses(per_page=50)
        assert seen[0].url.params.get_list("include[]") == ["term", "public_description"]
        first, second = page.items
        assert first.description == "Public course description."
        assert first.term_name == "Fall 2025"
        assert second.description is None
        assert second.term_name is None

    def test_pagination_follows_link_header(self) -> None:
        pages = {
            1: httpx.Response(
                200,
                json=[{"id": 1, "name": "A"}],
                headers={
                    "Link": '<https://canvas.test.edu/api/v1/courses?page=2&per_page=1>; rel="next"'
                },
            ),
            2: httpx.Response(200, json=[{"id": 2, "name": "B"}]),
        }

        def handler(request: httpx.Request) -> httpx.Response:
            page_no = int(request.url.params["page"])
            return pages.get(page_no, httpx.Response(200, json=[]))

        adapter = make_adapter(handler)
        first = adapter.list_courses(page=1, per_page=1)
        assert first.next_page == 2
        second = adapter.list_courses(page=first.next_page or 1, per_page=1)
        # No Link header on page 2 and it was full, so the adapter predicts
        # page 3; fetching it returns empty and ends pagination.
        assert second.next_page == 3
        third = adapter.list_courses(page=3, per_page=1)
        assert third.items == []
        assert third.next_page is None

    def test_pagination_short_page_with_next_link(self) -> None:
        # Canvas may return fewer items than per_page while still linking a
        # next page; the Link header's page= query param must be followed.
        pages = {
            1: httpx.Response(
                200,
                json=[{"id": 1, "name": "A"}],
                headers={
                    "Link": '<https://canvas.test.edu/api/v1/courses?page=3&per_page=5>; rel="next"'
                },
            ),
            3: httpx.Response(200, json=[{"id": 3, "name": "C"}]),
        }

        def handler(request: httpx.Request) -> httpx.Response:
            page_no = int(request.url.params["page"])
            return pages.get(page_no, httpx.Response(200, json=[]))

        adapter = make_adapter(handler)
        first = adapter.list_courses(page=1, per_page=5)
        assert len(first.items) == 1
        assert first.next_page == 3
        second = adapter.list_courses(page=first.next_page or 1, per_page=5)
        assert [c.provider_course_id for c in second.items] == ["3"]

    def test_pagination_follows_bookmark_cursor(self) -> None:
        # Canvas migrated /courses/:id/enrollments (and possibly others)
        # to bookmark pagination: the Link header's next URL carries an
        # opaque ``page=bookmark:...`` token that must be passed back
        # verbatim — integer pages are rejected with HTTP 400.
        bookmark = "bookmark:WyJTdHVkZW50RW5yb2xsbWVudCIsbnVsbF0"
        seen_pages: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            page_token = request.url.params["page"]
            seen_pages.append(page_token)
            if page_token == "1":
                return httpx.Response(
                    200,
                    json=[{"id": 1, "name": "A"}],
                    headers={
                        "Link": (
                            f"<https://canvas.test.edu/api/v1/courses"
                            f'?page={bookmark}&per_page=1>; rel="next"'
                        )
                    },
                )
            if page_token == bookmark:
                return httpx.Response(200, json=[{"id": 2, "name": "B"}])
            return httpx.Response(
                400, json={"status": "bad_request", "errors": [{"page": "Invalid page"}]}
            )

        adapter = make_adapter(handler)
        first = adapter.list_courses(page=1, per_page=1)
        assert first.next_page == bookmark
        second = adapter.list_courses(page=first.next_page or 1, per_page=1)
        assert [c.provider_course_id for c in second.items] == ["2"]
        assert second.next_page is None
        assert seen_pages == ["1", bookmark]

    def test_pagination_full_page_heuristic(self) -> None:
        # No Link header: a full page implies another page exists.
        def handler(request: httpx.Request) -> httpx.Response:
            page = int(request.url.params["page"])
            items = [{"id": page, "name": f"C{page}"}] if page <= 2 else []
            return httpx.Response(200, json=items)

        adapter = make_adapter(handler)
        first = adapter.list_courses(page=1, per_page=1)
        assert first.next_page == 2
        second = adapter.list_courses(page=2, per_page=1)
        assert second.next_page == 3
        third = adapter.list_courses(page=3, per_page=1)
        assert third.items == []
        assert third.next_page is None


class TestAssignmentsAndRoster:
    def test_list_assignments_maps_points(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 99,
                        "name": "Midterm",
                        "points_possible": 87.5,
                        "published": True,
                    }
                ],
            )

        page = make_adapter(handler).list_assignments("course-1")
        assignment = page.items[0]
        assert assignment.provider_assignment_id == "99"
        assert assignment.course_id == "course-1"
        assert assignment.points_possible == Decimal("87.5")

    def test_assignment_over_precision_rejected(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=[{"id": 1, "name": "X", "points_possible": 10.005}])

        with pytest.raises(LMSProviderError, match="decimal places"):
            make_adapter(handler).list_assignments("c")

    def test_list_roster_maps_enrollments_and_dedupes(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json=[
                    {
                        "user_id": 11,
                        "type": "StudentEnrollment",
                        "sis_user_id": "SIS-11",
                        "user": {"id": 11, "name": "Sam Student"},
                    },
                    {  # second section enrollment for same user
                        "user_id": 11,
                        "type": "StudentEnrollment",
                        "user": {"id": 11, "name": "Sam Student"},
                    },
                    {
                        "user_id": 22,
                        "type": "TeacherEnrollment",
                        "user": {"id": 22, "name": "Terry Teacher"},
                    },
                ],
            )

        page = make_adapter(handler).list_roster("course-1")
        assert len(page.items) == 2
        student, teacher = page.items
        assert student.provider_user_id == "11"
        assert student.sis_user_id == "SIS-11"
        assert student.role == "student"
        assert teacher.role == "instructor"

    def test_list_roster_maps_sections_to_names(self) -> None:
        """ADR 0103: enrollment ``course_section_id`` resolves to the
        section name via /courses/:id/sections; unknown ids fall back to
        the raw id and sections union across a user's enrollments."""

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/sections"):
                return httpx.Response(
                    200,
                    json=[
                        {"id": 501, "name": "Section 001"},
                        {"id": 502, "name": "Section 002"},
                    ],
                )
            return httpx.Response(
                200,
                json=[
                    {
                        "user_id": 11,
                        "type": "StudentEnrollment",
                        "course_section_id": 501,
                        "user": {"id": 11, "name": "Sam Student"},
                    },
                    {  # same user, second section + an unresolvable id
                        "user_id": 11,
                        "type": "StudentEnrollment",
                        "course_section_id": 777,
                        "user": {"id": 11, "name": "Sam Student"},
                    },
                    {
                        "user_id": 33,
                        "type": "StudentEnrollment",
                        "course_section_id": 502,
                        "user": {"id": 33, "name": "No Section Name"},
                    },
                ],
            )

        page = make_adapter(handler).list_roster("course-1")
        by_id = {u.provider_user_id: u for u in page.items}
        assert by_id["11"].sections == ("Section 001", "777")
        assert by_id["33"].sections == ("Section 002",)

    def test_list_roster_section_lookup_failure_falls_back_to_ids(
        self,
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/sections"):
                return httpx.Response(500, json={"errors": [{"message": "boom"}]})
            return httpx.Response(
                200,
                json=[
                    {
                        "user_id": 11,
                        "type": "StudentEnrollment",
                        "course_section_id": 501,
                        "user": {"id": 11, "name": "Sam Student"},
                    }
                ],
            )

        page = make_adapter(handler).list_roster("course-1")
        assert page.items[0].sections == ("501",)

    def test_list_roster_marks_observer_enrollments_independently(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json=[
                    {
                        "user_id": 44,
                        "type": "ObserverEnrollment",
                        "user": {
                            "id": 44,
                            "name": "Sam Observer",
                            "login_id": "observer@example.com",
                        },
                    },
                    {
                        "user_id": 55,
                        "type": "StudentEnrollment",
                        "user": {"id": 55, "name": "Overlap Person"},
                    },
                    {
                        "user_id": 55,
                        "type": "ObserverEnrollment",
                        "user": {"id": 55, "name": "Overlap Person"},
                    },
                ],
            )

        page = make_adapter(handler).list_roster("course-1")
        by_id = {u.provider_user_id: u for u in page.items}
        assert by_id["44"].role == "other"
        assert by_id["44"].is_observer is True
        assert by_id["55"].role == "student"
        assert by_id["55"].is_observer is True

    def test_list_roster_sends_repeated_type_params(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["query"] = request.url.params
            return httpx.Response(200, json=[])

        make_adapter(handler).list_roster("course-1")
        types = seen["query"].get_list("type[]")
        assert types == [
            "StudentEnrollment",
            "TeacherEnrollment",
            "TaEnrollment",
            "ObserverEnrollment",
        ]
        assert "type[]0" not in seen["query"]
        assert seen["query"].get("state[]") == "active"


class TestSubmissionsAndFiles:
    def _submission_payload(self) -> list[dict[str, Any]]:
        return [
            {
                "id": 500,
                "user_id": 11,
                "attempt": 2,
                "workflow_state": "graded",
                "submitted_at": "2026-01-01T12:00:00Z",
                "score": 42.5,
                "submissions": [
                    {
                        "id": 900,
                        "filename": "exam.pdf",
                        "content-type": "application/pdf",
                        "size": 1234,
                        "url": "https://canvas.test.edu/files/900/download?verifier=abc",
                    }
                ],
            }
        ]

    def test_list_submissions_maps_files_and_caches_url(self) -> None:
        adapter = make_adapter(lambda r: httpx.Response(200, json=self._submission_payload()))
        page = adapter.list_submissions("c", "a")
        submission = page.items[0]
        assert submission.provider_submission_id == "500"
        assert submission.attempt == 2
        assert submission.score == Decimal("42.5")
        assert submission.files[0].provider_file_id == "900"
        assert submission.files[0].attempt == 2
        assert adapter._file_urls["900"].endswith("verifier=abc")

    def test_get_file_downloads_without_auth_header(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            if "/submissions" in request.url.path:
                return httpx.Response(200, json=self._submission_payload())
            seen["auth"] = request.headers.get("authorization")
            return httpx.Response(200, content=b"%PDF-fake")

        adapter = make_adapter(handler)
        adapter.list_submissions("c", "a")
        data = adapter.get_file("c", "900")
        assert data == b"%PDF-fake"
        assert seen["auth"] is None

    def test_get_file_unknown_id(self) -> None:
        adapter = make_adapter(lambda r: httpx.Response(200, json=[]))
        with pytest.raises(LMSNotFoundError):
            adapter.get_file("c", "nope")

    def test_get_file_rejects_unapproved_url(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 1,
                        "user_id": 2,
                        "submissions": [
                            {
                                "id": 9,
                                "url": "https://evil.example.com/x",
                            }
                        ],
                    }
                ],
            )

        adapter = make_adapter(handler)
        adapter.list_submissions("c", "a")
        with pytest.raises(LMSProviderError, match="unapproved"):
            adapter.get_file("c", "9")

    def test_get_file_redirect_to_unapproved_host_refused(self) -> None:
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            if "/submissions" in request.url.path:
                return httpx.Response(
                    200,
                    json=[
                        {
                            "id": 1,
                            "user_id": 2,
                            "submissions": [
                                {
                                    "id": 9,
                                    "url": "https://canvas.test.edu/files/9/download",
                                }
                            ],
                        }
                    ],
                )
            return httpx.Response(302, headers={"Location": "https://evil.example.com/steal"})

        adapter = make_adapter(handler)
        adapter.list_submissions("c", "a")
        with pytest.raises(LMSProviderError, match="unapproved"):
            adapter.get_file("c", "9")
        assert calls["n"] == 2  # submissions + one download hop only

    def test_get_file_follows_approved_redirect(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if "/submissions" in request.url.path:
                return httpx.Response(
                    200,
                    json=[
                        {
                            "id": 1,
                            "user_id": 2,
                            "submissions": [
                                {
                                    "id": 9,
                                    "url": "https://canvas.test.edu/files/9/download",
                                }
                            ],
                        }
                    ],
                )
            if request.headers.get("host") == "canvas.test.edu":
                return httpx.Response(302, headers={"Location": "https://cdn.test.edu/files/9"})
            return httpx.Response(200, content=b"pdf-bytes")

        adapter = make_adapter(handler)
        adapter.list_submissions("c", "a")
        assert adapter.get_file("c", "9") == b"pdf-bytes"

    def _seed_file_url(self, adapter: CanvasAdapter) -> None:
        adapter._file_urls["9"] = "https://canvas.test.edu/files/9/download"

    def test_get_file_rejects_oversized_content_length_before_body(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, headers={"content-length": "999"}, content=b"x" * 999)

        adapter = make_adapter(handler)
        self._seed_file_url(adapter)
        with pytest.raises(LMSFileTooLargeError):
            adapter.get_file("c", "9", max_bytes=100)

    def test_get_file_aborts_stream_once_cap_exceeded(self) -> None:
        consumed: list[bytes] = []

        def body() -> Any:
            for chunk in (b"a" * 60, b"b" * 60, b"c" * 60):
                consumed.append(chunk)
                yield chunk

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=body())

        adapter = make_adapter(handler)
        self._seed_file_url(adapter)
        with pytest.raises(LMSFileTooLargeError):
            adapter.get_file("c", "9", max_bytes=100)
        # The third chunk was never pulled: the download aborted mid-stream
        # instead of buffering the whole body first.
        assert len(consumed) == 2

    def test_get_file_under_cap_returns_bytes(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"small-pdf")

        adapter = make_adapter(handler)
        self._seed_file_url(adapter)
        assert adapter.get_file("c", "9", max_bytes=100) == b"small-pdf"

    def test_get_file_mid_stream_error_is_retryable_provider_error(self) -> None:
        def body() -> Any:
            yield b"partial"
            raise httpx.ReadError("connection reset")

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=body())

        adapter = make_adapter(handler)
        self._seed_file_url(adapter)
        with pytest.raises(LMSProviderError, match="interrupted"):
            adapter.get_file("c", "9", max_bytes=100)


class TestUpdateGrade:
    def test_update_grade_payload(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["method"] = request.method
            seen["path"] = request.url.path
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={})

        adapter = make_adapter(handler)
        adapter.update_grade("c1", "a1", "u1", Decimal("87.50"), comment="Nice")
        assert seen["method"] == "PUT"
        assert seen["path"] == "/api/v1/courses/c1/assignments/a1/submissions/u1"
        assert seen["body"] == {
            "submission": {"posted_grade": "87.50", "comment": {"text_comment": "Nice"}}
        }

    def test_update_grade_refused_in_demo_mode(self) -> None:
        with override_settings(DEMO_MODE=True):
            adapter = make_adapter(lambda r: httpx.Response(200, json={}))
            with pytest.raises(LMSProviderError, match="demo mode"):
                adapter.update_grade("c", "a", "u", Decimal("1"))


class TestPointPrecision:
    @pytest.mark.parametrize(
        ("value", "ok"),
        [
            (Decimal("10"), True),
            (Decimal("10.0"), True),
            (Decimal("10.00"), True),
            (Decimal("10.005"), False),
            (Decimal("0.001"), False),
        ],
    )
    def test_ensure_point_precision(self, value: Decimal, ok: bool) -> None:
        if ok:
            assert ensure_point_precision(value) == value
        else:
            with pytest.raises(LMSProviderError):
                ensure_point_precision(value)
