"""API contract tests: health endpoint, error envelope, request IDs."""

from decimal import Decimal
from typing import Any, cast

import pytest
from django.conf import settings
from django.http import Http404
from django.test import Client, override_settings
from rest_framework import exceptions, serializers, status
from rest_framework.renderers import JSONRenderer
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from config.exceptions import exception_handler
from cornmark_runner import archive as runner_archive


@pytest.fixture
def api_client() -> Client:
    return Client()


def test_health_endpoint_is_public_and_minimal(api_client: Client) -> None:
    response = api_client.get("/api/v1/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response["X-Request-ID"]


def test_config_endpoint_is_public_and_reports_demo_mode(api_client: Client) -> None:
    response = api_client.get("/api/v1/config/")
    assert response.status_code == 200
    body = response.json()
    assert body["demo_mode"] is False
    assert body["code_project_submission_limits"] == {
        "max_upload_bytes": settings.CODE_PROJECT_MAX_SUBMISSION_BYTES,
        "max_archive_members": runner_archive.MAX_ARCHIVE_MEMBERS,
        "max_file_bytes": runner_archive.MAX_FILE_BYTES,
        "max_total_uncompressed_bytes": runner_archive.MAX_TOTAL_BYTES,
    }
    # Version stamp (ADR 0134): non-empty in every environment; "dev" is
    # the unstamped fallback, a git-describe string otherwise.
    assert isinstance(body["version"], str)
    assert body["version"]
    providers = {p["key"]: p for p in body["lms_providers"]}
    assert providers["canvas"]["credential"] == "token"
    assert providers["canvas"]["demo_allowed"] is False
    assert providers["fake"]["credential"] == "none"
    # Provider metadata is non-sensitive: no credential material fields.
    for provider in body["lms_providers"]:
        assert set(provider) == {
            "key",
            "name",
            "credential",
            "demo_allowed",
            "default_base_url",
        }


def test_config_endpoint_reports_demo_mode_when_enabled(api_client: Client) -> None:
    with override_settings(DEMO_MODE=True):
        response = api_client.get("/api/v1/config/")
    assert response.status_code == 200
    assert response.json()["demo_mode"] is True


def test_config_exposes_current_configured_project_upload_size(api_client: Client) -> None:
    with override_settings(CODE_PROJECT_MAX_SUBMISSION_BYTES=3 * 1024 * 1024):
        response = api_client.get("/api/v1/config/")
    assert response.status_code == 200
    limits = response.json()["code_project_submission_limits"]
    assert limits["max_upload_bytes"] == 3 * 1024 * 1024


def test_unauthenticated_error_uses_envelope(api_client: Client) -> None:
    response = api_client.get("/api/v1/schema/")
    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    body = response.json()
    assert body["code"] == "unauthenticated"
    assert body["detail"]
    assert body["request_id"] == response["X-Request-ID"]
    assert "field_errors" not in body


def _request_with_id(request_id: str) -> Request:
    factory = APIRequestFactory()
    request = Request(factory.get("/api/v1/"))
    cast(Any, request).id = request_id
    return request


def _handle(exc: exceptions.APIException) -> dict[str, Any]:
    response = exception_handler(exc, {"request": _request_with_id("test-request-id")})
    assert response is not None
    return cast(dict[str, Any], response.data)


def test_validation_error_envelope_has_field_errors() -> None:
    exc = exceptions.ValidationError({"email": ["Enter a valid email."]})
    body = _handle(exc)
    assert body["code"] == "validation_error"
    assert body["field_errors"] == {"email": ["Enter a valid email."]}
    assert body["request_id"] == "test-request-id"


def test_validation_error_string_field_detail_normalized_to_list() -> None:
    # Services raising ValidationError({"field": "msg"}) produce a bare
    # ErrorDetail; the envelope contract requires string lists so clients
    # can always join/iterate field_errors values.
    exc = exceptions.ValidationError({"email": "Only allowed domains may register."})
    body = _handle(exc)
    assert body["field_errors"] == {"email": ["Only allowed domains may register."]}


def test_validation_error_dict_detail_surfaces_message() -> None:
    # {"detail": "..."} is the non-field-error convention used when a
    # service failure has no form field to attach to.
    exc = exceptions.ValidationError(
        {"detail": "Batch has confirmed packets; unconfirm them first."}
    )
    body = _handle(exc)
    assert body["code"] == "validation_error"
    assert body["detail"] == "Batch has confirmed packets; unconfirm them first."


def test_validation_error_list_detail_is_joined() -> None:
    exc = exceptions.ValidationError("Nothing to update.")
    body = _handle(exc)
    assert body["code"] == "validation_error"
    assert body["detail"] == "Nothing to update."
    assert "field_errors" not in body


def test_csrf_permission_denied_maps_to_csrf_failed() -> None:
    exc = exceptions.PermissionDenied("CSRF Failed: CSRF token missing.")
    body = _handle(exc)
    assert body["code"] == "csrf_failed"


def test_throttled_error_code_and_status() -> None:
    response = exception_handler(exceptions.Throttled(), {"request": _request_with_id("rid")})
    assert response is not None
    assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert response.data["code"] == "throttled"


def test_unhandled_exception_returns_safe_500_envelope(caplog: pytest.LogCaptureFixture) -> None:
    request = _request_with_id("rid-500")
    with caplog.at_level("ERROR", logger="config.exceptions"):
        response = exception_handler(RuntimeError("boom"), {"request": request})
    assert response is not None
    assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
    assert response.data == {
        "code": "internal_error",
        "detail": "An unexpected error occurred.",
        "request_id": "rid-500",
    }
    assert "boom" not in str(response.data)
    assert "RuntimeError" in caplog.text


def test_http404_uses_error_envelope() -> None:
    response = exception_handler(Http404(), {"request": _request_with_id("rid-404")})
    assert response is not None
    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.data["code"] == "not_found"
    assert response.data["request_id"] == "rid-404"


def test_decimal_field_serializes_as_string() -> None:
    class PointsSerializer(serializers.Serializer[Any]):
        points = serializers.DecimalField(max_digits=10, decimal_places=2)

    data = PointsSerializer({"points": Decimal("12.34")}).data
    assert data == {"points": "12.34"}
    assert JSONRenderer().render(data) == b'{"points":"12.34"}'
