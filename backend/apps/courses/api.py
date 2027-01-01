"""Course and membership endpoints.

Every endpoint requires an authenticated session. Course list/detail and
member reads require course membership (instructor or TA); staff-membership
mutations require the instructor role. Student join-request decisions are
shared by instructors and TAs (ADR 0128). Django staff/superuser flags grant
no bypass — a superadmin without membership gets the same 404/empty list
as any unrelated user (PLAN.md, ARCHITECTURE.md).
"""

from datetime import timedelta
from typing import Any, BinaryIO, ClassVar, cast

from django.conf import settings
from django.db import IntegrityError, models
from django.db.models import Count, Exists, OuterRef, Prefetch, Q, QuerySet
from django.http import FileResponse, Http404, HttpResponse, HttpResponseBase
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import exceptions, serializers, status
from rest_framework.generics import GenericAPIView, ListAPIView, RetrieveAPIView
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts import services as registration_services
from apps.accounts.models import CourseJoinRequest, StudentRegistration, User
from apps.assignments.models import Question
from apps.courses import grading_setup, services, workflow_progress
from apps.courses import permissions as course_permissions
from apps.courses.models import (
    Course,
    CourseInvite,
    CourseMember,
    CourseObserverGrant,
)
from apps.exams import services as exam_services
from apps.exams.models import (
    BatchStatus,
    ExamPacket,
    ExamTemplate,
    PacketStatus,
    ScanBatch,
)
from apps.exams.render import RenderError
from apps.grading import regrade as regrade_services
from apps.grading import services as grading_services
from apps.grading.models import ExamGradeRelease, ExportItem, GradingResult, ReviewApproval
from apps.jobs.models import Job
from apps.lms.crypto import LMSCredentialError, decrypt_token
from apps.lms.models import (
    Assignment,
    Enrollment,
    StaffEnrollment,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)
from apps.lms.page_text import page_text_document
from apps.pdfassignments.models import PdfAssignment
from apps.projects.models import CodeAttempt, CodeProject, ManualScore, ProjectSyncPrompt, TestRun
from apps.quizzes.models import Quiz, QuizAnswerGrade, QuizAttempt
from apps.storage import UnsafeObjectKeyError, default_store
from config.exceptions import ConflictError

# Course-scoped job kinds that make homepage polling worthwhile: they
# update sync state and can create sync prompts. Mirrors the overview
# page's SYNC_KINDS.
_COURSE_SYNC_JOB_KINDS = ("lms.course_metadata", "lms.roster_sync")


class CourseSerializer(serializers.ModelSerializer[Course]):
    """Course with the requesting user's role.

    ``name``/``description``/``term``/``year`` are the *effective* course
    settings — instructor overrides layered over LMS-synced defaults —
    so every page that displays them shows what the settings page shows.
    """

    id = serializers.CharField(read_only=True)
    role = serializers.SerializerMethodField()
    name = serializers.CharField(source="display_name", read_only=True)
    description = serializers.CharField(read_only=True)
    term = serializers.ChoiceField(choices=Course.Term.choices, read_only=True, allow_null=True)
    year = serializers.IntegerField(read_only=True, allow_null=True)

    class Meta:
        model = Course
        fields: ClassVar[list[str]] = [
            "id",
            "name",
            "description",
            "term",
            "year",
            "role",
            "has_lms",
            "lms_connection",
            "lms_provider",
            "lms_time_zone",
            "last_sync_at",
            "last_sync_error",
            "last_roster_sync_at",
            "sync_stale",
            "pending_sync_prompt_count",
            "sync_in_progress",
            "can_release_grades",
            "can_export_grades",
            "can_manage_extensions",
            "can_update_roster",
        ]
        read_only_fields: ClassVar[list[str]] = fields

    has_lms = serializers.SerializerMethodField()
    lms_connection = serializers.SerializerMethodField()
    sync_stale = serializers.SerializerMethodField()
    pending_sync_prompt_count = serializers.SerializerMethodField()
    sync_in_progress = serializers.SerializerMethodField()
    can_release_grades = serializers.SerializerMethodField()
    can_export_grades = serializers.SerializerMethodField()
    can_manage_extensions = serializers.SerializerMethodField()
    can_update_roster = serializers.SerializerMethodField()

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

    def get_pending_sync_prompt_count(self, obj: Course) -> int:
        # The list view annotates this; detail/other callers fall back to
        # a single count query.
        annotated = getattr(obj, "_pending_sync_prompt_count", None)
        if isinstance(annotated, int):
            return annotated
        return ProjectSyncPrompt.objects.filter(
            project__course=obj, status=ProjectSyncPrompt.Status.PENDING
        ).count()

    def get_sync_in_progress(self, obj: Course) -> bool:
        # The list view annotates this; detail/other callers fall back to
        # a single exists query. Course syncs are what surface prompts, so
        # the homepage polls fast while this is true.
        annotated = getattr(obj, "_sync_in_progress", None)
        if isinstance(annotated, bool):
            return annotated
        return Job.objects.filter(
            course=obj,
            kind__in=_COURSE_SYNC_JOB_KINDS,
            status__in=Job.ACTIVE_STATUSES,
        ).exists()

    def _membership(self, obj: Course) -> CourseMember | None:
        membership = self.context.get("membership")
        if membership is None:
            mine = getattr(obj, "my_memberships", [])
            membership = mine[0] if mine else None
        return membership

    def get_role(self, obj: Course) -> str | None:
        membership = self._membership(obj)
        return membership.role if membership else None

    def get_can_release_grades(self, obj: Course) -> bool:
        membership = self._membership(obj)
        return bool(
            membership and course_permissions.can_release_grades(course=obj, membership=membership)
        )

    def get_can_export_grades(self, obj: Course) -> bool:
        membership = self._membership(obj)
        return bool(
            membership and course_permissions.can_export_grades(course=obj, membership=membership)
        )

    def get_can_manage_extensions(self, obj: Course) -> bool:
        membership = self._membership(obj)
        return bool(
            membership
            and course_permissions.can_manage_extensions(course=obj, membership=membership)
        )

    def get_can_update_roster(self, obj: Course) -> bool:
        membership = self._membership(obj)
        return bool(
            membership and course_permissions.can_update_roster(course=obj, membership=membership)
        )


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
        fields: ClassVar[list[str]] = [
            "id",
            "user",
            "role",
            "sis_user_id",
            "manually_added",
            "created_at",
        ]
        read_only_fields: ClassVar[list[str]] = [
            "id",
            "user",
            "sis_user_id",
            "manually_added",
            "created_at",
        ]


class AddMemberSerializer(serializers.Serializer[Any]):
    """Add an existing account to a course by email."""

    email = serializers.EmailField()
    role = serializers.ChoiceField(choices=CourseMember.Role.choices)


class ManualRosterAddSerializer(serializers.Serializer[Any]):
    """Staff-entered person to add to the course roster (ADR 0130/0136)."""

    name = serializers.CharField(max_length=255)
    role = serializers.ChoiceField(choices=("student", "instructor", "ta"))
    email = serializers.EmailField(max_length=254)
    sis_user_id = serializers.CharField(max_length=255, required=False, allow_blank=True)


class UpdateMemberSerializer(serializers.Serializer[Any]):
    role = serializers.ChoiceField(choices=CourseMember.Role.choices, required=False)
    sis_user_id = serializers.CharField(max_length=255, required=False, allow_blank=True)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if "role" not in attrs and "sis_user_id" not in attrs:
            raise exceptions.ValidationError("Provide role or sis_user_id.")
        return attrs


class UpdateRosterEnrollmentSerializer(serializers.Serializer[Any]):
    """Editable fields on a CornMark-native manual student row (ADR 0131)."""

    name = serializers.CharField(max_length=255, required=False)
    email = serializers.EmailField(max_length=254, required=False)
    sis_user_id = serializers.CharField(max_length=255, required=False, allow_blank=True)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if "name" not in attrs and "email" not in attrs and "sis_user_id" not in attrs:
            raise exceptions.ValidationError("Provide name, email, or sis_user_id.")
        return attrs


class UpdateStaffEnrollmentSerializer(serializers.Serializer[Any]):
    """Local role override for a provider-reported staff row (ADR 0131)."""

    role = serializers.ChoiceField(choices=StaffEnrollment.Role.choices)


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


def _course_and_student_join_manager(
    request: Request, course_id: str
) -> tuple[Course, CourseMember]:
    """Resolve a course whose staff may decide student join requests.

    Course roles are currently only instructor/TA; the explicit role check
    keeps this student-roster boundary narrow if another membership role is
    added later. Non-members still receive the hidden-course 404.
    """
    course, membership = _course_and_member(request, course_id)
    if membership.role not in {CourseMember.Role.INSTRUCTOR, CourseMember.Role.TA}:
        raise exceptions.PermissionDenied(
            "Only course instructors and TAs can manage student join requests."
        )
    return course, membership


class CourseCreateSerializer(serializers.Serializer[Any]):
    """Create a CornMark-native course with no LMS/LTI connection."""

    name = serializers.CharField(max_length=255)
    description = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    term = serializers.ChoiceField(choices=Course.Term.choices, required=False, allow_null=True)
    year = serializers.IntegerField(required=False, allow_null=True, min_value=1900, max_value=2100)


class CourseListView(ListAPIView[Course]):
    """List courses the authenticated user belongs to (any role), or
    create a disconnected CornMark-native course (ADR 0109)."""

    serializer_class = CourseSerializer

    @extend_schema(request=CourseCreateSerializer, responses={201: CourseSerializer})
    def post(self, request: Request) -> Response:
        serializer = CourseCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        course, member = services.create_course(
            creator=cast(User, request.user), **serializer.validated_data
        )
        return Response(
            CourseSerializer(course, context={"request": request, "membership": member}).data,
            status=status.HTTP_201_CREATED,
        )

    def get_queryset(self) -> QuerySet[Course]:
        user = cast(User, self.request.user)
        return (
            services.courses_for_user(user)
            .prefetch_related(
                Prefetch(
                    "members",
                    queryset=CourseMember.objects.filter(user=user),
                    to_attr="my_memberships",
                )
            )
            .annotate(
                _pending_sync_prompt_count=Count(
                    "code_projects__sync_prompts",
                    filter=Q(code_projects__sync_prompts__status=ProjectSyncPrompt.Status.PENDING),
                    distinct=True,
                ),
                _sync_in_progress=Exists(
                    Job.objects.filter(
                        course=OuterRef("pk"),
                        kind__in=_COURSE_SYNC_JOB_KINDS,
                        status__in=Job.ACTIVE_STATUSES,
                    )
                ),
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
    # List annotations so the UI can gate phase links and project-mapped rows.
    has_template = serializers.BooleanField(read_only=True)
    has_batches = serializers.BooleanField(read_only=True)
    has_confirmed_matches = serializers.BooleanField(read_only=True)
    has_outline = serializers.BooleanField(read_only=True)
    has_grades = serializers.BooleanField(read_only=True)
    grading_complete = serializers.SerializerMethodField()
    has_submissions = serializers.BooleanField(read_only=True)
    has_code_project = serializers.BooleanField(read_only=True)
    has_pdf_assignment = serializers.BooleanField(read_only=True)
    has_quiz = serializers.BooleanField(read_only=True)

    class Meta:
        model = Assignment
        fields: ClassVar[list[str]] = [
            "id",
            "name",
            "points_possible",
            "published",
            "lms_linked",
            "external_assignment_id",
            "unlock_at",
            "due_at",
            "ingestion_mode",
            "has_template",
            "has_batches",
            "has_confirmed_matches",
            "has_outline",
            "has_grades",
            "grading_complete",
            "has_submissions",
            "has_code_project",
            "has_pdf_assignment",
            "has_quiz",
        ]
        read_only_fields: ClassVar[list[str]] = fields

    def get_grading_complete(self, obj: Assignment) -> bool:
        # List/detail views put one bulk-computed mapping in serializer
        # context. The fallback keeps direct serializer use correct at the
        # cost of one single-assignment calculation.
        completion = self.context.get("grading_completion")
        if isinstance(completion, dict):
            attached = completion.get(obj.pk)
            if isinstance(attached, bool):
                return attached
        return workflow_progress.grading_completion_for_assignments(assignments=[obj])[obj.pk]


class ExamAttentionSerializer(serializers.Serializer[Any]):
    """Compact staff attention summary for one exam-mapped assignment.

    Counts intentionally contain no student names or identifiers, so the
    exam list can use them under anonymous grading. Completion counts are
    derived from the same authoritative review dataset as Review & export.
    """

    assignment_id = serializers.IntegerField(read_only=True)
    unresolved_batch_count = serializers.IntegerField(read_only=True)
    unverified_packet_count = serializers.IntegerField(read_only=True)
    eligible_count = serializers.IntegerField(read_only=True)
    complete_count = serializers.IntegerField(read_only=True)
    incomplete_count = serializers.IntegerField(read_only=True)
    approval_state = serializers.ChoiceField(
        choices=("missing", "stale", "current"), read_only=True
    )
    export_failed_count = serializers.IntegerField(read_only=True)
    export_uncertain_count = serializers.IntegerField(read_only=True)
    needs_reexport_count = serializers.IntegerField(read_only=True)


class RosterReviewChangeSerializer(serializers.Serializer[Any]):
    """One provider-observed roster change awaiting staff acknowledgment."""

    field = serializers.ChoiceField(
        choices=("name", "sis_user_id", "login_id", "state", "section"),
        read_only=True,
    )
    previous = serializers.CharField(read_only=True, allow_null=True)
    current = serializers.CharField(read_only=True, allow_null=True)


class RosterEnrollmentSerializer(serializers.ModelSerializer[Enrollment]):
    """Cached roster row for the course roster page (P02-04).

    Always shows the real name — the roster is the staff reference for
    *who* is enrolled, even while anonymous grading anonymizes grading
    surfaces (ADR 0065).
    """

    id = serializers.CharField(read_only=True)
    student_name = serializers.CharField(source="student.name", read_only=True)
    provider_user_id = serializers.CharField(source="student.provider_user_id", read_only=True)
    sis_user_id = serializers.CharField(source="student.sis_user_id", read_only=True)
    login_id = serializers.CharField(source="student.login_id", read_only=True)
    manually_added = serializers.BooleanField(source="student.manually_added", read_only=True)
    section = serializers.CharField(read_only=True)
    review_changes = RosterReviewChangeSerializer(many=True, read_only=True)

    class Meta:
        model = Enrollment
        fields: ClassVar[list[str]] = [
            "id",
            "student_name",
            "provider_user_id",
            "sis_user_id",
            "login_id",
            "manually_added",
            "section",
            "state",
            "needs_review",
            "review_changes",
            "last_synced_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class RosterEnrollmentDeleteResponseSerializer(serializers.Serializer[Any]):
    deleted = serializers.BooleanField(read_only=True)
    deactivated = serializers.BooleanField(read_only=True)
    enrollment = RosterEnrollmentSerializer(read_only=True, allow_null=True)


class ManualRosterAddResponseSerializer(serializers.Serializer[Any]):
    """Created roster/member row plus account-delivery metadata."""

    role = serializers.ChoiceField(choices=("student", "instructor", "ta"), read_only=True)
    enrollment = RosterEnrollmentSerializer(read_only=True, allow_null=True)
    member = CourseMemberSerializer(read_only=True, allow_null=True)
    account_created = serializers.BooleanField(read_only=True)
    password_reset_queued = serializers.BooleanField(read_only=True)


class CourseRosterView(ListAPIView[Enrollment]):
    """List cached roster enrollments for a course (any member)."""

    serializer_class = RosterEnrollmentSerializer

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        super().initial(request, *args, **kwargs)
        self.course, _membership = _course_and_member(request, str(kwargs["course_id"]))

    def get_queryset(self) -> QuerySet[Enrollment]:
        qs = (
            Enrollment.objects.filter(course=self.course)
            .select_related("student", "course")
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


class StaffEnrollmentSerializer(serializers.ModelSerializer[StaffEnrollment]):
    """Cached provider staff row (instructor/TA) for the roster page.

    Provider-reported roster state only — these people may or may not
    hold CornMark accounts; membership is managed separately.
    """

    id = serializers.CharField(read_only=True)

    class Meta:
        model = StaffEnrollment
        fields: ClassVar[list[str]] = [
            "id",
            "name",
            "provider_user_id",
            "sis_user_id",
            "login_id",
            "role",
            "state",
            "last_synced_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class CourseRosterStaffView(ListAPIView[StaffEnrollment]):
    """List cached provider staff enrollments for a course (any member)."""

    serializer_class = StaffEnrollmentSerializer

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        super().initial(request, *args, **kwargs)
        self.course, _membership = _course_and_member(request, str(kwargs["course_id"]))

    def get_queryset(self) -> QuerySet[StaffEnrollment]:
        qs = StaffEnrollment.objects.filter(course=self.course).order_by("name", "id")
        q = (self.request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(
                models.Q(name__icontains=q)
                | models.Q(login_id__icontains=q)
                | models.Q(sis_user_id__icontains=q)
                | models.Q(provider_user_id__icontains=q)
            )
        return qs


class ObserverTargetSerializer(serializers.Serializer[Any]):
    enrollment_id = serializers.IntegerField(read_only=True)
    student_name = serializers.CharField(read_only=True)


class CourseObserverGrantSerializer(serializers.ModelSerializer[CourseObserverGrant]):
    """Observer access row shown to course instructors on the roster page."""

    id = serializers.CharField(read_only=True)
    user_name = serializers.SerializerMethodField()
    user_email = serializers.CharField(source="user.email", read_only=True)
    targets = serializers.SerializerMethodField()

    class Meta:
        model = CourseObserverGrant
        fields: ClassVar[list[str]] = [
            "id",
            "user_name",
            "user_email",
            "source",
            "state",
            "provider_user_id",
            "provider_name",
            "targets",
            "last_synced_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields

    def get_user_name(self, obj: CourseObserverGrant) -> str:
        return obj.user.get_full_name() or obj.provider_name or obj.user.email

    def get_targets(self, obj: CourseObserverGrant) -> list[dict[str, Any]]:
        return [
            {
                "enrollment_id": target.enrollment_id,
                "student_name": target.enrollment.student.name,
            }
            for target in obj.targets.all()
            if target.enrollment.state == Enrollment.State.ACTIVE
        ]


class ManualObserverSerializer(serializers.Serializer[Any]):
    """Instructor-entered observer identity and explicit target students."""

    name = serializers.CharField(max_length=255)
    email = serializers.EmailField(max_length=254)
    enrollment_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), min_length=1, max_length=500
    )


class ObserverTargetUpdateSerializer(serializers.Serializer[Any]):
    """Replacement staff-selected target list; empty means observe nobody."""

    enrollment_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), max_length=500
    )


class ManualObserverResponseSerializer(serializers.Serializer[Any]):
    grant = CourseObserverGrantSerializer(read_only=True)
    account_created = serializers.BooleanField(read_only=True)
    password_reset_queued = serializers.BooleanField(read_only=True)


class CourseObserverListCreateView(APIView):
    """Instructor-only observer roster management (ADRs 0137/0143)."""

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        super().initial(request, *args, **kwargs)
        self.course, self.membership = _course_and_member(request, str(kwargs["course_id"]))
        _require_instructor(self.membership, detail="Only course instructors can manage observers.")

    @extend_schema(responses={200: CourseObserverGrantSerializer(many=True)})
    def get(self, request: Request, course_id: str) -> Response:
        grants = (
            CourseObserverGrant.objects.filter(course=self.course)
            .select_related("user")
            .prefetch_related("targets__enrollment__student")
            .order_by("user__email", "id")
        )
        return Response(CourseObserverGrantSerializer(grants, many=True).data)

    @extend_schema(
        request=ManualObserverSerializer, responses={201: ManualObserverResponseSerializer}
    )
    def post(self, request: Request, course_id: str) -> Response:
        serializer = ManualObserverSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        grant, account_created = services.add_manual_observer(
            course=self.course,
            name=data["name"],
            email=data["email"],
            enrollment_ids=data["enrollment_ids"],
            actor=cast(User, request.user),
            app_origin=settings.APP_ORIGIN or request.build_absolute_uri("/").rstrip("/"),
        )
        grant = (
            CourseObserverGrant.objects.select_related("user")
            .prefetch_related("targets__enrollment__student")
            .get(pk=grant.pk)
        )
        return Response(
            {
                "grant": CourseObserverGrantSerializer(grant).data,
                "account_created": account_created,
                "password_reset_queued": account_created,
            },
            status=status.HTTP_201_CREATED,
        )


class CourseObserverDetailView(APIView):
    """PATCH edits observer targets; DELETE revokes manual access (instructor-only)."""

    def _resolve(self, request: Request, course_id: str, grant_id: str) -> CourseObserverGrant:
        _course, membership = _course_and_member(request, course_id)
        _require_instructor(membership, detail="Only course instructors can manage observers.")
        try:
            pk = int(grant_id)
        except ValueError:
            raise Http404 from None
        return get_object_or_404(
            CourseObserverGrant.objects.select_related("course", "user").prefetch_related(
                "targets__enrollment__student"
            ),
            pk=pk,
            course_id=int(course_id),
        )

    @extend_schema(
        request=ObserverTargetUpdateSerializer, responses={200: CourseObserverGrantSerializer}
    )
    def patch(self, request: Request, course_id: str, grant_id: str) -> Response:
        grant = self._resolve(request, course_id, grant_id)
        serializer = ObserverTargetUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        updated = services.update_observer_targets(
            grant=grant,
            enrollment_ids=serializer.validated_data["enrollment_ids"],
            actor=cast(User, request.user),
        )
        return Response(CourseObserverGrantSerializer(updated).data)

    @extend_schema(request=None, responses={200: CourseObserverGrantSerializer})
    def delete(self, request: Request, course_id: str, grant_id: str) -> Response:
        grant = self._resolve(request, course_id, grant_id)
        updated = services.revoke_manual_observer(grant=grant, actor=cast(User, request.user))
        return Response(CourseObserverGrantSerializer(updated).data)


class ObserverCourseSerializer(serializers.Serializer[Any]):
    """One course where the caller has active observer access."""

    id = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True)
    targets = ObserverTargetSerializer(many=True, read_only=True)


class ObserverCourseListView(APIView):
    """List observable courses/students for the authenticated observer."""

    @extend_schema(responses={200: ObserverCourseSerializer(many=True)})
    def get(self, request: Request) -> Response:
        user = cast(User, request.user)
        rows: dict[int, dict[str, Any]] = {}
        grants = services.observer_grants_for_user(user)
        for grant in grants:
            row = rows.setdefault(
                grant.course_id,
                {
                    "id": str(grant.course_id),
                    "name": grant.course.display_name,
                    "targets": {},
                },
            )
            candidates = [
                target.enrollment
                for target in grant.targets.all()
                if target.enrollment.state == Enrollment.State.ACTIVE
            ]
            for enrollment in candidates:
                row["targets"][enrollment.pk] = {
                    "enrollment_id": enrollment.pk,
                    "student_name": enrollment.student.name,
                }
        payload = [
            {**row, "targets": list(row["targets"].values())}
            for row in sorted(rows.values(), key=lambda item: (item["name"], item["id"]))
        ]
        return Response(payload)


class CourseRosterEnrollmentDetailView(APIView):
    """Edit or locally delete a student roster enrollment (policy-gated)."""

    @extend_schema(request=UpdateRosterEnrollmentSerializer, responses=RosterEnrollmentSerializer)
    def patch(self, request: Request, course_id: str, enrollment_id: str) -> Response:
        course, membership, enrollment = _resolve_roster_enrollment(
            request, course_id, enrollment_id
        )
        course_permissions.require_roster_update(course=course, membership=membership)
        serializer = UpdateRosterEnrollmentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        updated = services.update_manual_student_enrollment(
            enrollment=enrollment, data=serializer.validated_data
        )
        return Response(RosterEnrollmentSerializer(updated).data)

    @extend_schema(request=None, responses={200: RosterEnrollmentDeleteResponseSerializer})
    def delete(self, request: Request, course_id: str, enrollment_id: str) -> Response:
        course, membership, enrollment = _resolve_roster_enrollment(
            request, course_id, enrollment_id
        )
        course_permissions.require_roster_update(course=course, membership=membership)
        result = services.delete_roster_enrollment(enrollment=enrollment)
        payload = {
            "deleted": result.deleted,
            "deactivated": result.deactivated,
            "enrollment": (
                RosterEnrollmentSerializer(result.enrollment).data
                if result.enrollment is not None
                else None
            ),
        }
        return Response(payload)


class CourseRosterStaffDetailView(APIView):
    """Override or delete a provider-reported staff roster row (instructor only)."""

    @extend_schema(request=UpdateStaffEnrollmentSerializer, responses=StaffEnrollmentSerializer)
    def patch(self, request: Request, course_id: str, staff_enrollment_id: str) -> Response:
        _course, membership, staff_enrollment = _resolve_staff_enrollment(
            request, course_id, staff_enrollment_id
        )
        _require_instructor(membership, detail="Only course instructors can edit roster entries.")
        serializer = UpdateStaffEnrollmentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        updated = services.update_provider_staff_role(
            staff_enrollment=staff_enrollment,
            role=serializer.validated_data["role"],
        )
        return Response(StaffEnrollmentSerializer(updated).data)

    @extend_schema(request=None, responses={204: None})
    def delete(self, request: Request, course_id: str, staff_enrollment_id: str) -> Response:
        _course, membership, staff_enrollment = _resolve_staff_enrollment(
            request, course_id, staff_enrollment_id
        )
        _require_instructor(membership, detail="Only course instructors can delete roster entries.")
        services.delete_provider_staff_enrollment(staff_enrollment=staff_enrollment)
        return Response(status=status.HTTP_204_NO_CONTENT)


class RosterReviewRequestSerializer(serializers.Serializer[Any]):
    """Scope for clearing roster review flags.

    Exactly one mode: ``enrollment_ids`` names specific rows, or
    ``all_flagged`` clears every flagged enrollment in the course.
    """

    enrollment_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
        max_length=1000,
    )
    all_flagged = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        has_ids = "enrollment_ids" in attrs
        ids = attrs.get("enrollment_ids") or []
        if attrs["all_flagged"] and has_ids:
            raise exceptions.ValidationError(
                "Provide either enrollment_ids or all_flagged, not both."
            )
        if not attrs["all_flagged"] and not ids:
            raise exceptions.ValidationError("Provide enrollment_ids or set all_flagged.")
        return attrs


class RosterReviewResultSerializer(serializers.Serializer[Any]):
    cleared = serializers.IntegerField()


class CourseRosterReviewView(APIView):
    """Staff acknowledgment of roster ``needs_review`` flags (policy-gated).

    Roster sync flags enrollments whose identity fields, state, or section
    changed; authorized staff review the row and clear the flag here.
    Scoped to the course — ids from other courses are rejected.
    """

    @extend_schema(
        request=RosterReviewRequestSerializer, responses={200: RosterReviewResultSerializer}
    )
    def post(self, request: Request, course_id: str) -> Response:
        course, membership = _course_and_member(request, course_id)
        course_permissions.require_roster_update(course=course, membership=membership)
        serializer = RosterReviewRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        cleared = services.acknowledge_roster_review(
            course=course,
            enrollment_ids=None if data["all_flagged"] else data["enrollment_ids"],
        )
        return Response({"cleared": cleared})


class CourseManualRosterAddView(APIView):
    """Manual addition of a student (policy-gated) or staff member (instructor-only).

    Student rows are CornMark-native roster records only (no login).
    Staff rows grant course membership and create a passwordless account
    plus a queued reset email when the email is not already registered
    (ADR 0130); learner-row writes are delegated by ADR 0136 policy.
    """

    @extend_schema(
        request=ManualRosterAddSerializer,
        responses={201: ManualRosterAddResponseSerializer},
    )
    def post(self, request: Request, course_id: str) -> Response:
        course, membership = _course_and_member(request, course_id)
        serializer = ManualRosterAddSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if data["role"] == "student":
            course_permissions.require_roster_update(course=course, membership=membership)
        else:
            # Staff rows create login-backed course membership, which remains
            # instructor-only even when TAs may update the learner roster (ADR 0136).
            _require_instructor(
                membership, detail="Only course instructors can manually add course staff."
            )
        result = services.add_manual_roster_entry(
            course=course,
            name=data["name"],
            role=data["role"],
            email=data["email"],
            sis_user_id=data.get("sis_user_id"),
            app_origin=settings.APP_ORIGIN or request.build_absolute_uri("/").rstrip("/"),
        )
        enrollment = result.enrollment
        member = result.member
        payload = {
            "role": result.role,
            "enrollment": (
                RosterEnrollmentSerializer(enrollment).data if enrollment is not None else None
            ),
            "member": (
                CourseMemberSerializer(member, context={"request": request}).data
                if member is not None
                else None
            ),
            "account_created": result.account_created,
            "password_reset_queued": result.password_reset_queued,
        }
        return Response(payload, status=status.HTTP_201_CREATED)


def _assignment_exam_annotations() -> dict[str, Any]:
    """Exists annotations marking which exam-grading surfaces an
    assignment has touched — the same signals the staff assignment table
    uses to decide an assignment is exam-mapped."""
    return {
        "has_template": Exists(ExamTemplate.objects.filter(assignment=OuterRef("pk"))),
        # Only a fully split (ready) batch yields matchable packets.
        "has_batches": Exists(
            ScanBatch.objects.filter(
                template__assignment=OuterRef("pk"),
                status=BatchStatus.READY,
            )
        ),
        "has_confirmed_matches": Exists(
            ExamPacket.objects.filter(assignment=OuterRef("pk"), status=PacketStatus.CONFIRMED)
        ),
        # Any outline node means exam grading setup has started, including
        # LMS-submission exams that never get a scan template.
        "has_outline": Exists(Question.objects.filter(assignment=OuterRef("pk"))),
        # Only results on the live attempt count: superseded versions
        # keep their rows as audit history after batches are deleted or
        # identities corrected, and must not re-enable Review. Quizzes
        # and code projects grade outside the unified submission
        # pipeline, so their answer grades and automated/manual scores
        # count as grades for Review gating too.
        "has_grades": (
            Exists(
                GradingResult.objects.filter(
                    version__submission__assignment=OuterRef("pk"),
                    version__superseded=False,
                )
            )
            | Exists(
                # Scoped to submitted attempts: in-progress autosaves already
                # produce auto-graded rows, but the workflow gates on
                # submitted work, so grade and review availability share the
                # same boundary (has_grades implies has_submissions).
                QuizAnswerGrade.objects.filter(
                    attempt__quiz__assignment=OuterRef("pk"),
                    attempt__state=QuizAttempt.State.SUBMITTED,
                    state=QuizAnswerGrade.State.GRADED,
                )
            )
            | Exists(TestRun.objects.filter(attempt__project__assignment=OuterRef("pk")))
            | Exists(
                ManualScore.objects.filter(
                    attempt__project__assignment=OuterRef("pk"),
                    score__isnull=False,
                )
            )
        ),
        # Grading is meaningful only once learner work exists. Direct
        # submissions cover PDF uploads and LMS-imported work; quiz and
        # project attempts live in their own models (any project attempt
        # state counts — a pending/failed attempt is still a submission).
        "has_submissions": (
            Exists(
                Submission.objects.filter(
                    assignment=OuterRef("pk"),
                    state=Submission.State.SUBMITTED,
                )
            )
            | Exists(
                QuizAttempt.objects.filter(
                    quiz__assignment=OuterRef("pk"),
                    state=QuizAttempt.State.SUBMITTED,
                )
            )
            | Exists(CodeAttempt.objects.filter(project__assignment=OuterRef("pk")))
        ),
        "has_code_project": Exists(CodeProject.objects.filter(assignment=OuterRef("pk"))),
        "has_pdf_assignment": Exists(PdfAssignment.objects.filter(assignment=OuterRef("pk"))),
        "has_quiz": Exists(Quiz.objects.filter(assignment=OuterRef("pk"))),
    }


def _serialized_assignments(value: Any) -> list[Assignment]:
    if isinstance(value, Assignment):
        return [value]
    if isinstance(value, QuerySet):
        return list(value)
    if isinstance(value, list | tuple):
        return [item for item in value if isinstance(item, Assignment)]
    return []


class AssignmentGradingCompletionMixin(GenericAPIView[Assignment]):
    """Attach one bulk grading-completion calculation to assignment serializers."""

    def get_serializer(self, *args: Any, **kwargs: Any) -> Any:
        serializer = super().get_serializer(*args, **kwargs)
        assignments = _serialized_assignments(args[0]) if args else []
        if assignments:
            cast(dict[str, Any], serializer.context)["grading_completion"] = (
                workflow_progress.grading_completion_for_assignments(assignments=assignments)
            )
        return serializer


class CourseAssignmentListView(AssignmentGradingCompletionMixin, ListAPIView[Assignment]):
    """List cached assignments for a course (any member)."""

    serializer_class = AssignmentSerializer

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        super().initial(request, *args, **kwargs)
        self.course, _membership = _course_and_member(request, str(kwargs["course_id"]))

    def get_queryset(self) -> QuerySet[Assignment]:
        return Assignment.objects.filter(course=self.course).annotate(
            **_assignment_exam_annotations()
        )


class CourseAssignmentDetailView(AssignmentGradingCompletionMixin, RetrieveAPIView[Assignment]):
    """Retrieve one cached assignment for a course (any member).

    Browser workflows are keyed by assignment id even when the concrete
    assessment profile (exam signals, PDF assignment, quiz, or project)
    is separate. This detail read carries the same mapping annotations
    as the assignment list so clients can fail closed instead of guessing
    a workflow for an unknown id.
    """

    serializer_class = AssignmentSerializer
    lookup_url_kwarg = "assignment_id"

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        super().initial(request, *args, **kwargs)
        self.course, _membership = _course_and_member(request, str(kwargs["course_id"]))

    def get_queryset(self) -> QuerySet[Assignment]:
        return Assignment.objects.filter(course=self.course).annotate(
            **_assignment_exam_annotations()
        )


def _exam_attention_destination(assignment: Assignment) -> dict[str, Any] | None:
    """Export destination identity, using the assignment's joined course row."""
    connection = assignment.course.lms_connection
    if connection is None or not assignment.lms_linked:
        return None
    return {
        "provider": connection.provider,
        "base_url": connection.base_url,
        "external_assignment_id": assignment.external_assignment_id,
    }


def _scan_unresolved_counts(assignments: list[Assignment]) -> dict[int, int]:
    """Bulk unresolved scan-batch counts matching ``identity_blockers``.

    Failed legacy batches without a pinned packet size can still invoke the
    historical revision fallback one batch at a time. Current upload paths
    pin ``packet_size``/``split_revision``, so ordinary scan attention is
    served by two constant queries plus this rare compatibility path.
    """
    assignment_ids = [assignment.pk for assignment in assignments]
    counts = dict.fromkeys(assignment_ids, 0)
    if not assignment_ids:
        return counts

    pending_rows = (
        ScanBatch.objects.filter(
            template__assignment_id__in=assignment_ids,
            status__in=(BatchStatus.QUEUED, BatchStatus.PROCESSING),
        )
        .values("template__assignment_id")
        .annotate(total=Count("id"))
    )
    for row in pending_rows:
        counts[row["template__assignment_id"]] += row["total"]

    failed_batches = (
        ScanBatch.objects.filter(
            template__assignment_id__in=assignment_ids, status=BatchStatus.FAILED
        )
        .select_related("split_revision", "template")
        .annotate(packet_total=Count("packets"))
        .order_by("pk")
    )
    for batch in failed_batches:
        expected = exam_services.expected_batch_packet_count(batch)
        if expected is not None and batch.packet_total >= expected:
            continue
        counts[batch.template.assignment_id] += 1
    return counts


def _latest_review_approvals(assignments: list[Assignment]) -> dict[int, ReviewApproval]:
    """Latest approval per assignment in one ordered scan."""
    assignment_ids = [assignment.pk for assignment in assignments]
    approvals: dict[int, ReviewApproval] = {}
    if not assignment_ids:
        return approvals
    for approval in ReviewApproval.objects.filter(assignment_id__in=assignment_ids).order_by(
        "assignment_id", "-created_at", "-pk"
    ):
        approvals.setdefault(approval.assignment_id, approval)
    return approvals


def _export_attention_inputs(assignments: list[Assignment]) -> dict[int, dict[str, Any]]:
    """Bulk per-recipient export state across every relevant batch.

    Export attention is per recipient, not per batch: a narrow successful
    re-export for one learner must not erase another learner's unresolved
    failure/uncertainty from an earlier broader batch. IDs are monotonic in
    creation order, and provider_user_id is the LMS write identity (also
    the fan-out unit for group submissions).
    """
    assignment_ids = [assignment.pk for assignment in assignments]
    data: dict[int, dict[str, Any]] = {
        pk: {"latest": {}, "needs_reexport": set()} for pk in assignment_ids
    }
    if not assignment_ids:
        return data
    rows = (
        ExportItem.objects.filter(batch__assignment_id__in=assignment_ids)
        .order_by("batch__assignment_id", "provider_user_id", "-id")
        .values("batch__assignment_id", "provider_user_id", "status", "needs_reexport")
    )
    for row in rows:
        bucket = data[row["batch__assignment_id"]]
        latest = bucket["latest"]
        provider_user_id = row["provider_user_id"]
        if provider_user_id not in latest:
            latest[provider_user_id] = row["status"]
        if row["needs_reexport"]:
            bucket["needs_reexport"].add(provider_user_id)
    return data


def _unverified_packet_counts(assignments: list[Assignment]) -> dict[int, int]:
    assignment_ids = [assignment.pk for assignment in assignments]
    counts = dict.fromkeys(assignment_ids, 0)
    if not assignment_ids:
        return counts
    rows = (
        ExamPacket.objects.filter(assignment_id__in=assignment_ids, status=PacketStatus.CANDIDATE)
        .values("assignment_id")
        .annotate(total=Count("id"))
    )
    for row in rows:
        counts[row["assignment_id"]] = row["total"]
    return counts


def _exam_attention_payload(
    assignment: Assignment,
    *,
    completion: dict[str, int],
    approval: ReviewApproval | None,
    unresolved_batch_count: int,
    unverified_packet_count: int,
    export_inputs: dict[str, Any],
) -> dict[str, Any]:
    """Compact, non-identifying attention counts for one exam assignment.

    Completion numbers use the same review eligibility rules without
    materializing the broader review dataset, so the response cannot expose
    names under anonymous grading.
    """
    approval_current = bool(
        approval is not None
        and approval.grading_revision == assignment.grading_revision
        and (approval.snapshot or {}).get("destination") == _exam_attention_destination(assignment)
    )
    latest_export_items: dict[str, str] = export_inputs["latest"]
    needs_reexport_ids: set[str] = export_inputs["needs_reexport"]
    return {
        "assignment_id": assignment.pk,
        "unresolved_batch_count": unresolved_batch_count,
        "unverified_packet_count": unverified_packet_count,
        "eligible_count": completion["eligible"],
        "complete_count": completion["complete"],
        "incomplete_count": completion["incomplete"],
        "approval_state": (
            "current" if approval_current else "stale" if approval is not None else "missing"
        ),
        "export_failed_count": sum(
            status_value == ExportItem.Status.FAILED
            for status_value in latest_export_items.values()
        ),
        "export_uncertain_count": sum(
            status_value == ExportItem.Status.UNCERTAIN
            for status_value in latest_export_items.values()
        ),
        # Match the export preview's re-export denominator: one changed
        # grade per provider identity, even if older batches also carry
        # historical stale marks.
        "needs_reexport_count": len(needs_reexport_ids),
    }


class CourseExamAttentionView(APIView):
    """List compact attention counts for a course's exam-mapped assignments.

    Course membership is limited to instructors/TAs, so the ordinary
    membership check is the authorization boundary. The payload contains
    counts only — no student names, identifiers, or grading responses.
    """

    serializer_class = ExamAttentionSerializer

    @extend_schema(responses={200: ExamAttentionSerializer(many=True)})
    def get(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_member(request, course_id)
        assignments = list(
            Assignment.objects.filter(course=course)
            .select_related("course__lms_connection")
            .annotate(**_assignment_exam_annotations())
        )
        exam_assignments = []
        for assignment in assignments:
            exam_mapped = bool(
                getattr(assignment, "has_template", False)
                or getattr(assignment, "has_batches", False)
                or getattr(assignment, "has_confirmed_matches", False)
                or getattr(assignment, "has_outline", False)
                or getattr(assignment, "has_grades", False)
            )
            # Quiz/project grade signals intentionally reuse the broad
            # assignment annotation for their own workflow gates. They are
            # not unified-pipeline exam work, so the concrete profile type
            # must win over those generic signals here (the same exclusion
            # order as exam grade-release mapping).
            if exam_mapped and not (
                getattr(assignment, "has_pdf_assignment", False)
                or getattr(assignment, "has_quiz", False)
                or getattr(assignment, "has_code_project", False)
            ):
                exam_assignments.append(assignment)

        completion_counts = grading_services.review_completion_counts_for_assignments(
            assignments=exam_assignments
        )
        approvals = _latest_review_approvals(exam_assignments)
        scan_counts = _scan_unresolved_counts(exam_assignments)
        packet_counts = _unverified_packet_counts(exam_assignments)
        export_inputs = _export_attention_inputs(exam_assignments)
        rows = [
            _exam_attention_payload(
                assignment,
                completion=completion_counts[assignment.pk],
                approval=approvals.get(assignment.pk),
                unresolved_batch_count=scan_counts[assignment.pk],
                unverified_packet_count=packet_counts[assignment.pk],
                export_inputs=export_inputs[assignment.pk],
            )
            for assignment in exam_assignments
        ]
        return Response(ExamAttentionSerializer(rows, many=True).data)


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
        member = services.update_member(member=member, data=serializer.validated_data)
        member = CourseMember.objects.select_related("user").get(pk=member.pk)
        return Response(CourseMemberSerializer(member, context={"request": request}).data)

    @extend_schema(request=None, responses={204: None})
    def delete(self, request: Request, course_id: str, member_id: str) -> Response:
        membership, member = _resolve_member(request, course_id, member_id)
        _require_instructor(membership)
        services.remove_member(member=member)
        return Response(status=status.HTTP_204_NO_CONTENT)


def _resolve_roster_enrollment(
    request: Request, course_id: str, enrollment_id: str
) -> tuple[Course, CourseMember, Enrollment]:
    course, membership = _course_and_member(request, course_id)
    try:
        pk = int(enrollment_id)
    except ValueError:
        raise Http404 from None
    enrollment = get_object_or_404(
        Enrollment.objects.select_related("student"), pk=pk, course=course
    )
    return course, membership, enrollment


def _resolve_staff_enrollment(
    request: Request, course_id: str, staff_enrollment_id: str
) -> tuple[Course, CourseMember, StaffEnrollment]:
    course, membership = _course_and_member(request, course_id)
    try:
        pk = int(staff_enrollment_id)
    except ValueError:
        raise Http404 from None
    staff_enrollment = get_object_or_404(StaffEnrollment, pk=pk, course=course)
    return course, membership, staff_enrollment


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


# --- course join requests + invites (M5, ADR 0038) --------------------------


class JoinRequestEnrollmentSerializer(serializers.ModelSerializer[Enrollment]):
    """Student roster link shown to staff deciding a join request."""

    id = serializers.CharField(read_only=True)
    student_name = serializers.CharField(source="display_name", read_only=True)

    class Meta:
        model = Enrollment
        fields: ClassVar[list[str]] = ["id", "student_name", "state"]
        read_only_fields: ClassVar[list[str]] = fields


class CourseJoinRequestSerializer(serializers.ModelSerializer[CourseJoinRequest]):
    """Student join request for the course-staff approval queue.

    Flattens the registration's claimed identity and never exposes
    ``password_hash`` or internal user linkage beyond the opaque
    approved-enrollment summary.
    """

    id = serializers.CharField(read_only=True)
    email = serializers.CharField(source="registration.email", read_only=True)
    name = serializers.CharField(source="registration.name", read_only=True)
    enrollment = JoinRequestEnrollmentSerializer(read_only=True)
    decided_by_email = serializers.SerializerMethodField()

    class Meta:
        model = CourseJoinRequest
        fields: ClassVar[list[str]] = [
            "id",
            "email",
            "name",
            "student_id",
            "status",
            "auto_approved",
            "enrollment",
            "decided_by_email",
            "decided_at",
            "created_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields

    def get_decided_by_email(self, obj: CourseJoinRequest) -> str | None:
        decider = obj.decided_by
        return decider.email if decider is not None else None


class ApproveJoinRequestSerializer(serializers.Serializer[Any]):
    """Staff-chosen roster enrollment for a student approval.

    Optional: courses with no LMS/LTI connection have no roster to pick
    from, so omitting it approves against a CornMark-native enrollment
    the service creates (ADR 0109). LMS-linked courses still require an
    explicit enrollment choice.
    """

    enrollment_id = serializers.IntegerField(required=False, allow_null=True)


def _join_request_or_404(course: Course, join_request_id: str) -> CourseJoinRequest:
    try:
        pk = int(join_request_id)
    except ValueError:
        raise Http404 from None
    return get_object_or_404(CourseJoinRequest, pk=pk, course=course)


def _join_request_response(join_request: CourseJoinRequest) -> Response:
    join_request = CourseJoinRequest.objects.select_related(
        "registration", "enrollment__student", "enrollment__course", "decided_by"
    ).get(pk=join_request.pk)
    return Response(CourseJoinRequestSerializer(join_request).data)


class CourseRegistrationListView(ListAPIView[CourseJoinRequest]):
    """List join requests aimed at this course — pending plus decided.

    Join requests are course-scoped by construction (each names its
    course), so course staff only ever see requests submitted against
    their course's invite or claim. Instructors and TAs may use this
    student-only queue; non-members receive 404.
    """

    serializer_class = CourseJoinRequestSerializer

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        super().initial(request, *args, **kwargs)
        self.course, _membership = _course_and_student_join_manager(
            request, str(kwargs["course_id"])
        )

    def get_queryset(self) -> QuerySet[CourseJoinRequest]:
        qs = (
            CourseJoinRequest.objects.filter(course=self.course)
            .select_related(
                "registration", "enrollment__student", "enrollment__course", "decided_by"
            )
            .order_by("created_at", "id")
        )
        status_filter = (self.request.query_params.get("status") or "").strip()
        if status_filter:
            if status_filter not in CourseJoinRequest.Status.values:
                raise exceptions.ValidationError({"status": "Unknown join request status."})
            qs = qs.filter(status=status_filter)
        q = (self.request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(registration__email__icontains=q)
                | Q(registration__name__icontains=q)
                | Q(student_id__icontains=q)
            )
        return qs


class CourseRegistrationApproveView(APIView):
    """Approve a pending student join request, linking it to an enrollment
    in this course. The acting instructor/TA must pick the roster
    enrollment explicitly — the claimed email/name is never used to infer
    the link (ADR 0038).
    Courses with no LMS/LTI connection have no roster: omitting
    ``enrollment_id`` approves against a CornMark-native enrollment
    created for the learner (ADR 0109)."""

    @extend_schema(
        request=ApproveJoinRequestSerializer, responses={200: CourseJoinRequestSerializer}
    )
    def post(self, request: Request, course_id: str, registration_id: str) -> Response:
        course, _membership = _course_and_student_join_manager(request, course_id)
        join_request = _join_request_or_404(course, registration_id)
        serializer = ApproveJoinRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        enrollment_id = serializer.validated_data.get("enrollment_id")
        enrollment: Enrollment | None = None
        if enrollment_id is not None:
            enrollment = Enrollment.objects.filter(pk=enrollment_id, course=course).first()
            if enrollment is None:
                raise exceptions.ValidationError(
                    {"enrollment_id": "Unknown enrollment for this course."}
                )
        elif course.lms_connection_id is not None:
            raise exceptions.ValidationError(
                {"enrollment_id": "A roster enrollment is required for this course."}
            )
        join_request = registration_services.approve_join_request(
            join_request=join_request,
            enrollment=enrollment,
            actor=cast(User, request.user),
        )
        return _join_request_response(join_request)


class CourseRegistrationRejectView(APIView):
    """Reject a pending join request (terminal for that row)."""

    @extend_schema(request=None, responses={200: CourseJoinRequestSerializer})
    def post(self, request: Request, course_id: str, registration_id: str) -> Response:
        course, _membership = _course_and_student_join_manager(request, course_id)
        join_request = _join_request_or_404(course, registration_id)
        join_request = registration_services.reject_join_request(
            join_request=join_request, actor=cast(User, request.user)
        )
        return _join_request_response(join_request)


class CourseRegistrationRevokeView(APIView):
    """Revoke an approval, ending this course's learner access.

    Only reachable for join requests approved into *this* course — other
    courses' requests 404 like any out-of-scope record, and revoking one
    course never deactivates a login still approved elsewhere.
    """

    @extend_schema(request=None, responses={200: CourseJoinRequestSerializer})
    def post(self, request: Request, course_id: str, registration_id: str) -> Response:
        course, _membership = _course_and_student_join_manager(request, course_id)
        join_request = _join_request_or_404(course, registration_id)
        if join_request.status != CourseJoinRequest.Status.APPROVED:
            raise Http404
        join_request = registration_services.revoke_join_request(
            join_request=join_request, actor=cast(User, request.user)
        )
        return _join_request_response(join_request)


# --- course join invites ----------------------------------------------------


def _invite_path(token: str) -> str:
    return f"/join/{token}"


class InviteCryptoUnavailable(exceptions.APIException):
    """503 when the deployment Fernet key is missing or invalid.

    Invite create/rotate encrypt the code at rest; without
    ``CORNMARK_LMS_TOKEN_KEY`` the write cannot proceed (ADR 0059).
    """

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_code = "invite_crypto_unavailable"


class CourseInviteSerializer(serializers.ModelSerializer[CourseInvite]):
    """Invite metadata for instructors, including the current join code.

    ``token``/``invite_path`` are decrypted from ``token_encrypted`` on
    every read (ADR 0059) — this endpoint is already instructor-scoped,
    and the code is the capability students present to join. A missing or
    undecryptable ciphertext yields ``null`` rather than a 500.
    """

    token = serializers.SerializerMethodField()
    invite_path = serializers.SerializerMethodField()

    class Meta:
        model = CourseInvite
        fields: ClassVar[list[str]] = [
            "active",
            "approval_mode",
            "created_at",
            "token",
            "invite_path",
        ]
        read_only_fields: ClassVar[list[str]] = ["created_at"]

    def get_token(self, obj: CourseInvite) -> str | None:
        # Cache per serializer instance: ``token`` and ``invite_path`` are
        # both serialized, so decrypt once per object per request.
        cache: dict[Any, str | None] = self.__dict__.setdefault("_token_cache", {})
        if obj.pk not in cache:
            token: str | None = None
            if obj.token_encrypted:
                try:
                    token = decrypt_token(obj.token_encrypted)
                except LMSCredentialError:
                    token = None
            cache[obj.pk] = token
        return cache[obj.pk]

    def get_invite_path(self, obj: CourseInvite) -> str | None:
        token = self.get_token(obj)
        return _invite_path(token) if token else None


class CourseInviteCreateSerializer(serializers.Serializer[Any]):
    approval_mode = serializers.ChoiceField(
        choices=CourseInvite.ApprovalMode.choices,
        required=False,
        default=CourseInvite.ApprovalMode.MANUAL,
    )


class CourseInviteUpdateSerializer(serializers.Serializer[Any]):
    active = serializers.BooleanField(required=False)
    approval_mode = serializers.ChoiceField(
        choices=CourseInvite.ApprovalMode.choices, required=False
    )


class CourseInviteTokenSerializer(CourseInviteSerializer):
    """Create/rotate response: the same invite shape as the detail read.

    Kept as a distinct schema component so the contract documents that
    these writes return the freshly rotated code alongside the metadata.
    """


def _invite_response(invite: CourseInvite) -> Response:
    return Response(CourseInviteSerializer(invite).data)


def _invite_created_response(invite: CourseInvite) -> Response:
    return Response(
        CourseInviteTokenSerializer(invite).data,
        status=status.HTTP_201_CREATED,
    )


class CourseInviteDetailView(APIView):
    """Read/create/update the course's single join invite (instructor only)."""

    @extend_schema(responses={200: CourseInviteSerializer})
    def get(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_instructor(request, course_id)
        try:
            invite = course.invite
        except CourseInvite.DoesNotExist:
            raise Http404 from None
        return _invite_response(invite)

    @extend_schema(
        request=CourseInviteCreateSerializer, responses={201: CourseInviteTokenSerializer}
    )
    def post(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_instructor(request, course_id)
        if CourseInvite.objects.filter(course=course).exists():
            raise ConflictError("This course already has a join invite; rotate it instead.")
        serializer = CourseInviteCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            invite, _token = CourseInvite.create_for_course(
                course=course,
                approval_mode=serializer.validated_data["approval_mode"],
            )
        except IntegrityError:
            # Lost a create race on the OneToOne — same 409 as the check above.
            raise ConflictError(
                "This course already has a join invite; rotate it instead."
            ) from None
        except LMSCredentialError as exc:
            raise InviteCryptoUnavailable(
                "Join invites are unavailable: server-side encryption is not configured."
            ) from exc
        return _invite_created_response(invite)

    @extend_schema(request=CourseInviteUpdateSerializer, responses={200: CourseInviteSerializer})
    def patch(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_instructor(request, course_id)
        try:
            invite = course.invite
        except CourseInvite.DoesNotExist:
            raise Http404 from None
        serializer = CourseInviteUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        update_fields: list[str] = []
        if "active" in serializer.validated_data:
            invite.active = serializer.validated_data["active"]
            update_fields.append("active")
        if "approval_mode" in serializer.validated_data:
            invite.approval_mode = serializer.validated_data["approval_mode"]
            update_fields.append("approval_mode")
        if update_fields:
            invite.save(update_fields=update_fields)
        return _invite_response(invite)

    @extend_schema(request=None, responses={204: None})
    def delete(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_instructor(request, course_id)
        CourseInvite.objects.filter(course=course).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class CourseInviteRotateView(APIView):
    """Rotate the join code: the old token stops working immediately and
    the new code is returned (and remains retrievable via GET, ADR 0059)."""

    serializer_class = CourseInviteTokenSerializer

    @extend_schema(responses={200: CourseInviteTokenSerializer})
    def post(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_instructor(request, course_id)
        try:
            invite = course.invite
        except CourseInvite.DoesNotExist:
            raise Http404 from None
        try:
            CourseInvite.rotate(invite)
        except LMSCredentialError as exc:
            raise InviteCryptoUnavailable(
                "Join invites are unavailable: server-side encryption is not configured."
            ) from exc
        return Response(CourseInviteTokenSerializer(invite).data)


# --- course settings -------------------------------------------------------


class CourseSettingsSerializer(serializers.Serializer[Any]):
    """Effective course settings plus the LMS-provided defaults.

    ``name``/``description``/``term``/``year`` are what pages display;
    ``lms_*`` exposes the provider-synced defaults the instructor can
    fall back to by clearing an override.
    """

    name = serializers.CharField()
    description = serializers.CharField(allow_blank=True)
    term = serializers.ChoiceField(choices=Course.Term.choices, allow_null=True)
    year = serializers.IntegerField(allow_null=True, min_value=1900, max_value=2100)
    lms_name = serializers.CharField()
    lms_description = serializers.CharField(allow_blank=True)
    lms_term = serializers.ChoiceField(choices=Course.Term.choices, allow_null=True)
    lms_year = serializers.IntegerField(allow_null=True, min_value=1900, max_value=2100)
    anonymous_grading = serializers.BooleanField()
    rubric_default_scoring_mode = serializers.ChoiceField(
        choices=Course.RubricDefaultScoringMode.choices
    )
    rubric_default_allow_negative = serializers.BooleanField()
    rubric_default_allow_over_max = serializers.BooleanField()
    grading_setup_edit_policy = serializers.ChoiceField(choices=grading_setup.POLICY_CHOICES)
    grade_release_policy = serializers.ChoiceField(choices=Course.StaffActionPolicy.choices)
    grade_export_policy = serializers.ChoiceField(choices=Course.StaffActionPolicy.choices)
    extension_management_policy = serializers.ChoiceField(choices=Course.StaffActionPolicy.choices)
    roster_update_policy = serializers.ChoiceField(choices=Course.StaffActionPolicy.choices)
    regrade_request_window_days = serializers.IntegerField(read_only=True, min_value=0)
    regrade_request_window_unlimited = serializers.BooleanField(read_only=True)


class CourseSettingsUpdateSerializer(serializers.Serializer[Any]):
    """Instructor settings write. Explicit ``null`` clears that field's
    override, reverting it to the LMS-synced default; omitted keys are
    left unchanged (PATCH semantics). ``anonymous_grading`` is a plain
    CornMark toggle, not an LMS-backed override."""

    name = serializers.CharField(required=False, allow_null=True, max_length=255)
    description = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    term = serializers.ChoiceField(choices=Course.Term.choices, required=False, allow_null=True)
    year = serializers.IntegerField(required=False, allow_null=True, min_value=1900, max_value=2100)
    anonymous_grading = serializers.BooleanField(required=False)
    rubric_default_scoring_mode = serializers.ChoiceField(
        choices=Course.RubricDefaultScoringMode.choices, required=False
    )
    rubric_default_allow_negative = serializers.BooleanField(required=False)
    rubric_default_allow_over_max = serializers.BooleanField(required=False)
    grading_setup_edit_policy = serializers.ChoiceField(
        choices=grading_setup.POLICY_CHOICES, required=False
    )
    grade_release_policy = serializers.ChoiceField(
        choices=Course.StaffActionPolicy.choices, required=False
    )
    grade_export_policy = serializers.ChoiceField(
        choices=Course.StaffActionPolicy.choices, required=False
    )
    extension_management_policy = serializers.ChoiceField(
        choices=Course.StaffActionPolicy.choices, required=False
    )
    roster_update_policy = serializers.ChoiceField(
        choices=Course.StaffActionPolicy.choices, required=False
    )
    regrade_request_window_days = serializers.IntegerField(required=False, min_value=0)
    regrade_request_window_unlimited = serializers.BooleanField(required=False)


def _settings_data(course: Course) -> dict[str, Any]:
    return {
        "name": course.display_name,
        "description": course.description,
        "term": course.term,
        "year": course.year,
        "lms_name": course.name,
        "lms_description": course.lms_description,
        "lms_term": course.lms_term or None,
        "lms_year": course.lms_year,
        "anonymous_grading": course.anonymous_grading,
        "rubric_default_scoring_mode": course.rubric_default_scoring_mode,
        "rubric_default_allow_negative": course.rubric_default_allow_negative,
        "rubric_default_allow_over_max": course.rubric_default_allow_over_max,
        "grading_setup_edit_policy": course.grading_setup_edit_policy,
        "grade_release_policy": course.grade_release_policy,
        "grade_export_policy": course.grade_export_policy,
        "extension_management_policy": course.extension_management_policy,
        "roster_update_policy": course.roster_update_policy,
        "regrade_request_window_days": course.regrade_request_window_days,
        "regrade_request_window_unlimited": course.regrade_request_window_unlimited,
    }


class CourseSettingsView(APIView):
    """Read course settings (any member); write is instructor-only."""

    @extend_schema(responses=CourseSettingsSerializer)
    def get(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_member(request, course_id)
        return Response(_settings_data(course))

    @extend_schema(request=CourseSettingsUpdateSerializer, responses=CourseSettingsSerializer)
    def patch(self, request: Request, course_id: str) -> Response:
        course, membership = _course_and_member(request, course_id)
        _require_instructor(
            membership, detail="Only course instructors can change course settings."
        )
        serializer = CourseSettingsUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        course = services.update_course_settings(course=course, data=serializer.validated_data)
        return Response(_settings_data(course))


def _learner_course_and_enrollment(request: Request, course_id: str) -> tuple[Course, Enrollment]:
    """Resolve course + the caller's active learner enrollment (ADR 0038)."""
    try:
        pk = int(course_id)
    except ValueError:
        raise Http404 from None
    course = get_object_or_404(Course, pk=pk)
    enrollment = services.learner_enrollment_for_request(cast(User, request.user), course, request)
    if enrollment is None:
        raise Http404
    return course, enrollment


class LearnerExamSerializer(serializers.Serializer[dict[str, Any]]):
    """Minimal exam summary for the learner's course list."""

    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    points_possible = serializers.CharField(read_only=True)
    due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    time_zone = serializers.CharField(allow_null=True, read_only=True)
    grade_released = serializers.BooleanField(read_only=True)


def _learner_exam_dict(
    assignment: Assignment, *, grade_released: bool, time_zone: str | None
) -> dict[str, Any]:
    return {
        "id": assignment.pk,
        "name": assignment.name,
        "points_possible": str(assignment.points_possible),
        "due_at": assignment.due_at,
        "time_zone": time_zone,
        "grade_released": grade_released,
    }


def _learner_active_exam_work_annotations(enrollment: Enrollment) -> dict[str, Exists]:
    """Per-ingestion-path annotations for the caller's matched exam work.

    Confirming a scanned packet creates an ``uploaded_exam`` version;
    unconfirming or an identity correction supersedes it. LMS-imported
    exams use ``lms`` versions instead. The source-type split matters
    when an assignment changed ingestion mode: stale LMS import history
    must not make an uploaded-scan exam visible before a packet is
    actually matched to the learner.
    """
    base = SubmissionVersion.objects.filter(
        submission__assignment=OuterRef("pk"),
        submission__enrollment=enrollment,
        submission__state=Submission.State.SUBMITTED,
        superseded=False,
    )
    return {
        "has_active_lms_exam_work": Exists(
            base.filter(source_type=SubmissionVersion.SourceType.LMS)
        ),
        "has_active_scan_exam_work": Exists(
            base.filter(source_type=SubmissionVersion.SourceType.UPLOADED_EXAM)
        ),
    }


def _learner_active_exam_work_filter() -> Q:
    """Match the caller's work only for the assignment's ingestion path."""
    return Q(ingestion_mode="lms_submissions", has_active_lms_exam_work=True) | Q(
        ingestion_mode="uploaded_scans", has_active_scan_exam_work=True
    )


class LearnerExamListView(APIView):
    """GET exam-mapped assignments visible to the learner's enrollment.

    Mirrors the staff ``isExamMapped`` signals (template/batches/matches/
    outline/grades) but returns only learner-safe fields, and excludes
    code-project-, PDF-assignment-, and quiz-mapped assignments so they
    never appear twice on the learner coursework list. Entries are
    matched-work gated (ADR 0125): an exam appears only when the caller
    has active matched exam work, such as a confirmed scan packet or an
    LMS-imported submission. ``grade_released`` is true once staff have
    released the exam's grades course-wide (``ExamGradeRelease``, ADR
    0070) — the point the learner feedback view opens. Release is
    independent of LMS export acceptance.
    """

    serializer_class = LearnerExamSerializer

    @extend_schema(responses={200: LearnerExamSerializer(many=True)})
    def get(self, request: Request, course_id: str) -> Response:
        course, enrollment = _learner_course_and_enrollment(request, course_id)
        exam_mapped = (
            Q(has_template=True)
            | Q(has_batches=True)
            | Q(has_confirmed_matches=True)
            | Q(has_outline=True)
            | Q(has_grades=True)
        )
        assignments = list(
            Assignment.objects.filter(course=course)
            .annotate(
                **_assignment_exam_annotations(),
                **_learner_active_exam_work_annotations(enrollment),
            )
            .filter(
                exam_mapped
                & ~Q(has_code_project=True)
                & ~Q(has_pdf_assignment=True)
                & ~Q(has_quiz=True)
                & _learner_active_exam_work_filter()
            )
            .order_by("due_at", "name", "id")
        )
        released_ids: set[int] = set()
        if assignments:
            released_ids = set(
                ExamGradeRelease.objects.filter(
                    assignment_id__in=[a.pk for a in assignments]
                ).values_list("assignment_id", flat=True)
            )
        return Response(
            [
                _learner_exam_dict(
                    a,
                    grade_released=a.pk in released_ids,
                    time_zone=course.lms_time_zone,
                )
                for a in assignments
            ]
        )


# --- Released exam grade view (ADR 0070) ------------------------------------


def _learner_exam_context(
    request: Request, course_id: str, assignment_id: int
) -> tuple[Course, Enrollment, Assignment]:
    """Course + caller's enrollment + exam-mapped assignment, or 404.

    Same visibility rules as the learner exam list: the assignment must
    carry exam-grading signals, must not belong to another assessment
    profile, and must have active matched work for the caller.
    """
    course, enrollment = _learner_course_and_enrollment(request, course_id)
    exam_mapped = (
        Q(has_template=True)
        | Q(has_batches=True)
        | Q(has_confirmed_matches=True)
        | Q(has_outline=True)
        | Q(has_grades=True)
    )
    assignment = (
        Assignment.objects.filter(course=course, pk=assignment_id)
        .annotate(
            **_assignment_exam_annotations(),
            **_learner_active_exam_work_annotations(enrollment),
        )
        .filter(
            exam_mapped
            & ~Q(has_code_project=True)
            & ~Q(has_pdf_assignment=True)
            & ~Q(has_quiz=True)
            & _learner_active_exam_work_filter()
        )
        .first()
    )
    if assignment is None:
        raise Http404
    return course, enrollment, assignment


def _learner_released_exam_context(
    request: Request, course_id: str, assignment_id: int
) -> tuple[Course, Enrollment, Assignment]:
    """Exam context plus the course-wide grade-release gate (404 before)."""
    course, enrollment, assignment = _learner_exam_context(request, course_id, assignment_id)
    if grading_services.exam_grade_release(assignment=assignment) is None:
        raise Http404
    return course, enrollment, assignment


def _learner_active_version(
    assignment: Assignment, enrollment: Enrollment
) -> SubmissionVersion | None:
    """The learner's active acknowledged version for grading surfaces."""
    submission = Submission.objects.filter(assignment=assignment, enrollment=enrollment).first()
    if submission is None or submission.state != Submission.State.SUBMITTED:
        return None
    return grading_services.active_version(submission)


class LearnerExamQuestionItemSerializer(serializers.Serializer[dict[str, Any]]):
    """One rubric entry applied to a graded question."""

    id = serializers.IntegerField(read_only=True)
    title = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True)
    points = serializers.CharField(read_only=True, allow_null=True)
    group = serializers.CharField(read_only=True, allow_null=True)


class LearnerExamResultSerializer(serializers.Serializer[dict[str, Any]]):
    """Per-question grading outcome visible to the learner."""

    status = serializers.CharField(read_only=True)
    score = serializers.CharField(read_only=True)
    adjustment = serializers.CharField(read_only=True)
    comment = serializers.CharField(read_only=True)
    items = LearnerExamQuestionItemSerializer(many=True, read_only=True)


class LearnerExamRegradeRequestSummarySerializer(serializers.Serializer[dict[str, Any]]):
    """One regrade request on a question (Phase 19, ADR 0071); the
    question's ``regrade_requests`` list carries the full history."""

    id = serializers.IntegerField(read_only=True)
    reason = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)
    resolution_note = serializers.CharField(read_only=True)
    created_at = serializers.CharField(read_only=True)
    resolved_at = serializers.CharField(read_only=True, allow_null=True)
    score_before = serializers.CharField(read_only=True, allow_null=True)
    score_after = serializers.CharField(read_only=True, allow_null=True)


class LearnerExamQuestionSerializer(serializers.Serializer[dict[str, Any]]):
    """One leaf question on the learner's exam with its result."""

    id = serializers.IntegerField(read_only=True)
    title = serializers.CharField(read_only=True)
    points = serializers.CharField(read_only=True, allow_null=True)
    scoring_mode = serializers.CharField(read_only=True)
    regrade_requests = LearnerExamRegradeRequestSummarySerializer(many=True, read_only=True)
    result = LearnerExamResultSerializer(read_only=True, allow_null=True)


class LearnerExamVersionSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    attempt = serializers.IntegerField(read_only=True)
    source_type = serializers.CharField(read_only=True)


class LearnerExamFileSerializer(serializers.Serializer[dict[str, Any]]):
    """Downloadable file on the learner's own submission version."""

    id = serializers.IntegerField(read_only=True)
    filename = serializers.CharField(read_only=True)
    position = serializers.IntegerField(read_only=True)
    page_count = serializers.IntegerField(read_only=True, allow_null=True)
    status = serializers.CharField(read_only=True)


class LearnerExamRegionSerializer(serializers.Serializer[dict[str, Any]]):
    page = serializers.IntegerField(read_only=True)
    rect = serializers.ListField(child=serializers.FloatField(), read_only=True)


class LearnerExamDetailSerializer(serializers.Serializer[dict[str, Any]]):
    """Released exam document: grades plus workspace fields for the PDF."""

    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    points_possible = serializers.CharField(read_only=True)
    due_at = serializers.DateTimeField(read_only=True, allow_null=True)
    time_zone = serializers.CharField(read_only=True, allow_null=True)
    released_at = serializers.CharField(read_only=True, allow_null=True)
    regrade_requests_enabled = serializers.BooleanField(read_only=True)
    regrade_request_deadline = serializers.CharField(read_only=True, allow_null=True)
    version = LearnerExamVersionSerializer(read_only=True, allow_null=True)
    applicable_question_ids = serializers.ListField(
        child=serializers.IntegerField(), read_only=True, allow_null=True
    )
    questions = LearnerExamQuestionSerializer(many=True, read_only=True)
    total = serializers.CharField(read_only=True, allow_null=True)
    all_graded = serializers.BooleanField(read_only=True)
    files = LearnerExamFileSerializer(many=True, read_only=True)
    question_regions = serializers.DictField(
        child=LearnerExamRegionSerializer(many=True), read_only=True
    )
    packet_id = serializers.IntegerField(read_only=True, allow_null=True)
    packet_page_count = serializers.IntegerField(read_only=True, allow_null=True)


class LearnerExamDetailView(APIView):
    """GET the released grade view for the caller's own exam work.

    404 until staff release the exam's grades course-wide, for
    non-learners, for learners without active matched exam work, and for
    non-exam-mapped assignments — the same no-existence-leak rule as
    every learner surface (ADR 0038/0070/0125).
    """

    serializer_class = LearnerExamDetailSerializer

    @extend_schema(responses={200: LearnerExamDetailSerializer})
    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, enrollment, assignment = _learner_released_exam_context(
            request, course_id, assignment_id
        )
        document = grading_services.learner_exam_document(
            assignment=assignment, enrollment=enrollment
        )
        return Response(LearnerExamDetailSerializer(document).data)


class LearnerExamRegradeRequestCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """File a regrade request on one leaf question of the learner's exam.

    ``reason`` is required and student-visible to staff; the request
    pins the learner's active acknowledged submission version (ADR 0071).
    """

    question_id = serializers.IntegerField()
    reason = serializers.CharField()


class LearnerExamRegradeRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Created request echo; status fields only — no staff internals."""

    id = serializers.IntegerField(read_only=True)
    status = serializers.CharField(read_only=True)
    reason = serializers.CharField(read_only=True)
    resolution_note = serializers.CharField(read_only=True)
    created_at = serializers.CharField(read_only=True)
    resolved_at = serializers.CharField(read_only=True, allow_null=True)


class LearnerExamRegradeRequestCreateView(APIView):
    """POST a regrade request on the caller's own released exam item.

    Same 404 scope as the released exam detail — approved enrollment,
    exam-mapped assignment, active matched exam work, course-wide grade
    release — so unreleased or out-of-scope targets never reveal
    existence (ADR 0038/0070/0071/0125).
    """

    serializer_class = LearnerExamRegradeRequestCreateSerializer

    @extend_schema(
        request=LearnerExamRegradeRequestCreateSerializer,
        responses={201: LearnerExamRegradeRequestSerializer},
    )
    def post(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, enrollment, assignment = _learner_released_exam_context(
            request, course_id, assignment_id
        )
        serializer = LearnerExamRegradeRequestCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        question = get_object_or_404(Question, pk=data["question_id"], assignment=assignment)
        regrade_request = regrade_services.file_exam_regrade_request(
            assignment=assignment,
            enrollment=enrollment,
            user=cast(User, request.user),
            question=question,
            reason=data["reason"],
        )
        return Response(
            LearnerExamRegradeRequestSerializer(
                {
                    "id": regrade_request.pk,
                    "status": regrade_request.status,
                    "reason": regrade_request.reason,
                    "resolution_note": regrade_request.resolution_note,
                    "created_at": regrade_request.created_at.isoformat(),
                    "resolved_at": (
                        regrade_request.resolved_at.isoformat()
                        if regrade_request.resolved_at
                        else None
                    ),
                }
            ).data,
            status=status.HTTP_201_CREATED,
        )


def _learner_ink_variant(request: Request) -> str:
    """Validated ``ink`` query param for the learner file endpoint."""
    ink = request.query_params.get("ink", "")
    if ink not in ("", "enhance"):
        raise exceptions.ValidationError({"ink": "Must be 'enhance' or omitted."})
    return ink


def _learner_exam_pdf_response(data: bytes) -> HttpResponse:
    response = HttpResponse(data, content_type="application/pdf")
    response["Content-Disposition"] = 'inline; filename="exam.pdf"'
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


class LearnerExamFileView(APIView):
    """Stream one of the learner's own exam files (release-gated).

    Serves only IMPORTED files on the caller's active acknowledged
    submission version for a released, matched-work-visible exam.
    Packet-backed versions get the same variants as the staff packet
    endpoint: ``?ink=enhance``
    returns the ink-tinted render, and under course anonymous grading
    the identity regions are blacked out on every variant (ADR 0066) —
    the raw scan's pixels carry the student's handwritten name/ID.
    LMS-imported files carry no marked regions and serve unchanged.
    """

    @extend_schema(
        parameters=[OpenApiParameter("ink", str, OpenApiParameter.QUERY, required=False)],
        responses={200: OpenApiTypes.BINARY},
    )
    def get(
        self, request: Request, course_id: str, assignment_id: int, file_id: int
    ) -> HttpResponseBase:
        course, enrollment, assignment = _learner_released_exam_context(
            request, course_id, assignment_id
        )
        ink = _learner_ink_variant(request)
        version = _learner_active_version(assignment, enrollment)
        if version is None:
            raise Http404
        submission_file = get_object_or_404(
            SubmissionFile.objects.select_related(
                "version__exam_packet__version__current_revision",
                "version__exam_packet__batch__version__current_revision",
                "version__exam_packet__template__current_revision",
                "version__exam_packet__assignment__course",
            ),
            pk=file_id,
            version=version,
            status=SubmissionFile.Status.IMPORTED,
        )
        if not submission_file.object_key:
            raise Http404
        packet = version.exam_packet
        uploaded_exam = version.source_type == SubmissionVersion.SourceType.UPLOADED_EXAM
        if packet is not None and ink == "enhance":
            try:
                raw = default_store.open(packet.object_key).read()
            except (FileNotFoundError, UnsafeObjectKeyError) as exc:
                raise Http404 from exc
            try:
                data = exam_services.packet_enhanced_pdf(packet=packet, pdf_bytes=raw)
            except RenderError as exc:
                raise exceptions.ValidationError({"detail": str(exc)}) from exc
            return _learner_exam_pdf_response(data)
        if course.anonymous_grading and uploaded_exam:
            # Same fail-closed rule as the staff download: a packet link
            # lost to SET_NULL leaves no safe variant, so 404.
            if packet is None:
                raise Http404
            try:
                raw = default_store.open(packet.object_key).read()
            except (FileNotFoundError, UnsafeObjectKeyError) as exc:
                raise Http404 from exc
            try:
                data = exam_services.packet_redacted_pdf(packet=packet, pdf_bytes=raw)
            except RenderError as exc:
                raise exceptions.ValidationError({"detail": str(exc)}) from exc
            return _learner_exam_pdf_response(data)
        try:
            stream: BinaryIO = default_store.open(submission_file.object_key)
        except (FileNotFoundError, UnsafeObjectKeyError) as exc:
            raise Http404 from exc
        response = FileResponse(stream, content_type="application/pdf")
        response["Content-Disposition"] = 'inline; filename="exam.pdf"'
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class LearnerExamFilePageTextSerializer(serializers.Serializer[dict[str, Any]]):
    status = serializers.CharField(read_only=True)
    pages = serializers.ListField(child=serializers.DictField(), read_only=True)


class LearnerExamFilePageTextView(APIView):
    """GET the per-page text alternative for the learner's own exam file.

    Same release-gated, active-version scoping as the file stream. The
    scan's text comes from the shared extraction pipeline (embedded
    text layer when present, OCR otherwise) so screen-reader users can
    read their graded exam as text (LA-01). First read lazy-triggers
    extraction for content created before the pipeline existed.
    """

    @extend_schema(responses={200: LearnerExamFilePageTextSerializer})
    def get(self, request: Request, course_id: str, assignment_id: int, file_id: int) -> Response:
        _course, enrollment, assignment = _learner_released_exam_context(
            request, course_id, assignment_id
        )
        version = _learner_active_version(assignment, enrollment)
        if version is None:
            raise Http404
        submission_file = get_object_or_404(
            SubmissionFile,
            pk=file_id,
            version=version,
            status=SubmissionFile.Status.IMPORTED,
        )
        if not submission_file.object_key:
            raise Http404
        # ADR 0066 redaction of handwritten identity regions is scoped to
        # staff surfaces; this endpoint only ever serves the owning
        # learner their own scan, so the raw-scan OCR text is safe here.
        return Response(page_text_document(submission_file))


class LearnerEnrollmentSerializer(serializers.ModelSerializer[Enrollment]):
    """Minimal learner-scope view of the caller's approved enrollments."""

    id = serializers.CharField(read_only=True)
    course_id = serializers.CharField(read_only=True)
    course_name = serializers.CharField(source="course.display_name", read_only=True)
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


class LearnerCourseLinkSerializer(serializers.ModelSerializer[CourseJoinRequest]):
    """Learner-scope view of one course join request (any status).

    Approved links carry the roster enrollment summary; pending,
    rejected, and revoked requests show the course they target so the
    learner can see where they stand per course.
    """

    id = serializers.CharField(read_only=True)
    course_id = serializers.CharField(read_only=True)
    course_name = serializers.CharField(source="course.display_name", read_only=True)
    enrollment_id = serializers.CharField(read_only=True)
    student_name = serializers.CharField(source="enrollment.student.name", read_only=True)
    enrollment_state = serializers.CharField(source="enrollment.state", read_only=True)
    student_id = serializers.CharField(read_only=True)

    class Meta:
        model = CourseJoinRequest
        fields: ClassVar[list[str]] = [
            "id",
            "course_id",
            "course_name",
            "status",
            "auto_approved",
            "student_id",
            "enrollment_id",
            "student_name",
            "enrollment_state",
            "decided_at",
            "created_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class LearnerRegistrationSerializer(serializers.ModelSerializer[StudentRegistration]):
    """The caller's own registration record for status display (ADR 0038).

    Exposes only self-asserted fields and the per-course join links —
    never ``password_hash`` or staff-side decision internals beyond the
    deciding staff member's email.
    """

    id = serializers.CharField(read_only=True)
    course_links = serializers.SerializerMethodField()
    decided_by_email = serializers.SerializerMethodField()

    class Meta:
        model = StudentRegistration
        fields: ClassVar[list[str]] = [
            "id",
            "email",
            "name",
            "student_id",
            "status",
            "course_links",
            "decided_by_email",
            "decided_at",
            "created_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields

    @extend_schema_field(LearnerCourseLinkSerializer(many=True))
    def get_course_links(self, obj: StudentRegistration) -> list[dict[str, Any]]:
        # Every decided status is included: a learner approved in one
        # course must still see rejections/revocations in others.
        links = list(obj.join_requests.all())
        return list(LearnerCourseLinkSerializer(links, many=True).data)

    def get_decided_by_email(self, obj: StudentRegistration) -> str | None:
        decider = obj.decided_by
        return decider.email if decider is not None else None


class LearnerRegistrationView(APIView):
    """Return the caller's own student registration plus course links.

    A reachable registration here belongs to a login account, which only
    exists after at least one course approval — revoked rows deactivate
    the login and rejected rows never get one. If a user ever accumulates
    multiple registration rows (revoke → re-register → re-approve), the
    approved row wins; otherwise the most recent row is returned. When
    no user-linked row exists, the caller's open claim matched by the
    authenticated email is returned instead — the same binding the join
    endpoint uses — so a signed-in learner can read their claimed
    student ID for join pre-fill even before any approval (ADR 0110).
    Users with no registration (staff, unrelated accounts) get the same
    404 as any out-of-scope record.
    """

    serializer_class = LearnerRegistrationSerializer

    def get(self, request: Request) -> Response:
        user = cast(User, request.user)
        qs = StudentRegistration.objects.filter(user=user).prefetch_related(
            "join_requests__course",
            "join_requests__enrollment__student",
        )
        registration = (
            qs.filter(status=StudentRegistration.Status.APPROVED).first()
            or qs.order_by("-created_at", "-id").first()
        )
        if registration is None:
            registration = registration_services.open_registration_for_user(user)
        if registration is None:
            raise Http404
        return Response(LearnerRegistrationSerializer(registration).data)


class LearnerJoinRequestCancelView(APIView):
    """Cancel the caller's own pending course join request (ADR 0038).

    Learner-scoped counterpart to the staff reject action: only a
    pending request owned by the caller's registration can be cancelled —
    anything else is a 404 like any out-of-scope record, and a request
    already decided returns 409.
    """

    @extend_schema(request=None, responses={200: LearnerCourseLinkSerializer})
    def post(self, request: Request, join_request_id: int) -> Response:
        user = cast(User, request.user)
        join_request = get_object_or_404(
            CourseJoinRequest.objects.select_related(
                "registration", "enrollment__student", "enrollment__course"
            ),
            pk=join_request_id,
            registration__user=user,
        )
        join_request = registration_services.cancel_join_request(
            join_request=join_request, actor=user
        )
        return Response(LearnerCourseLinkSerializer(join_request).data)
