"""LTI 1.3 tool HTTP endpoints (ADR 0096).

These are *platform-facing* routes — the LMS platform, not a CornMark
session, is the caller. They are intentionally unauthenticated: launch
JWTs are the authorization, and deep-link picker state is a signed,
expiring token (same capability pattern as the OAuth callback).

Routes (mounted under ``/api/v1/lti/``):

- ``jwks.json`` — the tool's public JWKS for platform registration.
- ``login/`` — OIDC third-party login initiation (GET or POST); redirects to the
  platform auth endpoint.
- ``launch/`` — ``id_token`` validation + dispatch (resource link or
  deep-linking request).
- ``deep-link/courses/`` + ``deep-link/complete/`` — the picker backend:
  list the launching instructor's CornMark courses and return a signed
  ``DeepLinkingResponse`` auto-submit form.
- ``courses/<id>/lti/lineitems/`` — authenticated instructor endpoint
  that creates an AGS lineitem + CornMark assignment for grade
  passback.
"""

import contextlib
import logging
import secrets
from decimal import Decimal, InvalidOperation
from typing import Any, cast
from urllib.parse import urlparse

from django.contrib.auth import login as auth_login
from django.core import signing
from django.db import IntegrityError, transaction
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views import View
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember, CourseObserverGrant
from apps.courses.services import learner_enrollment_for
from apps.lms import lti
from apps.lms.adapter import LMSError, LMSProviderError, ensure_point_precision
from apps.lms.models import (
    Assignment,
    LmsConnection,
    LtiCourseLink,
    LtiDeployment,
    LtiLineItem,
)
from apps.lms.roster_review import review_change, update_enrollment_review_state

_OIDC_STATE_SALT = "cornmark-lti-oidc-state"
_OIDC_STATE_MAX_AGE = 600
_DL_STATE_SALT = "cornmark-lti-dl-state"
_DL_STATE_MAX_AGE = 3600
_OIDC_COOKIE = "cornmark_lti_oidc"
_MODEL_BACKEND = "django.contrib.auth.backends.ModelBackend"

logger = logging.getLogger(__name__)


def _error_page(message: str, status: int = 400) -> HttpResponse:
    html = render_to_string("lms/lti_error.html", {"message": message})
    response = HttpResponse(html, status=status, content_type="text/html")
    # These pages only render inside the platform's iframe (launch POST
    # responses), so they must be frameable like the picker.
    response.xframe_options_exempt = True
    return response


def _find_deployment(*, issuer: str, client_id: str, deployment_id: str) -> LtiDeployment | None:
    qs = LtiDeployment.objects.filter(
        issuer=issuer, client_id=client_id, status=LtiDeployment.Status.ACTIVE
    )
    qs = qs.filter(deployment_id=deployment_id)
    return qs.first()


class LtiJwksView(View):
    """Public JWKS for platform tool registration."""

    def get(self, request: Any) -> JsonResponse | HttpResponse:
        try:
            return JsonResponse(lti.tool_jwks())
        except LMSError as exc:
            return _error_page(str(exc), status=503)


class LtiLoginView(APIView):
    """OIDC third-party login initiation.

    Platforms may send the initiation as GET (query params) or POST
    (form-encoded body) — both are spec-legal and Canvas uses POST in
    some flows. APIView is CSRF-exempt like the launch endpoint: the
    platform POSTs cross-site with no token, and the signed state
    cookie + nonce provide the binding instead.
    """

    authentication_classes = ()
    permission_classes = (AllowAny,)

    def get(self, request: Request) -> HttpResponse:
        return self._initiate(request)

    def post(self, request: Request) -> HttpResponse:
        return self._initiate(request)

    def _initiate(self, request: Request) -> HttpResponse:
        params = request.query_params if request.method == "GET" else request.data
        if isinstance(params, list):
            return _error_page("Malformed LTI login request.")
        issuer = params.get("iss", "")
        client_id = params.get("client_id", "")
        deployment_id = params.get("lti_deployment_id", "")
        target_link_uri = params.get("target_link_uri", "")
        login_hint = params.get("login_hint", "")
        # LTI 1.3 requires echoing lti_message_hint back to the platform
        # unaltered in the authentication request.
        message_hint = params.get("lti_message_hint", "")
        if not issuer or not client_id or not target_link_uri:
            return _error_page("Malformed LTI login request.")
        deployment = _find_deployment(
            issuer=issuer, client_id=client_id, deployment_id=deployment_id
        )
        if deployment is None:
            return _error_page("Unknown LTI deployment.", status=404)
        nonce = secrets.token_urlsafe(24)
        state = secrets.token_urlsafe(24)
        state_value = signing.dumps(
            {"d": deployment.pk, "n": nonce, "s": state, "t": target_link_uri},
            salt=_OIDC_STATE_SALT,
            compress=True,
        )
        from urllib.parse import urlencode

        auth_query = {
            "response_type": "id_token",
            "response_mode": "form_post",
            "scope": "openid",
            "client_id": client_id,
            "redirect_uri": request.build_absolute_uri(reverse("lti-launch")),
            "login_hint": login_hint,
            "state": state,
            "nonce": nonce,
            "prompt": "none",
        }
        if message_hint:
            auth_query["lti_message_hint"] = message_hint
        auth_params = urlencode(auth_query)
        response = HttpResponseRedirect(f"{deployment.auth_login_url}?{auth_params}")
        response.set_cookie(
            _OIDC_COOKIE,
            state_value,
            max_age=_OIDC_STATE_MAX_AGE,
            httponly=True,
            samesite="None",
            secure=request.is_secure(),
        )
        return response


class LtiLaunchView(APIView):
    """Validate the launch ``id_token`` and dispatch by message type."""

    authentication_classes = ()
    permission_classes = (AllowAny,)

    def post(self, request: Request) -> HttpResponse:
        data = cast(dict[str, Any], request.data)
        id_token = data.get("id_token")
        state = data.get("state")
        if not id_token or not state:
            return _error_page("Malformed LTI launch.")
        cookie_value = request.COOKIES.get(_OIDC_COOKIE, "")
        try:
            state_payload = signing.loads(
                cookie_value, salt=_OIDC_STATE_SALT, max_age=_OIDC_STATE_MAX_AGE
            )
        except signing.BadSignature:
            return _error_page("LTI login state expired or invalid; relaunch from the LMS.")
        if not isinstance(state_payload, dict) or state_payload.get("s") != state:
            return _error_page("LTI login state mismatch.")
        try:
            deployment = LtiDeployment.objects.get(
                pk=int(state_payload["d"]), status=LtiDeployment.Status.ACTIVE
            )
        except (LtiDeployment.DoesNotExist, KeyError, TypeError, ValueError):
            return _error_page("Unknown LTI deployment.", status=404)
        try:
            claims = lti.verify_launch_token(
                str(id_token), deployment, nonce=str(state_payload["n"])
            )
        except LMSError as exc:
            return _error_page(str(exc))

        message_type = claims.get(lti.MESSAGE_TYPE)
        if message_type == "LtiDeepLinkingRequest":
            return self._deep_linking(request, deployment, claims, state_payload)
        if message_type == "LtiResourceLinkRequest":
            return self._resource_link(request, deployment, claims)
        return _error_page(f"Unsupported LTI message type: {message_type}")

    # -- deep linking -------------------------------------------------

    def _deep_linking(
        self,
        request: Request,
        deployment: LtiDeployment,
        claims: dict[str, Any],
        state_payload: dict[str, Any],
    ) -> HttpResponse:
        """Serve the course picker: match the platform user to a CornMark
        account, then hand off to the SPA deep-link page."""
        user = _user_for_claims(claims)
        if user is None or not user.is_active:
            return _error_page(
                "No CornMark account matches this LMS user's email address. "
                "Ask your instructor to add you, or register first."
            )
        context = lti.context_from_claims(claims)
        dl_settings = claims.get(lti.DL_SETTINGS)
        dl_settings = dl_settings if isinstance(dl_settings, dict) else {}
        dl_data = dl_settings.get("data")
        dl_return_url = str(dl_settings.get("deep_link_return_url") or "")
        target_link_uri = str(state_payload.get("t") or "")
        if not dl_return_url or not target_link_uri:
            return _error_page("Deep-linking request is missing required URLs.")
        # The return URL is echoed into an auto-submit form — require
        # https (localhost http allowed for dev platforms) so a
        # platform-supplied javascript:/data: URL cannot execute.
        return_parsed = urlparse(dl_return_url)
        if return_parsed.scheme != "https" and (return_parsed.hostname or "").lower() not in (
            "localhost",
            "127.0.0.1",
            "::1",
        ):
            return _error_page("Deep-linking request is missing required URLs.")
        # For an already-linked context there is no course to choose, but
        # there usually IS an assignment to link — the picker backend
        # resolves the bound course from the signed context id and serves
        # the unlinked-assignment step instead of the course list.
        picker_state = signing.dumps(
            {
                "d": deployment.pk,
                "c": context["id"],
                "u": user.pk,
                "r": dl_return_url,
                "a": dl_data if isinstance(dl_data, str) else "",
                "t": target_link_uri,
                "ct": context["title"],
                "cl": context["label"],
                "al": bool(dl_settings.get("accept_lineitem")),
            },
            salt=_DL_STATE_SALT,
            compress=True,
        )
        return HttpResponseRedirect(f"/lti/deep-link?state={picker_state}")

    # -- resource link ------------------------------------------------

    def _resource_link(
        self, request: Request, deployment: LtiDeployment, claims: dict[str, Any]
    ) -> HttpResponse:
        context = lti.context_from_claims(claims)
        context_id = context["id"]
        if not context_id:
            return _error_page("LTI launch is missing a course context.")

        # Resolve the launching user BEFORE any mutation: the platform's
        # custom claim is echoed data, not authorization — a course bind
        # must never happen for a launch whose user cannot be matched.
        user = _user_for_claims(claims)
        if user is None or not user.is_active:
            return _error_page("No CornMark account matches this LMS user's email address.")

        # Resolve the CornMark course: deep-link custom claim first,
        # then an existing context link.
        course: Course | None = None
        custom_course_id = lti.decode_custom_course(claims)
        link = (
            LtiCourseLink.objects.filter(deployment=deployment, context_id=context_id)
            .select_related("course")
            .first()
        )
        if custom_course_id:
            course = Course.objects.filter(pk=custom_course_id).first()
            if course is None:
                return _error_page("Deep-linked CornMark course no longer exists.", status=404)
            if link is not None and link.course_id != course.pk:
                return _error_page(
                    "This LMS context is already linked to a different CornMark course."
                )
            # The custom claim is echoed by the platform — anyone able to
            # influence the tool placement could point it at an arbitrary
            # course. Only honor it when the launching user actually
            # instructs that course (same rule as the deep-link picker).
            is_course_instructor = CourseMember.objects.filter(
                course=course, user=user, role=CourseMember.Role.INSTRUCTOR
            ).exists()
            if not is_course_instructor:
                return _error_page("You are not an instructor of the selected CornMark course.")
        elif link is not None:
            course = link.course
        first_bind = link is None
        if course is None:
            # ADR 0097: an instructor-role launch into an unlinked context
            # auto-provisions the course (same rule as connection sync —
            # only provider-verified instructors create courses). TA and
            # learner launches still get the not-linked errors.
            if not lti.is_staff_launch(claims):
                return _error_page("This LMS course is not linked to CornMark.", status=404)
            course = _provision_lti_course(deployment, context)

        # (Re)bind/refresh the link with endpoints from this launch.
        try:
            LtiCourseLink.objects.update_or_create(
                deployment=deployment,
                context_id=context_id,
                defaults={
                    "course": course,
                    "context_title": context["title"],
                    "context_label": context["label"],
                    "nrps_members_url": lti.nrps_url_from_claims(claims),
                    "ags_lineitems_url": lti.ags_lineitems_url_from_claims(claims),
                    "last_launch_at": timezone.now(),
                },
            )
            # Keep the course's sync anchor pointed at the deployment
            # connection + context id so roster sync and export work.
            Course.objects.filter(pk=course.pk).update(
                lms_connection=deployment.connection,
                external_course_id=context_id,
                lms_provider=LmsConnection.Provider.LTI,
                lms_institution=deployment.connection.base_url,
                last_sync_error="",
            )
        except IntegrityError:
            # LtiCourseLink.course is OneToOne: this CornMark course is
            # already bound to a different LMS context.
            return _error_page("This CornMark course is already linked to another LMS context.")
        course.refresh_from_db()
        if first_bind:
            # First bind (auto-provisioned, deep-linked, or manually
            # linked): populate roster (NRPS) and assignments (AGS
            # lineitems) through the standard sync jobs, like the
            # connection-sync path does for verified instructors. A
            # failure here must not fail the launch — the binding is
            # already committed and sync can be retriggered manually.
            from apps.jobs.services import create_job
            from apps.lms.sync import KIND_COURSE, KIND_ROSTER

            try:
                create_job(kind=KIND_COURSE, actor=user, course=course)
                create_job(kind=KIND_ROSTER, actor=user, course=course)
            except Exception:
                logger.exception("LTI first-bind sync enqueue failed for course %s", course.pk)

        _ensure_membership(course, user, claims)
        _update_learner_section(course, user, claims)
        user.backend = _MODEL_BACKEND
        auth_login(request._request, user)
        # An instructor launch carrying a CornMark assignment custom claim
        # binds that unlinked assignment to the placement's AGS lineitem
        # (ADR 0101). Learners and unresolvable claims are ignored here —
        # landing resolution below is read-only.
        _bind_custom_assignment(deployment, course, context_id, claims, user)
        response = HttpResponseRedirect(
            _launch_landing_path(deployment, course, context_id, claims, user)
        )
        # Burn the single-use OIDC state so a captured launch cannot be
        # replayed within the state's validity window.
        response.delete_cookie(_OIDC_COOKIE)
        return response


def _user_for_claims(claims: dict[str, Any]) -> User | None:
    """Resolve the launching platform user to a CornMark account by email.

    Platforms that assert ``email_verified`` get it honored; when the
    claim is absent the match is accepted (ADR 0096 documents the
    residual email-match risk — there is no durable sub→user binding in
    v1).
    """
    email = claims.get("email")
    if not isinstance(email, str) or not email:
        return None
    verified = claims.get("email_verified")
    if verified is not None and str(verified).lower() not in ("true", "1"):
        return None
    return User.objects.filter(email__iexact=email.strip()).first()


def _provision_lti_course(deployment: LtiDeployment, context: dict[str, str]) -> Course:
    """Find-or-create the CornMark course for an LTI context (ADR 0097).

    Uses the same institution-scoped dedup triple as connection sync
    (``lms_provider``/``lms_institution``/``external_course_id``) so two
    instructors launching the same platform context converge on one
    course. The context title/label is platform-asserted display text —
    stored as plain course-name data, never trusted for authorization.
    """
    context_id = context["id"]
    name = (context["title"] or context["label"] or context_id)[:255]
    institution = deployment.connection.base_url
    existing = Course.objects.filter(
        lms_provider=LmsConnection.Provider.LTI,
        lms_institution=institution,
        external_course_id=context_id,
    ).first()
    if existing is not None:
        return existing
    try:
        return Course.objects.create(
            name=name,
            lms_connection=deployment.connection,
            external_course_id=context_id,
            lms_provider=LmsConnection.Provider.LTI,
            lms_institution=institution,
        )
    except IntegrityError:
        # Concurrent launch created it first; the unique constraint won.
        course = Course.objects.filter(
            lms_provider=LmsConnection.Provider.LTI,
            lms_institution=institution,
            external_course_id=context_id,
        ).first()
        if course is None:
            raise
        return course


def _ensure_membership(course: Course, user: User, claims: dict[str, Any]) -> None:
    """Grant course access matching the launch roles.

    Staff roles become instructor/TA course members; learner roles do
    not create staff memberships — learners reach course work through
    the learner enrollment flow.
    """
    roles = lti.roles_from_claims(claims)
    if "instructor" in roles:
        CourseMember.objects.get_or_create(
            course=course, user=user, defaults={"role": CourseMember.Role.INSTRUCTOR}
        )
    elif "ta" in roles:
        CourseMember.objects.get_or_create(
            course=course, user=user, defaults={"role": CourseMember.Role.TA}
        )


def _update_learner_section(course: Course, user: User, claims: dict[str, Any]) -> None:
    """Record the platform-asserted section on the learner's enrollment.

    ADR 0103: NRPS carries no section data, so a platform-configured
    ``custom.cornmark_section`` launch claim is the only LTI section
    source. Applies only to the launching user's approved learner
    enrollment in this course — staff launches and unlinked users are
    ignored, and a missing claim never clears a stored section.
    """
    section = lti.decode_custom_section(claims)
    if section is None:
        return
    enrollment = learner_enrollment_for(user, course)
    if enrollment is None or enrollment.section == section:
        return
    section_change = review_change("section", enrollment.section, section)
    update_enrollment_review_state(
        enrollment_id=enrollment.pk,
        updates={"section": section},
        changes=[section_change] if section_change is not None else [],
    )


def _bind_custom_assignment(
    deployment: LtiDeployment,
    course: Course,
    context_id: str,
    claims: dict[str, Any],
    user: User,
) -> None:
    """Link a CornMark-native assignment to the launch's AGS lineitem.

    Only instructors may bind; learners launching the same placement must
    not mutate course gradebook linkage. Failures are logged and ignored —
    the launch still lands on the assignment's page so the instructor can
    retry from CornMark.
    """
    custom_id = lti.decode_custom_assignment(claims)
    if not custom_id:
        return
    if not CourseMember.objects.filter(
        course=course, user=user, role=CourseMember.Role.INSTRUCTOR
    ).exists():
        return
    try:
        assignment_pk = int(custom_id)
    except (TypeError, ValueError):
        return
    assignment = Assignment.objects.filter(
        course=course, pk=assignment_pk, lms_linked=False
    ).first()
    if assignment is None:
        return
    link = (
        LtiCourseLink.objects.filter(deployment=deployment, context_id=context_id)
        .select_related("course")
        .first()
    )
    if link is None or link.course_id != course.pk:
        return
    lineitem_url = lti.lineitem_id_from_claims(claims, deployment)
    if lineitem_url is None:
        return
    line_item, _created = LtiLineItem.objects.get_or_create(
        link=link,
        lineitem_id=lineitem_url,
        defaults={"label": assignment.name, "score_maximum": assignment.points_possible},
    )
    # get_or_create defaults apply only on creation; refresh a stale row
    # so the gradebook column matches the assignment being linked.
    updates: list[str] = []
    if line_item.label != assignment.name:
        line_item.label = assignment.name
        updates.append("label")
    if line_item.score_maximum != assignment.points_possible:
        line_item.score_maximum = assignment.points_possible
        updates.append("score_maximum")
    if updates:
        line_item.save(update_fields=updates)
    try:
        lti.bind_assignment_to_lineitem(assignment=assignment, link=link, line_item=line_item)
    except LMSProviderError:
        logger.warning(
            "LTI assignment bind failed for course %s assignment %s",
            course.pk,
            assignment.pk,
            exc_info=True,
        )


def _deep_link_content_item(
    course: Course,
    target_link_uri: str,
    *,
    assignment: Assignment | None = None,
    accept_lineitem: bool = False,
) -> dict[str, Any]:
    custom: dict[str, str] = {lti.CUSTOM_COURSE_KEY: str(course.pk)}
    title = course.display_name
    if assignment is not None:
        custom[lti.CUSTOM_ASSIGNMENT_KEY] = str(assignment.pk)
        title = assignment.name
    item: dict[str, Any] = {
        "type": "ltiResourceLink",
        "url": target_link_uri,
        "title": title,
        "custom": custom,
    }
    if assignment is not None and accept_lineitem:
        # AGS deep-link ``lineItem`` declaration: the platform creates the
        # gradebook column with these values at link time. ``resourceId``
        # lets AGS sync claim this CornMark assignment instead of
        # upserting a duplicate (ADR 0101).
        item["lineItem"] = {
            "label": assignment.name,
            "scoreMaximum": float(assignment.points_possible),
            "resourceId": lti.assignment_resource_id(assignment),
            "tag": "cornmark",
        }
    return item


def _deep_link_jwt(
    deployment: LtiDeployment,
    course: Course,
    *,
    target_link_uri: str,
    return_url: str,
    dl_data: str,
    assignment: Assignment | None = None,
    accept_lineitem: bool = False,
) -> str:
    return lti.sign_tool_jwt(
        {
            # Canvas resolves the tool client from the JWT iss claim
            # (DeveloperKey.find_cached(iss)) — it must be the
            # platform-issued client_id, not the tool issuer URL, or the
            # platform responds "Client not found". sub/azp carry the
            # same value for platforms that read them instead.
            "sub": deployment.client_id,
            "azp": deployment.client_id,
            "aud": deployment.issuer,
            "nonce": "",
            lti.MESSAGE_TYPE: "LtiDeepLinkingResponse",
            lti.VERSION: "1.3.0",
            lti.DEPLOYMENT_ID: deployment.deployment_id,
            lti.DL_DATA: dl_data,
            lti.DL_CONTENT_ITEMS: [
                _deep_link_content_item(
                    course,
                    target_link_uri,
                    assignment=assignment,
                    accept_lineitem=accept_lineitem,
                )
            ],
        },
        issuer=deployment.client_id,
    )


def _assignment_for_launch(
    deployment: LtiDeployment,
    context_id: str,
    course: Course,
    claims: dict[str, Any],
) -> Assignment | None:
    """Resolve the CornMark assignment a resource-link launch targets.

    Platforms echo the placement's AGS lineitem in the launch claims; a
    matching ``LtiLineItem`` anchors the synced ``Assignment`` — via its
    ``assignment`` back-link, or the ``lti-li-<pk>`` external id when
    sync has not linked it yet.
    """
    lineitem_url = lti.lineitem_id_from_claims(claims, deployment)
    if lineitem_url is not None:
        line_item = (
            LtiLineItem.objects.filter(
                link__deployment=deployment,
                link__context_id=context_id,
                lineitem_id=lineitem_url,
            )
            .select_related("assignment")
            .first()
        )
        if line_item is not None:
            # The back-link should always point inside this course, but
            # verify — a divergent row must not land staff on another
            # course's assignment.
            assignment = line_item.assignment
            if assignment is not None and assignment.course_id == course.pk:
                return assignment
            return Assignment.objects.filter(
                course=course,
                external_assignment_id=f"{lti.LINEITEM_KEY_PREFIX}{line_item.pk}",
            ).first()
    # Deep-linked placements carry the CornMark assignment id directly;
    # use it for landing even before the AGS lineitem has been bound.
    custom_assignment_id = lti.decode_custom_assignment(claims)
    if custom_assignment_id:
        try:
            assignment_pk = int(custom_assignment_id)
        except (TypeError, ValueError):
            return None
        return Assignment.objects.filter(course=course, pk=assignment_pk).first()
    return None


def _learner_assignment_path(course: Course, assignment: Assignment) -> str | None:
    """Frontend learner route for the content bound to an assignment."""
    from apps.exams.models import ExamTemplate
    from apps.pdfassignments.models import PdfAssignment
    from apps.projects.models import CodeProject
    from apps.quizzes.models import Quiz

    cid, aid = course.pk, assignment.pk
    if ExamTemplate.objects.filter(assignment=assignment).exists():
        # The learner exam route is keyed by the LMS assignment id.
        return f"/learner/courses/{cid}/exams/{aid}"
    quiz = Quiz.objects.filter(assignment=assignment).only("pk").first()
    if quiz is not None:
        return f"/learner/courses/{cid}/quizzes/{quiz.pk}"
    pdf = PdfAssignment.objects.filter(assignment=assignment).only("pk").first()
    if pdf is not None:
        return f"/learner/courses/{cid}/assignments/{pdf.pk}"
    project = CodeProject.objects.filter(assignment=assignment).only("pk").first()
    if project is not None:
        return f"/learner/courses/{cid}/code-projects/{project.pk}"
    return None


def _launch_landing_path(
    deployment: LtiDeployment,
    course: Course,
    context_id: str,
    claims: dict[str, Any],
    user: User,
) -> str:
    """Post-launch redirect: the bound item's page when resolvable.

    CornMark membership decides the audience — platform roles only grant
    it. Instructors land on the assignment's setup page; TAs get the
    course overview (setup APIs are instructor-only); Mentor-role launches
    by users with active observer access land on observer student selection;
    learners land on the take-it page for whichever content type (exam,
    quiz, PDF, or code project) is bound to the assignment. Unresolvable
    non-observer launches keep the course-overview landing.
    """
    membership = CourseMember.objects.filter(course=course, user=user).first()
    assignment = _assignment_for_launch(deployment, context_id, course, claims)
    if membership is not None and membership.role == CourseMember.Role.INSTRUCTOR:
        if assignment is None:
            return f"/courses/{course.pk}"
        return f"/courses/{course.pk}/assignments/{assignment.pk}/setup"
    if membership is not None and membership.role == CourseMember.Role.TA:
        return f"/courses/{course.pk}"
    if (
        lti.is_observer_launch(claims)
        and CourseObserverGrant.objects.filter(
            course=course, user=user, state=CourseObserverGrant.State.ACTIVE
        ).exists()
    ):
        return f"/observer/courses/{course.pk}"
    if assignment is None:
        return f"/courses/{course.pk}"
    return _learner_assignment_path(course, assignment) or f"/courses/{course.pk}"


class LtiDeepLinkCoursesView(APIView):
    """Picker backend for deep linking.

    Returns ``mode="assignment"`` when the signed context is already bound
    to a CornMark course the launching user instructs — the SPA then
    fetches ``lti/deep-link/assignments/`` instead of showing the course
    list. Otherwise returns the instructor's linkable courses.
    """

    authentication_classes = ()
    permission_classes = (AllowAny,)

    def get(self, request: Request) -> Response:
        payload = _load_dl_state(request.query_params.get("state", ""))
        if payload is None:
            raise ValidationError({"state": "Invalid or expired deep-link state."})
        link = (
            LtiCourseLink.objects.filter(
                deployment_id=payload["d"], context_id=payload.get("c", "")
            )
            .select_related("course")
            .first()
        )
        if (
            link is not None
            and CourseMember.objects.filter(
                course=link.course, user_id=payload["u"], role=CourseMember.Role.INSTRUCTOR
            ).exists()
        ):
            return Response(
                {
                    "mode": "assignment",
                    "course": {"id": link.course_id, "name": link.course.display_name},
                    "context": {"id": payload.get("c", ""), "title": payload.get("ct", "")},
                    "accept_lineitem": bool(payload.get("al")),
                }
            )
        courses = (
            Course.objects.filter(
                members__user_id=payload["u"], members__role=CourseMember.Role.INSTRUCTOR
            )
            .order_by("name")
            .values("id", "name", "name_override")[:200]
        )
        return Response(
            {
                "mode": "course",
                "courses": [
                    {
                        "id": c["id"],
                        "name": c["name_override"] or c["name"],
                    }
                    for c in courses
                ],
                "context": {"id": payload.get("c", ""), "title": payload.get("ct", "")},
            }
        )


class LtiDeepLinkAssignmentsView(APIView):
    """List unlinked CornMark assignments for the bound course."""

    authentication_classes = ()
    permission_classes = (AllowAny,)

    def get(self, request: Request) -> Response:
        payload = _load_dl_state(request.query_params.get("state", ""))
        if payload is None:
            raise ValidationError({"state": "Invalid or expired deep-link state."})
        link = (
            LtiCourseLink.objects.filter(
                deployment_id=payload["d"], context_id=payload.get("c", "")
            )
            .select_related("course")
            .first()
        )
        if link is None:
            raise NotFound("This LMS context is not linked to a CornMark course.")
        if not CourseMember.objects.filter(
            course=link.course, user_id=payload["u"], role=CourseMember.Role.INSTRUCTOR
        ).exists():
            raise PermissionDenied(
                "This LMS context is not linked to a CornMark course you instruct."
            )
        assignments = (
            Assignment.objects.filter(course=link.course, lms_linked=False)
            .order_by("name", "id")
            .values("id", "name", "points_possible")[:200]
        )
        return Response(
            {
                "course": {"id": link.course_id, "name": link.course.display_name},
                "accept_lineitem": bool(payload.get("al")),
                "assignments": [
                    {
                        "id": a["id"],
                        "name": a["name"],
                        "points_possible": str(a["points_possible"]),
                    }
                    for a in assignments
                ],
            }
        )


def _assignment_fields(data: dict[str, Any]) -> tuple[str, Decimal]:
    """Validate name/points for a CornMark-native assignment."""
    name = str(data.get("name") or "").strip()
    if not name:
        raise ValidationError({"name": "Assignment name is required."})
    if len(name) > 255:
        raise ValidationError({"name": "Assignment name must be 255 characters or fewer."})
    try:
        points_dec = Decimal(str(data.get("points_possible")))
    except (InvalidOperation, TypeError):
        raise ValidationError({"points_possible": "A numeric point value is required."}) from None
    if not points_dec.is_finite() or points_dec <= 0:
        raise ValidationError({"points_possible": "Points possible must be a positive number."})
    try:
        points_dec = ensure_point_precision(points_dec)
    except Exception as exc:
        raise ValidationError({"points_possible": str(exc)}) from exc
    return name, points_dec


class LtiDeepLinkCompleteView(APIView):
    """Build + return the signed DeepLinkingResponse payload."""

    authentication_classes = ()
    permission_classes = (AllowAny,)

    def post(self, request: Request) -> Response | HttpResponse:
        data = cast(dict[str, Any], request.data)
        payload = _load_dl_state(str(data.get("state") or ""))
        if payload is None:
            return _error_page("Invalid or expired deep-link state.")
        deployment = get_object_or_404(
            LtiDeployment, pk=payload["d"], status=LtiDeployment.Status.ACTIVE
        )
        assignment_mode = "assignment_id" in data or "new_assignment" in data
        if assignment_mode:
            return self._complete_assignment(request, deployment, payload, data)
        return self._complete_course(request, deployment, payload, data)

    def _complete_course(
        self,
        request: Request,
        deployment: LtiDeployment,
        payload: dict[str, Any],
        data: dict[str, Any],
    ) -> Response | HttpResponse:
        try:
            course = Course.objects.get(pk=int(str(data.get("course_id"))))
        except (Course.DoesNotExist, TypeError, ValueError):
            return _error_page("Selected course not found.", status=404)
        # The picker state binds a specific user; only their instructor
        # courses may be linked.
        is_instructor = CourseMember.objects.filter(
            course=course, user_id=payload["u"], role=CourseMember.Role.INSTRUCTOR
        ).exists()
        if not is_instructor:
            raise PermissionDenied("You can only link courses you instruct.")
        response_jwt = _deep_link_jwt(
            deployment,
            course,
            target_link_uri=str(payload.get("t") or ""),
            return_url=str(payload.get("r") or ""),
            dl_data=str(payload.get("a") or ""),
        )
        # JSON payload; the SPA auto-submits a form_post to return_url.
        return Response({"return_url": payload["r"], "jwt": response_jwt})

    def _complete_assignment(
        self,
        request: Request,
        deployment: LtiDeployment,
        payload: dict[str, Any],
        data: dict[str, Any],
    ) -> Response | HttpResponse:
        link = (
            LtiCourseLink.objects.filter(deployment=deployment, context_id=payload.get("c", ""))
            .select_related("course")
            .first()
        )
        if link is None:
            return _error_page("This LMS context is not linked to a CornMark course.", status=404)
        course = link.course
        if not CourseMember.objects.filter(
            course=course, user_id=payload["u"], role=CourseMember.Role.INSTRUCTOR
        ).exists():
            raise PermissionDenied("You can only link assignments in courses you instruct.")
        course_id = data.get("course_id")
        if course_id is not None and str(course_id) != str(course.pk):
            return _error_page(
                "Selected assignment does not belong to the linked course.", status=400
            )

        assignment: Assignment | None = None
        new_assignment = data.get("new_assignment")
        if new_assignment is not None:
            if not isinstance(new_assignment, dict):
                raise ValidationError({"new_assignment": "Must be an object."})
            name, points_dec = _assignment_fields(new_assignment)
            from apps.lms import services as lms_services

            assignment = lms_services.create_unlinked_assignment(
                course=course, name=name, points_possible=points_dec
            )
        else:
            try:
                assignment_pk = int(str(data.get("assignment_id")))
            except (TypeError, ValueError):
                raise ValidationError(
                    {"assignment_id": "A valid assignment id is required."}
                ) from None
            assignment = Assignment.objects.filter(
                course=course, pk=assignment_pk, lms_linked=False
            ).first()
            if assignment is None:
                return _error_page("Selected assignment not found or already linked.", status=404)

        response_jwt = _deep_link_jwt(
            deployment,
            course,
            target_link_uri=str(payload.get("t") or ""),
            return_url=str(payload.get("r") or ""),
            dl_data=str(payload.get("a") or ""),
            assignment=assignment,
            accept_lineitem=bool(payload.get("al")),
        )
        return Response({"return_url": payload["r"], "jwt": response_jwt})


class LtiLocalAssignmentCreateView(APIView):
    """Create a CornMark-native unlinked assignment (instructor only)."""

    def post(self, request: Request, course_id: str) -> Response:
        from apps.courses.api import (
            AssignmentSerializer,
            _assignment_exam_annotations,
            _course_and_member,
            _require_instructor,
        )
        from apps.lms import services as lms_services

        course, membership = _course_and_member(request, course_id)
        _require_instructor(membership)
        data = cast(dict[str, Any], request.data)
        name, points_dec = _assignment_fields(data)
        assignment = lms_services.create_unlinked_assignment(
            course=course, name=name, points_possible=points_dec
        )
        annotated = Assignment.objects.annotate(**_assignment_exam_annotations()).get(
            pk=assignment.pk
        )
        return Response(AssignmentSerializer(annotated).data, status=201)


def _load_dl_state(state: str) -> dict[str, Any] | None:
    try:
        payload = signing.loads(state, salt=_DL_STATE_SALT, max_age=_DL_STATE_MAX_AGE)
    except signing.BadSignature:
        return None
    return payload if isinstance(payload, dict) else None


class LtiLineItemCreateView(APIView):
    """Create an AGS lineitem + CornMark assignment (instructor only)."""

    def post(self, request: Request, course_id: str) -> Response:
        from apps.courses.api import _course_and_member, _require_instructor

        course, membership = _course_and_member(request, course_id)
        _require_instructor(membership)
        link = getattr(course, "lti_link", None)
        if link is None:
            raise ValidationError({"course": "Course is not linked to an LTI context."})
        data = cast(dict[str, Any], request.data)
        name = str(data.get("name") or "").strip()
        if not name:
            raise ValidationError({"name": "Assignment name is required."})
        try:
            points_dec = Decimal(str(data.get("points_possible")))
        except (InvalidOperation, TypeError):
            raise ValidationError(
                {"points_possible": "A numeric point value is required."}
            ) from None
        if not points_dec.is_finite() or points_dec <= 0:
            raise ValidationError({"points_possible": "Points possible must be a positive number."})
        try:
            points_dec = ensure_point_precision(points_dec)
        except Exception as exc:
            raise ValidationError({"points_possible": str(exc)}) from exc

        # The platform call happens outside any DB transaction; if the
        # local write fails afterwards, best-effort delete the orphaned
        # lineitem so a retry does not stack duplicates.
        body = lti.create_lineitem(link, label=name, score_maximum=points_dec)
        lineitem_url = str(body["id"])
        try:
            with transaction.atomic():
                line_item = LtiLineItem.objects.create(
                    link=link,
                    lineitem_id=lineitem_url,
                    label=name,
                    score_maximum=points_dec,
                )
                key = f"{lti.LINEITEM_KEY_PREFIX}{line_item.pk}"
                assignment = Assignment.objects.create(
                    course=course,
                    external_assignment_id=key,
                    name=name,
                    points_possible=points_dec,
                )
                line_item.assignment = assignment
                line_item.save(update_fields=["assignment"])
        except IntegrityError:
            # Assignment sync may have anchored this lineitem between the
            # platform POST and our write — reuse its row rather than
            # deleting a live platform lineitem (unique_link_lineitem).
            line_item = LtiLineItem.objects.get(link=link, lineitem_id=lineitem_url)
            key = f"{lti.LINEITEM_KEY_PREFIX}{line_item.pk}"
            existing = Assignment.objects.filter(course=course, external_assignment_id=key).first()
            if existing is None:
                with transaction.atomic():
                    existing = Assignment.objects.create(
                        course=course,
                        external_assignment_id=key,
                        name=name,
                        points_possible=points_dec,
                    )
                    if line_item.assignment_id is None:
                        line_item.assignment = existing
                        line_item.save(update_fields=["assignment"])
            assignment = existing
            return Response(
                {
                    "id": assignment.pk,
                    "name": assignment.name,
                    "points_possible": str(assignment.points_possible),
                    "external_assignment_id": key,
                },
                status=201,
            )
        except Exception:
            with contextlib.suppress(LMSError):
                lti.delete_lineitem(link, lineitem_url)
            raise
        return Response(
            {
                "id": assignment.pk,
                "name": assignment.name,
                "points_possible": str(assignment.points_possible),
                "external_assignment_id": key,
            },
            status=201,
        )
