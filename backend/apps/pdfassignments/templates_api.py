"""Fixed-length PDF template API (P30-01, ADR 0119).

Staff endpoints (instructor-only, matching exam template
management per PLAN.md and the M9 decision) for the
``submission_format="fixed"`` template chain:
upload the template PDF, read the current template + revisions,
create the next immutable revision with edited regions/settings or a
replacement PDF, render template pages for the region-marking UI, and
stream the template PDF itself.
"""

import json
from typing import Any, ClassVar, cast

from django.http import Http404, HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.courses.models import CourseMember
from apps.exams.render import RenderError, render_page_png
from apps.pdfassignments import templates as template_services
from apps.pdfassignments.api import _pdf
from apps.pdfassignments.groups_api import _learner_scope
from apps.pdfassignments.models import PdfTemplate, PdfTemplateRevision
from apps.pdfassignments.submissions_api import (
    _read_pdf_upload_bounded,
    _reject_oversized_upload_request,
)
from apps.storage import default_store

# --- Serializers (OpenAPI shapes; documents are plain dicts) -------------


class PdfTemplateRevisionSerializer(serializers.ModelSerializer[PdfTemplateRevision]):
    class Meta:
        model = PdfTemplateRevision
        fields: ClassVar[list[str]] = [
            "id",
            "revision",
            "page_count",
            "page_dimensions",
            "regions",
            "settings",
            "processing_version",
            "created_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class PdfTemplateSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    pdf_id = serializers.IntegerField(read_only=True)
    assignment_id = serializers.IntegerField(read_only=True)
    current_revision = PdfTemplateRevisionSerializer(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class PdfTemplateRevisionUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    regions = serializers.ListField(child=serializers.DictField(), required=False)
    settings = serializers.DictField(required=False)


def _template_document(template: PdfTemplate) -> dict[str, Any]:
    revision = template.current_revision
    return {
        "id": template.id,
        "pdf_id": template.pdf_id,
        "assignment_id": template.pdf.assignment_id,
        "current_revision": (
            {
                "id": revision.id,
                "revision": revision.revision,
                "page_count": revision.page_count,
                "page_dimensions": revision.page_dimensions,
                "regions": revision.regions,
                "settings": revision.settings,
                "processing_version": revision.processing_version,
                "created_at": revision.created_at,
            }
            if revision is not None
            else None
        ),
        "created_at": template.created_at,
        "updated_at": template.updated_at,
    }


def _revision_for(template: PdfTemplate, revision_id: int) -> PdfTemplateRevision:
    revision = template.revisions.filter(pk=revision_id).first()
    if revision is None:
        raise Http404
    return revision


def _pdf_instructor(request: Request, course_id: str, pdf_id: int) -> tuple[Any, Any, Any]:
    """Template management is instructor-only (matching exam
    templates): TAs grade fixed-length submissions but do not configure
    the template chain."""
    course, pdf, membership = _pdf(request, course_id, pdf_id)
    if membership.role != CourseMember.Role.INSTRUCTOR:
        raise exceptions.PermissionDenied("Only course instructors can manage PDF templates.")
    return course, pdf, membership


class PdfTemplateDetailView(APIView):
    """GET the fixed-length template; POST upload the template PDF."""

    @extend_schema(responses={200: PdfTemplateSerializer})
    def get(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _course, pdf, _membership = _pdf_instructor(request, course_id, pdf_id)
        template = template_services.template_for(pdf)
        if template is None:
            return Response({"detail": "No PDF template configured."}, status=404)
        return Response(_template_document(template))

    @extend_schema(
        request={
            "multipart/form-data": {
                "type": "object",
                "properties": {"file": {"type": "string", "format": "binary"}},
                "required": ["file"],
            }
        },
        responses={201: PdfTemplateSerializer},
    )
    def post(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _reject_oversized_upload_request(request)
        _course, pdf, _membership = _pdf_instructor(request, course_id, pdf_id)
        upload = request.FILES.get("file")
        if upload is None:
            raise exceptions.ValidationError({"file": "A PDF file is required."})
        data = _read_pdf_upload_bounded(upload)
        template = template_services.create_template(pdf=pdf, actor=request.user, pdf_bytes=data)
        return Response(_template_document(template), status=status.HTTP_201_CREATED)


class PdfTemplateRevisionView(APIView):
    """PUT regions/settings (and optionally a replacement PDF) → the next
    immutable revision. Multipart fields ``regions``/``settings`` are
    JSON-encoded, matching the exam template endpoint."""

    @extend_schema(
        request=PdfTemplateRevisionUpdateSerializer,
        responses={201: PdfTemplateRevisionSerializer},
    )
    def put(
        self,
        request: Request,
        course_id: str,
        pdf_id: int,
        revision_id: int,
    ) -> Response:
        _course, pdf, _membership = _pdf_instructor(request, course_id, pdf_id)
        template = template_services.template_for(pdf)
        if template is None:
            raise Http404
        _reject_oversized_upload_request(request)
        payload = request.data
        if request.content_type and "multipart" in request.content_type:
            payload = dict(request.data)
            form = request.data
            for key in ("regions", "settings"):
                raw = form.get(key) if isinstance(form, dict) else None
                if isinstance(raw, str) and raw:
                    try:
                        payload[key] = json.loads(raw)
                    except json.JSONDecodeError:
                        raise exceptions.ValidationError({key: "Must be valid JSON."}) from None
        serializer = PdfTemplateRevisionUpdateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        pdf_bytes = None
        upload = request.FILES.get("file")
        if upload is not None:
            pdf_bytes = _read_pdf_upload_bounded(upload)
        validated = cast(dict[str, Any], serializer.validated_data)
        base_rev = _revision_for(template, revision_id)
        if base_rev.pk != template.current_revision_id:
            raise exceptions.ValidationError(
                {"detail": "Revisions can only extend the current template revision."}
            )
        rev = template_services.create_revision(
            template=template,
            actor=request.user,
            expected_revision_id=revision_id,
            pdf_bytes=pdf_bytes,
            regions=validated.get("regions"),
            settings=validated.get("settings"),
        )
        return Response(PdfTemplateRevisionSerializer(rev).data, status=status.HTTP_201_CREATED)


class PdfTemplatePageRenderView(APIView):
    """Render one template page to PNG for the region-marking UI."""

    @extend_schema(
        parameters=[OpenApiParameter("page", int, OpenApiParameter.PATH)],
        responses={200: OpenApiTypes.BINARY},
    )
    def get(
        self, request: Request, course_id: str, pdf_id: int, revision_id: int, page: int
    ) -> HttpResponse:
        _course, pdf, _membership = _pdf_instructor(request, course_id, pdf_id)
        template = template_services.template_for(pdf)
        if template is None:
            raise Http404
        rev = _revision_for(template, revision_id)
        try:
            data = default_store.open(rev.object_key).read()
        except Exception:
            raise Http404 from None
        try:
            png = render_page_png(data, page)
        except RenderError:
            raise Http404 from None
        response = HttpResponse(png, content_type="image/png")
        response["Cache-Control"] = "private, max-age=31536000, immutable"
        return response


class PdfTemplateFileView(APIView):
    """Stream the current template PDF (staff preview/download)."""

    @extend_schema(responses={200: OpenApiTypes.BINARY})
    def get(self, request: Request, course_id: str, pdf_id: int) -> HttpResponse:
        _course, pdf, _membership = _pdf_instructor(request, course_id, pdf_id)
        template = template_services.template_for(pdf)
        if template is None or template.current_revision is None:
            raise Http404
        rev = template.current_revision
        try:
            data = default_store.open(rev.object_key).read()
        except Exception:
            raise Http404 from None
        response = HttpResponse(data, content_type="application/pdf")
        response["Content-Disposition"] = 'attachment; filename="template.pdf"'
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class LearnerPdfTemplateFileView(APIView):
    """GET the current template PDF for an approved learner (ADR 0119).

    Fixed-length learners download the blank template to fill in and
    re-upload; the file is scoped through ``_learner_scope`` so drafts
    and non-members 404 exactly like the rest of the learner surface.
    """

    @extend_schema(responses={200: OpenApiTypes.BINARY})
    def get(self, request: Request, course_id: str, pdf_id: int) -> HttpResponse:
        _course, pdf, _enrollment = _learner_scope(request, course_id, pdf_id)
        template = template_services.template_for(pdf)
        if template is None or template.current_revision is None:
            raise Http404
        rev = template.current_revision
        try:
            data = default_store.open(rev.object_key).read()
        except Exception:
            raise Http404 from None
        response = HttpResponse(data, content_type="application/pdf")
        response["Content-Disposition"] = 'attachment; filename="template.pdf"'
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response
