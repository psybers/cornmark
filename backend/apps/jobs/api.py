"""Course-scoped job endpoints (P02-02).

Members may list/read jobs; creating and cancelling require the
instructor role. Responses expose status/progress only — never tokens,
provider payloads, or file contents.
"""

from typing import Any, ClassVar, cast

from django.db.models import QuerySet
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.generics import ListAPIView
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses import services as course_services
from apps.courses.models import Course, CourseMember
from apps.jobs import services
from apps.jobs.models import Job, JobItem


class JobSerializer(serializers.ModelSerializer[Job]):
    id = serializers.CharField(read_only=True)

    class Meta:
        model = Job
        fields: ClassVar[list[str]] = [
            "id",
            "kind",
            "status",
            "total_items",
            "completed_items",
            "error",
            "created_at",
            "started_at",
            "finished_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class JobItemSerializer(serializers.ModelSerializer[JobItem]):
    id = serializers.CharField(read_only=True)

    class Meta:
        model = JobItem
        fields: ClassVar[list[str]] = ["id", "key", "position", "status", "attempts", "error"]
        read_only_fields: ClassVar[list[str]] = fields


class JobDetailSerializer(JobSerializer):
    items = JobItemSerializer(many=True, read_only=True)

    class Meta(JobSerializer.Meta):
        fields: ClassVar[list[str]] = [*JobSerializer.Meta.fields, "items"]


class JobCreateSerializer(serializers.Serializer[Any]):
    kind = serializers.CharField(max_length=64)


def _course_and_member(request: Request, course_id: str) -> tuple[Course, CourseMember]:
    try:
        pk = int(course_id)
    except ValueError:
        raise Http404 from None
    course = get_object_or_404(Course, pk=pk)
    membership = course_services.membership_for(cast(User, request.user), course)
    if membership is None:
        raise Http404
    return course, membership


def _require_instructor(membership: CourseMember) -> None:
    if membership.role != CourseMember.Role.INSTRUCTOR:
        from rest_framework import exceptions

        raise exceptions.PermissionDenied("Only course instructors can manage jobs.")


def _get_job(course: Course, job_id: str) -> Job:
    try:
        pk = int(job_id)
    except ValueError:
        raise Http404 from None
    return get_object_or_404(Job, pk=pk, course=course)


class CourseJobListCreateView(ListAPIView[Job]):
    """List course jobs (any member); create is instructor-only."""

    serializer_class = JobSerializer

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        super().initial(request, *args, **kwargs)
        self.course, self.membership = _course_and_member(request, str(kwargs["course_id"]))

    def get_queryset(self) -> QuerySet[Job]:
        return Job.objects.filter(course=self.course)

    @extend_schema(request=JobCreateSerializer, responses={201: JobSerializer})
    def post(self, request: Request, course_id: str) -> Response:
        _require_instructor(self.membership)
        serializer = JobCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        job, created = services.create_job(
            course=self.course,
            kind=serializer.validated_data["kind"],
            actor=cast(User, request.user),
        )
        return Response(
            JobSerializer(job, context={"request": request}).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class CourseJobDetailView(APIView):
    @extend_schema(responses=JobDetailSerializer)
    def get(self, request: Request, course_id: str, job_id: str) -> Response:
        _, _membership = _course_and_member(request, course_id)
        job = _get_job(get_object_or_404(Course, pk=int(course_id)), job_id)
        return Response(JobDetailSerializer(job, context={"request": request}).data)


class CourseJobCancelView(APIView):
    @extend_schema(request=None, responses=JobSerializer)
    def post(self, request: Request, course_id: str, job_id: str) -> Response:
        course, membership = _course_and_member(request, course_id)
        _require_instructor(membership)
        job = services.request_cancel(_get_job(course, job_id))
        return Response(JobSerializer(job, context={"request": request}).data)
