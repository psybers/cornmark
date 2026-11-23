"""Course and membership endpoints.

Every endpoint requires an authenticated session. Course list/detail and
member reads require course membership (instructor or TA); membership
mutations require the instructor role. Django staff/superuser flags grant
no bypass — a superadmin without membership gets the same 404/empty list
as any unrelated user (PLAN.md, ARCHITECTURE.md).
"""

from datetime import timedelta
from typing import Any, ClassVar, cast

from django.conf import settings
from django.db import models
from django.db.models import Exists, OuterRef, Prefetch, QuerySet
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.generics import ListAPIView
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses import services
from apps.courses.models import Course, CourseMember
from apps.exams.models import (
    BatchStatus,
    ExamPacket,
    ExamTemplate,
    PacketStatus,
    ScanBatch,
)
from apps.grading.models import GradingResult
from apps.lms.models import Assignment, Enrollment


class CourseSerializer(serializers.ModelSerializer[Course]):
    """Course with the requesting user's role."""

    id = serializers.CharField(read_only=True)
    role = serializers.SerializerMethodField()

    class Meta:
        model = Course
        fields: ClassVar[list[str]] = [
            "id",
            "name",
            "role",
            "has_lms",
            "lms_connection",
            "last_sync_at",
            "last_sync_error",
            "last_roster_sync_at",
            "sync_stale",
        ]
        read_only_fields: ClassVar[list[str]] = fields

    has_lms = serializers.SerializerMethodField()
    lms_connection = serializers.SerializerMethodField()
    sync_stale = serializers.SerializerMethodField()

    def get_has_lms(self, obj: Course) -> bool:
        return obj.lms_connection_id is not None

    def get_lms_connection(self, obj: Course) -> str | None:
        if obj.lms_connection_id is None:
            return None
        return str(obj.lms_connection_id)

    def get_sync_stale(self, obj: Course) -> bool:
        if obj.last_sync_at is None:
            return False
        return timezone.now() - obj.last_sync_at > timedelta(
            seconds=settings.LMS_SYNC_STALE_SECONDS
        )

    def get_role(self, obj: Course) -> str | None:
        membership = self.context.get("membership")
        if membership is None:
            mine = getattr(obj, "my_memberships", [])
            membership = mine[0] if mine else None
        return membership.role if membership else None


class MemberUserSerializer(serializers.ModelSerializer[User]):
    id = serializers.CharField(read_only=True)

    class Meta:
        model = User
        fields: ClassVar[list[str]] = ["id", "email", "first_name", "last_name"]
        read_only_fields: ClassVar[list[str]] = fields


class CourseMemberSerializer(serializers.ModelSerializer[CourseMember]):
    id = serializers.CharField(read_only=True)
    user = MemberUserSerializer(read_only=True)

    class Meta:
        model = CourseMember
        fields: ClassVar[list[str]] = ["id", "user", "role", "created_at"]
        read_only_fields: ClassVar[list[str]] = ["id", "user", "created_at"]


class AddMemberSerializer(serializers.Serializer[Any]):
    """Add an existing account to a course by email."""

    email = serializers.EmailField()
    role = serializers.ChoiceField(choices=CourseMember.Role.choices)


class UpdateMemberSerializer(serializers.Serializer[Any]):
    role = serializers.ChoiceField(choices=CourseMember.Role.choices)


def _course_and_member(request: Request, course_id: str) -> tuple[Course, CourseMember]:
    """Resolve a course the user belongs to, else 404 (no existence leak)."""
    try:
        pk = int(course_id)
    except ValueError:
        raise Http404 from None
    course = get_object_or_404(Course, pk=pk)
    membership = services.membership_for(cast(User, request.user), course)
    if membership is None:
        raise Http404
    return course, membership


def _require_instructor(membership: CourseMember) -> None:
    if membership.role != CourseMember.Role.INSTRUCTOR:
        raise exceptions.PermissionDenied("Only course instructors can manage members.")


class CourseListView(ListAPIView[Course]):
    """List courses the authenticated user belongs to (any role)."""

    serializer_class = CourseSerializer

    def get_queryset(self) -> QuerySet[Course]:
        user = cast(User, self.request.user)
        return services.courses_for_user(user).prefetch_related(
            Prefetch(
                "members",
                queryset=CourseMember.objects.filter(user=user),
                to_attr="my_memberships",
            )
        )


class CourseDetailView(APIView):
    serializer_class = CourseSerializer

    @extend_schema(responses=CourseSerializer)
    def get(self, request: Request, course_id: str) -> Response:
        course, membership = _course_and_member(request, course_id)
        serializer = CourseSerializer(
            course, context={"request": request, "membership": membership}
        )
        return Response(serializer.data)


class AssignmentSerializer(serializers.ModelSerializer[Assignment]):
    """Cached LMS assignment metadata for the assignment table (P02-03)."""

    id = serializers.CharField(read_only=True)
    # Phase-readiness flags (annotated on the list queryset) so the UI can
    # disable links for phases that cannot succeed yet.
    has_template = serializers.BooleanField(read_only=True)
    has_batches = serializers.BooleanField(read_only=True)
    has_confirmed_matches = serializers.BooleanField(read_only=True)
    has_grades = serializers.BooleanField(read_only=True)

    class Meta:
        model = Assignment
        fields: ClassVar[list[str]] = [
            "id",
            "name",
            "points_possible",
            "published",
            "external_assignment_id",
            "has_template",
            "has_batches",
            "has_confirmed_matches",
            "has_grades",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class RosterEnrollmentSerializer(serializers.ModelSerializer[Enrollment]):
    """Cached roster row for the course roster page (P02-04)."""

    id = serializers.CharField(read_only=True)
    student_name = serializers.CharField(source="student.name", read_only=True)
    provider_user_id = serializers.CharField(source="student.provider_user_id", read_only=True)
    sis_user_id = serializers.CharField(source="student.sis_user_id", read_only=True)
    login_id = serializers.CharField(source="student.login_id", read_only=True)

    class Meta:
        model = Enrollment
        fields: ClassVar[list[str]] = [
            "id",
            "student_name",
            "provider_user_id",
            "sis_user_id",
            "login_id",
            "state",
            "needs_review",
            "last_synced_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class CourseRosterView(ListAPIView[Enrollment]):
    """List cached roster enrollments for a course (any member)."""

    serializer_class = RosterEnrollmentSerializer

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        super().initial(request, *args, **kwargs)
        self.course, _membership = _course_and_member(request, str(kwargs["course_id"]))

    def get_queryset(self) -> QuerySet[Enrollment]:
        qs = (
            Enrollment.objects.filter(course=self.course)
            .select_related("student")
            .order_by("student__name", "id")
        )
        q = (self.request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(
                models.Q(student__name__icontains=q)
                | models.Q(student__login_id__icontains=q)
                | models.Q(student__sis_user_id__icontains=q)
                | models.Q(student__provider_user_id__icontains=q)
            )
        return qs


class CourseAssignmentListView(ListAPIView[Assignment]):
    """List cached assignments for a course (any member)."""

    serializer_class = AssignmentSerializer

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        super().initial(request, *args, **kwargs)
        self.course, _membership = _course_and_member(request, str(kwargs["course_id"]))

    def get_queryset(self) -> QuerySet[Assignment]:
        return Assignment.objects.filter(course=self.course).annotate(
            has_template=Exists(ExamTemplate.objects.filter(assignment=OuterRef("pk"))),
            # Only a fully split (ready) batch yields matchable packets.
            has_batches=Exists(
                ScanBatch.objects.filter(
                    template__assignment=OuterRef("pk"),
                    status=BatchStatus.READY,
                )
            ),
            has_confirmed_matches=Exists(
                ExamPacket.objects.filter(assignment=OuterRef("pk"), status=PacketStatus.CONFIRMED)
            ),
            has_grades=Exists(
                GradingResult.objects.filter(version__submission__assignment=OuterRef("pk"))
            ),
        )


class CourseMemberListView(ListAPIView[CourseMember]):
    """List members (any course role); instructors may add members."""

    serializer_class = CourseMemberSerializer

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        super().initial(request, *args, **kwargs)
        self.course, self.membership = _course_and_member(request, str(kwargs["course_id"]))

    def get_queryset(self) -> QuerySet[CourseMember]:
        return CourseMember.objects.filter(course=self.course).select_related("user")

    @extend_schema(request=AddMemberSerializer, responses={201: CourseMemberSerializer})
    def post(self, request: Request, course_id: str) -> Response:
        _require_instructor(self.membership)
        serializer = AddMemberSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        member = services.add_member(
            course=self.course,
            email=serializer.validated_data["email"],
            role=serializer.validated_data["role"],
        )
        member = CourseMember.objects.select_related("user").get(pk=member.pk)
        return Response(
            CourseMemberSerializer(member, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class CourseMemberDetailView(APIView):
    """Change a member's role or remove them (instructor only)."""

    @extend_schema(request=UpdateMemberSerializer, responses=CourseMemberSerializer)
    def patch(self, request: Request, course_id: str, member_id: str) -> Response:
        membership, member = _resolve_member(request, course_id, member_id)
        _require_instructor(membership)
        serializer = UpdateMemberSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        member = services.change_role(member=member, role=serializer.validated_data["role"])
        member = CourseMember.objects.select_related("user").get(pk=member.pk)
        return Response(CourseMemberSerializer(member, context={"request": request}).data)

    @extend_schema(request=None, responses={204: None})
    def delete(self, request: Request, course_id: str, member_id: str) -> Response:
        membership, member = _resolve_member(request, course_id, member_id)
        _require_instructor(membership)
        services.remove_member(member=member)
        return Response(status=status.HTTP_204_NO_CONTENT)


def _resolve_member(
    request: Request, course_id: str, member_id: str
) -> tuple[CourseMember, CourseMember]:
    _, membership = _course_and_member(request, course_id)
    try:
        pk = int(member_id)
    except ValueError:
        raise Http404 from None
    member = get_object_or_404(CourseMember, pk=pk, course_id=int(course_id))
    return membership, member
