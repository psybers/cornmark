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
from django.db.models import Exists, OuterRef, Prefetch, Q, QuerySet
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.generics import ListAPIView
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts import services as registration_services
from apps.accounts.models import StudentRegistration, User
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


def _require_instructor(
    membership: CourseMember, *, detail: str = "Only course instructors can manage members."
) -> None:
    if membership.role != CourseMember.Role.INSTRUCTOR:
        raise exceptions.PermissionDenied(detail)


def _course_and_instructor(request: Request, course_id: str) -> tuple[Course, CourseMember]:
    """Resolve a course the user instructs, else 404/403 like membership."""
    course, membership = _course_and_member(request, course_id)
    _require_instructor(
        membership, detail="Only course instructors can manage student registrations."
    )
    return course, membership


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


# --- student registrations (M5, ADR 0038) ---------------------------------


class RegistrationEnrollmentSerializer(serializers.ModelSerializer[Enrollment]):
    """Roster link shown to instructors deciding a registration."""

    id = serializers.CharField(read_only=True)
    student_name = serializers.CharField(source="student.name", read_only=True)

    class Meta:
        model = Enrollment
        fields: ClassVar[list[str]] = ["id", "student_name", "state"]
        read_only_fields: ClassVar[list[str]] = fields


class StudentRegistrationSerializer(serializers.ModelSerializer[StudentRegistration]):
    """Registration record for the instructor approval queue.

    Never exposes ``password_hash`` or internal user linkage beyond the
    opaque approved-enrollment summary.
    """

    id = serializers.CharField(read_only=True)
    enrollment = RegistrationEnrollmentSerializer(read_only=True)
    decided_by_email = serializers.SerializerMethodField()

    class Meta:
        model = StudentRegistration
        fields: ClassVar[list[str]] = [
            "id",
            "email",
            "name",
            "status",
            "enrollment",
            "decided_by_email",
            "decided_at",
            "created_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields

    def get_decided_by_email(self, obj: StudentRegistration) -> str | None:
        decider = obj.decided_by
        return decider.email if decider is not None else None


class ApproveRegistrationSerializer(serializers.Serializer[Any]):
    """Instructor-chosen roster enrollment for an approval."""

    enrollment_id = serializers.IntegerField()


def _registration_or_404(registration_id: str) -> StudentRegistration:
    try:
        pk = int(registration_id)
    except ValueError:
        raise Http404 from None
    return get_object_or_404(StudentRegistration, pk=pk)


def _registration_response(registration: StudentRegistration) -> Response:
    registration = StudentRegistration.objects.select_related(
        "enrollment__student", "decided_by"
    ).get(pk=registration.pk)
    return Response(StudentRegistrationSerializer(registration).data)


class CourseRegistrationListView(ListAPIView[StudentRegistration]):
    """List the pending queue plus registrations linked to this course.

    Pending registrations are course-agnostic — the roster link is chosen
    at approval — so every course instructor sees the same pending queue.
    Decided registrations surface only on the course they were linked to
    (rejected rows belong to no course and stay in the audit trail).
    Instructors only; TAs get 403, non-members 404.
    """

    serializer_class = StudentRegistrationSerializer

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        super().initial(request, *args, **kwargs)
        self.course, _membership = _course_and_instructor(request, str(kwargs["course_id"]))

    def get_queryset(self) -> QuerySet[StudentRegistration]:
        qs = (
            StudentRegistration.objects.select_related("enrollment__student", "decided_by")
            .filter(
                Q(status=StudentRegistration.Status.PENDING) | Q(enrollment__course=self.course)
            )
            .order_by("created_at", "id")
        )
        status_filter = (self.request.query_params.get("status") or "").strip()
        if status_filter:
            if status_filter not in StudentRegistration.Status.values:
                raise exceptions.ValidationError({"status": "Unknown registration status."})
            qs = qs.filter(status=status_filter)
        q = (self.request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(email__icontains=q) | Q(name__icontains=q))
        return qs


class CourseRegistrationApproveView(APIView):
    """Approve a pending registration, linking it to an enrollment in this
    course. The instructor must pick the roster enrollment explicitly —
    the claimed email/name is never used to infer the link (ADR 0038)."""

    @extend_schema(
        request=ApproveRegistrationSerializer, responses={200: StudentRegistrationSerializer}
    )
    def post(self, request: Request, course_id: str, registration_id: str) -> Response:
        course, _membership = _course_and_instructor(request, course_id)
        registration = _registration_or_404(registration_id)
        serializer = ApproveRegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        enrollment = Enrollment.objects.filter(
            pk=serializer.validated_data["enrollment_id"], course=course
        ).first()
        if enrollment is None:
            raise exceptions.ValidationError(
                {"enrollment_id": "Unknown enrollment for this course."}
            )
        registration = registration_services.approve_registration(
            registration=registration,
            enrollment=enrollment,
            actor=cast(User, request.user),
        )
        return _registration_response(registration)


class CourseRegistrationRejectView(APIView):
    """Reject a pending registration (terminal for that row)."""

    @extend_schema(request=None, responses={200: StudentRegistrationSerializer})
    def post(self, request: Request, course_id: str, registration_id: str) -> Response:
        _course, _membership = _course_and_instructor(request, course_id)
        registration = _registration_or_404(registration_id)
        registration = registration_services.reject_registration(
            registration=registration, actor=cast(User, request.user)
        )
        return _registration_response(registration)


class CourseRegistrationRevokeView(APIView):
    """Revoke an approval, disabling the learner's login immediately.

    Only reachable for registrations approved into *this* course — other
    courses' registrations 404 like any out-of-scope record.
    """

    @extend_schema(request=None, responses={200: StudentRegistrationSerializer})
    def post(self, request: Request, course_id: str, registration_id: str) -> Response:
        course, _membership = _course_and_instructor(request, course_id)
        registration = _registration_or_404(registration_id)
        enrollment = registration.enrollment
        if (
            registration.status != StudentRegistration.Status.APPROVED
            or enrollment is None
            or enrollment.course_id != course.pk
        ):
            raise Http404
        registration = registration_services.revoke_registration(
            registration=registration, actor=cast(User, request.user)
        )
        return _registration_response(registration)


class LearnerEnrollmentSerializer(serializers.ModelSerializer[Enrollment]):
    """Minimal learner-scope view of the caller's approved enrollments."""

    id = serializers.CharField(read_only=True)
    course_id = serializers.CharField(read_only=True)
    course_name = serializers.CharField(source="course.name", read_only=True)
    student_name = serializers.CharField(source="student.name", read_only=True)

    class Meta:
        model = Enrollment
        fields: ClassVar[list[str]] = [
            "id",
            "course_id",
            "course_name",
            "student_name",
            "state",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class LearnerEnrollmentListView(ListAPIView[Enrollment]):
    """List the approved learner's linked roster enrollments (ADR 0038).

    This is the whole learner scope for now: approved students see only
    their own course link and hold no staff membership, so every course
    staff endpoint continues to 404 for them. Code-project surfaces arrive
    in later phases on top of ``learner_enrollments_for_user``.
    """

    serializer_class = LearnerEnrollmentSerializer

    def get_queryset(self) -> QuerySet[Enrollment]:
        return services.learner_enrollments_for_user(cast(User, self.request.user))


class LearnerRegistrationEnrollmentSerializer(serializers.ModelSerializer[Enrollment]):
    """Learner-scope view of the registration's linked roster enrollment."""

    id = serializers.CharField(read_only=True)
    course_id = serializers.CharField(read_only=True)
    course_name = serializers.CharField(source="course.name", read_only=True)
    student_name = serializers.CharField(source="student.name", read_only=True)

    class Meta:
        model = Enrollment
        fields: ClassVar[list[str]] = [
            "id",
            "course_id",
            "course_name",
            "student_name",
            "state",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class LearnerRegistrationSerializer(serializers.ModelSerializer[StudentRegistration]):
    """The caller's own registration record for status display (ADR 0038).

    Exposes only self-asserted fields and the opaque enrollment summary —
    never ``password_hash`` or staff-side decision internals beyond the
    deciding instructor's email.
    """

    id = serializers.CharField(read_only=True)
    enrollment = LearnerRegistrationEnrollmentSerializer(read_only=True)
    decided_by_email = serializers.SerializerMethodField()

    class Meta:
        model = StudentRegistration
        fields: ClassVar[list[str]] = [
            "id",
            "email",
            "name",
            "status",
            "enrollment",
            "decided_by_email",
            "decided_at",
            "created_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields

    def get_decided_by_email(self, obj: StudentRegistration) -> str | None:
        decider = obj.decided_by
        return decider.email if decider is not None else None


class LearnerRegistrationView(APIView):
    """Return the caller's own student registration, or 404.

    Pending registrations have no ``User`` (the account is created only at
    approval), so a reachable registration here is approved in practice —
    revoked rows deactivate the login and rejected rows never get one. If
    a user ever accumulates multiple registration rows (revoke →
    re-register → re-approve), the approved row wins; otherwise the most
    recent row is returned. Users with no registration (staff, unrelated
    accounts) get the same 404 as any out-of-scope record.
    """

    serializer_class = LearnerRegistrationSerializer

    def get(self, request: Request) -> Response:
        user = cast(User, request.user)
        qs = StudentRegistration.objects.filter(user=user).select_related(
            "enrollment__course",
            "enrollment__student",
            "decided_by",
        )
        registration = (
            qs.filter(status=StudentRegistration.Status.APPROVED).first()
            or qs.order_by("-created_at", "-id").first()
        )
        if registration is None:
            raise Http404
        return Response(LearnerRegistrationSerializer(registration).data)
