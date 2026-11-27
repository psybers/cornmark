"""DRF authentication classes for CornMark."""

from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework.authentication import SessionAuthentication


class CornMarkSessionAuthentication(SessionAuthentication):
    """Session auth that returns HTTP 401 (not 403) when unauthenticated.

    DRF only sends 401 for unauthenticated requests when the authenticator
    provides an ``authenticate_header`` value; without it clients cannot
    distinguish "log in" from "forbidden".
    """

    def authenticate_header(self, request: object) -> str:
        return "Session"


class CornMarkSessionAuthenticationScheme(OpenApiAuthenticationExtension):  # type: ignore[no-untyped-call]
    """OpenAPI scheme for cookie-session auth (sessionid cookie + CSRF)."""

    target_class = "config.authentication.CornMarkSessionAuthentication"
    name = "sessionCookieAuth"

    def get_security_definition(self, auto_schema: object) -> dict[str, str]:
        return {
            "type": "apiKey",
            "in": "cookie",
            "name": "sessionid",
            "description": (
                "Django session cookie. Unsafe requests must also send the "
                "CSRF token in the X-CSRFToken header (see /api/v1/ contract)."
            ),
        }
