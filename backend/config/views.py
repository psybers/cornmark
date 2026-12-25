"""API views for CornMark.

Only infrastructure endpoints live here; feature endpoints are added by
their owning apps under /api/v1/.
"""

from pathlib import Path
from typing import Any, get_args

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.views import defaults
from django.views.csrf import csrf_failure as django_csrf_failure
from django.views.decorators.http import require_GET
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.lms.providers import CredentialKind
from config.api_schema import ErrorEnvelopeSerializer
from cornmark_runner import archive as runner_archive


class HealthSerializer(serializers.Serializer[Any]):
    status = serializers.CharField()


class HealthView(APIView):
    """Liveness probe. Intentionally unauthenticated and minimal."""

    permission_classes = (AllowAny,)

    @extend_schema(responses={200: HealthSerializer, 401: ErrorEnvelopeSerializer})
    def get(self, request: Request) -> Response:
        return Response({"status": "ok"})


class LmsProviderSerializer(serializers.Serializer[Any]):
    """Non-sensitive provider metadata from the LMS registry."""

    key = serializers.CharField()
    name = serializers.CharField()
    credential = serializers.ChoiceField(choices=get_args(CredentialKind))
    demo_allowed = serializers.BooleanField()
    default_base_url = serializers.CharField(allow_null=True)


class CodeProjectSubmissionLimitsSerializer(serializers.Serializer[Any]):
    """Current server-side learner archive limits, in bytes/counts."""

    max_upload_bytes = serializers.IntegerField()
    max_archive_members = serializers.IntegerField()
    max_file_bytes = serializers.IntegerField()
    max_total_uncompressed_bytes = serializers.IntegerField()


class AppConfigSerializer(serializers.Serializer[Any]):
    """Public deployment flags the SPA needs before authentication."""

    demo_mode = serializers.BooleanField()
    version = serializers.CharField()
    lms_providers = LmsProviderSerializer(many=True)
    code_project_submission_limits = CodeProjectSubmissionLimitsSerializer()


class AppConfigView(APIView):
    """Return non-sensitive client configuration (e.g. demo-mode notice)."""

    permission_classes = (AllowAny,)

    @extend_schema(responses={200: AppConfigSerializer, 401: ErrorEnvelopeSerializer})
    def get(self, request: Request) -> Response:
        from apps.lms.providers import provider_choices

        return Response(
            {
                "demo_mode": settings.DEMO_MODE,
                "version": settings.VERSION,
                "lms_providers": provider_choices(),
                "code_project_submission_limits": {
                    "max_upload_bytes": settings.CODE_PROJECT_MAX_SUBMISSION_BYTES,
                    "max_archive_members": runner_archive.MAX_ARCHIVE_MEMBERS,
                    "max_file_bytes": runner_archive.MAX_FILE_BYTES,
                    "max_total_uncompressed_bytes": runner_archive.MAX_TOTAL_BYTES,
                },
            }
        )


@require_GET
def spa_index(request: HttpRequest) -> HttpResponse:
    """Serve the built React app for client-side routes (ADR 0013).

    The catch-all URL pattern excludes ``/api/`` and ``/admin/`` so API and
    admin errors are never intercepted by the SPA fallback. The response is
    never cached so a rebuilt frontend is picked up without a restart.
    """
    index_path = Path(settings.FRONTEND_DIST_DIR) / "index.html"
    if not index_path.is_file():
        raise Http404("Frontend build not found; run `pnpm build` in frontend/.")
    response = HttpResponse(index_path.read_bytes(), content_type="text/html; charset=utf-8")
    response["Cache-Control"] = "no-cache"
    # The LTI deep-link picker renders inside the platform's iframe, so it
    # must not carry X-Frame-Options: DENY (ADR 0013 catch-all would
    # otherwise block every platform embed).
    if request.path == "/lti/deep-link" or request.path.startswith("/lti/deep-link/"):
        response.xframe_options_exempt = True
    return response


def handler404(request: HttpRequest, exception: Exception) -> HttpResponse:
    """Return the JSON error envelope for unmatched API paths.

    Non-API misses (e.g. admin typos) keep Django's default 404 page.
    """
    if request.path == "/api" or request.path.startswith("/api/"):
        return JsonResponse(
            {
                "code": "not_found",
                "detail": "Not found.",
                "request_id": getattr(request, "id", ""),
            },
            status=404,
        )
    return defaults.page_not_found(request, exception)


def csrf_failure(request: HttpRequest, reason: str = "") -> HttpResponse:
    """Return the JSON error envelope for CSRF failures on API paths.

    Django's CsrfViewMiddleware rejects unsafe requests before DRF runs,
    so without this hook API clients would get Django's HTML 403 instead of
    the documented error envelope. Non-API paths keep the default page.
    """
    if request.path == "/api" or request.path.startswith("/api/"):
        return JsonResponse(
            {
                "code": "csrf_failed",
                "detail": "CSRF verification failed.",
                "request_id": getattr(request, "id", ""),
            },
            status=403,
        )
    return django_csrf_failure(request)
