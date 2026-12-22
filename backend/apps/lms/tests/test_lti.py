"""LTI 1.3 tool tests: JWT sign/verify, NRPS roster, AGS passback.

Platform endpoints are exercised through httpx.MockTransport with
stubbed public DNS, matching the other provider adapter tests. The
tool/platform RSA keys are generated per test run.
"""

import json
import socket
import time
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qs

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.test import override_settings

from apps.accounts.models import User
from apps.courses.models import Course
from apps.lms import lti
from apps.lms.adapter import (
    LMSAuthError,
    LMSNotFoundError,
    LMSProviderError,
)
from apps.lms.models import (
    Assignment,
    LmsConnection,
    LtiCourseLink,
    LtiDeployment,
    LtiLineItem,
)

PUBLIC_IP = "93.184.216.34"
PLATFORM_ISSUER = "https://lms.platform.test"
PLATFORM_HOST = "lms.platform.test"
TOOL_ISSUER = "https://cornmark.test"


def _keypair() -> tuple[bytes, bytes]:
    """Return (private_pem, public_pem) for a fresh RSA key."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return private, public


TOOL_PRIVATE, _TOOL_PUBLIC = _keypair()
PLATFORM_PRIVATE, PLATFORM_PUBLIC = _keypair()


def _public_getaddrinfo(host: str, port: Any, **kwargs: Any) -> list[Any]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, 443))]


@pytest.fixture(autouse=True)
def lti_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr("apps.lms.canvas.socket.getaddrinfo", _public_getaddrinfo)
    with override_settings(
        LTI_TOOL_PRIVATE_KEY=TOOL_PRIVATE.decode(),
        LTI_TOOL_KID="test-kid",
        LTI_TOOL_ISSUER=TOOL_ISSUER,
        DEMO_MODE=False,
    ):
        yield


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner@example.com", password="pw")


@pytest.fixture
def connection(db: None, owner: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.LTI,
        base_url=TOOL_ISSUER,
        status=LmsConnection.Status.ACTIVE,
    )


@pytest.fixture
def deployment(db: None, connection: LmsConnection) -> LtiDeployment:
    return LtiDeployment.objects.create(
        name="Test Platform",
        issuer=PLATFORM_ISSUER,
        client_id="platform-client",
        deployment_id="dep-1",
        auth_login_url=f"https://{PLATFORM_HOST}/auth",
        auth_token_url=f"https://{PLATFORM_HOST}/token",
        public_key_pem=PLATFORM_PUBLIC.decode(),
        connection=connection,
    )


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def link(db: None, deployment: LtiDeployment, course: Course) -> LtiCourseLink:
    return LtiCourseLink.objects.create(
        course=course,
        deployment=deployment,
        context_id="ctx-1",
        context_title="Biology 101",
        context_label="BIO101",
        nrps_members_url=f"https://{PLATFORM_HOST}/nrps/members",
        ags_lineitems_url=f"https://{PLATFORM_HOST}/ags/lineitems",
    )


def _platform_token(claims: dict[str, Any], **overrides: Any) -> str:
    now = int(time.time())
    payload = {
        "iss": PLATFORM_ISSUER,
        "aud": "platform-client",
        "exp": now + 300,
        "iat": now,
        "nonce": "nonce-1",
        **claims,
        **overrides,
    }
    return jwt.encode(
        payload,
        PLATFORM_PRIVATE,
        algorithm="RS256",
        headers={"kid": "platform-kid"},
    )


def _launch_claims(**overrides: Any) -> dict[str, Any]:
    claims = {
        lti.MESSAGE_TYPE: "LtiResourceLinkRequest",
        lti.VERSION: "1.3.0",
        lti.DEPLOYMENT_ID: "dep-1",
        lti.CONTEXT: {"id": "ctx-1", "title": "Biology 101", "label": "BIO101"},
        lti.ROLES: ["http://purl.imsglobal.org/vocab/lis/v2/membership#Learner"],
        "email": "student@example.com",
    }
    claims.update(overrides)
    return claims


def _service_handler(
    requests: list[httpx.Request],
    *,
    members: list[dict[str, Any]] | None = None,
    lineitems: list[dict[str, Any]] | None = None,
    lineitem_id: str = f"https://{PLATFORM_HOST}/ags/lineitems/li-1",
) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path == "/token":
            return httpx.Response(200, json={"access_token": "svc-token", "expires_in": 3600})
        if path == "/nrps/members":
            return httpx.Response(200, json={"members": members or []})
        if path == "/ags/lineitems" and request.method == "GET":
            return httpx.Response(200, json={"lineitems": lineitems or []})
        if path == "/ags/lineitems" and request.method == "POST":
            return httpx.Response(200, json={"id": lineitem_id, "label": "A1"})
        if path.endswith("/results") and request.method == "POST":
            return httpx.Response(200, json={})
        return httpx.Response(404, json={"error": "not found"})

    return handler


class TestToolIdentity:
    def test_jwks_shape(self) -> None:
        jwks = lti.tool_jwks()
        assert len(jwks["keys"]) == 1
        key = jwks["keys"][0]
        assert key["kid"] == "test-kid"
        assert key["alg"] == "RS256"
        assert key["kty"] == "RSA"
        assert "d" not in key  # public only

    def test_sign_verify_roundtrip(self) -> None:
        token = lti.sign_tool_jwt({"sub": "tool", "aud": PLATFORM_ISSUER}, issuer=TOOL_ISSUER)
        claims = jwt.decode(
            token,
            key=_TOOL_PUBLIC,
            algorithms=["RS256"],
            audience=PLATFORM_ISSUER,
            issuer=TOOL_ISSUER,
        )
        assert claims["sub"] == "tool"

    def test_missing_private_key(self) -> None:
        with override_settings(LTI_TOOL_PRIVATE_KEY=""), pytest.raises(LMSProviderError):
            lti.tool_jwks()


class TestLaunchToken:
    def test_valid_launch(self, deployment: LtiDeployment) -> None:
        token = _platform_token(_launch_claims())
        claims = lti.verify_launch_token(token, deployment, nonce="nonce-1")
        assert claims[lti.MESSAGE_TYPE] == "LtiResourceLinkRequest"

    def test_nonce_mismatch(self, deployment: LtiDeployment) -> None:
        token = _platform_token(_launch_claims())
        with pytest.raises(LMSAuthError):
            lti.verify_launch_token(token, deployment, nonce="other")

    def test_wrong_audience(self, deployment: LtiDeployment) -> None:
        token = _platform_token(_launch_claims(), aud="someone-else")
        with pytest.raises(LMSAuthError):
            lti.verify_launch_token(token, deployment, nonce="nonce-1")

    def test_wrong_issuer(self, deployment: LtiDeployment) -> None:
        token = _platform_token(_launch_claims(), iss="https://evil.test")
        with pytest.raises(LMSAuthError):
            lti.verify_launch_token(token, deployment, nonce="nonce-1")

    def test_garbage_token(self, deployment: LtiDeployment) -> None:
        with pytest.raises(LMSAuthError):
            lti.verify_launch_token("not-a-jwt", deployment, nonce="nonce-1")


class TestClaimHelpers:
    def test_roles_staff_wins(self) -> None:
        claims = _launch_claims(
            **{
                lti.ROLES: [
                    "http://purl.imsglobal.org/vocab/lis/v2/membership#Learner",
                    "http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor",
                ]
            }
        )
        assert lti.roles_from_claims(claims) == ["instructor"]
        assert lti.is_staff_launch(claims)

    def test_roles_string_and_unknown(self) -> None:
        claims = _launch_claims(
            **{lti.ROLES: "http://purl.imsglobal.org/vocab/lis/v2/membership#Member"}
        )
        assert lti.roles_from_claims(claims) == ["student"]
        claims = _launch_claims(**{lti.ROLES: ["https://example.com/custom#Role"]})
        assert lti.roles_from_claims(claims) == ["other"]
        assert not lti.is_staff_launch(claims)

    def test_context_and_custom(self) -> None:
        claims = _launch_claims(
            **{
                lti.CUSTOM: {lti.CUSTOM_COURSE_KEY: "42"},
                lti.NRPS_MEMBERS: {"context_membership_url": f"https://{PLATFORM_HOST}/m"},
                lti.AGS_ENDPOINT: {"lineitems": f"https://{PLATFORM_HOST}/li"},
            }
        )
        assert lti.decode_custom_course(claims) == "42"
        assert lti.context_from_claims(claims)["id"] == "ctx-1"
        assert lti.nrps_url_from_claims(claims).endswith("/m")
        # Canvas emits the plural key; the spec-singular key must still win
        # when both are present.
        plural = _launch_claims(
            **{lti.NRPS_MEMBERS: {"context_memberships_url": f"https://{PLATFORM_HOST}/p"}}
        )
        assert lti.nrps_url_from_claims(plural).endswith("/p")
        both = _launch_claims(
            **{
                lti.NRPS_MEMBERS: {
                    "context_membership_url": f"https://{PLATFORM_HOST}/s",
                    "context_memberships_url": f"https://{PLATFORM_HOST}/p",
                }
            }
        )
        assert lti.nrps_url_from_claims(both).endswith("/s")
        assert lti.ags_lineitems_url_from_claims(claims).endswith("/li")
        assert lti.decode_custom_course(_launch_claims()) is None

    def test_context_claims_clamped_to_field_width(self) -> None:
        claims = _launch_claims(
            **{lti.CONTEXT: {"id": "x" * 400, "title": "t" * 400, "label": "l" * 400}}
        )
        context = lti.context_from_claims(claims)
        assert all(len(v) == 255 for v in context.values())


class TestServiceCalls:
    def test_token_then_members(self, link: LtiCourseLink, deployment: LtiDeployment) -> None:
        requests: list[httpx.Request] = []
        members = [
            {
                "user_id": "u1",
                "name": "Ada Learner",
                "given_name": "Ada",
                "family_name": "Learner",
                "email": "ada@example.com",
                "lis_person_sourcedid": "sis-1",
                "status": "Active",
                "roles": ["http://purl.imsglobal.org/vocab/lis/v2/membership#Learner"],
            },
            {
                "user_id": "u2",
                "name": "Inactive Person",
                "status": "Inactive",
                "roles": [],
            },
            {
                "user_id": "u3",
                "name": "Prof Instructor",
                "roles": ["http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"],
            },
        ]
        transport = httpx.MockTransport(_service_handler(requests, members=members))
        users = lti.nrps_members(link, transport=transport)
        # Token fetched once, then members with bearer auth.
        assert [r.url.path for r in requests] == ["/token", "/nrps/members"]
        assert requests[1].headers["Authorization"] == "Bearer svc-token"
        assert requests[1].url.params["limit"] == "100"
        by_id = {u.provider_user_id: u for u in users}
        assert set(by_id) == {"u1", "u3"}  # inactive skipped
        assert by_id["u1"].role == "student"
        assert by_id["u1"].sis_user_id == "sis-1"
        assert by_id["u1"].login_id == "ada@example.com"
        assert by_id["u3"].role == "instructor"

    def test_nrps_paginates(self, link: LtiCourseLink) -> None:
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if request.url.path == "/token":
                return httpx.Response(200, json={"access_token": "t", "expires_in": 60})
            page = int(request.url.params.get("page", "1"))
            if page == 1:
                members = [
                    {"user_id": f"u{i}", "name": f"User {i}", "roles": [], "status": "Active"}
                    for i in range(100)
                ]
            else:
                members = [{"user_id": "u-last", "name": "Last", "roles": [], "status": "Active"}]
            return httpx.Response(200, json={"members": members})

        users = lti.nrps_members(link, transport=httpx.MockTransport(handler))
        assert len(users) == 101
        member_requests = [r for r in requests if r.url.path == "/nrps/members"]
        assert [r.url.params["page"] for r in member_requests] == ["1", "2"]

    def test_nrps_staff_wins_over_learner_order(self, link: LtiCourseLink) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/token":
                return httpx.Response(200, json={"access_token": "t", "expires_in": 60})
            return httpx.Response(
                200,
                json={
                    "members": [
                        {
                            "user_id": "u1",
                            "name": "Both Roles",
                            "roles": [
                                "http://purl.imsglobal.org/vocab/lis/v2/membership#Learner",
                                "http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor",
                            ],
                            "status": "Active",
                        }
                    ]
                },
            )

        users = lti.nrps_members(link, transport=httpx.MockTransport(handler))
        assert users[0].role == "instructor"

    def test_nrps_marks_mentor_roles_as_observers(self, link: LtiCourseLink) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/token":
                return httpx.Response(200, json={"access_token": "t", "expires_in": 60})
            return httpx.Response(
                200,
                json={
                    "members": [
                        {
                            "user_id": "u-observer",
                            "name": "Sam Observer",
                            "email": "observer@example.com",
                            "roles": ["http://purl.imsglobal.org/vocab/lis/v2/membership#Mentor"],
                            "status": "Active",
                        },
                        {
                            "user_id": "u-overlap",
                            "name": "Overlap Person",
                            "roles": [
                                "http://purl.imsglobal.org/vocab/lis/v2/membership#Learner",
                                "http://purl.imsglobal.org/vocab/lis/v2/institution/person#Mentor",
                            ],
                            "status": "Active",
                        },
                    ]
                },
            )

        users = lti.nrps_members(link, transport=httpx.MockTransport(handler))
        by_id = {u.provider_user_id: u for u in users}
        assert by_id["u-observer"].role == "other"
        assert by_id["u-observer"].is_observer is True
        assert by_id["u-overlap"].role == "student"
        assert by_id["u-overlap"].is_observer is True

    def test_service_url_off_issuer_host_rejected(self, link: LtiCourseLink) -> None:
        link.nrps_members_url = "https://evil.example.com/nrps"
        with pytest.raises(LMSProviderError):
            lti.nrps_members(link, transport=httpx.MockTransport(lambda r: httpx.Response(500)))

    def test_http_service_url_upgraded_to_https(self, link: LtiCourseLink) -> None:
        # Platforms behind TLS-terminating proxies can emit http:// service
        # URLs; same-host URLs upgrade to https rather than failing.
        link.nrps_members_url = f"http://{PLATFORM_HOST}/nrps/members"
        requests: list[httpx.Request] = []
        members = [{"user_id": "u1", "name": "A", "roles": [], "status": "Active"}]
        lti.nrps_members(
            link,
            transport=httpx.MockTransport(_service_handler(requests, members=members)),
        )
        member_request = next(r for r in requests if r.url.path == "/nrps/members")
        assert member_request.url.scheme == "https"

    def test_http_service_url_off_issuer_host_rejected(self, link: LtiCourseLink) -> None:
        link.nrps_members_url = "http://evil.example.com/nrps"
        with pytest.raises(LMSProviderError):
            lti.nrps_members(link, transport=httpx.MockTransport(lambda r: httpx.Response(500)))

    def test_token_cached(self, link: LtiCourseLink, deployment: LtiDeployment) -> None:
        requests: list[httpx.Request] = []
        members = [{"user_id": "u1", "name": "A", "roles": [], "status": "Active"}]
        transport = httpx.MockTransport(_service_handler(requests, members=members))
        lti.nrps_members(link, transport=transport)
        lti.nrps_members(link, transport=transport)
        # Second call reuses the cached service token.
        assert [r.url.path for r in requests] == ["/token", "/nrps/members", "/nrps/members"]

    def test_nrps_requires_url(self, link: LtiCourseLink) -> None:
        link.nrps_members_url = ""
        link.save(update_fields=["nrps_members_url"])
        with pytest.raises(LMSProviderError):
            lti.nrps_members(link, transport=httpx.MockTransport(_service_handler([])))

    def test_malformed_nrps(self, link: LtiCourseLink) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/token":
                return httpx.Response(200, json={"access_token": "t", "expires_in": 60})
            return httpx.Response(200, json={"oops": True})

        with pytest.raises(LMSProviderError):
            lti.nrps_members(link, transport=httpx.MockTransport(handler))

    def test_create_lineitem(self, link: LtiCourseLink) -> None:
        requests: list[httpx.Request] = []
        transport = httpx.MockTransport(
            _service_handler(requests, lineitem_id=f"https://{PLATFORM_HOST}/ags/lineitems/li-9")
        )
        body = lti.create_lineitem(
            link, label="Quiz 1", score_maximum=Decimal("25.00"), transport=transport
        )
        assert body["id"].endswith("/li-9")
        create = [r for r in requests if r.url.path == "/ags/lineitems"]
        assert create[0].method == "POST"
        payload = json.loads(create[0].content)
        assert payload["scoreMaximum"] == 25.0
        assert payload["label"] == "Quiz 1"

    def test_ags_score_posts_results(self, link: LtiCourseLink) -> None:
        requests: list[httpx.Request] = []
        transport = httpx.MockTransport(_service_handler(requests))
        lti.ags_score(
            link,
            f"https://{PLATFORM_HOST}/ags/lineitems/li-1",
            "u1",
            Decimal("8.5"),
            Decimal("10"),
            transport=transport,
        )
        score_req = [r for r in requests if r.url.path.endswith("/results")]
        assert len(score_req) == 1
        payload = json.loads(score_req[0].content)
        assert payload["userId"] == "u1"
        assert payload["scoreGiven"] == 8.5
        assert payload["scoreMaximum"] == 10.0
        assert payload["gradingProgress"] == "FullyGraded"
        token_req = next(r for r in requests if r.url.path == "/token")
        scopes = parse_qs(token_req.content.decode())["scope"][0].split()
        assert lti.AGS_SCOPE_SCORE in scopes


class TestAdapter:
    def _adapter(self, connection: LmsConnection, transport: httpx.BaseTransport) -> lti.LtiAdapter:
        return lti.LtiAdapter(
            connection_id=str(connection.pk),
            base_url=TOOL_ISSUER,
            connection=connection,
            transport=transport,
        )

    def test_get_self_and_courses(
        self, connection: LmsConnection, deployment: LtiDeployment, link: LtiCourseLink
    ) -> None:
        adapter = self._adapter(connection, httpx.MockTransport(lambda r: httpx.Response(500)))
        self_info = adapter.get_self()
        assert self_info.provider == "lti"
        assert self_info.provider_user_id == "platform-client"
        page = adapter.list_courses()
        assert page.next_page is None
        assert [c.provider_course_id for c in page.items] == ["ctx-1"]
        assert page.items[0].name == "Bio 101"

    def test_list_roster(
        self, connection: LmsConnection, deployment: LtiDeployment, link: LtiCourseLink
    ) -> None:
        requests: list[httpx.Request] = []
        members = [{"user_id": "u9", "name": "Roster Person", "roles": [], "status": "Active"}]
        adapter = self._adapter(
            connection,
            httpx.MockTransport(_service_handler(requests, members=members)),
        )
        page = adapter.list_roster("ctx-1")
        assert [u.provider_user_id for u in page.items] == ["u9"]

    def test_list_roster_unknown_context(
        self, connection: LmsConnection, deployment: LtiDeployment
    ) -> None:
        adapter = self._adapter(connection, httpx.MockTransport(lambda r: httpx.Response(500)))
        with pytest.raises(LMSNotFoundError):
            adapter.list_roster("missing-ctx")

    def test_list_assignments(
        self, connection: LmsConnection, deployment: LtiDeployment, link: LtiCourseLink
    ) -> None:
        lineitems: list[dict[str, Any]] = [
            {
                "id": f"https://{PLATFORM_HOST}/ags/lineitems/li-1",
                "label": "Problem Set 1",
                "scoreMaximum": "20.00",
            },
            {
                "id": f"https://{PLATFORM_HOST}/ags/lineitems/li-2",
                "label": "Quiz 1",
                "scoreMaximum": 10.0,
            },
        ]
        requests: list[httpx.Request] = []
        adapter = self._adapter(
            connection,
            httpx.MockTransport(_service_handler(requests, lineitems=lineitems)),
        )
        page = adapter.list_assignments("ctx-1")
        assert len(page.items) == 2
        first = page.items[0]
        assert first.name == "Problem Set 1"
        assert first.points_possible == Decimal("20.00")
        assert first.provider_assignment_id.startswith(lti.LINEITEM_KEY_PREFIX)
        # Each platform lineitem is anchored to an LtiLineItem row so the
        # lti-li-<pk> key resolves for AGS score passback.
        assert LtiLineItem.objects.filter(link=link).count() == 2
        line_item = LtiLineItem.objects.get(
            link=link, lineitem_id=f"https://{PLATFORM_HOST}/ags/lineitems/li-1"
        )
        assert first.provider_assignment_id == f"{lti.LINEITEM_KEY_PREFIX}{line_item.pk}"

    def test_list_assignments_is_idempotent_and_refreshes(
        self, connection: LmsConnection, deployment: LtiDeployment, link: LtiCourseLink
    ) -> None:
        lineitems = [
            {
                "id": f"https://{PLATFORM_HOST}/ags/lineitems/li-1",
                "label": "Old Name",
                "scoreMaximum": "20.00",
            }
        ]
        adapter = self._adapter(
            connection,
            httpx.MockTransport(_service_handler([], lineitems=lineitems)),
        )
        first = adapter.list_assignments("ctx-1").items[0]
        line_item = LtiLineItem.objects.get(link=link)
        assert line_item.label == "Old Name"
        # A second sync with a renamed/re-pointed lineitem reuses the same
        # LtiLineItem row (and therefore the same lti-li-<pk> key).
        lineitems[0] = {
            "id": f"https://{PLATFORM_HOST}/ags/lineitems/li-1",
            "label": "New Name",
            "scoreMaximum": "25.00",
        }
        second = adapter.list_assignments("ctx-1").items[0]
        assert second.provider_assignment_id == first.provider_assignment_id
        assert second.name == "New Name"
        assert second.points_possible == Decimal("25.00")
        assert LtiLineItem.objects.filter(link=link).count() == 1
        line_item.refresh_from_db()
        assert line_item.label == "New Name"
        assert line_item.score_maximum == Decimal("25.00")

    def test_list_assignments_links_synced_assignment(
        self, connection: LmsConnection, deployment: LtiDeployment, link: LtiCourseLink
    ) -> None:
        lineitems = [
            {
                "id": f"https://{PLATFORM_HOST}/ags/lineitems/li-1",
                "label": "Problem Set 1",
                "scoreMaximum": "20.00",
            }
        ]
        adapter = self._adapter(
            connection,
            httpx.MockTransport(_service_handler([], lineitems=lineitems)),
        )
        key = adapter.list_assignments("ctx-1").items[0].provider_assignment_id
        assignment = Assignment.objects.create(
            course=link.course,
            external_assignment_id=key,
            name="Problem Set 1",
            points_possible=Decimal("20.00"),
        )
        adapter.list_assignments("ctx-1")
        assert LtiLineItem.objects.get(link=link).assignment_id == assignment.pk

    def test_list_assignments_claims_unlinked_assignment_via_resource_id(
        self, connection: LmsConnection, deployment: LtiDeployment, link: LtiCourseLink
    ) -> None:
        """A deep-link ``lineItem.resourceId`` binds the CornMark-native
        assignment instead of upserting a duplicate synced row."""
        assignment = Assignment.objects.create(
            course=link.course,
            external_assignment_id="cm-local-abc",
            name="CornMark Quiz",
            points_possible=Decimal("15.00"),
            lms_linked=False,
        )
        lineitems = [
            {
                "id": f"https://{PLATFORM_HOST}/ags/lineitems/li-9",
                "label": "CornMark Quiz",
                "scoreMaximum": "15.00",
                "resourceId": f"cornmark-assignment-{assignment.pk}",
            }
        ]
        adapter = self._adapter(
            connection,
            httpx.MockTransport(_service_handler([], lineitems=lineitems)),
        )
        page = adapter.list_assignments("ctx-1")
        assert len(page.items) == 1
        assert page.items[0].provider_assignment_id.startswith(lti.LINEITEM_KEY_PREFIX)
        assignment.refresh_from_db()
        assert assignment.lms_linked is True
        assert assignment.external_assignment_id == page.items[0].provider_assignment_id
        line_item = LtiLineItem.objects.get(link=link)
        assert line_item.assignment_id == assignment.pk
        # No second synced Assignment row was created for the lineitem.
        assert Assignment.objects.filter(course=link.course).count() == 1

    def test_list_assignments_resource_id_conflict_is_skipped(
        self, connection: LmsConnection, deployment: LtiDeployment, link: LtiCourseLink
    ) -> None:
        """A resourceId naming an assignment whose lineitem already backs
        real CornMark content must not create a duplicate assignment."""
        unlinked = Assignment.objects.create(
            course=link.course,
            external_assignment_id="cm-local-abc",
            name="CornMark Quiz",
            points_possible=Decimal("15.00"),
            lms_linked=False,
        )
        # Simulate sync having already anchored this lineitem to a
        # placeholder that has since gained content (a submission).
        line_item = LtiLineItem.objects.create(
            link=link,
            lineitem_id=f"https://{PLATFORM_HOST}/ags/lineitems/li-9",
            label="Platform Name",
            score_maximum=Decimal("15.00"),
        )
        placeholder_key = f"{lti.LINEITEM_KEY_PREFIX}{line_item.pk}"
        placeholder = Assignment.objects.create(
            course=link.course,
            external_assignment_id=placeholder_key,
            name="Synced placeholder",
            points_possible=Decimal("15.00"),
        )
        from apps.lms.models import Enrollment, Student, Submission

        # Give the placeholder a submission so it is not "unclaimed".
        student = Student.objects.create(
            connection=connection,
            provider_user_id="u-conflict",
            name="Conflict Student",
        )
        enrollment = Enrollment.objects.create(course=link.course, student=student)
        Submission.objects.create(assignment=placeholder, enrollment=enrollment)
        lineitems = [
            {
                "id": f"https://{PLATFORM_HOST}/ags/lineitems/li-9",
                "label": "Platform Name",
                "scoreMaximum": "15.00",
                "resourceId": f"cornmark-assignment-{unlinked.pk}",
            }
        ]
        adapter = self._adapter(
            connection,
            httpx.MockTransport(_service_handler([], lineitems=lineitems)),
        )
        page = adapter.list_assignments("ctx-1")
        # Conflicting claim skipped: no ProviderAssignment emitted, no
        # duplicate Assignment created, unlinked row untouched.
        assert page.items == []
        unlinked.refresh_from_db()
        assert unlinked.lms_linked is False
        assert Assignment.objects.filter(course=link.course).count() == 2

    def test_list_assignments_resource_id_replaces_anchored_placeholder(
        self, connection: LmsConnection, deployment: LtiDeployment, link: LtiCourseLink
    ) -> None:
        """An unclaimed synced placeholder already anchored to the
        lineitem is detached before deletion — the CASCADE OneToOne must
        not take the LtiLineItem row down with it (ADR 0101)."""
        unlinked = Assignment.objects.create(
            course=link.course,
            external_assignment_id="cm-local-abc",
            name="CornMark Quiz",
            points_possible=Decimal("15.00"),
            lms_linked=False,
        )
        line_item = LtiLineItem.objects.create(
            link=link,
            lineitem_id=f"https://{PLATFORM_HOST}/ags/lineitems/li-9",
            label="Platform Name",
            score_maximum=Decimal("15.00"),
        )
        placeholder_key = f"{lti.LINEITEM_KEY_PREFIX}{line_item.pk}"
        placeholder = Assignment.objects.create(
            course=link.course,
            external_assignment_id=placeholder_key,
            name="Synced placeholder",
            points_possible=Decimal("15.00"),
        )
        line_item.assignment = placeholder
        line_item.save(update_fields=["assignment"])
        lineitems = [
            {
                "id": f"https://{PLATFORM_HOST}/ags/lineitems/li-9",
                "label": "Platform Name",
                "scoreMaximum": "15.00",
                "resourceId": f"cornmark-assignment-{unlinked.pk}",
            }
        ]
        adapter = self._adapter(
            connection,
            httpx.MockTransport(_service_handler([], lineitems=lineitems)),
        )
        page = adapter.list_assignments("ctx-1")
        assert len(page.items) == 1
        unlinked.refresh_from_db()
        assert unlinked.lms_linked is True
        assert unlinked.external_assignment_id == page.items[0].provider_assignment_id
        line_item.refresh_from_db()
        assert line_item.assignment_id == unlinked.pk
        assert not Assignment.objects.filter(pk=placeholder.pk).exists()
        assert Assignment.objects.filter(course=link.course).count() == 1

    def test_list_assignments_skips_unusable_lineitems(
        self, connection: LmsConnection, deployment: LtiDeployment, link: LtiCourseLink
    ) -> None:
        lineitems: list[dict[str, Any]] = [
            # Off-host id — _service_url rejects; must not abort the sync.
            {"id": "https://evil.example.com/ags/li-x", "label": "Bad", "scoreMaximum": "5"},
            # Non-numeric scoreMaximum.
            {
                "id": f"https://{PLATFORM_HOST}/ags/lineitems/li-bad",
                "label": "Bad points",
                "scoreMaximum": "abc",
            },
            # Non-finite scoreMaximum — quantize would raise InvalidOperation.
            {
                "id": f"https://{PLATFORM_HOST}/ags/lineitems/li-nan",
                "label": "NaN points",
                "scoreMaximum": "NaN",
            },
            # Missing scoreMaximum.
            {"id": f"https://{PLATFORM_HOST}/ags/lineitems/li-none", "label": "No points"},
            # Duplicate id — deduped to a single item.
            {
                "id": f"https://{PLATFORM_HOST}/ags/lineitems/li-1",
                "label": "First",
                "scoreMaximum": "10",
            },
            {
                "id": f"https://{PLATFORM_HOST}/ags/lineitems/li-1",
                "label": "Duplicate",
                "scoreMaximum": "10",
            },
            # >2-decimal points flow raw so sync applies ADR 0015 rejection.
            {
                "id": f"https://{PLATFORM_HOST}/ags/lineitems/li-precise",
                "label": "Precise",
                "scoreMaximum": "20.005",
            },
        ]
        adapter = self._adapter(
            connection,
            httpx.MockTransport(_service_handler([], lineitems=lineitems)),
        )
        page = adapter.list_assignments("ctx-1")
        assert [i.name for i in page.items] == ["First", "Precise"]
        assert page.items[1].points_possible == Decimal("20.005")
        assert LtiLineItem.objects.filter(link=link).count() == 2

    def test_list_assignments_empty_without_ags_endpoint(
        self, connection: LmsConnection, deployment: LtiDeployment, link: LtiCourseLink
    ) -> None:
        link.ags_lineitems_url = ""
        link.save(update_fields=["ags_lineitems_url"])
        adapter = self._adapter(connection, httpx.MockTransport(lambda r: httpx.Response(500)))
        assert adapter.list_assignments("ctx-1").items == []

    def test_update_grade(
        self, connection: LmsConnection, deployment: LtiDeployment, link: LtiCourseLink
    ) -> None:
        line_item = LtiLineItem.objects.create(
            link=link,
            lineitem_id=f"https://{PLATFORM_HOST}/ags/lineitems/li-7",
            label="Quiz",
            score_maximum=Decimal("10.00"),
        )
        Assignment.objects.create(
            course=link.course,
            external_assignment_id=f"{lti.LINEITEM_KEY_PREFIX}{line_item.pk}",
            name="Quiz",
            points_possible=Decimal("10.00"),
        )
        requests: list[httpx.Request] = []
        adapter = self._adapter(
            connection,
            httpx.MockTransport(_service_handler(requests)),
        )
        key = f"{lti.LINEITEM_KEY_PREFIX}{line_item.pk}"
        adapter.update_grade("ctx-1", key, "u1", Decimal("9.5"))
        score_req = [r for r in requests if r.url.path.endswith("/results")]
        assert len(score_req) == 1
        payload = json.loads(score_req[0].content)
        assert payload["scoreGiven"] == 9.5
        assert payload["userId"] == "u1"

    def test_update_grade_wrong_context(
        self, connection: LmsConnection, deployment: LtiDeployment, link: LtiCourseLink
    ) -> None:
        line_item = LtiLineItem.objects.create(
            link=link,
            lineitem_id=f"https://{PLATFORM_HOST}/ags/lineitems/li-8",
            label="Quiz",
            score_maximum=Decimal("10.00"),
        )
        adapter = self._adapter(connection, httpx.MockTransport(lambda r: httpx.Response(500)))
        with pytest.raises(LMSProviderError):
            adapter.update_grade(
                "other-ctx", f"{lti.LINEITEM_KEY_PREFIX}{line_item.pk}", "u1", Decimal("1")
            )

    def test_update_grade_malformed_key(
        self, connection: LmsConnection, deployment: LtiDeployment
    ) -> None:
        adapter = self._adapter(connection, httpx.MockTransport(lambda r: httpx.Response(500)))
        with pytest.raises(LMSProviderError):
            adapter.update_grade("ctx-1", "not-a-key", "u1", Decimal("1"))

    def test_submissions_unsupported(
        self, connection: LmsConnection, deployment: LtiDeployment, link: LtiCourseLink
    ) -> None:
        adapter = self._adapter(connection, httpx.MockTransport(lambda r: httpx.Response(500)))
        with pytest.raises(LMSProviderError):
            adapter.list_submissions("ctx-1", "a1")
        with pytest.raises(LMSProviderError):
            adapter.get_file("ctx-1", "f1")
