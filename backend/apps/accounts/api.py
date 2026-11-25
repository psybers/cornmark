"""Authentication endpoints: CSRF bootstrap, login, logout, current user.

Sessions are Django database-backed sessions behind HttpOnly cookies
(ADR 0003). Unsafe requests must carry the CSRF token in ``X-CSRFToken``;
Django's CsrfViewMiddleware enforces this for every POST, including the
unauthenticated login endpoint, and DRF's SessionAuthentication repeats
the check for authenticated requests.
"""

from typing import Any, ClassVar, cast

from django.contrib.auth import authenticate, login, logout, password_validation
from django.core.exceptions import ValidationError as DjangoValidationError
from django.middleware.csrf import get_token
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from apps.accounts import services as registration_services
from apps.accounts.managers import normalize_email_address
from apps.accounts.models import StudentRegistration, User
from apps.courses.models import CourseMember


class LoginSerializer(serializers.Serializer[Any]):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class CurrentUserSerializer(serializers.ModelSerializer[User]):
    # Opaque string IDs per the API contract (PLAN.md).
    id = serializers.CharField(read_only=True)
    is_learner = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields: ClassVar[list[str]] = [
            "id",
            "email",
            "first_name",
            "last_name",
            "is_superuser",
            "is_learner",
        ]
        read_only_fields: ClassVar[list[str]] = fields

    def get_is_learner(self, obj: User) -> bool:
        """Learner accounts (ADR 0038) hold no staff flag and no course
        membership — the UI uses this to hide instructor-only surfaces."""
        if obj.is_staff or obj.is_superuser:
            return False
        if CourseMember.objects.filter(user=obj).exists():
            return False
        return StudentRegistration.objects.filter(
            user=obj, status=StudentRegistration.Status.APPROVED
        ).exists()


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


class LogoutView(APIView):
    """Flush the session so the cookie can no longer authenticate."""

    @extend_schema(request=None, responses={204: None})
    def post(self, request: Request) -> Response:
        logout(request._request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class UpdateMeSerializer(serializers.Serializer[Any]):
    """Self-service profile fields (settings page).

    Only the display name is editable here; email and privilege flags are
    never writable through this endpoint.
    """

    first_name = serializers.CharField(max_length=150, required=False)
    last_name = serializers.CharField(max_length=150, required=False)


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
            field for field in ("first_name", "last_name") if field in serializer.validated_data
        ]
        for field in update_fields:
            setattr(user, field, serializer.validated_data[field])
        if update_fields:
            user.save(update_fields=update_fields)
        return Response(CurrentUserSerializer(user).data)


class StudentRegistrationCreateSerializer(serializers.Serializer[Any]):
    """Self-asserted registration fields (M5, ADR 0038).

    ``password`` is write-only and validated with Django's configured
    password validators; only its hash is stored, on the registration —
    no ``User`` exists until instructor approval.
    """

    email = serializers.EmailField()
    name = serializers.CharField(max_length=255)
    password = serializers.CharField(write_only=True, trim_whitespace=False)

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
    """Public self-registration for code projects (M5, ADR 0038).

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
        )
        return Response(
            {"status": StudentRegistration.Status.PENDING},
            status=status.HTTP_201_CREATED,
        )
