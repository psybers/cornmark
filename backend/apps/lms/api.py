"""LMS connection endpoints (P02-01).

A connection belongs to one instructor-owner; every endpoint is scoped to
``request.user`` so other users get 404 (no existence leak). Tokens are
write-only inputs — the API never returns credential material. Status is
the reconnect signal: ``revoked``/``error`` mean the owner must update
the token before sync can proceed.
"""

from typing import Any, ClassVar, cast

from django.db.models import QuerySet
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.generics import ListAPIView, ListCreateAPIView
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.jobs import services as job_services
from apps.jobs.api import JobSerializer
from apps.jobs.models import Job
from apps.lms import services
from apps.lms.models import LmsConnection


class LmsConnectionSerializer(serializers.ModelSerializer[LmsConnection]):
    id = serializers.CharField(read_only=True)

    class Meta:
        model = LmsConnection
        fields: ClassVar[list[str]] = [
            "id",
            "provider",
            "base_url",
            "status",
            "created_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class ConnectionCreateSerializer(serializers.Serializer[Any]):
    provider = serializers.ChoiceField(choices=LmsConnection.Provider.values)
    base_url = serializers.CharField(max_length=2048)
    token = serializers.CharField(required=False, allow_blank=False)


class ConnectionUpdateSerializer(serializers.Serializer[Any]):
    base_url = serializers.CharField(required=False, max_length=2048)
    token = serializers.CharField(required=False, allow_blank=False)


def _owned_connection(request: Request, connection_id: int) -> LmsConnection:
    return get_object_or_404(LmsConnection, pk=connection_id, owner=cast(User, request.user))


class ConnectionListCreateView(ListCreateAPIView[LmsConnection]):
    """List the caller's connections; create + verify a new one."""

    serializer_class = LmsConnectionSerializer

    def get_queryset(self) -> QuerySet[LmsConnection]:
        return LmsConnection.objects.filter(owner=cast(User, self.request.user))

    @extend_schema(request=ConnectionCreateSerializer, responses={201: LmsConnectionSerializer})
    def post(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        serializer = ConnectionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        connection = services.create_connection(
            owner=cast(User, request.user), **serializer.validated_data
        )
        return Response(
            LmsConnectionSerializer(connection, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class ConnectionDetailView(APIView):
    """Read, reconnect (PATCH token/base_url), or delete own connection."""

    @extend_schema(responses=LmsConnectionSerializer)
    def get(self, request: Request, connection_id: int) -> Response:
        connection = _owned_connection(request, connection_id)
        return Response(LmsConnectionSerializer(connection, context={"request": request}).data)

    @extend_schema(request=ConnectionUpdateSerializer, responses=LmsConnectionSerializer)
    def patch(self, request: Request, connection_id: int) -> Response:
        connection = _owned_connection(request, connection_id)
        serializer = ConnectionUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        connection = services.update_connection(connection, **serializer.validated_data)
        return Response(LmsConnectionSerializer(connection, context={"request": request}).data)

    @extend_schema(request=None, responses={204: None})
    def delete(self, request: Request, connection_id: int) -> Response:
        services.delete_connection(_owned_connection(request, connection_id))
        return Response(status=status.HTTP_204_NO_CONTENT)


class ConnectionSyncView(APIView):
    """Start (or return the active) connection metadata sync job (P02-03)."""

    @extend_schema(request=None, responses={201: JobSerializer, 200: JobSerializer})
    def post(self, request: Request, connection_id: int) -> Response:
        connection = _owned_connection(request, connection_id)
        job, created = job_services.create_job(
            kind="lms.connection_metadata",
            actor=cast(User, request.user),
            lms_connection=connection,
        )
        return Response(
            JobSerializer(job, context={"request": request}).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class ConnectionJobListView(ListAPIView[Job]):
    """List connection-scoped jobs for the owner (sync progress)."""

    serializer_class = JobSerializer

    def get_queryset(self) -> QuerySet[Job]:
        connection = _owned_connection(self.request, int(self.kwargs["connection_id"]))
        return Job.objects.filter(lms_connection=connection)
