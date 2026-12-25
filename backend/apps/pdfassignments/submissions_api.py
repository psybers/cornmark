"""PDF-assignment submission APIs (P20-04, ADR 0073).

- **Learner** (``/api/v1/learner/...``): approved students list their
  course's PDF assignments with availability + own submission status,
  read their submission's full attempt history, and upload a PDF
  (multipart ``file``). Uploads validate synchronously through the
  Phase-2 private-PDF pipeline and the newest attempt becomes the
  active gradable version immediately — resubmission is unlimited
  until the effective due time.
- **Staff** (``/api/v1/courses/...``): instructors *and* TAs list and
  inspect every submission subject (individual enrollments and group
  submissions) with attempt/file metadata. Byte streaming reuses the
  existing ``submission-files`` route — no new file endpoint.
"""

from typing import Any, ClassVar, cast

from django.conf import settings
from django.db.models import Count, Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses import services as course_services
from apps.courses.models import Course
from apps.lms.models import Enrollment, Submission, SubmissionFile
from apps.lms.page_text import page_text_document
from apps.pdfassignments import extensions, uploads
from apps.pdfassignments.api import _pdf
from apps.pdfassignments.groups_api import _learner_scope
from apps.pdfassignments.models import (
    PdfAssignment,
    PdfAssignmentGroupMember,
    PdfTemplate,
    SubmissionFormat,
)
from apps.storage import UnsafeObjectKeyError, default_store

_UPLOAD_FRAMING_ALLOWANCE = 64 * 1024


def _reject_oversized_upload_request(request: Request) -> None:
    """Reject before multipart parsing buffers an oversize upload.

    Same contract as the exam/project upload views: a declared
    Content-Length over the cap plus framing allowance is rejected
    before ``request.FILES`` triggers Django's parser.
    """
    length = request.META.get("CONTENT_LENGTH")
    try:
        total = int(length) if length else None
    except ValueError:
        total = None
    if total is None or total < 0:
        raise exceptions.ValidationError(
            {"file": "A valid Content-Length header is required for uploads."}
        )
    limit = settings.LMS_MAX_FILE_BYTES + _UPLOAD_FRAMING_ALLOWANCE
    if total > limit:
        raise exceptions.ValidationError(
            {"file": f"Upload exceeds the {settings.LMS_MAX_FILE_BYTES}-byte limit."}
        )


def _read_pdf_upload_bounded(upload: Any) -> bytes:
    """Read an uploaded PDF without buffering past the configured cap."""
    limit = settings.LMS_MAX_FILE_BYTES
    size = getattr(upload, "size", None)
    if size is not None and size > limit:
        raise exceptions.ValidationError({"file": f"PDF exceeds the {limit}-byte limit."})
    data: bytes = upload.read(limit + 1)
    if len(data) > limit:
        raise exceptions.ValidationError({"file": f"PDF exceeds the {limit}-byte limit."})
    return data


# --- Serializers (OpenAPI shapes; documents are plain dicts) -------------


class LearnerPdfAssignmentSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    assignment_id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    points_possible = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True)
    effective_open_at = serializers.DateTimeField(allow_null=True, read_only=True)
    effective_due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    allow_late_submissions = serializers.BooleanField(read_only=True)
    late_acceptance_deadline = serializers.DateTimeField(allow_null=True, read_only=True)
    group_submissions = serializers.BooleanField(read_only=True)
    group_max_size = serializers.IntegerField(allow_null=True, read_only=True)
    time_zone = serializers.CharField(allow_null=True, read_only=True)
    grade_released = serializers.BooleanField(read_only=True)
    submission_format = serializers.CharField(read_only=True)
    template_available = serializers.BooleanField(read_only=True)
    submission = serializers.DictField(allow_null=True, read_only=True)
    can_upload = serializers.BooleanField(read_only=True)


class LearnerPdfAssignmentDetailSerializer(LearnerPdfAssignmentSerializer):
    submission_detail = serializers.DictField(allow_null=True, read_only=True)
    max_file_bytes = serializers.IntegerField(read_only=True)
    max_file_pages = serializers.IntegerField(read_only=True)
    template_page_count = serializers.IntegerField(allow_null=True, read_only=True)


class SubmissionVersionFileSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    filename = serializers.CharField(read_only=True)
    size_bytes = serializers.IntegerField(read_only=True)
    page_count = serializers.IntegerField(allow_null=True, read_only=True)


class SelectionItemSerializer(serializers.Serializer[dict[str, Any]]):
    question_id = serializers.IntegerField(read_only=True)
    title = serializers.CharField(read_only=True)
    points = serializers.CharField(allow_null=True, read_only=True)
    pages = serializers.ListField(child=serializers.IntegerField(), read_only=True)


class SubmissionVersionSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    attempt = serializers.IntegerField(read_only=True)
    submitted_at = serializers.DateTimeField(allow_null=True, read_only=True)
    submitted_on_behalf = serializers.BooleanField(read_only=True)
    late_penalty_exempt = serializers.BooleanField(read_only=True)
    submitted_by_email = serializers.CharField(read_only=True, allow_null=True)
    submitted_by_name = serializers.CharField(read_only=True)
    page_count = serializers.IntegerField(allow_null=True, read_only=True)
    files = SubmissionVersionFileSerializer(many=True, read_only=True)
    selections = SelectionItemSerializer(many=True, read_only=True)


class LearnerSubmissionSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    state = serializers.CharField(read_only=True)
    attempt_count = serializers.IntegerField(read_only=True)
    last_attempt_at = serializers.DateTimeField(allow_null=True, read_only=True)
    subject = serializers.DictField(read_only=True)
    versions = SubmissionVersionSerializer(many=True, read_only=True)


class SubmissionDocumentSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    state = serializers.CharField(read_only=True)
    display_name = serializers.CharField(read_only=True)
    subject = serializers.DictField(read_only=True)
    attempt_count = serializers.IntegerField(read_only=True)
    versions = SubmissionVersionSerializer(many=True, read_only=True)


class StaffSubmissionListItemSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    display_name = serializers.CharField(read_only=True)
    state = serializers.CharField(read_only=True)
    subject = serializers.DictField(read_only=True)
    attempt_count = serializers.IntegerField(read_only=True)
    last_attempt_at = serializers.DateTimeField(allow_null=True, read_only=True)


_UPLOAD_REQUEST = {
    "multipart/form-data": {
        "type": "object",
        "properties": {"file": {"type": "string", "format": "binary"}},
        "required": ["file"],
    }
}


# --- Learner views --------------------------------------------------------


def _learner_pdf_documents(course: Course, enrollment: Enrollment) -> list[dict[str, Any]]:
    """All course PDF assignments with the caller's submission summary.

    Bulk-resolves group membership and submission rows so the list stays
    a constant number of queries.
    """
    pdfs = list(
        PdfAssignment.objects.filter(course=course, state=PdfAssignment.State.PUBLISHED)
        .select_related("assignment", "course")
        .order_by("assignment__due_at", "assignment__name", "id")
    )
    if not pdfs:
        return []
    membership = dict(
        PdfAssignmentGroupMember.objects.filter(
            pdf_assignment__in=pdfs, enrollment=enrollment
        ).values_list("pdf_assignment_id", "group_id")
    )
    group_ids = set(membership.values())
    assignment_ids = [p.assignment_id for p in pdfs]
    submissions = {
        (s.assignment_id, s.enrollment_id, s.submission_group_id): s
        for s in Submission.objects.filter(assignment_id__in=assignment_ids)
        .filter(Q(enrollment=enrollment) | Q(submission_group_id__in=group_ids))
        .annotate(_attempt_count=Count("versions"))
    }
    # ADR 0114: one batch query resolves each learner's scope extension.
    ext_by_pdf = extensions.scope_extensions_by_pdf(pdfs, enrollment, memberships=membership)
    # ADR 0115: one batch query resolves which assignments released grades.
    from apps.pdfassignments import grades as grade_services

    released_ids = grade_services.grade_released_for_pdf_ids([p.pk for p in pdfs])
    # ADR 0119: one batch query for fixed-length templates with a
    # current revision (the learner template download link).
    template_pdf_ids = set(
        PdfTemplate.objects.filter(
            pdf__in=pdfs,
            pdf__submission_format=SubmissionFormat.FIXED,
            current_revision__isnull=False,
        ).values_list("pdf_id", flat=True)
    )
    docs: list[dict[str, Any]] = []
    for pdf in pdfs:
        group_id = membership.get(pdf.pk)
        submission = submissions.get(
            (pdf.assignment_id, enrollment.pk if group_id is None else None, group_id)
        )
        docs.append(
            uploads.learner_assignment_document(
                pdf,
                submission,
                attempt_count=(
                    cast(int, getattr(submission, "_attempt_count", 0))
                    if submission is not None
                    else 0
                ),
                extension=ext_by_pdf.get(pdf.pk),
                grade_released=pdf.pk in released_ids,
                template_available=pdf.pk in template_pdf_ids,
            )
        )
    return docs


class LearnerPdfAssignmentListView(APIView):
    """GET the caller's course PDF assignments with own submission status."""

    serializer_class = LearnerPdfAssignmentSerializer

    @extend_schema(responses={200: LearnerPdfAssignmentSerializer(many=True)})
    def get(self, request: Request, course_id: str) -> Response:
        course, enrollment = _learner_course_and_enrollment(request, course_id)
        return Response(_learner_pdf_documents(course, enrollment))


class LearnerPdfAssignmentDetailView(APIView):
    """GET one PDF assignment + the caller's full attempt history."""

    serializer_class = LearnerPdfAssignmentDetailSerializer

    @extend_schema(responses={200: LearnerPdfAssignmentDetailSerializer})
    def get(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _course, pdf, enrollment = _learner_scope(request, course_id, pdf_id)
        submission = uploads.learner_submission_for(pdf, enrollment)
        attempt_count = submission.versions.count() if submission is not None else 0
        from apps.pdfassignments import grades as grade_services
        from apps.pdfassignments import templates as template_services

        template_revision = (
            template_services.current_revision_for(pdf)
            if pdf.submission_format == SubmissionFormat.FIXED
            else None
        )
        return Response(
            uploads.learner_assignment_document(
                pdf,
                submission,
                attempt_count=attempt_count,
                extension=extensions.extension_for_learner(pdf, enrollment),
                grade_released=grade_services.pdf_grade_release(pdf=pdf) is not None,
                template_available=template_revision is not None,
            )
            | {
                "submission_detail": (
                    _learner_submission_doc(submission) if submission is not None else None
                ),
                "max_file_bytes": settings.LMS_MAX_FILE_BYTES,
                "max_file_pages": settings.LMS_MAX_FILE_PAGES,
                "template_page_count": (
                    template_revision.page_count if template_revision is not None else None
                ),
            }
        )


class LearnerPdfSubmissionView(APIView):
    """GET own submission history; POST upload a new attempt (multipart)."""

    @extend_schema(request=_UPLOAD_REQUEST, responses={200: LearnerSubmissionSerializer})
    def get(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _course, pdf, enrollment = _learner_scope(request, course_id, pdf_id)
        submission = uploads.learner_submission_for(pdf, enrollment)
        if submission is None:
            raise Http404
        return Response(_learner_submission_doc(submission))

    @extend_schema(
        request={"multipart/form-data": _UPLOAD_REQUEST["multipart/form-data"]},
        responses={201: LearnerSubmissionSerializer},
    )
    def post(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _reject_oversized_upload_request(request)
        _course, pdf, enrollment = _learner_scope(request, course_id, pdf_id)
        upload = request.FILES.get("file")
        if upload is None:
            raise exceptions.ValidationError({"file": "A PDF file is required."})
        data = _read_pdf_upload_bounded(upload)
        version, created = uploads.submit_pdf(
            pdf=pdf,
            enrollment=enrollment,
            data=data,
            filename=getattr(upload, "name", "") or "submission.pdf",
            actor=cast(User, request.user),
        )
        submission = version.submission
        submission = Submission.objects.prefetch_related("versions__files").get(pk=submission.pk)
        http_status = status.HTTP_201_CREATED if created else status.HTTP_200_OK
        return Response(_learner_submission_doc(submission), status=http_status)


def _learner_submission_doc(submission: Submission) -> dict[str, Any]:
    # for_learner strips login emails and keeps real roster names even in
    # anonymous-grading courses (ADR 0065 — only staff views hide names).
    doc = uploads.submission_document(submission, for_learner=True)
    versions = [
        {k: v for k, v in version.items() if k != "submitted_by_email"}
        for version in doc["versions"]
    ]
    return {
        "id": doc["id"],
        "state": doc["state"],
        "attempt_count": doc["attempt_count"],
        "last_attempt_at": doc["versions"][0]["submitted_at"] if doc["versions"] else None,
        "subject": doc["subject"],
        "versions": versions,
    }


def _learner_course_and_enrollment(request: Request, course_id: str) -> tuple[Course, Enrollment]:
    """Course + caller's active learner enrollment (ADR 0038); 404 else."""
    try:
        pk = int(course_id)
    except ValueError:
        raise Http404 from None
    course = get_object_or_404(Course, pk=pk)
    enrollment = course_services.learner_enrollment_for_request(
        cast(User, request.user), course, request
    )
    if enrollment is None:
        raise Http404
    return course, enrollment


class LearnerPdfSubmissionFileView(APIView):
    """GET stream one file of the caller's own submission.

    Scoped to the caller's resolved submission subject — a learner can
    never reach another subject's bytes. Learners always receive their
    own uploaded bytes raw; the anonymous-grading redaction variant
    only applies to staff-facing uploaded-exam packets (ADR 0066) and
    is not meaningful for a learner viewing their own document.
    """

    @extend_schema(responses={200: OpenApiTypes.BINARY})
    def get(self, request: Request, course_id: str, pdf_id: int, file_id: int) -> FileResponse:
        _course, pdf, enrollment = _learner_scope(request, course_id, pdf_id)
        submission = uploads.learner_submission_for(pdf, enrollment)
        if submission is None:
            raise Http404
        submission_file = get_object_or_404(
            SubmissionFile.objects.select_related("version__submission"),
            pk=file_id,
            version__submission=submission,
            status=SubmissionFile.Status.IMPORTED,
            object_key__isnull=False,
        )
        try:
            stream = default_store.open(cast(str, submission_file.object_key))
        except (FileNotFoundError, UnsafeObjectKeyError) as exc:
            raise Http404 from exc
        response = FileResponse(stream, content_type="application/pdf")
        response["Content-Disposition"] = (
            f'inline; filename="submission-file-{submission_file.pk}.pdf"'
        )
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class LearnerPdfSubmissionFilePageTextSerializer(serializers.Serializer[dict[str, Any]]):
    status = serializers.CharField(read_only=True)
    pages = serializers.ListField(child=serializers.DictField(), read_only=True)


class LearnerPdfSubmissionFilePageTextView(APIView):
    """GET the per-page text alternative for one of the caller's files.

    Same subject scoping as the file stream — a learner only ever reads
    their own submission's text. Extraction is lazy-triggered on first
    read so pre-existing uploads gain the alternative on first view
    (LA-01/LA-09).
    """

    @extend_schema(responses={200: LearnerPdfSubmissionFilePageTextSerializer})
    def get(self, request: Request, course_id: str, pdf_id: int, file_id: int) -> Response:
        _course, pdf, enrollment = _learner_scope(request, course_id, pdf_id)
        submission = uploads.learner_submission_for(pdf, enrollment)
        if submission is None:
            raise Http404
        submission_file = get_object_or_404(
            SubmissionFile,
            pk=file_id,
            version__submission=submission,
            status=SubmissionFile.Status.IMPORTED,
            object_key__isnull=False,
        )
        return Response(page_text_document(submission_file))


# --- Staff views ----------------------------------------------------------


def _staff_submissions_qs(pdf: PdfAssignment) -> Any:
    return (
        Submission.objects.filter(assignment=pdf.assignment)
        .select_related("enrollment__student", "submission_group")
        .prefetch_related("versions")
        .annotate(_attempt_count=Count("versions"))
    )


class StaffPdfSubmissionListView(APIView):
    """GET every submission subject on the PDF assignment (staff)."""

    serializer_class = StaffSubmissionListItemSerializer

    @extend_schema(responses={200: StaffSubmissionListItemSerializer(many=True)})
    def get(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _course, pdf, _membership = _pdf(request, course_id, pdf_id)
        rows = []
        submissions = sorted(
            _staff_submissions_qs(pdf), key=lambda s: (s.display_name.casefold(), s.pk)
        )
        for s in submissions:
            versions = list(s.versions.all())
            latest = versions[-1] if versions else None
            rows.append(
                {
                    "id": s.pk,
                    "display_name": s.display_name,
                    "state": s.state,
                    "subject": uploads.subject_dict(s),
                    "attempt_count": cast(int, getattr(s, "_attempt_count", 0)),
                    "last_attempt_at": latest.submitted_at if latest is not None else None,
                }
            )
        return Response(rows)


class StaffPdfSubmissionDetailView(APIView):
    """GET one submission's full attempt/file history (staff)."""

    serializer_class = SubmissionDocumentSerializer

    @extend_schema(responses={200: SubmissionDocumentSerializer})
    def get(self, request: Request, course_id: str, pdf_id: int, submission_id: int) -> Response:
        _course, pdf, _membership = _pdf(request, course_id, pdf_id)
        submission = get_object_or_404(_staff_submissions_qs(pdf), pk=submission_id)
        doc = uploads.submission_document(submission)
        return Response({**doc, "display_name": submission.display_name})


class StaffPdfOnBehalfSubmissionView(APIView):
    """POST upload a PDF on behalf of a roster learner (ADR 0118).

    Multipart ``file`` plus ``enrollment_id`` and ``apply_late_penalty``
    ("true"/"false", default true). Behaves exactly like the learner
    upload — same scope resolution, newest-attempt-wins, and grading —
    except the acceptance deadline is bypassed and the version records
    the acting staff member plus the optional penalty waiver.
    """

    serializer_class = SubmissionDocumentSerializer

    _REQUEST: ClassVar[dict[str, Any]] = {
        "multipart/form-data": {
            "type": "object",
            "properties": {
                "file": {"type": "string", "format": "binary"},
                "enrollment_id": {"type": "integer"},
                "apply_late_penalty": {"type": "string", "enum": ["true", "false"]},
            },
            "required": ["file", "enrollment_id"],
        }
    }

    @extend_schema(request=_REQUEST, responses={201: SubmissionDocumentSerializer})
    def post(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _reject_oversized_upload_request(request)
        course, pdf, _membership = _pdf(request, course_id, pdf_id)
        form = cast(dict[str, Any], request.data)
        try:
            enrollment_id = int(str(form.get("enrollment_id") or ""))
        except (TypeError, ValueError):
            raise exceptions.ValidationError(
                {"enrollment_id": "A roster enrollment is required."}
            ) from None
        enrollment = get_object_or_404(
            Enrollment.objects.filter(course=course, state=Enrollment.State.ACTIVE),
            pk=enrollment_id,
        )
        upload = request.FILES.get("file")
        if upload is None:
            raise exceptions.ValidationError({"file": "A PDF file is required."})
        data = _read_pdf_upload_bounded(upload)
        apply_penalty = str(form.get("apply_late_penalty", "true")).lower() != "false"
        version, created = uploads.submit_pdf(
            pdf=pdf,
            enrollment=enrollment,
            data=data,
            filename=getattr(upload, "name", "") or "submission.pdf",
            actor=cast(User, request.user),
            staff_override=True,
            late_penalty_exempt=not apply_penalty,
        )
        submission = Submission.objects.prefetch_related("versions__files").get(
            pk=version.submission_id
        )
        doc = uploads.submission_document(submission)
        http_status = status.HTTP_201_CREATED if created else status.HTTP_200_OK
        return Response({**doc, "display_name": submission.display_name}, status=http_status)
