"""Learner-visible answer crops for fixed-length PDF assignments.

Fixed-length submissions pin the immutable template revision they
matched at intake. After course-wide grade release, the learner grade
surface may show the caller's own active attempt cropped to the single
question region marked on that pinned revision. Crops are derived with
the existing bounded PDFium sandbox and cached in private storage; no
OCR or answer-recognition pipeline is involved.
"""

from typing import Any

from apps.exams.render import RenderError, extract_crops
from apps.lms.models import SubmissionFile, SubmissionVersion
from apps.pdfassignments.models import PdfAssignment, PdfTemplateRevision, SubmissionFormat
from apps.storage import UnsafeObjectKeyError, default_store

# Bump when the rendering arguments change in a way that should not reuse
# previously cached PNGs. Inputs (version bytes + immutable revision) are
# otherwise stable by construction.
CACHE_SCHEMA_VERSION = "v1"


def active_submission_file(version: SubmissionVersion) -> SubmissionFile | None:
    """The uploaded PDF for one student-upload version, when servable."""
    return (
        version.files.filter(
            position=0,
            status=SubmissionFile.Status.IMPORTED,
            object_key__isnull=False,
        )
        .order_by("id")
        .first()
    )


def marked_question_region(
    revision: PdfTemplateRevision, question_id: int
) -> dict[str, Any] | None:
    """The single region marked for ``question_id`` on an immutable revision.

    Mirroring answer grouping, zero or multiple regions are unsupported
    rather than guessed. Template validation already constrains shape;
    malformed legacy/imported rows are treated as unavailable here.
    """
    regions = [
        region
        for region in (revision.regions or [])
        if isinstance(region, dict)
        and region.get("kind") == "question"
        and region.get("question_id") == question_id
    ]
    if len(regions) != 1:
        return None
    region = regions[0]
    try:
        page = int(region.get("page", -1))
    except (TypeError, ValueError):
        return None
    rect = region.get("rect")
    if page < 0 or not isinstance(rect, list) or len(rect) != 4:
        return None
    return region


def _pinned_revision(
    pdf: PdfAssignment, version: SubmissionVersion | None
) -> PdfTemplateRevision | None:
    """The version's template pin, verified to belong to this assignment."""
    if version is None or version.template_revision_id is None:
        return None
    revision = version.template_revision
    if revision is None or revision.template.pdf_id != pdf.pk:
        return None
    return revision


def answer_crop_available(
    *,
    pdf: PdfAssignment,
    version: SubmissionVersion | None,
    question_id: int,
    submission_file: SubmissionFile | None,
) -> bool:
    """Whether the released grade document can offer one answer crop."""
    if pdf.submission_format != SubmissionFormat.FIXED or version is None:
        return False
    if submission_file is None or not submission_file.object_key:
        return False
    revision = _pinned_revision(pdf, version)
    if revision is None:
        return False
    region = marked_question_region(revision, question_id)
    if region is None:
        return False
    page = int(region["page"])
    page_count = submission_file.page_count or revision.page_count
    return 0 <= page < page_count


def _cache_key(pdf: PdfAssignment, version: SubmissionVersion, question_id: int) -> str:
    revision_id = version.template_revision_id or 0
    return (
        f"fixed-answer-crops/{pdf.course_id}/{pdf.pk}/{version.pk}/"
        f"{question_id}-r{revision_id}-{CACHE_SCHEMA_VERSION}.png"
    )


def answer_crop_png(
    *, pdf: PdfAssignment, version: SubmissionVersion, question_id: int
) -> bytes | None:
    """Return the caller-owned answer crop PNG, deriving and caching it once.

    ``None`` means unavailable (not fixed-format, no single marked region,
    missing bytes/pin, or bounded rendering failed). Callers map that to
    404 so crop availability never leaks course or assignment structure.
    """
    submission_file = active_submission_file(version)
    if not answer_crop_available(
        pdf=pdf,
        version=version,
        question_id=question_id,
        submission_file=submission_file,
    ):
        return None
    revision = _pinned_revision(pdf, version)
    region = marked_question_region(revision, question_id) if revision is not None else None
    if revision is None or region is None or submission_file is None:
        return None

    key = _cache_key(pdf, version, question_id)
    if default_store.exists(key):
        try:
            return default_store.open(key).read()
        except (FileNotFoundError, UnsafeObjectKeyError):
            pass

    try:
        assert submission_file.object_key is not None
        pdf_bytes = default_store.open(submission_file.object_key).read()
        template_pdf = default_store.open(revision.object_key).read()
    except (FileNotFoundError, UnsafeObjectKeyError):
        return None

    page = int(region["page"])
    rotation = float((revision.settings or {}).get("rotation_degrees", 0.0))
    try:
        crops = extract_crops(
            pdf_bytes,
            page_index=page,
            regions=[region],
            rotation_degrees=rotation,
            align_pdf=template_pdf,
            align_page=page,
        )
    except RenderError:
        return None
    if len(crops) != 1:
        return None
    png = crops[0].get("png")
    if not isinstance(png, bytes) or not png.startswith(b"\x89PNG"):
        return None
    default_store.put(key, png)
    return png
