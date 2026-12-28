"""Exam template, scan ingestion, and packet-matching API.

Template/structure management and post-grading identity correction
remain instructor-only. Scan upload/deletion, batch/page inspection
and ordering, OCR, packet matching, and private packet evidence are
shared with course TAs (ADR 0129). Non-members get the
same 404 as any unrelated user; members without a required role get 403.
"""

import base64
import json
import logging
from typing import Any, ClassVar, cast

from django.conf import settings
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, generics, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses import services as course_services
from apps.courses.models import Course, CourseMember
from apps.exams import services
from apps.exams.identity import correct_packet_identity, preview_identity_correction
from apps.exams.matching import (
    bulk_apply_matches,
    confirm_packet,
    unconfirm_packet,
)
from apps.exams.models import (
    BatchStatus,
    ExamPacket,
    ExamTemplate,
    IdentityRead,
    PacketStatus,
    ScanBatch,
    TemplateRevision,
    TemplateVersion,
)
from apps.exams.render import (
    RenderError,
    extract_crops,
    render_page_png,
)
from apps.jobs.api import JobSerializer
from apps.lms.models import Assignment, Enrollment
from apps.lms.pdf import PdfValidationError, validate_pdf_bytes
from apps.storage import default_store

logger = logging.getLogger(__name__)

# Multipart framing (boundaries, field headers, the JSON fields on PUT)
# adds bytes around the file payload; the file-byte cap stays enforced
# exactly by _read_pdf_upload_bounded. This allowance only bounds the
# whole-request size checked before parsing begins.
_UPLOAD_FRAMING_ALLOWANCE = 64 * 1024

# Student-ink enhancement is an opt-in per-view variant: ``?ink=enhance``
# (or the ``ink`` form field on the crop-preview POST) returns the
# dark-red-tinted render; omitting it serves the original bytes. The
# original is never replaced.
_INK_QUERY_VALUES = ("", "enhance")


def _ink_variant(request: Request) -> str:
    """Validated ``ink`` query param: ``""`` (plain) or ``"enhance"``."""
    ink = request.query_params.get("ink", "")
    if ink not in _INK_QUERY_VALUES:
        raise exceptions.ValidationError({"ink": "Must be 'enhance' or omitted."})
    return ink


def _reject_oversized_upload_request(request: Request) -> None:
    """Reject before multipart parsing buffers/spills the upload.

    ``request.FILES``/``request.data`` access triggers Django's
    multipart parser, which can spool large uploads to temp disk before
    the view ever sees them, and the parser has no cumulative byte cap.
    Requests without a valid Content-Length are therefore rejected
    outright — browsers and fetch always send one for FormData posts —
    and a declared length over the cap plus framing allowance is
    rejected before parsing begins.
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
    """Read an uploaded PDF without buffering past the configured cap.

    ``upload.size`` is checked first (multipart already parsed it), then
    a bounded ``read(limit + 1)`` guards the case where size is absent —
    the file is never fully buffered before the limit rejects it.
    """
    limit = settings.LMS_MAX_FILE_BYTES
    size = getattr(upload, "size", None)
    if size is not None and size > limit:
        raise exceptions.ValidationError({"file": f"PDF exceeds the {limit}-byte limit."})
    data: bytes = upload.read(limit + 1)
    if len(data) > limit:
        raise exceptions.ValidationError({"file": f"PDF exceeds the {limit}-byte limit."})
    return data


def _course_assignment_member(
    request: Request, course_id: str, assignment_id: int
) -> tuple[Course, Assignment, CourseMember]:
    try:
        pk = int(course_id)
    except ValueError:
        raise Http404 from None
    course = get_object_or_404(Course, pk=pk)
    membership = course_services.membership_for(cast(User, request.user), course)
    if membership is None:
        raise Http404
    assignment = get_object_or_404(Assignment, pk=assignment_id, course=course)
    return course, assignment, membership


def _course_assignment_instructor(
    request: Request, course_id: str, assignment_id: int
) -> tuple[Course, Assignment]:
    course, assignment, membership = _course_assignment_member(request, course_id, assignment_id)
    if membership.role != CourseMember.Role.INSTRUCTOR:
        raise exceptions.PermissionDenied("Only course instructors can manage exam templates.")
    return course, assignment


def _course_assignment_staff(
    request: Request, course_id: str, assignment_id: int
) -> tuple[Course, Assignment]:
    course, assignment, membership = _course_assignment_member(request, course_id, assignment_id)
    if membership.role not in (CourseMember.Role.INSTRUCTOR, CourseMember.Role.TA):
        raise exceptions.PermissionDenied(
            "Only course instructors and TAs can manage the exam workflow."
        )
    return course, assignment


def _template_for(assignment: Assignment) -> ExamTemplate:
    template = services.template_for_assignment(assignment)
    if template is None:
        raise Http404
    return template


def _serialized_template(template: ExamTemplate) -> dict[str, Any]:
    """Serialize with versions + their current revisions prefetched."""
    fresh = ExamTemplate.objects.prefetch_related(
        "versions__current_revision", "current_revision"
    ).get(pk=template.pk)
    return cast(dict[str, Any], ExamTemplateSerializer(fresh).data)


def _png_response(png: bytes) -> HttpResponse:
    """Rendered page PNG for the private preview UI.

    Render URLs pin immutable content: template revisions and batch
    source pages never change, and packet page URLs carry
    ``?v=<page_order_version>`` so a reorder produces a new URL rather
    than stale cached pixels. Long private caching avoids re-rendering
    through the sandbox on every expand/collapse.
    """
    response = HttpResponse(png, content_type="image/png")
    response["Cache-Control"] = "private, max-age=31536000, immutable"
    return response


class RevisionSerializer(serializers.ModelSerializer[TemplateRevision]):
    class Meta:
        model = TemplateRevision
        fields: ClassVar[list[str]] = [
            "id",
            "version",
            "revision",
            "page_count",
            "page_dimensions",
            "regions",
            "settings",
            "processing_version",
            "created_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class TemplateVersionSerializer(serializers.ModelSerializer[TemplateVersion]):
    """One printable exam form: label, applicable questions, marker
    expectation, and its own current immutable revision (ADR 0058)."""

    current_revision = RevisionSerializer(read_only=True)
    has_marker = serializers.SerializerMethodField()
    marker_texts = serializers.ListField(
        child=serializers.CharField(allow_blank=True), required=False
    )

    class Meta:
        model = TemplateVersion
        fields: ClassVar[list[str]] = [
            "id",
            "label",
            "position",
            "revision",
            "applicable_questions",
            "marker_texts",
            "has_marker",
            "current_revision",
            "created_at",
            "updated_at",
        ]
        read_only_fields: ClassVar[list[str]] = [
            "id",
            "position",
            "revision",
            "has_marker",
            "current_revision",
            "created_at",
            "updated_at",
        ]

    def get_has_marker(self, obj: TemplateVersion) -> bool:
        return services.version_has_marker(obj)


class ExamTemplateSerializer(serializers.ModelSerializer[ExamTemplate]):
    current_revision = RevisionSerializer(read_only=True)
    versions = TemplateVersionSerializer(many=True, read_only=True)
    assignment_id = serializers.IntegerField(read_only=True)
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = ExamTemplate
        fields: ClassVar[list[str]] = [
            "id",
            "assignment_id",
            "current_revision",
            "versions",
            "can_delete",
            "created_at",
            "updated_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields

    def get_can_delete(self, obj: ExamTemplate) -> bool:
        return services.exam_template_can_delete(obj)


class RevisionUpdateSerializer(serializers.Serializer[Any]):
    regions = serializers.ListField(child=serializers.DictField(), required=False)
    settings = serializers.DictField(required=False)


class ExamDuplicateRequestSerializer(serializers.Serializer[Any]):
    source_assignment_id = serializers.IntegerField(min_value=1)


class ExamDuplicateResultSerializer(serializers.Serializer[Any]):
    assignment_id = serializers.IntegerField()
    questions = serializers.IntegerField()
    template_copied = serializers.BooleanField()
    versions = serializers.IntegerField()


class ExamDuplicateView(APIView):
    """POST copy another exam's outline + template onto this assignment.

    The URL assignment is the *target* in a course where the requester is
    staff; ``source_assignment_id`` may belong to any course where the
    requester is an instructor. The copy is always an unpublished draft —
    no batches, packets, matches, or grading state carry over.
    """

    @extend_schema(
        request=ExamDuplicateRequestSerializer,
        responses={201: ExamDuplicateResultSerializer},
    )
    def post(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, target = _course_assignment_staff(request, course_id, assignment_id)
        serializer = ExamDuplicateRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        source_id = cast(int, serializer.validated_data["source_assignment_id"])
        source = get_object_or_404(Assignment, pk=source_id)
        membership = course_services.membership_for(cast(User, request.user), source.course)
        if membership is None:
            raise Http404
        if membership.role != CourseMember.Role.INSTRUCTOR:
            raise exceptions.PermissionDenied(
                "Duplication sources require instructor membership in the source course."
            )
        result = services.duplicate_exam(
            source_assignment=source, target_assignment=target, actor=request.user
        )
        return Response(result, status=status.HTTP_201_CREATED)


class ExamTemplateDetailView(APIView):
    """GET/POST/DELETE the uploaded-scan exam configuration.

    POST creates the exam by uploading its initial blank PDF. DELETE removes
    the configuration before scan/submission work exists.
    """

    serializer_class = ExamTemplateSerializer

    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
        template = services.template_for_assignment(assignment)
        if template is None:
            return Response({"detail": "No exam template configured."}, status=404)
        return Response(_serialized_template(template))

    @extend_schema(
        request={
            "multipart/form-data": {
                "type": "object",
                "properties": {"file": {"type": "string", "format": "binary"}},
                "required": ["file"],
            }
        },
        responses={201: ExamTemplateSerializer},
    )
    def post(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _reject_oversized_upload_request(request)
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
        upload = request.FILES.get("file")
        if upload is None:
            raise exceptions.ValidationError({"file": "A PDF file is required."})
        data = _read_pdf_upload_bounded(upload)
        template = services.create_template(
            assignment=assignment, actor=request.user, pdf_bytes=data
        )
        return Response(_serialized_template(template), status=status.HTTP_201_CREATED)

    @extend_schema(operation_id="exam_template_destroy", responses={204: None})
    def delete(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
        template = _template_for(assignment)
        services.delete_exam_template(template=template)
        return Response(status=status.HTTP_204_NO_CONTENT)


class RevisionCreateView(APIView):
    """PUT regions/settings → creates the next immutable revision.

    Also accepts multipart ``file`` to replace the blank PDF in the same
    revision bump.
    """

    @extend_schema(request=RevisionUpdateSerializer, responses={201: RevisionSerializer})
    def put(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        revision_id: int,
    ) -> Response:
        _course, assignment = _course_assignment_instructor(request, course_id, assignment_id)
        template = _template_for(assignment)
        _reject_oversized_upload_request(request)
        payload = request.data
        if request.content_type and "multipart" in request.content_type:
            # Multipart fields arrive as strings; regions/settings are
            # JSON-encoded by the client. request.data is a QueryDict whose
            # dict() values are lists, so read scalars via .get().
            payload = dict(request.data)
            form = request.data
            for key in ("regions", "settings"):
                raw = form.get(key) if isinstance(form, dict) else None
                if isinstance(raw, str) and raw:
                    try:
                        payload[key] = json.loads(raw)
                    except json.JSONDecodeError:
                        raise exceptions.ValidationError({key: "Must be valid JSON."}) from None
        serializer = RevisionUpdateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        pdf_bytes = None
        upload = request.FILES.get("file")
        if upload is not None:
            pdf_bytes = _read_pdf_upload_bounded(upload)
        validated = cast(dict[str, Any], serializer.validated_data)
        # The URL's revision id identifies which version's revision chain
        # is being extended (revisions are version-scoped, ADR 0058).
        base_rev = get_object_or_404(TemplateRevision, pk=revision_id, template=template)
        version = base_rev.version or services.default_version(template)
        if version is None:
            raise Http404
        rev = services.create_revision(
            version=version,
            actor=request.user,
            expected_revision_id=revision_id,
            pdf_bytes=pdf_bytes,
            regions=validated.get("regions"),
            settings=validated.get("settings"),
        )
        return Response(RevisionSerializer(rev).data, status=status.HTTP_201_CREATED)


class RevisionPageRenderView(APIView):
    """Render one template page to PNG for the region-marking UI."""

    @extend_schema(responses={200: OpenApiTypes.BINARY})
    @extend_schema(
        parameters=[OpenApiParameter("page", int, OpenApiParameter.PATH)],
        responses={200: OpenApiTypes.BINARY},
    )
    def get(
        self, request: Request, course_id: str, assignment_id: int, revision_id: int, page: int
    ) -> HttpResponse:
        _course, assignment = _course_assignment_instructor(request, course_id, assignment_id)
        template = _template_for(assignment)
        rev = get_object_or_404(TemplateRevision, pk=revision_id, template=template)
        try:
            data = default_store.open(rev.object_key).read()
        except Exception:
            raise Http404 from None
        try:
            png = render_page_png(data, page)
        except RenderError:
            raise Http404 from None
        return _png_response(png)


class CropPreviewView(APIView):
    """POST a sample scan PDF (multipart ``file`` + ``page``) and return
    the marked identity-region crops as base64 PNGs for preview."""

    @extend_schema(
        request={
            "multipart/form-data": {
                "type": "object",
                "properties": {
                    "file": {"type": "string", "format": "binary"},
                    "page": {"type": "integer"},
                    "ink": {"type": "string", "enum": ["", "enhance", "both"]},
                },
                "required": ["file"],
            }
        },
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(
        self, request: Request, course_id: str, assignment_id: int, revision_id: int
    ) -> Response:
        _course, assignment = _course_assignment_instructor(request, course_id, assignment_id)
        template = _template_for(assignment)
        rev = get_object_or_404(TemplateRevision, pk=revision_id, template=template)
        _reject_oversized_upload_request(request)
        upload = request.FILES.get("file")
        if upload is None:
            raise exceptions.ValidationError({"file": "A scan PDF is required."})
        try:
            page = int(cast(dict[str, Any], request.data).get("page", "0"))
        except (TypeError, ValueError):
            raise exceptions.ValidationError({"page": "Must be an integer."}) from None
        scan_bytes = _read_pdf_upload_bounded(upload)
        # Same untrusted-PDF bounds as template uploads (ADR 0018):
        # byte cap, signature, bounded parse before PDFium ever sees it.
        try:
            validate_pdf_bytes(scan_bytes)
        except PdfValidationError as exc:
            raise exceptions.ValidationError({"file": str(exc)}) from exc
        settings_dict = rev.settings or {}
        rotation = float(settings_dict.get("rotation_degrees", 0.0))
        try:
            template_bytes = default_store.open(rev.object_key).read()
        except Exception:
            raise Http404 from None
        # ``ink`` form field: "" plain, "enhance" enhanced-only images,
        # "both" returns ``image`` plus ``image_enhanced`` per crop.
        ink = str(cast(dict[str, Any], request.data).get("ink", "") or "")
        if ink not in ("", "enhance", "both"):
            raise exceptions.ValidationError({"ink": "Must be 'enhance', 'both', or omitted."})
        try:
            items = extract_crops(
                scan_bytes,
                page_index=page,
                regions=services.identity_regions(rev.regions),
                rotation_degrees=rotation,
                align_pdf=template_bytes,
                align_page=page,
                with_ink=ink in ("enhance", "both"),
            )
        except RenderError as exc:
            raise exceptions.ValidationError({"detail": str(exc)}) from exc

        def _data_uri(png: bytes) -> str:
            return "data:image/png;base64," + base64.b64encode(png).decode("ascii")

        out = []
        for item in items:
            ink_png = item.get("ink_png")
            entry: dict[str, str] = {
                "kind": item["kind"],
                "image": _data_uri(ink_png if ink == "enhance" and ink_png else item["png"]),
            }
            if ink == "both" and ink_png:
                entry["image_enhanced"] = _data_uri(ink_png)
            out.append(entry)
        return Response({"crops": out})


# --- Template versions (ADR 0058) ----------------------------------------


class TemplateVersionListCreateView(APIView):
    """GET the exam's versions; POST create one via the wizard paths.

    JSON body ``{"mode": "reorder", ...}`` generates a reordered blank
    PDF from a source version with regions auto-remapped. Multipart
    ``file`` + fields creates from an uploaded PDF (``mode``:
    ``blank`` | ``index`` | ``permutation``; ``index``/``permutation``
    require ``source_version_id``, ``permutation`` also ``page_order``).
    """

    @extend_schema(responses={200: TemplateVersionSerializer(many=True)})
    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
        template = _template_for(assignment)
        versions = template.versions.select_related("current_revision").order_by("position", "id")
        return Response(TemplateVersionSerializer(versions, many=True).data)

    @extend_schema(
        request=OpenApiTypes.OBJECT,
        responses={201: OpenApiTypes.OBJECT},
    )
    def post(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment = _course_assignment_instructor(request, course_id, assignment_id)
        template = _template_for(assignment)
        is_multipart = bool(request.content_type and "multipart" in request.content_type)
        if is_multipart:
            _reject_oversized_upload_request(request)
            upload = request.FILES.get("file")
            if upload is None:
                raise exceptions.ValidationError({"file": "A PDF file is required."})
            data = _read_pdf_upload_bounded(upload)
            form = cast(dict[str, Any], request.data)
            mode = str(form.get("mode", "blank") or "blank")
            copy_mode = "none" if mode == "blank" else mode
            raw_order = form.get("page_order")
            page_order = None
            if isinstance(raw_order, str) and raw_order:
                try:
                    page_order = json.loads(raw_order)
                except json.JSONDecodeError:
                    raise exceptions.ValidationError(
                        {"page_order": "Must be valid JSON."}
                    ) from None
            raw_questions = form.get("applicable_questions")
            applicable_questions = None
            if isinstance(raw_questions, str) and raw_questions:
                try:
                    applicable_questions = json.loads(raw_questions)
                except json.JSONDecodeError:
                    raise exceptions.ValidationError(
                        {"applicable_questions": "Must be valid JSON."}
                    ) from None
            source_version_id = _parse_optional_int(form.get("source_version_id"))
            try:
                version, warnings = services.create_version_from_pdf(
                    template=template,
                    actor=request.user,
                    pdf_bytes=data,
                    source_version_id=source_version_id,
                    copy_mode=copy_mode,
                    page_order=page_order,
                    label=str(form.get("label") or "") or None,
                    marker_texts=_parse_marker_texts(
                        form.get("marker_texts"), fallback=form.get("marker_text")
                    ),
                    applicable_questions=applicable_questions,
                )
            except services.TemplateError as exc:
                raise exceptions.ValidationError({"detail": exc.detail}) from exc
            return Response(
                {
                    "version": TemplateVersionSerializer(version).data,
                    "warnings": warnings,
                },
                status=status.HTTP_201_CREATED,
            )
        # JSON path: reorder-only creation.
        try:
            payload = cast(dict[str, Any], request.data)
            if payload.get("mode") != "reorder":
                raise exceptions.ValidationError({"mode": "JSON creation requires mode 'reorder'."})
            source_version_id = _parse_optional_int(payload.get("source_version_id"))
            if source_version_id is None:
                raise exceptions.ValidationError({"source_version_id": "This field is required."})
            version = services.create_version_reorder(
                template=template,
                actor=request.user,
                source_version_id=source_version_id,
                page_order=payload.get("page_order"),
                label=payload.get("label") or None,
                marker_texts=_parse_marker_texts(
                    payload.get("marker_texts", payload.get("marker_text"))
                ),
            )
        except services.TemplateError as exc:
            raise exceptions.ValidationError({"detail": exc.detail}) from exc
        return Response(
            {"version": TemplateVersionSerializer(version).data},
            status=status.HTTP_201_CREATED,
        )


def _parse_marker_texts(raw: Any, *, fallback: Any = None) -> Any:
    """Resolve marker texts from multipart/JSON input (ADR 0079).

    ``marker_texts`` may arrive as a JSON-encoded list (multipart) or a
    native list (JSON); a legacy ``marker_text`` string maps to a
    one-item expectation.
    """
    if raw in (None, ""):
        raw = fallback
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw
    return raw


def _parse_optional_int(raw: Any) -> int | None:
    if raw in (None, ""):
        return None
    try:
        return int(str(raw))
    except (TypeError, ValueError):
        raise exceptions.ValidationError({"detail": "Integer field expected."}) from None


class TemplateVersionDetailView(APIView):
    """PATCH a version's label / expected marker texts."""

    @extend_schema(
        request=OpenApiTypes.OBJECT,
        responses={200: TemplateVersionSerializer},
    )
    def patch(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        version_id: int,
    ) -> Response:
        _course, assignment = _course_assignment_instructor(request, course_id, assignment_id)
        template = _template_for(assignment)
        version = services.get_version(template, version_id)
        payload = cast(dict[str, Any], request.data)
        try:
            version = services.update_version_meta(
                version=version,
                actor=request.user,
                label=payload.get("label"),
                marker_texts=_parse_marker_texts(
                    payload.get("marker_texts", payload.get("marker_text"))
                ),
                expected_revision=_parse_optional_int(payload.get("expected_revision")),
            )
        except services.TemplateError as exc:
            raise exceptions.ValidationError({"detail": exc.detail}) from exc
        return Response(TemplateVersionSerializer(version).data)


class TemplateVersionQuestionsView(APIView):
    """PUT the version's applicable-question set (CAS on ``revision``)."""

    @extend_schema(
        request=OpenApiTypes.OBJECT,
        responses={200: TemplateVersionSerializer},
    )
    def put(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        version_id: int,
    ) -> Response:
        _course, assignment = _course_assignment_instructor(request, course_id, assignment_id)
        template = _template_for(assignment)
        version = services.get_version(template, version_id)
        payload = cast(dict[str, Any], request.data)
        try:
            expected = _parse_optional_int(payload.get("expected_revision"))
            if expected is None:
                raise exceptions.ValidationError({"expected_revision": "This field is required."})
            version = services.update_version_questions(
                version=version,
                actor=request.user,
                expected_revision=expected,
                question_ids=payload.get("question_ids"),
            )
        except services.TemplateError as exc:
            raise exceptions.ValidationError({"detail": exc.detail}) from exc
        return Response(TemplateVersionSerializer(version).data)


class ScanBatchVersionSuggestView(APIView):
    """POST a scan PDF (multipart ``file``) → version suggestion via
    marker-region OCR (ADR 0058). Runs before batch creation so the
    staff member can pick the version at upload time."""

    @extend_schema(
        request={
            "multipart/form-data": {
                "type": "object",
                "properties": {"file": {"type": "string", "format": "binary"}},
                "required": ["file"],
            }
        },
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _reject_oversized_upload_request(request)
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
        template = _template_for(assignment)
        upload = request.FILES.get("file")
        if upload is None:
            raise exceptions.ValidationError({"file": "A PDF file is required."})
        data = _read_pdf_upload_bounded(upload)
        try:
            result = services.suggest_batch_version(template=template, pdf_bytes=data)
        except services.TemplateError as exc:
            raise exceptions.ValidationError({"file": exc.detail}) from exc
        return Response(result)


class ScanBatchVersionView(APIView):
    """PUT ``{version_id}`` to (re)assign a pre-split batch's version."""

    @extend_schema(request=OpenApiTypes.OBJECT, responses={200: OpenApiTypes.OBJECT})
    def put(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        batch_id: int,
    ) -> Response:
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
        template = _template_for(assignment)
        batch = get_object_or_404(ScanBatch, pk=batch_id, template=template)
        payload = cast(dict[str, Any], request.data)
        version_id = _parse_optional_int(payload.get("version_id"))
        if version_id is None:
            raise exceptions.ValidationError({"version_id": "This field is required."})
        version = services.get_version(template, version_id)
        try:
            batch = services.set_batch_version(batch=batch, version=version, actor=request.user)
            if not batch.page_correction_hold and batch.status in (
                BatchStatus.QUEUED,
                BatchStatus.FAILED,
            ):
                services.enqueue_batch_split(batch, actor=request.user)
                batch.refresh_from_db()
        except services.TemplateError as exc:
            raise exceptions.ValidationError({"detail": exc.detail}) from exc
        return Response(ScanBatchSerializer(batch).data)


# --- Scan batches and packets (P03-03) ----------------------------------


class ScanBatchSerializer(serializers.ModelSerializer[ScanBatch]):
    packet_count = serializers.SerializerMethodField()
    ignored_page_count = serializers.SerializerMethodField()
    job_id = serializers.IntegerField(read_only=True, allow_null=True)
    version_label = serializers.CharField(
        source="version.label", read_only=True, default=None, allow_null=True
    )
    version_detection = serializers.JSONField(read_only=True)

    class Meta:
        model = ScanBatch
        fields: ClassVar[list[str]] = [
            "id",
            "packet_count",
            "job_id",
            "version",
            "version_label",
            "version_hold",
            "page_correction_hold",
            "version_detection",
            "original_filename",
            "page_count",
            "ignored_page_count",
            "status",
            "error",
            "created_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields

    def get_packet_count(self, instance: ScanBatch) -> int:
        return instance.packets.count()

    def get_ignored_page_count(self, instance: ScanBatch) -> int:
        return len(instance.ignored_pages or [])


class ScanBatchListSerializer(serializers.Serializer[dict[str, Any]]):
    """Scan batches plus the server-side upload constraints staff need
    before selecting a potentially large PDF."""

    results = ScanBatchSerializer(many=True)
    max_file_bytes = serializers.IntegerField(read_only=True)
    max_file_pages = serializers.IntegerField(read_only=True)


class ExamPacketSerializer(serializers.ModelSerializer[ExamPacket]):
    student_name = serializers.CharField(
        source="enrollment.display_name", read_only=True, default=None
    )

    class Meta:
        model = ExamPacket
        fields: ClassVar[list[str]] = [
            "id",
            "packet_index",
            "page_map",
            "page_map_history",
            "page_order_version",
            "status",
            "student_name",
            "created_at",
            "updated_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class ScanBatchDetailSerializer(ScanBatchSerializer):
    packets = ExamPacketSerializer(many=True, read_only=True)

    class Meta:
        model = ScanBatch
        fields: ClassVar[list[str]] = [
            "id",
            "packet_count",
            "job_id",
            "version",
            "version_label",
            "version_hold",
            "page_correction_hold",
            "version_detection",
            "original_filename",
            "page_count",
            "packet_size",
            "ignored_page_count",
            "status",
            "error",
            "page_order",
            "ignored_pages",
            "page_order_history",
            "page_order_version",
            "created_at",
            "packets",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class PageOrderSerializer(serializers.Serializer[Any]):
    page_map = serializers.ListField(child=serializers.IntegerField())


class BatchPageOrderSerializer(serializers.Serializer[Any]):
    page_order = serializers.ListField(child=serializers.IntegerField())
    ignored_pages = serializers.ListField(child=serializers.IntegerField(), required=False)
    expected_page_order_version = serializers.IntegerField(required=False, min_value=1)


def _template_for_assignment_strict(assignment: Assignment) -> ExamTemplate:
    template = services.template_for_assignment(assignment)
    if template is None:
        raise Http404
    return template


class ScanBatchListCreateView(APIView):
    """GET scan batches; POST upload a batch PDF (multipart ``file``)."""

    serializer_class = ScanBatchSerializer

    @extend_schema(operation_id="exam_batch_list", responses={200: ScanBatchListSerializer})
    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
        template = _template_for_assignment_strict(assignment)
        batches = ScanBatch.objects.filter(template=template).prefetch_related("packets", "version")
        return Response(
            {
                "results": ScanBatchSerializer(batches, many=True).data,
                "max_file_bytes": settings.LMS_MAX_FILE_BYTES,
                "max_file_pages": settings.LMS_MAX_FILE_PAGES,
            }
        )

    @extend_schema(
        request={
            "multipart/form-data": {
                "type": "object",
                "properties": {
                    "file": {"type": "string", "format": "binary"},
                    "version_id": {"type": "integer"},
                },
                "required": ["file"],
            }
        },
        responses={201: ScanBatchSerializer, 200: ScanBatchSerializer},
    )
    def post(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _reject_oversized_upload_request(request)
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
        services.require_roster_synced(assignment.course)
        template = _template_for_assignment_strict(assignment)
        upload = request.FILES.get("file")
        if upload is None:
            raise exceptions.ValidationError({"file": "A PDF file is required."})
        data = _read_pdf_upload_bounded(upload)
        version = None
        version_detection: dict[str, Any] | None = None
        hold_for_version = False
        version_from_detection = False
        raw_version = cast(dict[str, Any], request.data).get("version_id")
        if raw_version not in (None, ""):
            try:
                version = services.get_version(template, int(str(raw_version)))
            except (ValueError, TypeError, exceptions.NotFound):
                raise exceptions.ValidationError(
                    {"version_id": "Unknown template version."}
                ) from None
        elif template.versions.count() > 1:
            detected_version = None
            try:
                detected_version, version_detection = services.detect_batch_version(
                    template=template, pdf_bytes=data
                )
            except services.TemplateError as exc:
                raise exceptions.ValidationError({"file": exc.detail}) from exc
            except Exception:
                logger.exception("Scan-batch version detection failed")
                version_detection = {
                    "status": "error",
                    "version_id": None,
                    "label": "",
                    "read": "",
                    "detail": "Version detection failed.",
                }
            if detected_version is not None:
                version = detected_version
                version_from_detection = True
            else:
                hold_for_version = True
        try:
            batch, created = services.create_scan_batch(
                template=template,
                actor=request.user,
                pdf_bytes=data,
                filename=getattr(upload, "name", "") or "",
                version=version,
                hold_for_version=hold_for_version,
                version_detection=version_detection,
                hold_on_version_mismatch=version_from_detection,
            )
        except services.TemplateError as exc:
            raise exceptions.ValidationError({"file": exc.detail}) from exc
        # Enqueue whenever the batch still needs processing: new uploads,
        # plus dedup hits on QUEUED batches stranded by cancellation and
        # FAILED batches staff retry by re-uploading. Held
        # batches wait for ``set_batch_version`` (ADR 0082).
        if (
            not batch.version_hold
            and not batch.page_correction_hold
            and batch.status in (BatchStatus.QUEUED, BatchStatus.FAILED)
        ):
            services.enqueue_batch_split(batch, actor=request.user)
            batch.refresh_from_db()
        if created:
            return Response(ScanBatchSerializer(batch).data, status=status.HTTP_201_CREATED)
        return Response(ScanBatchSerializer(batch).data)


class ScanBatchDetailView(APIView):
    """GET one batch with its packets and page provenance; DELETE removes it."""

    serializer_class = ScanBatchDetailSerializer

    @extend_schema(operation_id="exam_batch_retrieve")
    def get(self, request: Request, course_id: str, assignment_id: int, batch_id: int) -> Response:
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
        template = _template_for_assignment_strict(assignment)
        batch = get_object_or_404(
            ScanBatch.objects.prefetch_related(
                "packets__enrollment__student", "packets__enrollment__course"
            ),
            pk=batch_id,
            template=template,
        )
        return Response(ScanBatchDetailSerializer(batch).data)

    @extend_schema(operation_id="exam_batch_destroy", responses={204: None})
    def delete(
        self, request: Request, course_id: str, assignment_id: int, batch_id: int
    ) -> Response:
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
        template = _template_for_assignment_strict(assignment)
        batch = get_object_or_404(ScanBatch, pk=batch_id, template=template)
        try:
            services.delete_scan_batch(batch=batch, actor=request.user)
        except services.TemplateError as exc:
            raise exceptions.ValidationError({"detail": exc.detail}) from exc
        return Response(status=status.HTTP_204_NO_CONTENT)


class PacketPageOrderView(APIView):
    """PUT a permutation of a packet's page_map to correct page order."""

    @extend_schema(request=PageOrderSerializer, responses={200: ExamPacketSerializer})
    def put(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        packet_id: int,
    ) -> Response:
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
        template = _template_for_assignment_strict(assignment)
        packet = get_object_or_404(
            ExamPacket.objects.select_related(
                "batch",
                "template",
                "enrollment__student",
                "enrollment__course",
                "suggested_enrollment__student",
                "suggested_enrollment__course",
            ),
            pk=packet_id,
            template=template,
        )
        serializer = PageOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            packet = services.reorder_packet_pages(
                packet=packet,
                actor=request.user,
                new_page_map=serializer.validated_data["page_map"],
            )
        except (services.TemplateError, RenderError) as exc:
            raise exceptions.ValidationError({"page_map": str(exc)}) from exc
        return Response(ExamPacketSerializer(packet).data)


class ScanBatchPageOrderView(APIView):
    """PUT a permutation of the batch's page order (boundary correction)."""

    @extend_schema(request=BatchPageOrderSerializer, responses={200: ScanBatchDetailSerializer})
    def put(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        batch_id: int,
    ) -> Response:
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
        template = _template_for_assignment_strict(assignment)
        batch = get_object_or_404(
            ScanBatch.objects.prefetch_related("packets"), pk=batch_id, template=template
        )
        serializer = BatchPageOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            batch = services.reorder_batch_pages(
                batch=batch,
                actor=request.user,
                new_page_order=serializer.validated_data["page_order"],
                ignored_pages=serializer.validated_data.get("ignored_pages"),
                expected_page_order_version=serializer.validated_data.get(
                    "expected_page_order_version"
                ),
            )
        except services.TemplateError as exc:
            raise exceptions.ValidationError({"page_order": exc.detail}) from exc
        return Response(ScanBatchDetailSerializer(batch).data)


class ScanBatchPageRenderView(APIView):
    """GET a rendered PNG of one page of the stored batch scan PDF."""

    @extend_schema(
        parameters=[
            OpenApiParameter("page", int, OpenApiParameter.PATH),
            OpenApiParameter("ink", str, OpenApiParameter.QUERY, required=False),
        ],
        responses={200: OpenApiTypes.BINARY},
    )
    def get(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        batch_id: int,
        page: int,
    ) -> HttpResponse:
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
        template = _template_for_assignment_strict(assignment)
        batch = get_object_or_404(
            ScanBatch.objects.select_related(
                "template__current_revision",
                "template__assignment__course",
            ),
            pk=batch_id,
            template=template,
        )
        if page < 0 or page >= batch.page_count:
            raise Http404
        ink = _ink_variant(request)
        try:
            pdf_bytes = default_store.open(batch.object_key).read()
        except Exception:
            raise Http404 from None
        # Key computation and the cached render live in services so the
        # exams.page_warm job writes exactly the entries this endpoint
        # reads — the view only supplies the request-derived ink variant.
        try:
            png = services.cached_batch_page_png(
                batch=batch, page=page, ink=ink, pdf_bytes=pdf_bytes
            )
        except RenderError as exc:
            raise exceptions.ValidationError({"page": str(exc)}) from exc
        return _png_response(png)


class PacketPageRenderView(APIView):
    """GET a rendered PNG of one page of a packet's stored PDF."""

    @extend_schema(
        parameters=[
            OpenApiParameter("page", int, OpenApiParameter.PATH),
            OpenApiParameter("ink", str, OpenApiParameter.QUERY, required=False),
        ],
        responses={200: OpenApiTypes.BINARY},
    )
    def get(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        packet_id: int,
        page: int,
    ) -> HttpResponse:
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
        template = _template_for_assignment_strict(assignment)
        packet = get_object_or_404(
            ExamPacket.objects.select_related(
                "batch",
                "template__current_revision",
                "template__assignment__course",
                "assignment__course",
            ),
            pk=packet_id,
            template=template,
        )
        if page < 0 or page >= len(packet.page_map):
            raise Http404
        ink = _ink_variant(request)
        try:
            pdf_bytes = default_store.open(packet.object_key).read()
        except Exception:
            raise Http404 from None
        # Packet scans are warped into the template's coordinate space so
        # region overlays (drawn at template-normalized rects) track the
        # printed content rather than raw scan drift; the transform
        # degrades to identity when alignment confidence is low. The key
        # computation and cached render are shared with the
        # exams.page_warm job (services.cached_packet_page_png) so the
        # background pass writes exactly the entries this endpoint reads.
        try:
            png = services.cached_packet_page_png(
                packet=packet, page=page, ink=ink, pdf_bytes=pdf_bytes
            )
        except RenderError as exc:
            raise exceptions.ValidationError({"page": str(exc)}) from exc
        return _png_response(png)


# --- Verify Matches (P03-04) ---------------------------------------------


class ExamPacketMatchSerializer(serializers.ModelSerializer[ExamPacket]):
    """Packet row for the Verify Matches page: provenance + match state."""

    batch_id = serializers.IntegerField(read_only=True)
    student_name = serializers.CharField(
        source="enrollment.display_name", read_only=True, default=None
    )
    enrollment_id = serializers.IntegerField(read_only=True, allow_null=True)
    suggested_enrollment_id = serializers.IntegerField(read_only=True, allow_null=True)
    suggested_student_name = serializers.CharField(
        source="suggested_enrollment.display_name",
        read_only=True,
        default=None,
    )
    suggested_login_id = serializers.SerializerMethodField()
    suggested_sis_user_id = serializers.SerializerMethodField()
    suggested_provider_user_id = serializers.SerializerMethodField()
    suggested_section = serializers.SerializerMethodField()
    suggested_manually_added = serializers.SerializerMethodField()
    suggested_enrollment_state = serializers.SerializerMethodField()
    # The OCR suggestion evidence blob (status/basis/reasons/engine
    # provenance) computed by P03-05; empty until a run completes.
    suggestion = serializers.JSONField(read_only=True)
    # Append-only match audit trail (confirm/unconfirm actions with
    # actor, timestamp, and prior state) recorded by P03-04/P03-06.
    match_history = serializers.JSONField(read_only=True)
    suggestion_stale = serializers.SerializerMethodField()
    version_label = serializers.SerializerMethodField()

    class Meta:
        model = ExamPacket
        fields: ClassVar[list[str]] = [
            "id",
            "batch_id",
            "version_label",
            "packet_index",
            "page_map",
            "page_order_version",
            "status",
            "enrollment_id",
            "student_name",
            "suggested_enrollment_id",
            "suggested_student_name",
            "suggested_login_id",
            "suggested_sis_user_id",
            "suggested_provider_user_id",
            "suggested_section",
            "suggested_manually_added",
            "suggested_enrollment_state",
            "suggestion",
            "suggestion_stale",
            "match_history",
            "confirmed_at",
            "match_version",
            "created_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields

    def get_suggested_login_id(self, obj: ExamPacket) -> str | None:
        enrollment = obj.suggested_enrollment
        return enrollment.student.login_id if enrollment is not None else None

    def get_suggested_sis_user_id(self, obj: ExamPacket) -> str | None:
        enrollment = obj.suggested_enrollment
        return enrollment.student.sis_user_id if enrollment is not None else None

    def get_suggested_provider_user_id(self, obj: ExamPacket) -> str | None:
        enrollment = obj.suggested_enrollment
        return enrollment.student.provider_user_id if enrollment is not None else None

    def get_suggested_section(self, obj: ExamPacket) -> str | None:
        enrollment = obj.suggested_enrollment
        return enrollment.section if enrollment is not None else None

    def get_suggested_manually_added(self, obj: ExamPacket) -> bool | None:
        enrollment = obj.suggested_enrollment
        return enrollment.student.manually_added if enrollment is not None else None

    def get_suggested_enrollment_state(self, obj: ExamPacket) -> str | None:
        enrollment = obj.suggested_enrollment
        return enrollment.state if enrollment is not None else None

    def get_suggestion_stale(self, obj: ExamPacket) -> bool:
        suggestion = obj.suggestion or {}
        revision_id = suggestion.get("template_revision")
        if not suggestion or revision_id is None:
            return False
        version = services.packet_version(obj)
        current = (
            version.current_revision_id if version is not None else obj.template.current_revision_id
        )
        return current is not None and revision_id != current

    def get_version_label(self, obj: ExamPacket) -> str | None:
        version = services.packet_version(obj)
        return version.label if version is not None else None


class ExamVerificationSerializer(serializers.Serializer[Any]):
    total = serializers.IntegerField()
    candidate = serializers.IntegerField()
    confirmed = serializers.IntegerField()
    # Every packet confirmed — a weaker signal than workflow
    # completion; kept distinct so an empty assignment does not look
    # "complete".
    all_candidates_resolved = serializers.BooleanField()
    # Grading can proceed: at least one confirmed student packet and no
    # scan batch still queued/processing or failed mid-split.
    # Unconfirmed candidates are ignored for grading.
    complete = serializers.BooleanField()


class PacketConfirmSerializer(serializers.Serializer[Any]):
    enrollment_id = serializers.IntegerField()
    expected_match_version = serializers.IntegerField(required=False)


class BulkMatchItemSerializer(serializers.Serializer[Any]):
    packet_id = serializers.IntegerField()
    action = serializers.ChoiceField(choices=["confirm", "unconfirm"])
    enrollment_id = serializers.IntegerField(required=False)
    expected_match_version = serializers.IntegerField(required=False)


class BulkMatchSerializer(serializers.Serializer[Any]):
    items = BulkMatchItemSerializer(many=True)


@extend_schema(
    parameters=[
        OpenApiParameter("status", str, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("batch", int, OpenApiParameter.QUERY, required=False),
        OpenApiParameter(
            "packet_number",
            int,
            OpenApiParameter.QUERY,
            required=False,
            description="One-based packet number within its scan batch.",
        ),
        OpenApiParameter("q", str, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("suggestion", str, OpenApiParameter.QUERY, required=False),
    ]
)
class ExamPacketListView(generics.ListAPIView[ExamPacket]):
    """All candidate packets for an assignment's uploaded exams.

    Filters: ``status`` (candidate/confirmed), ``batch`` (database id),
    ``packet_number`` (one-based number within the batch), ``q``
    (confirmed student name search), and OCR ``suggestion`` state.
    Paginated via DRF defaults.
    """

    serializer_class = ExamPacketMatchSerializer

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        super().initial(request, *args, **kwargs)
        self.course, self.assignment = _course_assignment_staff(
            request, str(kwargs["course_id"]), kwargs["assignment_id"]
        )

    def get_queryset(self) -> Any:
        qs = (
            ExamPacket.objects.filter(assignment=self.assignment)
            .select_related(
                "batch",
                "version__current_revision",
                "batch__version__current_revision",
                "enrollment__student",
                "enrollment__course",
                "suggested_enrollment__student",
                "suggested_enrollment__course",
                "template__current_revision",
            )
            .order_by("batch_id", "packet_index")
        )
        status_filter = self.request.query_params.get("status")
        if status_filter in PacketStatus.values:
            qs = qs.filter(status=status_filter)
        batch_id = self.request.query_params.get("batch")
        if batch_id and batch_id.isascii() and batch_id.isdigit():
            qs = qs.filter(batch_id=int(batch_id))
        packet_number = self.request.query_params.get("packet_number")
        if packet_number is not None:
            if (
                not packet_number.isascii()
                or not packet_number.isdigit()
                or len(packet_number) > 10
                or int(packet_number) < 1
            ):
                raise exceptions.ValidationError({"packet_number": "Enter a positive integer."})
            value = int(packet_number)
            # Packet numbers are one-based in staff workflows; packet_index is
            # the zero-based storage field used for page-order calculations.
            # The largest storable positive index is 2_147_483_647, so the
            # largest meaningful one-based packet number is one greater.
            qs = qs.none() if value > 2_147_483_648 else qs.filter(packet_index=value - 1)
        q = (self.request.query_params.get("q") or "").strip()
        if q:
            # See CourseRosterView: with anonymous grading on, only the
            # displayed anon id matches — never the real name.
            name_filter = (
                Q(enrollment__anon_id__icontains=q)
                if self.course.anonymous_grading
                else Q(enrollment__student__name__icontains=q)
            )
            qs = qs.filter(name_filter)
        suggestion = self.request.query_params.get("suggestion")
        if suggestion in ("suggested", "ambiguous", "unresolved"):
            qs = qs.filter(suggestion__status=suggestion)
        elif suggestion == "pending":
            qs = qs.exclude(suggestion__has_key="status")
        return qs


class ExamVerificationView(APIView):
    """GET the assignment's match-verification rollup.

    Derived state (P03-06): ``all_candidates_resolved`` is true when no
    candidate packets remain; ``complete`` means grading can proceed —
    at least one confirmed student packet and no scan batch still
    queued/processing or failed mid-split. Candidate packets staff
    never confirm are ignored for grading and do not affect
    ``complete`` (PLAN.md §3). Uploading a new batch adds candidates
    without invalidating confirmed matches.
    """

    @extend_schema(responses={200: ExamVerificationSerializer})
    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
        counts = ExamPacket.objects.filter(assignment=assignment).aggregate(
            total=Count("pk"),
            candidate=Count("pk", filter=Q(status=PacketStatus.CANDIDATE)),
            confirmed=Count("pk", filter=Q(status=PacketStatus.CONFIRMED)),
        )
        body = {
            **counts,
            "all_candidates_resolved": counts["candidate"] == 0,
            "complete": counts["confirmed"] >= 1
            and not services.unresolved_batch_blockers(assignment=assignment),
        }
        return Response(ExamVerificationSerializer(body).data)


def _packet_for_assignment(
    request: Request,
    course_id: str,
    assignment_id: int,
    packet_id: int,
    *,
    instructor_only: bool = False,
) -> ExamPacket:
    if instructor_only:
        _course, assignment = _course_assignment_instructor(request, course_id, assignment_id)
    else:
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
    return get_object_or_404(
        ExamPacket.objects.select_related(
            "batch",
            "version__current_revision",
            "batch__version__current_revision",
            "template__current_revision",
            "enrollment__student",
            "enrollment__course",
            "suggested_enrollment__student",
            "suggested_enrollment__course",
            "assignment__course",
        ),
        pk=packet_id,
        assignment=assignment,
    )


class ExamPacketConfirmView(APIView):
    """POST confirm/override a packet to a roster enrollment."""

    @extend_schema(request=PacketConfirmSerializer, responses={200: ExamPacketMatchSerializer})
    def post(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        packet_id: int,
    ) -> Response:
        packet = _packet_for_assignment(request, course_id, assignment_id, packet_id)
        serializer = PacketConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        enrollment = get_object_or_404(
            Enrollment.objects.select_related("student", "course"),
            pk=serializer.validated_data["enrollment_id"],
            course=packet.assignment.course,
        )
        packet = confirm_packet(
            packet=packet,
            enrollment=enrollment,
            actor=request.user,
            expected_match_version=serializer.validated_data.get("expected_match_version"),
        )
        packet.refresh_from_db()
        return Response(ExamPacketMatchSerializer(packet).data)


class PacketUnconfirmSerializer(serializers.Serializer[Any]):
    expected_match_version = serializers.IntegerField(required=False)


class ExamPacketUnconfirmView(APIView):
    """POST return a confirmed packet to candidate status."""

    @extend_schema(request=PacketUnconfirmSerializer, responses={200: ExamPacketMatchSerializer})
    def post(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        packet_id: int,
    ) -> Response:
        packet = _packet_for_assignment(request, course_id, assignment_id, packet_id)
        serializer = PacketUnconfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        packet = unconfirm_packet(
            packet=packet,
            actor=request.user,
            expected_match_version=serializer.validated_data.get("expected_match_version"),
        )
        packet.refresh_from_db()
        return Response(ExamPacketMatchSerializer(packet).data)


class ExamMatchBulkView(APIView):
    """POST apply confirm/unconfirm actions to an exact reviewed set."""

    @extend_schema(request=BulkMatchSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
        serializer = BulkMatchSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        items = [dict(i) for i in serializer.validated_data["items"]]
        return Response(bulk_apply_matches(assignment=assignment, items=items, actor=request.user))


class IdentityCorrectionResultsSerializer(serializers.Serializer[Any]):
    result_count = serializers.IntegerField()
    graded_count = serializers.IntegerField()
    draft_count = serializers.IntegerField()
    graded_score_total = serializers.CharField()


class IdentityCorrectionTargetSerializer(serializers.Serializer[Any]):
    confirmed_packet_id = serializers.IntegerField(allow_null=True)
    submission_excluded = serializers.BooleanField()
    active_result_count = serializers.IntegerField()
    requires_acknowledgement = serializers.BooleanField()


class IdentityCorrectionPreviewSerializer(serializers.Serializer[Any]):
    """Impact preview for a post-verification identity correction."""

    packet_id = serializers.IntegerField()
    match_version = serializers.IntegerField()
    grading_started = serializers.BooleanField()
    from_enrollment_id = serializers.IntegerField(allow_null=True)
    from_student_name = serializers.CharField(allow_null=True)
    to_enrollment_id = serializers.IntegerField()
    to_student_name = serializers.CharField()
    results = IdentityCorrectionResultsSerializer()
    target = IdentityCorrectionTargetSerializer()
    blockers = serializers.ListField(child=serializers.CharField())


class IdentityCorrectionApplySerializer(serializers.Serializer[Any]):
    enrollment_id = serializers.IntegerField()
    expected_match_version = serializers.IntegerField()
    acknowledge_target_work = serializers.BooleanField(required=False, default=False)


class IdentityCorrectionResultSerializer(serializers.Serializer[Any]):
    packet = ExamPacketMatchSerializer()
    transferred_result_count = serializers.IntegerField()
    new_version_id = serializers.IntegerField()
    grading_revision = serializers.IntegerField()


class ExamPacketIdentityCorrectionView(APIView):
    """GET impact preview / POST audited identity correction (P06-04).

    Once grading has started, ``confirm`` rejects enrollment changes;
    this endpoint is the only path. GET is read-only; POST applies the
    correction atomically with the results-revision bump.
    """

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="enrollment_id", type=OpenApiTypes.INT, location=OpenApiParameter.QUERY
            )
        ],
        responses={200: IdentityCorrectionPreviewSerializer},
    )
    def get(self, request: Request, course_id: str, assignment_id: int, packet_id: int) -> Response:
        packet = _packet_for_assignment(
            request, course_id, assignment_id, packet_id, instructor_only=True
        )
        raw = request.query_params.get("enrollment_id")
        try:
            enrollment_id = int(raw) if raw is not None else None
        except ValueError:
            enrollment_id = None
        if enrollment_id is None:
            raise exceptions.ValidationError(
                {"enrollment_id": "A target enrollment_id query parameter is required."}
            )
        preview = preview_identity_correction(packet=packet, enrollment_id=enrollment_id)
        return Response(IdentityCorrectionPreviewSerializer(preview).data)

    @extend_schema(
        request=IdentityCorrectionApplySerializer,
        responses={200: IdentityCorrectionResultSerializer},
    )
    def post(
        self, request: Request, course_id: str, assignment_id: int, packet_id: int
    ) -> Response:
        packet = _packet_for_assignment(
            request, course_id, assignment_id, packet_id, instructor_only=True
        )
        serializer = IdentityCorrectionApplySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        enrollment = get_object_or_404(
            Enrollment.objects.select_related("student", "course"),
            pk=serializer.validated_data["enrollment_id"],
            course=packet.assignment.course,
        )
        packet, info = correct_packet_identity(
            packet=packet,
            enrollment=enrollment,
            actor=request.user,
            expected_match_version=serializer.validated_data["expected_match_version"],
            acknowledge_target_work=serializer.validated_data["acknowledge_target_work"],
        )
        packet.refresh_from_db()
        return Response(
            IdentityCorrectionResultSerializer(
                {"packet": packet, **info}, context={"request": request}
            ).data
        )


class ExamPacketFileView(APIView):
    """GET the packet PDF inline for full-packet preview (private).

    ``?ink=enhance`` returns an image-only PDF with detected student
    handwriting tinted dark red — the grading workspace consumes it
    through the same PDF viewer. The original PDF is never replaced;
    the enhanced variant is cached content-addressed. Under course
    anonymous grading both variants are raster renders with opaque
    black boxes over the marked name/ID regions — the raw scan PDF is
    never served because its pixels contain the student's identity
    (ADR 0066).
    """

    @extend_schema(
        parameters=[OpenApiParameter("ink", str, OpenApiParameter.QUERY, required=False)],
        responses={200: OpenApiTypes.BINARY},
    )
    def get(
        self, request: Request, course_id: str, assignment_id: int, packet_id: int
    ) -> HttpResponse:
        packet = _packet_for_assignment(request, course_id, assignment_id, packet_id)
        ink = _ink_variant(request)
        try:
            data = default_store.open(packet.object_key).read()
        except Exception:
            raise Http404 from None
        if ink == "enhance":
            # Shared with the exams.ink_warm job so the background pass
            # writes exactly the cache entry this endpoint reads.
            try:
                data = services.packet_enhanced_pdf(packet=packet, pdf_bytes=data)
            except RenderError as exc:
                raise exceptions.ValidationError({"detail": str(exc)}) from exc
        elif services.anonymous_grading(packet.assignment.course):
            try:
                data = services.packet_redacted_pdf(packet=packet, pdf_bytes=data)
            except RenderError as exc:
                raise exceptions.ValidationError({"detail": str(exc)}) from exc
        response = HttpResponse(data, content_type="application/pdf")
        response["Content-Disposition"] = (
            f'inline; filename="packet-{packet.batch_id}-{packet.packet_index}.pdf"'
        )
        response["X-Content-Type-Options"] = "nosniff"
        return response


class IdentityCropSerializer(serializers.Serializer[Any]):
    kind = serializers.CharField()
    page = serializers.IntegerField()
    rect = serializers.ListField(
        child=serializers.FloatField(), allow_null=True, min_length=4, max_length=4
    )
    image = serializers.CharField()


class ExamPacketCropsResponseSerializer(serializers.Serializer[Any]):
    crops = IdentityCropSerializer(many=True)


class ExamPacketCropsView(APIView):
    """GET name/ID identity crops cut from the packet's pages.

    Packet page ``i`` corresponds to template page ``i``; regions and
    rotation come from the template's current revision. Returns base64
    PNGs — the same evidence OCR will consume in P03-05.
    """

    @extend_schema(
        parameters=[OpenApiParameter("ink", str, OpenApiParameter.QUERY, required=False)],
        responses={200: ExamPacketCropsResponseSerializer},
    )
    def get(self, request: Request, course_id: str, assignment_id: int, packet_id: int) -> Response:
        packet = _packet_for_assignment(request, course_id, assignment_id, packet_id)
        ink = _ink_variant(request)
        try:
            crops = services.packet_identity_crops(packet=packet, ink=ink)
        except RenderError as exc:
            raise exceptions.ValidationError({"detail": str(exc)}) from exc
        except Exception:
            raise Http404 from None
        return Response(
            {
                "crops": [
                    {
                        "kind": crop["kind"],
                        "page": crop["page"],
                        "rect": (
                            crop["rect"]
                            if isinstance(crop.get("rect"), list) and len(crop["rect"]) == 4
                            else None
                        ),
                        "image": base64.b64encode(crop["png"]).decode("ascii"),
                    }
                    for crop in crops
                ]
            }
        )


class ExamOcrRunView(APIView):
    """POST queue local OCR for the assignment's pending candidate packets.

    One course-scoped job (deduped like batch splits) with one item per
    candidate packet lacking reads for the current template revision.
    Returns 201 for a new job, 200 when an active job already covers the
    course.
    """

    @extend_schema(request=None, responses={201: JobSerializer, 200: JobSerializer})
    def post(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment = _course_assignment_staff(request, course_id, assignment_id)
        job, created = services.enqueue_ocr(assignment, actor=request.user)
        return Response(
            JobSerializer(job, context={"request": request}).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class IdentityReadSerializer(serializers.ModelSerializer[IdentityRead]):
    class Meta:
        model = IdentityRead
        fields: ClassVar[list[str]] = [
            "id",
            "ordinal",
            "kind",
            "page",
            "region",
            "raw_text",
            "normalized_text",
            "confidence",
            "engine",
            "engine_version",
            "error",
            "created_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class ExamPacketSuggestionView(APIView):
    """GET the packet's OCR reads and roster-suggestion evidence.

    Under course anonymous grading the read text is blanked: the OCR
    strings are the student's handwritten name/ID and would defeat the
    marked-region redaction (ADR 0066). Kind/page/region/confidence and
    the aggregate suggestion stay visible — they carry no identity.
    """

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request: Request, course_id: str, assignment_id: int, packet_id: int) -> Response:
        packet = _packet_for_assignment(request, course_id, assignment_id, packet_id)
        reads = IdentityReadSerializer(packet.identity_reads.all(), many=True).data
        if services.anonymous_grading(packet.assignment.course):
            for read in reads:
                read["raw_text"] = ""
                read["normalized_text"] = ""
        return Response(
            {
                "suggestion": packet.suggestion or {},
                "suggested_enrollment_id": packet.suggested_enrollment_id,
                "reads": reads,
            }
        )
