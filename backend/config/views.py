"""API views for Gradely.

Only infrastructure endpoints live here; feature endpoints are added by
their owning apps under /api/v1/.
"""

from typing import Any

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from config.api_schema import ErrorEnvelopeSerializer


class HealthSerializer(serializers.Serializer[Any]):
    status = serializers.CharField()


class HealthView(APIView):
    """Liveness probe. Intentionally unauthenticated and minimal."""

    permission_classes = (AllowAny,)

    @extend_schema(responses={200: HealthSerializer, 401: ErrorEnvelopeSerializer})
    def get(self, request: Request) -> Response:
        return Response({"status": "ok"})
