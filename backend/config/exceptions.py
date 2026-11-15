"""DRF exception handler producing the Gradely error envelope.

Every API error response uses ``{code, detail, field_errors?, request_id}``
(see ARCHITECTURE.md browser/API contract and ADR 0012). ``code`` prefers an
explicit mapping and otherwise falls back to the DRF exception's
``default_code``.
"""

from typing import Any

from rest_framework import exceptions
from rest_framework.renderers import JSONRenderer
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

_CODE_OVERRIDES = {
    exceptions.NotAuthenticated: "unauthenticated",
    exceptions.AuthenticationFailed: "authentication_failed",
    exceptions.ValidationError: "validation_error",
    exceptions.ParseError: "invalid_request",
}


def _error_code(exc: exceptions.APIException) -> str:
    override = _CODE_OVERRIDES.get(type(exc))
    if override:
        return override
    if isinstance(exc, exceptions.PermissionDenied) and "CSRF" in str(exc.detail):
        return "csrf_failed"
    return getattr(exc, "default_code", None) or "error"


def _error_detail(exc: exceptions.APIException) -> str:
    detail = exc.detail
    if isinstance(detail, (list, dict)):
        return "Request failed."
    return str(detail)


def exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    response = drf_exception_handler(exc, context)
    if response is None or not isinstance(exc, exceptions.APIException):
        return response

    request: Request = context["request"]
    request_id = getattr(request, "id", "")

    body: dict[str, Any] = {
        "code": _error_code(exc),
        "detail": _error_detail(exc),
        "request_id": request_id,
    }
    if isinstance(exc, exceptions.ValidationError) and isinstance(exc.detail, dict):
        body["field_errors"] = exc.detail

    response.data = body
    # Force JSON rendering: some views (e.g. the OpenAPI schema endpoint)
    # negotiate non-JSON renderers, but API errors must always use the
    # JSON error envelope.
    request.accepted_renderer = JSONRenderer()
    request.accepted_media_type = "application/json"
    return response
