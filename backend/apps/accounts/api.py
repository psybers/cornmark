"""Authentication endpoints: CSRF bootstrap, login, logout, current user.

Sessions are Django database-backed sessions behind HttpOnly cookies
(ADR 0003). Unsafe requests must carry the CSRF token in ``X-CSRFToken``;
Django's CsrfViewMiddleware enforces this for every POST, including the
unauthenticated login endpoint, and DRF's SessionAuthentication repeats
the check for authenticated requests.
"""

from typing import Any, ClassVar, cast

from django.contrib.auth import authenticate, login, logout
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

from apps.accounts.managers import normalize_email_address
from apps.accounts.models import User


class LoginSerializer(serializers.Serializer[Any]):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class CurrentUserSerializer(serializers.ModelSerializer[User]):
    # Opaque string IDs per the API contract (PLAN.md).
    id = serializers.CharField(read_only=True)

    class Meta:
        model = User
        fields: ClassVar[list[str]] = ["id", "email", "first_name", "last_name", "is_superuser"]
        read_only_fields: ClassVar[list[str]] = fields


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


class MeView(APIView):
    """Return the authenticated user, or 401 with the error envelope."""

    serializer_class = CurrentUserSerializer

    def get(self, request: Request) -> Response:
        user = cast(User, request.user)
        return Response(CurrentUserSerializer(user).data)
