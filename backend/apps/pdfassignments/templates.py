"""Fixed-length PDF template services (P30-01, ADR 0119).

Owns the ``PdfTemplate``/``PdfTemplateRevision`` lifecycle for
``submission_format="fixed"`` assignments: the instructor uploads a
template PDF and marks one region per leaf question; every template or
region/settings change creates a new immutable revision. There are no
name/ID regions, no version markers, and no template versions — and
no OCR/identity matching anywhere in this workflow.

Authorization (instructor-only, matching exam template management —
ADR 0119) is enforced at the API layer.
"""

import hashlib
import logging
from typing import Any

from django.db import transaction
from rest_framework import exceptions

from apps.assignments.models import Question
from apps.exams.render import PageSize, template_page_dimensions
from apps.lms.models import Assignment
from apps.lms.pdf import PdfValidationError, validate_pdf_bytes
from apps.pdfassignments.models import (
    PdfAssignment,
    PdfTemplate,
    PdfTemplateRevision,
    SubmissionFormat,
)
from apps.storage import default_store
from config.exceptions import ConflictError

logger = logging.getLogger(__name__)

MAX_REGIONS = 200
MAX_ROTATION_DEGREES = 10.0
QUESTION_REGION_KIND = "question"


class TemplateError(exceptions.APIException):
    status_code = 400
    default_detail = "Invalid PDF template request."
    default_code = "template_error"


def template_for(pdf: PdfAssignment) -> PdfTemplate | None:
    return PdfTemplate.objects.filter(pdf=pdf).first()


def current_revision(template: PdfTemplate) -> PdfTemplateRevision | None:
    return template.current_revision


def _require_fixed(pdf: PdfAssignment) -> None:
    if pdf.submission_format != SubmissionFormat.FIXED:
        raise exceptions.ValidationError(
            {"detail": "Templates only apply to fixed-length PDF assignments."}
        )


def _store_pdf(course_id: int, assignment_id: int, data: bytes) -> tuple[str, str]:
    digest = hashlib.sha256(data).hexdigest()
    object_key = f"pdf-templates/{course_id}/{assignment_id}/{digest[:32]}.pdf"
    default_store.put(object_key, data)
    return object_key, digest


def _validate_regions(
    regions: Any, page_count: int, assignment: Assignment
) -> list[dict[str, Any]]:
    """Question-only regions — same entry shape as exam templates.

    Every entry must be ``{"kind": "question", "page": int, "rect":
    [x, y, w, h], "question_id": int}`` with the rect normalized inside
    the page and ``question_id`` a leaf question on the assignment.
    """
    if not isinstance(regions, list) or len(regions) > MAX_REGIONS:
        raise TemplateError("Regions must be a list of at most 200 entries.")
    out: list[dict[str, Any]] = []
    for region in regions:
        if not isinstance(region, dict):
            raise TemplateError("Each region must be an object.")
        if region.get("kind") != QUESTION_REGION_KIND:
            raise TemplateError("Fixed-length templates only support 'question' regions.")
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
        out.append(
            {
                "kind": QUESTION_REGION_KIND,
                "page": page,
                "rect": [x, y, w, h],
                "question_id": _validate_region_question(region, assignment),
            }
        )
    return out


def _validate_region_question(region: dict[str, Any], assignment: Assignment) -> int:
    """A question region must reference a leaf question on the assignment."""
    raw = region.get("question_id")
    try:
        question_id = int(str(raw))
    except (TypeError, ValueError):
        raise TemplateError("Question regions require a question_id.") from None
    question = (
        Question.objects.filter(assignment=assignment, pk=question_id)
        .exclude(children__isnull=False)
        .first()
    )
    if question is None:
        raise TemplateError("Region question_id must be a leaf question on this assignment.")
    return question.pk


def _validate_settings(settings: Any) -> dict[str, Any]:
    if settings is None:
        return {}
    if not isinstance(settings, dict):
        raise TemplateError("Settings must be an object.")
    rotation = settings.get("rotation_degrees", 0.0)
    if not isinstance(rotation, (int, float)) or abs(float(rotation)) > MAX_ROTATION_DEGREES:
        raise TemplateError(f"rotation_degrees must be a number within ±{MAX_ROTATION_DEGREES}.")
    return {"rotation_degrees": float(rotation)}


# Point tolerance for the fixed-length geometry match: both sides are
# measured by the same PDFium sandbox, so identical MediaBox values
# compare exactly; the small epsilon absorbs float noise across
# producers without accepting meaningfully different page sizes.
_GEOMETRY_TOLERANCE_PT = 0.01


def template_match_error(
    *, page_count: int, sizes: list[PageSize], revision: PdfTemplateRevision
) -> str | None:
    """Rejection reason when an upload's geometry differs from the template.

    ``sizes`` comes from ``apps.exams.render.page_sizes`` — the same
    engine that produced ``revision.page_dimensions`` — so the
    comparison is engine-consistent (ADR 0119: exact page count and
    per-page dimensions).
    """
    if page_count != revision.page_count:
        return (
            f"This PDF has {page_count} page(s); the assignment template "
            f"requires exactly {revision.page_count}."
        )
    dims = revision.page_dimensions or []
    if len(sizes) != len(dims):
        return "This PDF's page geometry could not be verified against the template."
    for index, (size, dim) in enumerate(zip(sizes, dims, strict=True)):
        try:
            width = float(dim["width_pt"])
            height = float(dim["height_pt"])
        except (KeyError, TypeError, ValueError):
            return "The template's page geometry is invalid; contact course staff."
        if (
            abs(size.width_pt - width) > _GEOMETRY_TOLERANCE_PT
            or abs(size.height_pt - height) > _GEOMETRY_TOLERANCE_PT
        ):
            return (
                f"Page {index + 1} dimensions ({size.width_pt:.0f}x{size.height_pt:.0f} pt) "
                "do not match the assignment template. Use the downloadable template."
            )
    return None


def current_revision_for(pdf: PdfAssignment) -> PdfTemplateRevision | None:
    """The template revision fixed-length uploads must match, if any."""
    template = template_for(pdf)
    return template.current_revision if template is not None else None


def _validate_template_pdf(pdf_bytes: bytes) -> tuple[int, list[dict[str, float]]]:
    """Validate template bytes; return (page_count, page_dimensions)."""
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
    return page_count, page_dimensions


@transaction.atomic
def create_template(*, pdf: PdfAssignment, actor: Any, pdf_bytes: bytes) -> PdfTemplate:
    """Upload the fixed-length template PDF; creates template + revision 1."""
    locked = PdfAssignment.objects.select_for_update().get(pk=pdf.pk)
    _require_fixed(locked)
    if PdfTemplate.objects.filter(pdf=locked).exists():
        raise exceptions.ValidationError("This assignment already has a PDF template.")
    page_count, page_dimensions = _validate_template_pdf(pdf_bytes)
    object_key, digest = _store_pdf(locked.course_id, locked.assignment_id, pdf_bytes)
    template = PdfTemplate.objects.create(pdf=locked, created_by=actor)
    rev = PdfTemplateRevision.objects.create(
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
    return template


@transaction.atomic
def create_revision(
    *,
    template: PdfTemplate,
    actor: Any,
    expected_revision_id: int | None = None,
    pdf_bytes: bytes | None = None,
    regions: Any = None,
    settings: Any = None,
) -> PdfTemplateRevision:
    """Create the next immutable template revision (ADR 0119).

    ``pdf_bytes`` replaces the template PDF; otherwise the current
    revision's object key/checksum/page geometry carry forward.
    ``regions``/``settings`` fully replace the previous values when
    provided (validated); omitted values carry forward. When
    ``expected_revision_id`` is given, the check re-runs under the
    template row lock so concurrent revisions serialize instead of
    racing to the same revision number.
    """
    template = PdfTemplate.objects.select_for_update().get(pk=template.pk)
    _require_fixed(template.pdf)
    if expected_revision_id is not None and template.current_revision_id != expected_revision_id:
        raise ConflictError("Template changed since this revision was loaded; reload and retry.")
    current = template.current_revision
    if current is None:
        raise TemplateError("Template has no current revision.")
    if pdf_bytes is not None:
        page_count, page_dimensions = _validate_template_pdf(pdf_bytes)
        object_key, digest = _store_pdf(
            template.pdf.course_id, template.pdf.assignment_id, pdf_bytes
        )
    else:
        page_count = current.page_count
        page_dimensions = current.page_dimensions
        object_key = current.object_key
        digest = current.sha256

    # Validate the final region set even when regions carry forward:
    # a replacement PDF with fewer pages must not produce an immutable
    # revision whose regions reference out-of-range pages.
    new_regions = _validate_regions(
        regions if regions is not None else current.regions,
        page_count,
        template.pdf.assignment,
    )
    new_settings = _validate_settings(settings) if settings is not None else dict(current.settings)
    rev = PdfTemplateRevision.objects.create(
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
    # Grouping runs pin the template revision/regions they analyzed —
    # a new revision marks them stale (ADR 0120). Best-effort: never
    # fail the revision itself.
    try:
        from apps.grouping import services as grouping_services

        grouping_services.mark_stale_for_assignment(
            template.pdf.assignment, reason="template_revision"
        )
    except Exception:
        logger.exception("Grouping staleness marking failed for template %s", template.pk)
    return rev
