"""DRF exception handler producing the CornMark error envelope.

Every API error response uses ``{code, detail, field_errors?, request_id}``
(see ARCHITECTURE.md browser/API contract and ADR 0012). ``code`` prefers an
explicit mapping and otherwise falls back to the DRF exception's
``default_code``.
"""

import logging
from typing import Any

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.renderers import JSONRenderer
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

logger = logging.getLogger(__name__)


class ConflictError(exceptions.APIException):
    """409 for state conflicts (duplicate membership, final-instructor guard).

    ``payload`` is an optional dict merged into the error envelope body —
    used when the contract requires structured conflict context (e.g. the
    current authorized result on a stale grading write, PLAN.md §3).
    """

    status_code = status.HTTP_409_CONFLICT
    default_code = "conflict"

    def __init__(self, detail: Any = None, *, payload: dict[str, Any] | None = None):
        super().__init__(detail)
        self.payload = payload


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
    detail: Any = exc.detail
    if isinstance(detail, dict):
        # {"detail": "..."} is DRF's non-field-error convention; surface
        # the message instead of the generic fallback. Other dict keys
        # remain field errors.
        nested = detail.get("detail")
        if nested is not None:
            if isinstance(nested, list):
                return "; ".join(str(item) for item in nested) or "Request failed."
            return str(nested)
        return "Request failed."
    if isinstance(detail, list):
        return "; ".join(str(item) for item in detail) or "Request failed."
    return str(detail)


def _force_json(request: Request) -> None:
    # Some views (e.g. the OpenAPI schema endpoint) negotiate non-JSON
    # renderers, but API errors must always use the JSON error envelope.
    request.accepted_renderer = JSONRenderer()
    request.accepted_media_type = "application/json"


def _json_error_response(request: Request, status_code: int, body: dict[str, Any]) -> Response:
    response = Response(body, status=status_code)
    _force_json(request)
    return response


def exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    # DRF converts Django's Http404/PermissionDenied internally but passes the
    # original exception to this handler; normalize first so they get the
    # envelope treatment too.
    if isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, DjangoPermissionDenied):
        exc = exceptions.PermissionDenied()

    response = drf_exception_handler(exc, context)
    request: Request = context["request"]
    request_id = getattr(request, "id", "")

    if response is None:
        # Unexpected (non-API) exception: return a safe JSON envelope so API
        # clients get the documented error shape instead of Django's HTML 500.
        # Details are logged server-side only; never leak internals to clients.
        logger.error("Unhandled API exception", exc_info=exc)
        return _json_error_response(
            request,
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            {
                "code": "internal_error",
                "detail": "An unexpected error occurred.",
                "request_id": request_id,
            },
        )
    if not isinstance(exc, exceptions.APIException):
        return response

    body: dict[str, Any] = {
        "code": _error_code(exc),
        "detail": _error_detail(exc),
        "request_id": request_id,
    }
    if isinstance(exc, exceptions.ValidationError) and isinstance(exc.detail, dict):
        # The contract declares field_errors values as string lists, but
        # DRF keeps a plain string as a bare ErrorDetail when a service
        # raises ValidationError({"field": "msg"}) — normalize so API
        # clients can always iterate/join the messages.
        body["field_errors"] = {
            key: value if isinstance(value, list) else [value] for key, value in exc.detail.items()
        }
    payload = getattr(exc, "payload", None)
    if isinstance(payload, dict):
        body.update(payload)

    response.data = body
    _force_json(request)
    return response
