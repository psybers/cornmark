"""LTI 1.3 HTTP endpoint tests (ADR 0096).

Covers the public JWKS endpoint, OIDC login initiation, launch token
dispatch (resource link + deep linking), the picker backend, and the
authenticated lineitem-creation endpoint.
"""

import socket
import time
from collections.abc import Iterator
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.core import signing
from django.test import Client, override_settings

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember, CourseObserverGrant
from apps.lms import lti
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    LtiCourseLink,
    LtiDeployment,
    LtiLineItem,
    Student,
)

PUBLIC_IP = "93.184.216.34"
PLATFORM_ISSUER = "https://lms.platform.test"
PLATFORM_HOST = "lms.platform.test"
TOOL_ISSUER = "https://cornmark.test"


def _keypair() -> tuple[bytes, bytes]:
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

pytestmark = pytest.mark.django_db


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
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def student(db: None) -> User:
    return User.objects.create_user(email="student@example.com", password="pw")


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
def course(db: None, owner: User) -> Course:
    course = Course.objects.create(name="Bio 101")
    CourseMember.objects.create(course=course, user=owner, role=CourseMember.Role.INSTRUCTOR)
    return course


@pytest.fixture
def link(db: None, deployment: LtiDeployment, course: Course) -> LtiCourseLink:
    return LtiCourseLink.objects.create(
        course=course,
        deployment=deployment,
        context_id="ctx-1",
        context_title="Biology 101",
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
    return jwt.encode(payload, PLATFORM_PRIVATE, algorithm="RS256", headers={"kid": "pk"})


def _launch_claims(**overrides: Any) -> dict[str, Any]:
    claims = {
        lti.MESSAGE_TYPE: "LtiResourceLinkRequest",
        lti.VERSION: "1.3.0",
        lti.DEPLOYMENT_ID: "dep-1",
        lti.CONTEXT: {"id": "ctx-1", "title": "Biology 101", "label": "BIO101"},
        lti.NRPS_MEMBERS: {"context_membership_url": f"https://{PLATFORM_HOST}/nrps/members"},
        lti.AGS_ENDPOINT: {"lineitems": f"https://{PLATFORM_HOST}/ags/lineitems"},
        lti.ROLES: ["http://purl.imsglobal.org/vocab/lis/v2/membership#Learner"],
        "email": "student@example.com",
    }
    claims.update(overrides)
    return claims


def _oidc_cookie_and_state(client: Client, deployment: LtiDeployment) -> tuple[str, str, str]:
    """Drive /lti/login/ and return (cookie, state, nonce) params."""
    response = client.get(
        "/api/v1/lti/login/",
        {
            "iss": PLATFORM_ISSUER,
            "client_id": "platform-client",
            "lti_deployment_id": "dep-1",
            "target_link_uri": "https://cornmark.test/lti/launch",
            "login_hint": "student@example.com",
        },
    )
    assert response.status_code == 302
    assert response["Location"].startswith(deployment.auth_login_url)
    from urllib.parse import parse_qs, urlparse

    query = parse_qs(urlparse(response["Location"]).query)
    state = query["state"][0]
    nonce = query["nonce"][0]
    morsel = client.cookies.get("cornmark_lti_oidc")
    assert morsel is not None
    return morsel.value, state, nonce


def _post_launch(client: Client, id_token: str, state: str) -> Any:
    return client.post(
        "/api/v1/lti/launch/",
        {"id_token": id_token, "state": state},
        content_type="application/json",
    )


class TestJwks:
    def test_jwks_public(self, client: Client) -> None:
        response = client.get("/api/v1/lti/jwks.json")
        assert response.status_code == 200
        body = response.json()
        assert body["keys"][0]["kid"] == "test-kid"
        assert "d" not in body["keys"][0]


class TestLogin:
    def test_redirects_to_platform(self, client: Client, deployment: LtiDeployment) -> None:
        response = client.get(
            "/api/v1/lti/login/",
            {
                "iss": PLATFORM_ISSUER,
                "client_id": "platform-client",
                "lti_deployment_id": "dep-1",
                "target_link_uri": "https://cornmark.test/launch",
            },
        )
        assert response.status_code == 302
        location = response["Location"]
        assert location.startswith(f"https://{PLATFORM_HOST}/auth?")
        assert "response_type=id_token" in location
        assert "prompt=none" in location
        assert client.cookies.get("cornmark_lti_oidc")

    def test_post_initiation(self, client: Client, deployment: LtiDeployment) -> None:
        # LTI 1.3 allows the platform to send login initiation as a
        # form-encoded POST (Canvas does); it must not hit CSRF.
        response = client.post(
            "/api/v1/lti/login/",
            {
                "iss": PLATFORM_ISSUER,
                "client_id": "platform-client",
                "lti_deployment_id": "dep-1",
                "target_link_uri": "https://cornmark.test/launch",
                "login_hint": "student@example.com",
            },
        )
        assert response.status_code == 302
        assert response["Location"].startswith(deployment.auth_login_url)
        assert client.cookies.get("cornmark_lti_oidc")

    def test_message_hint_echoed(self, client: Client, deployment: LtiDeployment) -> None:
        # LTI 1.3: the tool MUST return lti_message_hint unaltered in the
        # authentication request; Canvas rejects the launch without it.
        hint = "eyJhbGciOiJIUzI1NiJ9.opaque-hint"
        response = client.post(
            "/api/v1/lti/login/",
            {
                "iss": PLATFORM_ISSUER,
                "client_id": "platform-client",
                "lti_deployment_id": "dep-1",
                "target_link_uri": "https://cornmark.test/launch",
                "login_hint": "student@example.com",
                "lti_message_hint": hint,
            },
        )
        assert response.status_code == 302
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(response["Location"]).query)
        assert query["lti_message_hint"] == [hint]

    def test_unknown_deployment(self, client: Client) -> None:
        response = client.get(
            "/api/v1/lti/login/",
            {
                "iss": "https://unknown.test",
                "client_id": "x",
                "target_link_uri": "https://cornmark.test/launch",
            },
        )
        assert response.status_code == 404

    def test_missing_params(self, client: Client) -> None:
        response = client.get("/api/v1/lti/login/", {})
        assert response.status_code == 400


class TestLaunch:
    def test_resource_link_binds_and_redirects(
        self,
        client: Client,
        deployment: LtiDeployment,
        course: Course,
        student: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # First bind via the deep-link custom claim also enqueues the
        # standard sync jobs (ADR 0097); stub dispatch so eager Celery
        # does not call the platform.
        monkeypatch.setattr("apps.jobs.services._publish", lambda job_id: None)
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        # Deep-linked launches echo the CornMark course id in `custom`;
        # it is honored only when the launching user instructs the course.
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                email="instructor@example.com",
                **{lti.CUSTOM: {lti.CUSTOM_COURSE_KEY: str(course.pk)}},
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assert response["Location"] == f"/courses/{course.pk}"
        link = LtiCourseLink.objects.get(deployment=deployment, context_id="ctx-1")
        assert link.course_id == course.pk
        assert link.nrps_members_url.endswith("/nrps/members")
        # The course's sync anchor points at the deployment connection.
        course.refresh_from_db()
        assert course.lms_connection_id == deployment.connection_id
        assert course.external_course_id == "ctx-1"
        from apps.jobs.models import Job

        assert set(Job.objects.filter(course=course).values_list("kind", flat=True)) == {
            "lms.course_metadata",
            "lms.roster_sync",
        }
        # Student is NOT made a staff member by a learner launch.
        assert not CourseMember.objects.filter(course=course, user=student).exists()

    def test_resource_link_existing_link_reuses_course(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        student: User,
    ) -> None:
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(_launch_claims(nonce=nonce))
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assert f"/courses/{link.course_id}" in response["Location"]

    def _learner_enrollment(
        self, deployment: LtiDeployment, course: Course, student: User
    ) -> Enrollment:
        roster_student = Student.objects.create(
            connection=deployment.connection,
            provider_user_id="stu-1",
            name="Roster Student",
        )
        enrollment = Enrollment.objects.create(course=course, student=roster_student)
        approved_learner_link(user=student, enrollment=enrollment)
        return enrollment

    def test_learner_launch_updates_enrollment_section(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        course: Course,
        student: User,
    ) -> None:
        """ADR 0103: a platform-configured ``custom.cornmark_section``
        claim updates the launching learner's roster enrollment."""
        enrollment = self._learner_enrollment(deployment, course, student)
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                **{lti.CUSTOM: {lti.CUSTOM_SECTION_KEY: "Section 9"}},
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        enrollment.refresh_from_db()
        assert enrollment.section == "Section 9"
        assert enrollment.needs_review is True
        assert enrollment.review_changes == [
            {"field": "section", "previous": None, "current": "Section 9"}
        ]

        # A relaunch with the same section does not re-flag review.
        Enrollment.objects.filter(pk=enrollment.pk).update(needs_review=False)
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                **{lti.CUSTOM: {lti.CUSTOM_SECTION_KEY: "Section 9"}},
            )
        )
        _post_launch(client, token, state)
        enrollment.refresh_from_db()
        assert enrollment.needs_review is False

    def test_learner_launch_without_section_claim_preserves_section(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        course: Course,
        student: User,
    ) -> None:
        enrollment = self._learner_enrollment(deployment, course, student)
        Enrollment.objects.filter(pk=enrollment.pk).update(section="Section 4")
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(_launch_claims(nonce=nonce))
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        enrollment.refresh_from_db()
        assert enrollment.section == "Section 4"

    def test_staff_launch_ignores_section_claim(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        course: Course,
        owner: User,
    ) -> None:
        """Instructors have no learner enrollment; the claim is a no-op."""
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                email="instructor@example.com",
                **{
                    lti.ROLES: ["http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"],
                    lti.CUSTOM: {lti.CUSTOM_SECTION_KEY: "Section 1"},
                },
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assert not Enrollment.objects.filter(course=course, section="Section 1").exists()

    def test_unlinked_context_instructor_auto_provisions(
        self,
        client: Client,
        deployment: LtiDeployment,
        owner: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # ADR 0097: instructor launches into unlinked contexts create the
        # course, link, membership, and first-bind sync jobs.
        monkeypatch.setattr("apps.jobs.services._publish", lambda job_id: None)
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                **{
                    lti.CONTEXT: {"id": "ctx-new", "title": "New", "label": "NEW101"},
                    lti.ROLES: ["http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"],
                    "email": "instructor@example.com",
                },
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        course = Course.objects.get(external_course_id="ctx-new")
        assert response["Location"] == f"/courses/{course.pk}"
        assert course.name == "New"
        assert course.lms_connection_id == deployment.connection_id
        assert course.lms_provider == "lti"
        assert course.lms_institution == deployment.connection.base_url
        link = LtiCourseLink.objects.get(deployment=deployment, context_id="ctx-new")
        assert link.course_id == course.pk
        assert CourseMember.objects.filter(
            course=course, user=owner, role=CourseMember.Role.INSTRUCTOR
        ).exists()
        from apps.jobs.models import Job

        assert set(Job.objects.filter(course=course).values_list("kind", flat=True)) == {
            "lms.course_metadata",
            "lms.roster_sync",
        }

    def test_unlinked_context_instructor_reuses_deduped_course(
        self,
        client: Client,
        deployment: LtiDeployment,
        owner: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # A course already carrying the institution-scoped LMS identity is
        # reused rather than duplicated (same dedup as connection sync).
        monkeypatch.setattr("apps.jobs.services._publish", lambda job_id: None)
        existing = Course.objects.create(
            name="Existing",
            lms_connection=deployment.connection,
            external_course_id="ctx-new",
            lms_provider="lti",
            lms_institution=deployment.connection.base_url,
        )
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                **{
                    lti.CONTEXT: {"id": "ctx-new", "title": "Ignored"},
                    lti.ROLES: ["http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"],
                    "email": "instructor@example.com",
                },
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assert response["Location"] == f"/courses/{existing.pk}"
        assert Course.objects.count() == 1
        existing.refresh_from_db()
        assert existing.name == "Existing"

    def test_unlinked_context_ta_gets_404(
        self, client: Client, deployment: LtiDeployment, student: User
    ) -> None:
        # Only instructor-role launches may provision courses (ADR 0097);
        # TA launches into unlinked contexts still fail.
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                **{
                    lti.CONTEXT: {"id": "ctx-new", "title": "New"},
                    lti.ROLES: [
                        "http://purl.imsglobal.org/vocab/lis/v2/membership#TeachingAssistant"
                    ],
                    "email": "student@example.com",
                },
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 404
        assert not Course.objects.filter(external_course_id="ctx-new").exists()

    def test_unlinked_context_learner_404(
        self, client: Client, deployment: LtiDeployment, student: User
    ) -> None:
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                **{lti.CONTEXT: {"id": "ctx-new", "title": "New"}},
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 404

    def test_bad_state_rejected(self, client: Client, deployment: LtiDeployment) -> None:
        _cookie, _state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(_launch_claims(nonce=nonce))
        response = _post_launch(client, token, "forged-state")
        assert response.status_code == 400

    def test_missing_cookie_rejected(self, client: Client, deployment: LtiDeployment) -> None:
        # No login call → no OIDC cookie.
        token = _platform_token(_launch_claims(nonce="nonce-1"))
        response = client.post(
            "/api/v1/lti/launch/",
            {"id_token": token, "state": "anything"},
            content_type="application/json",
        )
        assert response.status_code == 400

    def test_invalid_token_rejected(self, client: Client, deployment: LtiDeployment) -> None:
        _cookie, state, _nonce = _oidc_cookie_and_state(client, deployment)
        response = _post_launch(client, "garbage", state)
        assert response.status_code == 400

    def test_staff_launch_grants_membership(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        owner: User,
    ) -> None:
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                **{
                    lti.ROLES: ["http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"],
                    "email": "instructor@example.com",
                },
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assert CourseMember.objects.filter(
            course=link.course, user=owner, role=CourseMember.Role.INSTRUCTOR
        ).exists()

    def test_custom_claim_denied_for_non_instructor(
        self,
        client: Client,
        deployment: LtiDeployment,
        course: Course,
        student: User,
    ) -> None:
        """A learner (or anyone not instructing the course) cannot bind an
        arbitrary course via the platform-echoed custom claim."""
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                **{lti.CUSTOM: {lti.CUSTOM_COURSE_KEY: str(course.pk)}},
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 400
        assert not LtiCourseLink.objects.filter(deployment=deployment).exists()
        course.refresh_from_db()
        assert course.lms_connection_id is None

    def test_custom_claim_denied_for_unknown_course(
        self, client: Client, deployment: LtiDeployment, owner: User
    ) -> None:
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                email="instructor@example.com",
                **{lti.CUSTOM: {lti.CUSTOM_COURSE_KEY: "999999"}},
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 404

    def test_duplicate_course_binding_rejected(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        owner: User,
    ) -> None:
        """A course already bound to one context cannot bind to another."""
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                email="instructor@example.com",
                **{
                    lti.CONTEXT: {"id": "ctx-2", "title": "Other"},
                    lti.CUSTOM: {lti.CUSTOM_COURSE_KEY: str(link.course_id)},
                },
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 400
        assert b"already linked" in response.content

    def test_deployment_id_mismatch_rejected(
        self, client: Client, deployment: LtiDeployment, link: LtiCourseLink
    ) -> None:
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(_launch_claims(nonce=nonce, **{lti.DEPLOYMENT_ID: "other-dep"}))
        response = _post_launch(client, token, state)
        assert response.status_code == 400

    def test_unverified_email_rejected(
        self, client: Client, deployment: LtiDeployment, link: LtiCourseLink, student: User
    ) -> None:
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(_launch_claims(nonce=nonce, email_verified=False))
        response = _post_launch(client, token, state)
        assert response.status_code == 400

    def test_inactive_user_rejected(
        self, client: Client, deployment: LtiDeployment, link: LtiCourseLink, student: User
    ) -> None:
        student.is_active = False
        student.save(update_fields=["is_active"])
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(_launch_claims(nonce=nonce))
        response = _post_launch(client, token, state)
        assert response.status_code == 400

    def _lineitem_claims(self, link: LtiCourseLink, **overrides: Any) -> dict[str, Any]:
        return {
            lti.LINEITEM_CLAIM: {
                "id": f"https://{PLATFORM_HOST}/ags/lineitems/li-1",
                "label": "Problem Set 1",
            }
        } | overrides

    def test_lineitem_claim_redirects_staff_to_assignment(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        owner: User,
    ) -> None:
        """A launch carrying the placement's AGS lineitem opens the
        matching CornMark assignment's setup page for staff."""
        assignment = Assignment.objects.create(
            course=link.course,
            external_assignment_id="lti-li-9",
            name="Problem Set 1",
            points_possible="10.00",
        )
        LtiLineItem.objects.create(
            link=link,
            assignment=assignment,
            lineitem_id=f"https://{PLATFORM_HOST}/ags/lineitems/li-1",
            label="Problem Set 1",
            score_maximum="10.00",
        )
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                email="instructor@example.com",
                **{
                    lti.ROLES: ["http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"],
                    **self._lineitem_claims(link),
                },
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assert response["Location"] == (
            f"/courses/{link.course_id}/assignments/{assignment.pk}/setup"
        )

    def test_lineitem_claim_resolves_via_external_id(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        owner: User,
    ) -> None:
        """When the LtiLineItem.assignment back-link is unset (sync has
        not run yet), the lti-li-<pk> external id still resolves."""
        line_item = LtiLineItem.objects.create(
            link=link,
            lineitem_id=f"https://{PLATFORM_HOST}/ags/lineitems/li-1",
            label="Problem Set 1",
            score_maximum="10.00",
        )
        assignment = Assignment.objects.create(
            course=link.course,
            external_assignment_id=f"lti-li-{line_item.pk}",
            name="Problem Set 1",
            points_possible="10.00",
        )
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                email="instructor@example.com",
                **{
                    lti.ROLES: ["http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"],
                    **self._lineitem_claims(link),
                },
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assert response["Location"].endswith(f"/assignments/{assignment.pk}/setup")

    def test_lineitem_claim_learner_gets_content_page(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        student: User,
    ) -> None:
        """Learner launches resolve to the bound content's take-it page."""
        from apps.quizzes.models import Quiz

        assignment = Assignment.objects.create(
            course=link.course,
            external_assignment_id="lti-li-9",
            name="Quiz 1",
            points_possible="10.00",
        )
        quiz = Quiz.objects.create(course=link.course, assignment=assignment)
        LtiLineItem.objects.create(
            link=link,
            assignment=assignment,
            lineitem_id=f"https://{PLATFORM_HOST}/ags/lineitems/li-1",
            label="Quiz 1",
            score_maximum="10.00",
        )
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(_launch_claims(nonce=nonce, **self._lineitem_claims(link)))
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assert response["Location"] == (f"/learner/courses/{link.course_id}/quizzes/{quiz.pk}")

    def test_mentor_launch_with_observer_grant_lands_on_observer_selection(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
    ) -> None:
        observer = User.objects.create_user(email="observer@example.com", password="pw")
        CourseObserverGrant.objects.create(
            course=link.course,
            user=observer,
            source=CourseObserverGrant.Source.PROVIDER,
            observe_all=True,
            provider_user_id="lti-observer-1",
        )
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                email="observer@example.com",
                **{lti.ROLES: ["http://purl.imsglobal.org/vocab/lis/v2/membership#Mentor"]},
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assert response["Location"] == f"/observer/courses/{link.course_id}"

    def test_lineitem_claim_learner_pdf_assignment_uses_assignment_namespace(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        student: User,
    ) -> None:
        from apps.pdfassignments import services as pdf_services

        assignment = Assignment.objects.create(
            course=link.course,
            external_assignment_id="lti-li-pdf",
            name="Problem Set PDF",
            points_possible="10.00",
        )
        pdf = pdf_services.create_pdf_assignment(course=link.course, assignment=assignment)
        LtiLineItem.objects.create(
            link=link,
            assignment=assignment,
            lineitem_id=f"https://{PLATFORM_HOST}/ags/lineitems/li-1",
            label="Problem Set PDF",
            score_maximum="10.00",
        )
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(_launch_claims(nonce=nonce, **self._lineitem_claims(link)))
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assert response["Location"] == (f"/learner/courses/{link.course_id}/assignments/{pdf.pk}")

    def test_lineitem_claim_unmatched_falls_back_to_course(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        owner: User,
    ) -> None:
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                email="instructor@example.com",
                **{
                    lti.ROLES: ["http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"],
                    lti.LINEITEM_CLAIM: {
                        "id": f"https://{PLATFORM_HOST}/ags/lineitems/unknown",
                    },
                },
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assert response["Location"] == f"/courses/{link.course_id}"

    def test_lineitem_claim_ta_gets_course_page(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
    ) -> None:
        """TAs land on the course overview — the assignment setup page
        is instructor-only."""
        ta = User.objects.create_user(email="ta@example.com", password="pw")
        assignment = Assignment.objects.create(
            course=link.course,
            external_assignment_id="lti-li-9",
            name="Problem Set 1",
            points_possible="10.00",
        )
        LtiLineItem.objects.create(
            link=link,
            assignment=assignment,
            lineitem_id=f"https://{PLATFORM_HOST}/ags/lineitems/li-1",
            label="Problem Set 1",
            score_maximum="10.00",
        )
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                email="ta@example.com",
                **{
                    lti.ROLES: [
                        "http://purl.imsglobal.org/vocab/lis/v2/membership#TeachingAssistant"
                    ],
                    **self._lineitem_claims(link),
                },
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assert response["Location"] == f"/courses/{link.course_id}"
        assert CourseMember.objects.filter(
            course=link.course, user=ta, role=CourseMember.Role.TA
        ).exists()

    def test_lineitem_claim_membership_decides_staff(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        owner: User,
    ) -> None:
        """A CornMark instructor launching with a learner role claim
        still lands on the setup page — membership, not the platform
        role, picks the surface."""
        assignment = Assignment.objects.create(
            course=link.course,
            external_assignment_id="lti-li-9",
            name="Problem Set 1",
            points_possible="10.00",
        )
        LtiLineItem.objects.create(
            link=link,
            assignment=assignment,
            lineitem_id=f"https://{PLATFORM_HOST}/ags/lineitems/li-1",
            label="Problem Set 1",
            score_maximum="10.00",
        )
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                email="instructor@example.com",
                **self._lineitem_claims(link),
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assert response["Location"].endswith(f"/assignments/{assignment.pk}/setup")

    def test_lineitem_claim_http_upgrades_to_stored_https(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        owner: User,
    ) -> None:
        """An http:// lineitem id on the issuer host normalizes to the
        https value stored by sync."""
        assignment = Assignment.objects.create(
            course=link.course,
            external_assignment_id="lti-li-9",
            name="Problem Set 1",
            points_possible="10.00",
        )
        LtiLineItem.objects.create(
            link=link,
            assignment=assignment,
            lineitem_id=f"https://{PLATFORM_HOST}/ags/lineitems/li-1",
            label="Problem Set 1",
            score_maximum="10.00",
        )
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                email="instructor@example.com",
                **{
                    lti.ROLES: ["http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"],
                    lti.LINEITEM_CLAIM: {
                        "id": f"http://{PLATFORM_HOST}/ags/lineitems/li-1",
                    },
                },
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assert response["Location"].endswith(f"/assignments/{assignment.pk}/setup")

    def test_lineitem_claim_malformed_falls_back(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        owner: User,
    ) -> None:
        for bad_claim in ("not-a-dict", {"id": 123}, {"id": ""}, {"no_id": "x"}):
            # Each launch burns the single-use OIDC state cookie.
            _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
            token = _platform_token(
                _launch_claims(
                    nonce=nonce,
                    email="instructor@example.com",
                    **{
                        lti.ROLES: ["http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"],
                        lti.LINEITEM_CLAIM: bad_claim,
                    },
                )
            )
            response = _post_launch(client, token, state)
            assert response.status_code == 302
            assert response["Location"] == f"/courses/{link.course_id}"


class TestDeepLinking:
    def _dl_claims(self, **overrides: Any) -> dict[str, Any]:
        claims = _launch_claims(
            **{
                lti.MESSAGE_TYPE: "LtiDeepLinkingRequest",
                lti.DL_SETTINGS: {
                    "deep_link_return_url": "https://lms.platform.test/dl/return",
                    "data": "picker-data",
                },
                "email": "instructor@example.com",
                lti.ROLES: ["http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"],
            }
        )
        claims.update(overrides)
        return claims

    def test_deep_link_redirects_to_picker(
        self, client: Client, deployment: LtiDeployment, course: Course, owner: User
    ) -> None:
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(self._dl_claims(nonce=nonce))
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assert response["Location"].startswith("/lti/deep-link?state=")

    def test_picker_lists_courses(
        self, client: Client, deployment: LtiDeployment, course: Course, owner: User
    ) -> None:
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(self._dl_claims(nonce=nonce))
        launch = _post_launch(client, token, state)
        picker_state = launch["Location"].split("state=", 1)[1]
        response = client.get(f"/api/v1/lti/deep-link/courses/?state={picker_state}")
        assert response.status_code == 200
        body = response.json()
        assert [c["name"] for c in body["courses"]] == ["Bio 101"]
        assert body["context"]["title"] == "Biology 101"

    def test_picker_rejects_bad_state(self, client: Client) -> None:
        response = client.get("/api/v1/lti/deep-link/courses/?state=forged")
        assert response.status_code == 400

    def test_complete_returns_signed_response(
        self, client: Client, deployment: LtiDeployment, course: Course, owner: User
    ) -> None:
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(self._dl_claims(nonce=nonce))
        launch = _post_launch(client, token, state)
        picker_state = launch["Location"].split("state=", 1)[1]
        csrf = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
        response = client.post(
            "/api/v1/lti/deep-link/complete/",
            {"state": picker_state, "course_id": course.pk},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["return_url"] == "https://lms.platform.test/dl/return"
        # Decode (not verify — signature check is covered in test_lti)
        # the response JWT and confirm the content item echoes the course.
        claims = jwt.decode(body["jwt"], options={"verify_signature": False})
        items = claims[lti.DL_CONTENT_ITEMS]
        assert items[0]["custom"][lti.CUSTOM_COURSE_KEY] == str(course.pk)
        assert claims[lti.MESSAGE_TYPE] == "LtiDeepLinkingResponse"
        # Canvas resolves the tool client from the JWT iss claim
        # (DeveloperKey.find_cached(iss)); sub/azp carry the same
        # client_id for platforms that read them instead. The tool
        # issuer URL in iss produces "Client not found".
        assert claims["iss"] == deployment.client_id
        assert claims["sub"] == deployment.client_id
        assert claims["azp"] == deployment.client_id

    def test_complete_rejects_non_instructor_course(
        self,
        client: Client,
        deployment: LtiDeployment,
        course: Course,
        owner: User,
        student: User,
    ) -> None:
        # Student has no instructor membership; build picker state as if
        # a student somehow launched deep linking.
        picker_state = signing.dumps(
            {
                "d": deployment.pk,
                "u": student.pk,
                "r": "https://lms.platform.test/dl/return",
                "a": "",
                "t": "https://cornmark.test/launch",
                "ct": "",
                "cl": "",
            },
            salt="cornmark-lti-dl-state",
            compress=True,
        )
        csrf = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
        response = client.post(
            "/api/v1/lti/deep-link/complete/",
            {"state": picker_state, "course_id": course.pk},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        assert response.status_code == 403

    def test_linked_context_serves_assignment_picker(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        course: Course,
        owner: User,
    ) -> None:
        """An already-linked context redirects to the picker, which
        resolves the bound course and serves the assignment step."""
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(self._dl_claims(nonce=nonce))
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assert response["Location"].startswith("/lti/deep-link?state=")
        picker_state = response["Location"].split("state=", 1)[1]
        courses = client.get(f"/api/v1/lti/deep-link/courses/?state={picker_state}")
        assert courses.status_code == 200
        assert courses.json()["mode"] == "assignment"
        assert courses.json()["course"]["id"] == course.pk

    def test_assignment_picker_lists_unlinked_only(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        course: Course,
        owner: User,
    ) -> None:
        linked = Assignment.objects.create(
            course=course,
            external_assignment_id="lti-li-1",
            name="Linked A1",
            points_possible="10.00",
        )
        unlinked = Assignment.objects.create(
            course=course,
            external_assignment_id="cm-local-abc",
            name="Draft A2",
            points_possible="20.00",
            lms_linked=False,
        )
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(self._dl_claims(nonce=nonce))
        launch = _post_launch(client, token, state)
        picker_state = launch["Location"].split("state=", 1)[1]
        response = client.get(f"/api/v1/lti/deep-link/assignments/?state={picker_state}")
        assert response.status_code == 200
        body = response.json()
        assert [a["id"] for a in body["assignments"]] == [unlinked.pk]
        assert body["assignments"][0]["name"] == "Draft A2"
        assert linked.pk not in [a["id"] for a in body["assignments"]]

    def test_assignment_picker_rejects_unbound_context(
        self, client: Client, deployment: LtiDeployment, course: Course, owner: User
    ) -> None:
        """Without an LtiCourseLink the assignments endpoint 404s."""
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(self._dl_claims(nonce=nonce))
        launch = _post_launch(client, token, state)
        picker_state = launch["Location"].split("state=", 1)[1]
        response = client.get(f"/api/v1/lti/deep-link/assignments/?state={picker_state}")
        assert response.status_code == 404

    def test_complete_assignment_returns_lineitem(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        course: Course,
        owner: User,
    ) -> None:
        assignment = Assignment.objects.create(
            course=course,
            external_assignment_id="cm-local-abc",
            name="Draft A2",
            points_possible="20.00",
            lms_linked=False,
        )
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        claims = self._dl_claims(
            nonce=nonce,
            **{
                lti.DL_SETTINGS: {
                    "deep_link_return_url": "https://lms.platform.test/dl/return",
                    "accept_lineitem": True,
                }
            },
        )
        token = _platform_token(claims)
        launch = _post_launch(client, token, state)
        picker_state = launch["Location"].split("state=", 1)[1]
        csrf = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
        response = client.post(
            "/api/v1/lti/deep-link/complete/",
            {"state": picker_state, "assignment_id": assignment.pk},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        assert response.status_code == 200
        claims = jwt.decode(response.json()["jwt"], options={"verify_signature": False})
        item = claims[lti.DL_CONTENT_ITEMS][0]
        assert item["custom"][lti.CUSTOM_COURSE_KEY] == str(course.pk)
        assert item["custom"][lti.CUSTOM_ASSIGNMENT_KEY] == str(assignment.pk)
        assert item["lineItem"]["label"] == "Draft A2"
        assert item["lineItem"]["scoreMaximum"] == 20.0
        assert item["lineItem"]["resourceId"] == f"cornmark-assignment-{assignment.pk}"

    def test_complete_new_assignment_creates_unlinked(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        course: Course,
        owner: User,
    ) -> None:
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(self._dl_claims(nonce=nonce))
        launch = _post_launch(client, token, state)
        picker_state = launch["Location"].split("state=", 1)[1]
        csrf = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
        response = client.post(
            "/api/v1/lti/deep-link/complete/",
            {
                "state": picker_state,
                "new_assignment": {"name": "New Quiz", "points_possible": "15"},
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        assert response.status_code == 200
        assignment = Assignment.objects.get(course=course, lms_linked=False)
        assert assignment.name == "New Quiz"
        assert assignment.external_assignment_id.startswith("cm-local-")
        claims = jwt.decode(response.json()["jwt"], options={"verify_signature": False})
        item = claims[lti.DL_CONTENT_ITEMS][0]
        assert item["custom"][lti.CUSTOM_ASSIGNMENT_KEY] == str(assignment.pk)

    def test_launch_binds_custom_assignment_to_lineitem(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        course: Course,
        owner: User,
    ) -> None:
        assignment = Assignment.objects.create(
            course=course,
            external_assignment_id="cm-local-abc",
            name="Draft A2",
            points_possible="20.00",
            lms_linked=False,
        )
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                email="instructor@example.com",
                **{
                    lti.ROLES: ["http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"],
                    lti.CUSTOM: {
                        lti.CUSTOM_COURSE_KEY: str(course.pk),
                        lti.CUSTOM_ASSIGNMENT_KEY: str(assignment.pk),
                    },
                    lti.AGS_ENDPOINT: {
                        "lineitems": f"https://{PLATFORM_HOST}/ags/lineitems",
                        "lineitem": f"https://{PLATFORM_HOST}/ags/lineitems/li-9",
                    },
                },
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assignment.refresh_from_db()
        assert assignment.lms_linked is True
        assert assignment.external_assignment_id.startswith("lti-li-")
        line_item = LtiLineItem.objects.get()
        assert line_item.assignment_id == assignment.pk
        assert response["Location"].endswith(f"/assignments/{assignment.pk}/setup")

    def test_launch_bind_rejects_non_instructor_claim(
        self,
        client: Client,
        deployment: LtiDeployment,
        link: LtiCourseLink,
        course: Course,
        owner: User,
        student: User,
    ) -> None:
        """A learner echoing the deep-link custom claims is rejected by the
        course-claim instructor check before any binding can happen."""
        assignment = Assignment.objects.create(
            course=course,
            external_assignment_id="cm-local-abc",
            name="Draft A2",
            points_possible="20.00",
            lms_linked=False,
        )
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(
            _launch_claims(
                nonce=nonce,
                email="student@example.com",
                **{
                    lti.CUSTOM: {
                        lti.CUSTOM_COURSE_KEY: str(course.pk),
                        lti.CUSTOM_ASSIGNMENT_KEY: str(assignment.pk),
                    },
                    lti.AGS_ENDPOINT: {
                        "lineitems": f"https://{PLATFORM_HOST}/ags/lineitems",
                        "lineitem": f"https://{PLATFORM_HOST}/ags/lineitems/li-9",
                    },
                },
            )
        )
        response = _post_launch(client, token, state)
        assert response.status_code == 400
        assignment.refresh_from_db()
        assert assignment.lms_linked is False
        assert not LtiLineItem.objects.exists()

    def test_linked_context_non_instructor_gets_picker(
        self, client: Client, deployment: LtiDeployment, course: Course, owner: User
    ) -> None:
        """A user who does not instruct the linked course still gets the
        course picker (they may instruct other CornMark courses)."""
        other = Course.objects.create(name="Chem 202")
        LtiCourseLink.objects.create(
            course=other,
            deployment=deployment,
            context_id="ctx-1",
            context_title="Chemistry",
            nrps_members_url=f"https://{PLATFORM_HOST}/nrps/members",
            ags_lineitems_url=f"https://{PLATFORM_HOST}/ags/lineitems",
        )
        _cookie, state, nonce = _oidc_cookie_and_state(client, deployment)
        token = _platform_token(self._dl_claims(nonce=nonce))
        response = _post_launch(client, token, state)
        assert response.status_code == 302
        assert response["Location"].startswith("/lti/deep-link?state=")


class TestLineItemCreate:
    def test_requires_auth(self, client: Client, link: LtiCourseLink) -> None:
        response = client.post(
            f"/api/v1/courses/{link.course_id}/lti/lineitems/",
            {"name": "A1", "points_possible": "10"},
            content_type="application/json",
        )
        assert response.status_code in (401, 403)

    def test_creates_lineitem_and_assignment(
        self,
        client: Client,
        owner: User,
        link: LtiCourseLink,
        deployment: LtiDeployment,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Mock the platform token + lineitem endpoints.
        import apps.lms.lti as lti_mod

        def fake_request(method: str, url: str, **kwargs: Any) -> httpx.Response:
            def handler(request: httpx.Request) -> httpx.Response:
                if request.url.path == "/token":
                    return httpx.Response(200, json={"access_token": "svc", "expires_in": 3600})
                if request.url.path == "/ags/lineitems":
                    return httpx.Response(
                        200,
                        json={"id": f"https://{PLATFORM_HOST}/ags/lineitems/li-1"},
                    )
                return httpx.Response(404)

            # The real _platform_request consumes `token`/`transport`
            # itself; the mock only needs standard request kwargs.
            request_kwargs = {k: v for k, v in kwargs.items() if k not in ("token", "transport")}
            return httpx.Client(transport=httpx.MockTransport(handler)).request(
                method, url, **request_kwargs
            )

        monkeypatch.setattr(lti_mod, "_platform_request", fake_request)
        client.force_login(owner)
        csrf = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
        response = client.post(
            f"/api/v1/courses/{link.course_id}/lti/lineitems/",
            {"name": "Problem Set 1", "points_possible": "25.00"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        assert response.status_code == 201, response.content
        body = response.json()
        assert body["external_assignment_id"].startswith("lti-li-")
        line_item = LtiLineItem.objects.get()
        assert line_item.lineitem_id.endswith("/li-1")
        assert line_item.assignment_id is not None

    def test_rejects_non_finite_points(
        self, client: Client, owner: User, link: LtiCourseLink
    ) -> None:
        client.force_login(owner)
        csrf = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
        for bad in ("NaN", "Infinity", "-5", "0"):
            response = client.post(
                f"/api/v1/courses/{link.course_id}/lti/lineitems/",
                {"name": "A1", "points_possible": bad},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf,
            )
            assert response.status_code == 400, bad
        assert not LtiLineItem.objects.exists()

    def test_rejects_unlinked_course(self, client: Client, owner: User, course: Course) -> None:
        client.force_login(owner)
        csrf = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
        response = client.post(
            f"/api/v1/courses/{course.pk}/lti/lineitems/",
            {"name": "A1", "points_possible": "10"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        assert response.status_code == 400


class TestLocalAssignmentCreate:
    """POST /api/v1/courses/<id>/assignments/local/ (ADR 0101)."""

    def test_requires_auth(self, client: Client, link: LtiCourseLink) -> None:
        response = client.post(
            f"/api/v1/courses/{link.course_id}/assignments/local/",
            {"name": "A1", "points_possible": "10"},
            content_type="application/json",
        )
        assert response.status_code in (401, 403)

    def test_creates_unlinked_assignment(
        self, client: Client, owner: User, link: LtiCourseLink
    ) -> None:
        client.force_login(owner)
        csrf = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
        response = client.post(
            f"/api/v1/courses/{link.course_id}/assignments/local/",
            {"name": "CornMark Quiz", "points_possible": "20.00"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        assert response.status_code == 201, response.content
        body = response.json()
        assert body["lms_linked"] is False
        assert body["external_assignment_id"].startswith("cm-local-")
        assignment = Assignment.objects.get(pk=body["id"])
        assert assignment.lms_linked is False

    def test_rejects_non_lti_course(
        self, client: Client, owner: User, course: Course, connection: LmsConnection
    ) -> None:
        # A course designated to a credentialed LMS connection (no LTI
        # link) must link a real provider assignment; unlinked rows are
        # for LTI-linked or fully disconnected courses (ADR 0109).
        course.lms_connection = connection
        course.save(update_fields=["lms_connection"])
        client.force_login(owner)
        csrf = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
        response = client.post(
            f"/api/v1/courses/{course.pk}/assignments/local/",
            {"name": "A1", "points_possible": "10"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        assert response.status_code == 400
        assert not Assignment.objects.filter(course=course).exists()

    def test_creates_unlinked_assignment_on_disconnected_course(
        self, client: Client, owner: User, course: Course
    ) -> None:
        # The bare ``course`` fixture has no lms_connection and no LTI
        # link — a fully disconnected course (ADR 0109).
        client.force_login(owner)
        csrf = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
        response = client.post(
            f"/api/v1/courses/{course.pk}/assignments/local/",
            {"name": "A1", "points_possible": "10"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        assert response.status_code == 201, response.content
        assert response.json()["lms_linked"] is False

    def test_rejects_invalid_points(self, client: Client, owner: User, link: LtiCourseLink) -> None:
        client.force_login(owner)
        csrf = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
        for bad in ("NaN", "0", "-5", "abc"):
            response = client.post(
                f"/api/v1/courses/{link.course_id}/assignments/local/",
                {"name": "A1", "points_possible": bad},
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf,
            )
            assert response.status_code == 400, bad

    def test_denies_non_instructor(
        self, client: Client, student: User, link: LtiCourseLink
    ) -> None:
        CourseMember.objects.create(course=link.course, user=student, role=CourseMember.Role.TA)
        client.force_login(student)
        csrf = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
        response = client.post(
            f"/api/v1/courses/{link.course_id}/assignments/local/",
            {"name": "A1", "points_possible": "10"},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        assert response.status_code == 403


class TestDeepLinkFrameOptions:
    """The LTI deep-link picker must be frameable by the platform."""

    def test_deep_link_page_has_no_xfo(self, client: Client, tmp_path: Any) -> None:
        (tmp_path / "index.html").write_text("<html></html>")
        with override_settings(FRONTEND_DIST_DIR=tmp_path):
            response = client.get("/lti/deep-link")
        assert response.status_code == 200
        assert "X-Frame-Options" not in response.headers

    def test_other_spa_routes_keep_deny(self, client: Client, tmp_path: Any) -> None:
        (tmp_path / "index.html").write_text("<html></html>")
        with override_settings(FRONTEND_DIST_DIR=tmp_path):
            response = client.get("/courses")
        assert response.status_code == 200
        assert response.headers["X-Frame-Options"] == "DENY"
