"""Portable assessment-package API.

Package exports are instructor-only because they contain complete
assessment authoring configuration and answer keys. Import inspection
and execution are available to course staff (instructors and TAs),
while applying instructor-owned course defaults remains instructor-only.
Non-members receive the same 404 as other course-scoped endpoints.
"""

from typing import Any, ClassVar, cast

from django.conf import settings as django_settings
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.assessment_packages import services
from apps.assessment_packages.models import AssessmentPackageArtifact, AssessmentPackageImportResult
from apps.courses import services as course_services
from apps.courses.models import Course, CourseMember
from apps.jobs.api import JobSerializer
from apps.storage import default_store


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
        raise exceptions.PermissionDenied("Only course instructors can export assessment packages.")


def _require_staff(membership: CourseMember) -> None:
    if membership.role not in (CourseMember.Role.INSTRUCTOR, CourseMember.Role.TA):
        raise exceptions.PermissionDenied(
            "Only course instructors and TAs can import assessment packages."
        )


class ExportableAssessmentSerializer(serializers.Serializer[dict[str, Any]]):
    kind = serializers.CharField(read_only=True)
    id = serializers.IntegerField(read_only=True)
    assignment_id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    points_possible = serializers.CharField(read_only=True)


class AssessmentRefSerializer(serializers.Serializer[dict[str, Any]]):
    kind = serializers.ChoiceField(choices=["exam", "pdf_assignment", "quiz", "code_project"])
    id = serializers.IntegerField(min_value=1)


class ExportCreateSerializer(serializers.Serializer[dict[str, Any]]):
    assessments = serializers.ListField(
        child=AssessmentRefSerializer(), min_length=1, max_length=100
    )
    include_settings = serializers.BooleanField(required=False, default=True)


class ImportSelectionSerializer(serializers.Serializer[dict[str, Any]]):
    assessment_key = serializers.CharField(max_length=64)
    target_assignment_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    create_new = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if not attrs.get("create_new") and attrs.get("target_assignment_id") is None:
            raise serializers.ValidationError(
                {"target_assignment_id": "Choose a target assignment."}
            )
        return attrs


class ImportStartSerializer(serializers.Serializer[dict[str, Any]]):
    selections = serializers.ListField(
        child=ImportSelectionSerializer(), min_length=1, max_length=100
    )
    apply_teaching_defaults = serializers.BooleanField(required=False, default=False)


class ImportResultSerializer(serializers.ModelSerializer[AssessmentPackageImportResult]):
    class Meta:
        model = AssessmentPackageImportResult
        fields: ClassVar[list[str]] = [
            "assessment_key",
            "assessment_kind",
            "assessment_name",
            "target_assignment",
            "status",
            "error",
            "created_object_id",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class ArtifactSerializer(serializers.ModelSerializer[AssessmentPackageArtifact]):
    job = JobSerializer(read_only=True)
    download_ready = serializers.SerializerMethodField()
    import_results = ImportResultSerializer(many=True, read_only=True)

    class Meta:
        model = AssessmentPackageArtifact
        fields: ClassVar[list[str]] = [
            "id",
            "kind",
            "filename",
            "size_bytes",
            "sha256",
            "include_settings",
            "summary",
            "expires_at",
            "created_at",
            "job",
            "download_ready",
            "import_results",
        ]
        read_only_fields: ClassVar[list[str]] = fields

    def get_download_ready(self, obj: AssessmentPackageArtifact) -> bool:
        return (
            bool(obj.object_key)
            and obj.kind == AssessmentPackageArtifact.Kind.EXPORT
            and not services.artifact_expired(obj)
        )


class ExportCreateResponseSerializer(serializers.Serializer[dict[str, Any]]):
    artifact = ArtifactSerializer(read_only=True)
    job = JobSerializer(read_only=True)


class PackageUploadSerializer(serializers.Serializer[dict[str, Any]]):
    file = serializers.FileField()


def _artifact(course: Course, artifact_id: str, kind: str) -> AssessmentPackageArtifact:
    try:
        pk = int(artifact_id)
    except ValueError:
        raise Http404 from None
    return get_object_or_404(
        AssessmentPackageArtifact.objects.select_related("job").prefetch_related("import_results"),
        pk=pk,
        course=course,
        kind=kind,
    )


def _artifact_data(artifact: AssessmentPackageArtifact) -> dict[str, Any]:
    fresh = (
        AssessmentPackageArtifact.objects.select_related("job")
        .prefetch_related("import_results")
        .get(pk=artifact.pk)
    )
    return cast(dict[str, Any], ArtifactSerializer(fresh).data)


def _artifact_response(artifact: AssessmentPackageArtifact) -> Response:
    return Response(_artifact_data(artifact))


class ExportableAssessmentListView(APIView):
    """List configured assessments eligible for export (staff-readable)."""

    @extend_schema(responses={200: ExportableAssessmentSerializer(many=True)})
    def get(self, request: Request, course_id: str) -> Response:
        course, membership = _course_and_member(request, course_id)
        _require_staff(membership)
        return Response(services.exportable_assessments(course))


class ExportListCreateView(APIView):
    """Create asynchronous export jobs; list recent generated artifacts."""

    @extend_schema(responses={200: ArtifactSerializer(many=True)})
    def get(self, request: Request, course_id: str) -> Response:
        course, membership = _course_and_member(request, course_id)
        _require_instructor(membership)
        artifacts = (
            AssessmentPackageArtifact.objects.filter(
                course=course, kind=AssessmentPackageArtifact.Kind.EXPORT
            )
            .select_related("job")
            .prefetch_related("import_results")[:20]
        )
        return Response(ArtifactSerializer(artifacts, many=True).data)

    @extend_schema(request=ExportCreateSerializer, responses={202: ExportCreateResponseSerializer})
    def post(self, request: Request, course_id: str) -> Response:
        course, membership = _course_and_member(request, course_id)
        _require_instructor(membership)
        serializer = ExportCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        artifact, job, _created = services.create_export(
            course=course,
            actor=cast(User, request.user),
            refs=cast(list[dict[str, Any]], serializer.validated_data["assessments"]),
            include_settings=bool(serializer.validated_data.get("include_settings", True)),
        )
        fresh = (
            AssessmentPackageArtifact.objects.select_related("job")
            .prefetch_related("import_results")
            .get(pk=artifact.pk)
        )
        return Response(
            {"artifact": ArtifactSerializer(fresh).data, "job": JobSerializer(job).data},
            status=status.HTTP_202_ACCEPTED,
        )


class ExportDetailView(APIView):
    @extend_schema(responses={200: ArtifactSerializer})
    def get(self, request: Request, course_id: str, artifact_id: str) -> Response:
        course, membership = _course_and_member(request, course_id)
        _require_instructor(membership)
        return _artifact_response(
            _artifact(course, artifact_id, AssessmentPackageArtifact.Kind.EXPORT)
        )


class ExportDownloadView(APIView):
    """Authorized private-file download for a completed export artifact."""

    @extend_schema(responses={200: bytes})
    def get(self, request: Request, course_id: str, artifact_id: str) -> FileResponse:
        course, membership = _course_and_member(request, course_id)
        _require_instructor(membership)
        artifact = _artifact(course, artifact_id, AssessmentPackageArtifact.Kind.EXPORT)
        if not artifact.object_key or services.artifact_expired(artifact):
            raise Http404
        try:
            handle = default_store.open(artifact.object_key)
        except FileNotFoundError:
            raise Http404 from None
        response = FileResponse(handle, content_type="application/zip")
        filename = artifact.filename or f"cornmark-assessments-{artifact.id}.cornmark.zip"
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class ImportListCreateView(APIView):
    """Stage uploaded packages for inspection; list recent import sessions."""

    @extend_schema(responses={200: ArtifactSerializer(many=True)})
    def get(self, request: Request, course_id: str) -> Response:
        course, membership = _course_and_member(request, course_id)
        _require_staff(membership)
        artifacts = (
            AssessmentPackageArtifact.objects.filter(
                course=course, kind=AssessmentPackageArtifact.Kind.IMPORT
            )
            .select_related("job")
            .prefetch_related("import_results")[:20]
        )
        return Response(ArtifactSerializer(artifacts, many=True).data)

    @extend_schema(request=PackageUploadSerializer, responses={201: ArtifactSerializer})
    def post(self, request: Request, course_id: str) -> Response:
        course, membership = _course_and_member(request, course_id)
        _require_staff(membership)
        length = request.META.get("CONTENT_LENGTH")
        try:
            total = int(length) if length else None
        except ValueError:
            total = None
        limit = django_settings.ASSESSMENT_PACKAGE_MAX_BYTES + 64 * 1024
        if total is None or total < 0:
            raise exceptions.ValidationError(
                {"file": "A valid Content-Length header is required for uploads."}
            )
        if total > limit:
            raise exceptions.ValidationError(
                {
                    "file": (
                        "Package exceeds the "
                        f"{django_settings.ASSESSMENT_PACKAGE_MAX_BYTES}-byte limit."
                    )
                }
            )
        upload = request.FILES.get("file")
        if upload is None:
            raise exceptions.ValidationError({"file": "Choose a CornMark package file."})
        size = getattr(upload, "size", None)
        max_bytes = django_settings.ASSESSMENT_PACKAGE_MAX_BYTES
        if size is not None and size > max_bytes:
            raise exceptions.ValidationError(
                {"file": f"Package exceeds the {max_bytes}-byte limit."}
            )
        data = upload.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise exceptions.ValidationError(
                {"file": f"Package exceeds the {max_bytes}-byte limit."}
            )
        artifact = services.stage_import(
            course=course,
            actor=cast(User, request.user),
            filename=str(getattr(upload, "name", "") or "assessments.cornmark.zip"),
            data=data,
        )
        return Response(_artifact_data(artifact), status=status.HTTP_201_CREATED)


class ImportDetailView(APIView):
    @extend_schema(responses={200: ArtifactSerializer})
    def get(self, request: Request, course_id: str, artifact_id: str) -> Response:
        course, membership = _course_and_member(request, course_id)
        _require_staff(membership)
        return _artifact_response(
            _artifact(course, artifact_id, AssessmentPackageArtifact.Kind.IMPORT)
        )


class ImportStartView(APIView):
    """Create the persisted per-assessment import job for a staged package."""

    @extend_schema(request=ImportStartSerializer, responses={202: ArtifactSerializer})
    def post(self, request: Request, course_id: str, artifact_id: str) -> Response:
        course, membership = _course_and_member(request, course_id)
        _require_staff(membership)
        artifact = _artifact(course, artifact_id, AssessmentPackageArtifact.Kind.IMPORT)
        if artifact.job_id is not None:
            raise exceptions.ValidationError({"detail": "This import has already been started."})
        serializer = ImportStartSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.start_import(
            artifact=artifact,
            actor=cast(User, request.user),
            selections=cast(list[dict[str, Any]], serializer.validated_data["selections"]),
            apply_teaching_defaults=bool(
                serializer.validated_data.get("apply_teaching_defaults", False)
            ),
        )
        artifact.refresh_from_db()
        return Response(_artifact_data(artifact), status=status.HTTP_202_ACCEPTED)
