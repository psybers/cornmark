"""Authentication endpoints: CSRF bootstrap, login, logout, current user.

Sessions are Django database-backed sessions behind HttpOnly cookies
(ADR 0003). Unsafe requests must carry the CSRF token in ``X-CSRFToken``;
Django's CsrfViewMiddleware enforces this for every POST, including the
unauthenticated login endpoint, and DRF's SessionAuthentication repeats
the check for authenticated requests.
"""

from typing import Any, ClassVar, cast

from django.conf import settings
from django.contrib.auth import (
    authenticate,
    login,
    logout,
    password_validation,
    update_session_auth_hash,
)
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from django.middleware.csrf import get_token
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, SimpleRateThrottle
from rest_framework.views import APIView

from apps.accounts import services as registration_services
from apps.accounts.managers import normalize_email_address
from apps.accounts.models import CourseJoinRequest, StudentRegistration, User
from apps.courses.models import CourseInvite, CourseMember, CourseObserverGrant


class PasswordResetRequestSerializer(serializers.Serializer[Any]):
    email = serializers.EmailField()


class PasswordResetRequestResponseSerializer(serializers.Serializer[Any]):
    detail = serializers.CharField()


class PasswordResetConfirmSerializer(serializers.Serializer[Any]):
    uid = serializers.CharField()
    token = serializers.CharField(trim_whitespace=False)
    new_password = serializers.CharField(write_only=True, trim_whitespace=False)
    new_password_confirm = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate_new_password(self, value: str) -> str:
        try:
            password_validation.validate_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages)) from exc
        return value

    def validate(self, attrs: dict[str, str]) -> dict[str, str]:
        if attrs["new_password"] != attrs["new_password_confirm"]:
            raise serializers.ValidationError(
                {"new_password_confirm": "The new passwords do not match."}
            )
        return attrs


class LoginSerializer(serializers.Serializer[Any]):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class CurrentUserSerializer(serializers.ModelSerializer[User]):
    # Opaque string IDs per the API contract (PLAN.md).
    id = serializers.CharField(read_only=True)
    is_learner = serializers.SerializerMethodField()
    is_observer = serializers.SerializerMethodField()
    is_course_staff = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields: ClassVar[list[str]] = [
            "id",
            "email",
            "first_name",
            "last_name",
            "is_superuser",
            "is_learner",
            "is_observer",
            "is_course_staff",
            "keyboard_shortcuts_enabled",
        ]
        read_only_fields: ClassVar[list[str]] = fields

    def get_is_learner(self, obj: User) -> bool:
        """Learner accounts (ADR 0038) hold no staff flag and no course
        membership — the UI uses this to hide instructor-only surfaces."""
        if obj.is_staff or obj.is_superuser:
            return False
        if CourseMember.objects.filter(user=obj).exists():
            return False
        return CourseJoinRequest.objects.filter(
            registration__user=obj, status=CourseJoinRequest.Status.APPROVED
        ).exists()

    def get_is_observer(self, obj: User) -> bool:
        """Whether the account holds any active course observer grant."""
        return CourseObserverGrant.objects.filter(
            user=obj, state=CourseObserverGrant.State.ACTIVE
        ).exists()

    def get_is_course_staff(self, obj: User) -> bool:
        """Whether the account holds instructor/TA membership in any course."""
        return CourseMember.objects.filter(user=obj).exists()


class CsrfTokenSerializer(serializers.Serializer[Any]):
    csrf_token = serializers.CharField()


class CsrfTokenView(APIView):
    """CSRF bootstrap: sets the CSRF cookie and returns the token.

    The SPA fetches this once, then sends the token back in the
    ``X-CSRFToken`` header on unsafe requests (PLAN.md API contract).
    """

    permission_classes = (AllowAny,)
    serializer_class = CsrfTokenSerializer

    @method_decorator(ensure_csrf_cookie)
    def get(self, request: Request) -> Response:
        return Response({"csrf_token": get_token(request._request)})


class LoginRateThrottle(AnonRateThrottle):
    """Per-IP throttle on login attempts (rate from DRF settings).

    ``AnonRateThrottle`` skips authenticated requests, but login is
    AllowAny — an existing session must not bypass the limit, so the
    cache key is always the client IP.
    """

    scope = "login"

    def get_cache_key(self, request: Request, view: object) -> str | None:
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class LoginView(APIView):
    """Email+password login for pre-created staff users. No signup exists."""

    permission_classes = (AllowAny,)
    throttle_classes = (LoginRateThrottle,)
    serializer_class = LoginSerializer

    @extend_schema(request=LoginSerializer, responses={200: CurrentUserSerializer})
    def post(self, request: Request) -> Response:
        # DRF exempts APIViews from CsrfViewMiddleware and only enforces CSRF
        # for authenticated session requests, so the unauthenticated login
        # endpoint must check explicitly (PLAN.md API contract).
        SessionAuthentication().enforce_csrf(request)
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = normalize_email_address(serializer.validated_data["email"])
        user = authenticate(
            request._request,
            username=email,
            password=serializer.validated_data["password"],
        )
        if user is None or not user.is_active:
            raise exceptions.AuthenticationFailed("Invalid email or password.")
        login(request._request, user)
        return Response(CurrentUserSerializer(user).data)


class PasswordResetRateThrottle(AnonRateThrottle):
    """Per-IP throttle on password-reset requests and confirmations."""

    scope = "password_reset"

    def get_cache_key(self, request: Request, view: object) -> str | None:
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class PasswordResetRequestView(APIView):
    """Request a reset link without disclosing whether the account exists."""

    permission_classes = (AllowAny,)
    throttle_classes = (PasswordResetRateThrottle,)
    serializer_class = PasswordResetRequestSerializer

    @extend_schema(
        request=PasswordResetRequestSerializer,
        responses={200: PasswordResetRequestResponseSerializer},
    )
    def post(self, request: Request) -> Response:
        SessionAuthentication().enforce_csrf(request)
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        registration_services.queue_password_reset(
            email=serializer.validated_data["email"],
            app_origin=settings.APP_ORIGIN or request.build_absolute_uri("/").rstrip("/"),
        )
        return Response(
            {
                "detail": (
                    "If an account exists for that email address, "
                    "a password reset link has been sent."
                )
            }
        )


class PasswordResetConfirmView(APIView):
    """Set a new password using the signed one-time link token."""

    permission_classes = (AllowAny,)
    throttle_classes = (PasswordResetRateThrottle,)
    serializer_class = PasswordResetConfirmSerializer

    @extend_schema(request=PasswordResetConfirmSerializer, responses={204: None})
    def post(self, request: Request) -> Response:
        SessionAuthentication().enforce_csrf(request)
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        registration_services.reset_password_with_token(
            uid=serializer.validated_data["uid"],
            token=serializer.validated_data["token"],
            new_password=serializer.validated_data["new_password"],
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class LogoutView(APIView):
    """Flush the session so the cookie can no longer authenticate."""

    @extend_schema(request=None, responses={204: None})
    def post(self, request: Request) -> Response:
        logout(request._request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class UpdateMeSerializer(serializers.Serializer[Any]):
    """Self-service profile fields (settings page).

    Only the display name and the keyboard-shortcut preference are editable
    here; email and privilege flags are never writable through this endpoint.
    """

    first_name = serializers.CharField(max_length=150, required=False)
    last_name = serializers.CharField(max_length=150, required=False)
    keyboard_shortcuts_enabled = serializers.BooleanField(required=False)


class MeView(APIView):
    """Return the authenticated user, or 401 with the error envelope."""

    serializer_class = CurrentUserSerializer

    def get(self, request: Request) -> Response:
        user = cast(User, request.user)
        return Response(CurrentUserSerializer(user).data)

    @extend_schema(request=UpdateMeSerializer, responses={200: CurrentUserSerializer})
    def patch(self, request: Request) -> Response:
        serializer = UpdateMeSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        user = cast(User, request.user)
        update_fields = [
            field
            for field in ("first_name", "last_name", "keyboard_shortcuts_enabled")
            if field in serializer.validated_data
        ]
        for field in update_fields:
            setattr(user, field, serializer.validated_data[field])
        if update_fields:
            user.save(update_fields=update_fields)
        return Response(CurrentUserSerializer(user).data)


class ChangePasswordSerializer(serializers.Serializer[Any]):
    """Self-service password change (settings page).

    ``new_password`` is validated with Django's configured password
    validators and must be typed twice by the client; the server re-checks
    the confirmation so a mismatch can never reach the credential write.
    """

    current_password = serializers.CharField(write_only=True, trim_whitespace=False)
    new_password = serializers.CharField(write_only=True, trim_whitespace=False)
    new_password_confirm = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate_new_password(self, value: str) -> str:
        try:
            password_validation.validate_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages)) from exc
        return value

    def validate(self, attrs: dict[str, str]) -> dict[str, str]:
        if attrs["new_password"] != attrs["new_password_confirm"]:
            raise serializers.ValidationError(
                {"new_password_confirm": "The new passwords do not match."}
            )
        return attrs


class PasswordChangeThrottle(SimpleRateThrottle):
    """Per-account throttle on password changes.

    ``current_password`` verification is a password oracle for anyone
    holding a session, so guesses are bounded per user (rate from DRF
    settings, ``DJANGO_PASSWORD_CHANGE_THROTTLE_RATE``).
    """

    scope = "password_change"

    def get_cache_key(self, request: Request, view: object) -> str | None:
        user = request.user
        if user is not None and user.is_authenticated:
            ident = f"user-{user.pk}"
        else:
            ident = self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


class ChangePasswordView(APIView):
    """Change the authenticated user's password (staff and learners)."""

    throttle_classes = (PasswordChangeThrottle,)
    serializer_class = ChangePasswordSerializer

    @extend_schema(request=ChangePasswordSerializer, responses={204: None})
    def post(self, request: Request) -> Response:
        serializer = ChangePasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = cast(User, request.user)
        registration_services.change_password(
            user=user,
            current_password=serializer.validated_data["current_password"],
            new_password=serializer.validated_data["new_password"],
        )
        # Session auth stores the password hash, so the change invalidates
        # every existing session; refresh this one so the user stays signed
        # in while other sessions are forced to re-authenticate.
        update_session_auth_hash(request._request, user)
        return Response(status=status.HTTP_204_NO_CONTENT)


class StudentRegistrationCreateSerializer(serializers.Serializer[Any]):
    """Self-asserted registration fields (M5, ADR 0038).

    ``password`` is write-only and validated with Django's configured
    password validators; only its hash is stored, on the registration —
    no ``User`` exists until instructor approval.
    """

    email = serializers.EmailField()
    name = serializers.CharField(max_length=255)
    # Optional self-asserted institutional student ID (ADR 0110); stored
    # on the claim at creation and pre-fills the per-course join field.
    student_id = serializers.CharField(max_length=255, required=False, allow_blank=True)
    password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate_email(self, value: str) -> str:
        # Runs during serializer validation so a disallowed domain is
        # reported in the same 400 as any other field errors (e.g. a weak
        # password) instead of surfacing only on a later submission.
        domain_error = registration_services.registration_email_domain_error(value)
        if domain_error is not None:
            raise serializers.ValidationError(domain_error)
        return value

    def validate_password(self, value: str) -> str:
        try:
            password_validation.validate_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages)) from exc
        return value


class RegistrationSubmitSerializer(serializers.Serializer[Any]):
    """Uniform acceptance body — identical for new and duplicate emails."""

    status = serializers.CharField()


class RegistrationRateThrottle(AnonRateThrottle):
    """Per-IP throttle on registration submissions (rate from DRF settings).

    Same always-IP keying as ``LoginRateThrottle``: an existing session
    must not bypass the limit on this AllowAny endpoint.
    """

    scope = "registration"

    def get_cache_key(self, request: Request, view: object) -> str | None:
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class StudentRegistrationCreateView(APIView):
    """Public student-account self-registration for course access (M5, ADR 0038).

    Unauthenticated but CSRF-protected (checked explicitly like login) and
    throttled. The 201 response is uniform whether the email belongs to an
    existing account, an open registration, or nothing at all — no
    account-enumeration signal. Submitting grants no access: approval by a
    course instructor is the only path to a usable login.
    """

    permission_classes = (AllowAny,)
    throttle_classes = (RegistrationRateThrottle,)
    serializer_class = StudentRegistrationCreateSerializer

    @extend_schema(
        request=StudentRegistrationCreateSerializer,
        responses={201: RegistrationSubmitSerializer},
    )
    def post(self, request: Request) -> Response:
        # See LoginView: DRF does not enforce CSRF on unauthenticated
        # APIViews, so the check must be explicit (PLAN.md API contract).
        SessionAuthentication().enforce_csrf(request)
        serializer = StudentRegistrationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        registration_services.submit_registration(
            email=serializer.validated_data["email"],
            name=serializer.validated_data["name"],
            password=serializer.validated_data["password"],
            student_id=serializer.validated_data.get("student_id"),
        )
        return Response(
            {"status": StudentRegistration.Status.PENDING},
            status=status.HTTP_201_CREATED,
        )


class InviteInfoSerializer(serializers.Serializer[Any]):
    """Public, minimal description of an active join invite.

    Only reachable with a valid token — the token itself is the
    capability, so the course name and approval mode are safe to show.
    """

    course_name = serializers.CharField()
    approval_mode = serializers.CharField()


class JoinSubmitSerializer(serializers.Serializer[Any]):
    """Uniform acceptance body for a join submission."""

    status = serializers.CharField()


class JoinRegistrationSerializer(StudentRegistrationCreateSerializer):
    """Anonymous join submission: registration credentials plus the
    claimed institutional student ID, which is required on every join
    (ADR 0110) — it feeds the auto-approve roster match and is shown to
    the approving instructor.
    """

    student_id = serializers.CharField(max_length=255)


class LearnerJoinSerializer(serializers.Serializer[Any]):
    """Authenticated join submission: claimed student ID only.

    Signed-in learners reuse their session identity, so credentials are
    neither accepted nor required — only the per-course claimed student
    ID is collected.
    """

    student_id = serializers.CharField(max_length=255)


class JoinInviteInfoView(APIView):
    """Describe the course an invite token belongs to (public landing).

    Invalid, disabled, or unknown tokens all return the same 404 — the
    endpoint never reveals whether a code existed.
    """

    permission_classes = (AllowAny,)
    throttle_classes = (RegistrationRateThrottle,)
    serializer_class = InviteInfoSerializer

    @extend_schema(responses={200: InviteInfoSerializer})
    def get(self, request: Request, token: str) -> Response:
        invite = CourseInvite.lookup(token)
        if invite is None:
            raise Http404
        return Response(
            {
                "course_name": invite.course.display_name,
                "approval_mode": invite.approval_mode,
            }
        )


class JoinRequestCreateView(APIView):
    """Submit a course join request against an invite token.

    Every submission carries the registrant's claimed institutional
    student ID (ADR 0110): anonymous callers provide
    email/name/password/student_id, which flows through the same
    uniform, anti-enumeration registration path as ``POST
    /registrations/`` before the join request is recorded; authenticated
    callers provide ``student_id`` only and join with their session
    identity — their open registration claim is resolved from the
    authenticated email. The response reports only this request's own
    status (``pending`` or ``approved``); it never reveals whether the
    email maps to an existing account elsewhere.
    """

    permission_classes = (AllowAny,)
    throttle_classes = (RegistrationRateThrottle,)
    serializer_class = JoinSubmitSerializer

    @extend_schema(
        request=JoinRegistrationSerializer,
        responses={201: JoinSubmitSerializer},
    )
    def post(self, request: Request, token: str) -> Response:
        # See LoginView: DRF does not enforce CSRF on unauthenticated
        # APIViews, so the check must be explicit.
        SessionAuthentication().enforce_csrf(request)
        invite = CourseInvite.lookup(token)
        if invite is None:
            raise Http404
        user = request.user
        if user is not None and user.is_authenticated:
            serializer = LearnerJoinSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            student_id = serializer.validated_data["student_id"]
            registration = registration_services.open_registration_for_user(user)
            if registration is None:
                raise Http404
        else:
            registration_serializer = JoinRegistrationSerializer(data=request.data)
            registration_serializer.is_valid(raise_exception=True)
            student_id = registration_serializer.validated_data["student_id"]
            registration = registration_services.submit_registration(
                email=registration_serializer.validated_data["email"],
                name=registration_serializer.validated_data["name"],
                password=registration_serializer.validated_data["password"],
                # Reusing an existing claim requires proving its password;
                # a wrong guess gets the same 404 as an unknown token.
                existing_password=registration_serializer.validated_data["password"],
                student_id=student_id,
            )
        join_request = registration_services.request_join(
            registration=registration,
            course=invite.course,
            invite=invite,
            student_id=student_id,
        )
        return Response(
            {"status": join_request.status},
            status=status.HTTP_201_CREATED,
        )
