"""Exam template services (P03-02).

Owns the invariants: roster sync must have completed before uploaded
scans are configured, template revisions are immutable snapshots, and
region/settings payloads are strictly validated before they can pin a
revision. Authorization (instructor-only) is enforced at the API layer.
"""

import hashlib
from typing import Any

from django.db import transaction
from rest_framework import exceptions

from apps.exams.models import ExamTemplate, RegionKind, TemplateRevision
from apps.exams.render import template_page_dimensions
from apps.lms.models import Assignment
from apps.lms.pdf import PdfValidationError, validate_pdf_bytes
from apps.storage import default_store
from config.exceptions import ConflictError

MAX_REGIONS = 20
MAX_ROTATION_DEGREES = 10.0


class TemplateError(exceptions.APIException):
    status_code = 400
    default_detail = "Invalid exam template request."
    default_code = "template_error"


def require_roster_synced(course: Any) -> None:
    if course.last_roster_sync_at is None:
        raise exceptions.ValidationError(
            {"detail": "Sync the course roster before configuring uploaded exams."}
        )


def _store_pdf(course_id: int, assignment_id: int, data: bytes) -> tuple[str, str]:
    digest = hashlib.sha256(data).hexdigest()
    object_key = f"exam-templates/{course_id}/{assignment_id}/{digest[:32]}.pdf"
    default_store.put(object_key, data)
    return object_key, digest


def _validate_regions(regions: Any, page_count: int) -> list[dict[str, Any]]:
    if not isinstance(regions, list) or len(regions) > MAX_REGIONS:
        raise TemplateError("Regions must be a list of at most 20 entries.")
    out: list[dict[str, Any]] = []
    for region in regions:
        if not isinstance(region, dict):
            raise TemplateError("Each region must be an object.")
        kind = region.get("kind")
        if kind not in RegionKind.values:
            raise TemplateError("Region kind must be 'name' or 'id'.")
        raw_page = region.get("page")
        try:
            page = int(str(raw_page))
        except (TypeError, ValueError):
            raise TemplateError("Region page must be an integer.") from None
        if page < 0 or page >= page_count:
            raise TemplateError("Region page is outside the template.")
        rect = region.get("rect")
        if (
            not isinstance(rect, list)
            or len(rect) != 4
            or not all(isinstance(v, (int, float)) for v in rect)
        ):
            raise TemplateError("Region rect must be [x, y, width, height] numbers.")
        x, y, w, h = (float(v) for v in rect)
        if not (0.0 <= x < 1.0 and 0.0 <= y < 1.0 and 0.0 < w <= 1.0 - x and 0.0 < h <= 1.0 - y):
            raise TemplateError("Region rect must lie inside the normalized page.")
        out.append({"kind": kind, "page": page, "rect": [x, y, w, h]})
    return out


def _validate_settings(settings: Any) -> dict[str, Any]:
    if settings is None:
        return {}
    if not isinstance(settings, dict):
        raise TemplateError("Settings must be an object.")
    rotation = settings.get("rotation_degrees", 0.0)
    if not isinstance(rotation, (int, float)) or abs(float(rotation)) > MAX_ROTATION_DEGREES:
        raise TemplateError(f"rotation_degrees must be a number within ±{MAX_ROTATION_DEGREES}.")
    return {"rotation_degrees": float(rotation)}


@transaction.atomic
def create_template(*, assignment: Assignment, actor: Any, pdf_bytes: bytes) -> ExamTemplate:
    """Upload a blank template PDF; creates template + revision 1 and
    switches the assignment to uploaded-scan ingestion."""
    require_roster_synced(assignment.course)
    if hasattr(assignment, "exam_template"):
        raise exceptions.ValidationError("This assignment already has an exam template.")
    try:
        page_count = validate_pdf_bytes(pdf_bytes)
    except PdfValidationError as exc:
        raise TemplateError(str(exc)) from exc
    try:
        page_dimensions = template_page_dimensions(pdf_bytes)
    except Exception as exc:
        raise TemplateError("Template PDF could not be rendered for page geometry.") from exc
    if len(page_dimensions) != page_count:
        raise TemplateError("Template page geometry is inconsistent.")

    object_key, digest = _store_pdf(assignment.course_id, assignment.pk, pdf_bytes)
    template = ExamTemplate.objects.create(assignment=assignment, created_by=actor)
    rev = TemplateRevision.objects.create(
        template=template,
        revision=1,
        object_key=object_key,
        sha256=digest,
        page_count=page_count,
        page_dimensions=page_dimensions,
        regions=[],
        settings={},
        created_by=actor,
    )
    template.current_revision = rev
    template.save(update_fields=["current_revision", "updated_at"])
    Assignment.objects.filter(pk=assignment.pk).update(ingestion_mode="uploaded_scans")
    assignment.ingestion_mode = "uploaded_scans"
    return template


@transaction.atomic
def create_revision(
    *,
    template: ExamTemplate,
    actor: Any,
    expected_revision_id: int | None = None,
    pdf_bytes: bytes | None = None,
    regions: Any = None,
    settings: Any = None,
) -> TemplateRevision:
    """Create the next immutable revision of ``template``.

    ``pdf_bytes`` replaces the blank PDF; otherwise the current
    revision's object key/checksum/page geometry are carried forward.
    ``regions``/``settings`` fully replace the previous values when
    provided (validated); omitted values carry forward.

    When ``expected_revision_id`` is given, the template row is locked
    and the check re-run inside this transaction, so concurrent
    revisions serialize on the row lock instead of racing to the same
    revision number (unique constraint → 409, not 500).
    """
    if expected_revision_id is not None:
        template = ExamTemplate.objects.select_for_update().get(pk=template.pk)
        if template.current_revision_id != expected_revision_id:
            raise ConflictError(
                "Template changed since this revision was loaded; reload and retry."
            )
    current = template.current_revision
    if current is None:
        raise TemplateError("Template has no current revision.")
    if pdf_bytes is not None:
        try:
            page_count = validate_pdf_bytes(pdf_bytes)
        except PdfValidationError as exc:
            raise TemplateError(str(exc)) from exc
        try:
            page_dimensions = template_page_dimensions(pdf_bytes)
        except Exception as exc:
            raise TemplateError("Template PDF could not be rendered for page geometry.") from exc
        if len(page_dimensions) != page_count:
            raise TemplateError("Template page geometry is inconsistent.")
        object_key, digest = _store_pdf(
            template.assignment.course_id, template.assignment_id, pdf_bytes
        )
    else:
        page_count = current.page_count
        page_dimensions = current.page_dimensions
        object_key = current.object_key
        digest = current.sha256

    new_regions = _validate_regions(regions, page_count) if regions is not None else current.regions
    new_settings = _validate_settings(settings) if settings is not None else dict(current.settings)
    rev = TemplateRevision.objects.create(
        template=template,
        revision=current.revision + 1,
        object_key=object_key,
        sha256=digest,
        page_count=page_count,
        page_dimensions=page_dimensions,
        regions=new_regions,
        settings=new_settings,
        created_by=actor,
    )
    template.current_revision = rev
    template.save(update_fields=["current_revision", "updated_at"])
    return rev


def template_for_assignment(assignment: Assignment) -> ExamTemplate | None:
    return ExamTemplate.objects.filter(assignment=assignment).first()
