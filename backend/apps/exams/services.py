"""Exam template services (P03-02).

Owns the invariants: roster sync must have completed before uploaded
scans are configured, template revisions are immutable snapshots, and
region/settings payloads are strictly validated before they can pin a
revision. Role-based authorization is enforced at the API layer.
"""

import contextlib
import hashlib
import json
import logging
import re
from collections.abc import Callable
from difflib import SequenceMatcher
from typing import Any

from django.db import transaction
from django.db.models import F
from django.utils import timezone
from rest_framework import exceptions

from apps.assignments.models import Question
from apps.exams import ink_core, matching, ocr
from apps.exams.models import (
    BatchStatus,
    ExamPacket,
    ExamTemplate,
    IdentityRead,
    PacketStatus,
    RegionKind,
    ScanBatch,
    TemplateRevision,
    TemplateVersion,
)
from apps.exams.render import (
    extract_crops as extract_crops,
)
from apps.exams.render import (
    extract_packet_pdfs,
    render_enhanced_pdf,
    render_page_png,
    template_page_dimensions,
)
from apps.jobs.models import Job, JobItem
from apps.jobs.services import create_job
from apps.jobs.tasks import JobAborted
from apps.lms.models import Assignment, Enrollment, Submission, SubmissionFile, SubmissionVersion
from apps.lms.pdf import PdfValidationError, validate_pdf_bytes
from apps.storage import default_store
from config.exceptions import ConflictError

logger = logging.getLogger(__name__)

MAX_REGIONS = 200
MAX_ROTATION_DEGREES = 10.0
# Identity crops consume at most name+id regions; question regions are
# grading-view hints and must never reach OCR.
IDENTITY_REGION_KINDS = frozenset({RegionKind.NAME.value, RegionKind.ID.value})


class TemplateError(exceptions.APIException):
    status_code = 400
    default_detail = "Invalid exam template request."
    default_code = "template_error"


def require_roster_synced(course: Any) -> None:
    # Disconnected courses (no LMS connection, ADR 0109) have no roster sync;
    # their roster is built from approved join requests instead.
    if course.lms_connection_id is None:
        return
    if course.last_roster_sync_at is None:
        raise exceptions.ValidationError(
            {"detail": "Sync the course roster before configuring uploaded exams."}
        )


def _store_pdf(course_id: int, assignment_id: int, data: bytes) -> tuple[str, str]:
    digest = hashlib.sha256(data).hexdigest()
    object_key = f"exam-templates/{course_id}/{assignment_id}/{digest[:32]}.pdf"
    default_store.put(object_key, data)
    return object_key, digest


def identity_regions(regions: Any) -> list[dict[str, Any]]:
    """The subset of template regions that are identity (name/ID) crops.

    Question regions guide the grading view only — they must never be
    fed to OCR or the identity-crop previews.
    """
    return [r for r in regions or [] if r.get("kind") in IDENTITY_REGION_KINDS]


def anonymous_grading(course: Any) -> bool:
    """Whether the course anonymizes staff-facing student identity."""
    return bool(getattr(course, "anonymous_grading", False))


def _redact_rects_for_page(regions: Any, page: int) -> list[list[float]] | None:
    """Normalized rects of identity regions on one template page.

    Returns ``None`` when the page has no identity regions so callers
    can pass the result straight through to the render ops.
    """
    rects: list[list[float]] = []
    for region in identity_regions(regions):
        if int(region.get("page", -1)) != page:
            continue
        rect = region.get("rect")
        if isinstance(rect, list) and len(rect) == 4:
            rects.append([float(v) for v in rect])
    return rects or None


def _redact_entries_for_revision(revision: TemplateRevision | None) -> list[dict[str, Any]]:
    """``{"page", "rect"}`` redact entries covering every identity region."""
    if revision is None:
        return []
    entries: list[dict[str, Any]] = []
    for region in identity_regions(revision.regions):
        rect = region.get("rect")
        if isinstance(rect, list) and len(rect) == 4:
            entries.append({"page": int(region.get("page", -1)), "rect": [float(v) for v in rect]})
    return entries


def _packet_redact_entries(
    packet: ExamPacket, revision: TemplateRevision | None
) -> list[dict[str, Any]]:
    """Redact entries for a packet's PDF variant — fail closed without a revision.

    With no current revision there are no trustworthy marked regions,
    so under anonymous grading every page blacked out is the only safe
    answer (the scan pixels still contain the handwriting).
    """
    if revision is None:
        return [{"page": i, "rect": [0.0, 0.0, 1.0, 1.0]} for i in range(len(packet.page_map))]
    return _redact_entries_for_revision(revision)


def _validate_regions(
    regions: Any, page_count: int, assignment: Assignment
) -> list[dict[str, Any]]:
    if not isinstance(regions, list) or len(regions) > MAX_REGIONS:
        raise TemplateError("Regions must be a list of at most 200 entries.")
    out: list[dict[str, Any]] = []
    marker_count = 0
    for region in regions:
        if not isinstance(region, dict):
            raise TemplateError("Each region must be an object.")
        kind = region.get("kind")
        if kind not in RegionKind.values:
            raise TemplateError("Region kind must be 'name', 'id', 'question', or 'marker'.")
        if kind == RegionKind.MARKER.value:
            marker_count += 1
            if marker_count > 1:
                raise TemplateError("At most one version-marker region per revision.")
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
        entry: dict[str, Any] = {"kind": kind, "page": page, "rect": [x, y, w, h]}
        if kind == RegionKind.QUESTION.value:
            entry["question_id"] = _validate_region_question(region, assignment)
        out.append(entry)
    return out


def _validate_region_question(region: dict[str, Any], assignment: Assignment) -> int:
    """A question region must reference a leaf question on the template's
    assignment — parents are never graded, so they cannot be framed."""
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


@transaction.atomic
def create_template(*, assignment: Assignment, actor: Any, pdf_bytes: bytes) -> ExamTemplate:
    """Upload a blank template PDF; creates template + default version
    (revision 1) and switches the assignment to uploaded-scan ingestion."""
    require_roster_synced(assignment.course)
    if hasattr(assignment, "exam_template"):
        raise exceptions.ValidationError("This assignment already has an exam template.")
    if hasattr(assignment, "pdf_assignment"):
        raise exceptions.ValidationError("This assignment already has a PDF assignment.")
    if hasattr(assignment, "quiz"):
        raise exceptions.ValidationError("This assignment already has a quiz.")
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
    version = TemplateVersion.objects.create(
        template=template, label="A", position=0, created_by=actor
    )
    rev = TemplateRevision.objects.create(
        template=template,
        version=version,
        revision=1,
        object_key=object_key,
        sha256=digest,
        page_count=page_count,
        page_dimensions=page_dimensions,
        regions=[],
        settings={},
        created_by=actor,
    )
    version.current_revision = rev
    version.save(update_fields=["current_revision", "updated_at"])
    version.applicable_questions = _leaf_question_ids(assignment)
    version.save(update_fields=["applicable_questions"])
    template.current_revision = rev
    template.save(update_fields=["current_revision", "updated_at"])
    Assignment.objects.filter(pk=assignment.pk).update(ingestion_mode="uploaded_scans")
    assignment.ingestion_mode = "uploaded_scans"
    return template


def _assignment_has_submission_work(assignment: Assignment) -> bool:
    """Whether the assignment carries real submission history.

    Placeholder ``missing`` rows are bookkeeping and may be removed;
    submitted/excluded rows or any versioned attempt pin the exam.
    """
    submissions = assignment.submissions.all()
    return (
        submissions.exclude(state=Submission.State.MISSING).exists()
        or submissions.filter(versions__isnull=False).exists()
    )


def exam_template_can_delete(template: ExamTemplate) -> bool:
    """Whether the exam configuration currently satisfies the delete guard."""
    return not template.scan_batches.exists() and not _assignment_has_submission_work(
        template.assignment
    )


def delete_exam_template(*, template: ExamTemplate) -> None:
    """Delete an uploaded-scan exam configuration before scan/submission work.

    Mirrors PDF-assignment profile deletion: the shared outline/rubric draft
    belongs to the LMS assignment and intentionally remains. Scan batches are
    not cascaded implicitly because they are learner-work evidence; staff can
    delete eligible batches first, then delete the exam configuration.
    """
    object_keys: list[str] = []
    with transaction.atomic():
        assignment = Assignment.objects.select_for_update().get(pk=template.assignment_id)
        locked = ExamTemplate.objects.select_for_update().get(pk=template.pk)
        if locked.scan_batches.exists():
            raise ConflictError("Delete the exam's scan batches before deleting the exam.")
        if _assignment_has_submission_work(assignment):
            raise ConflictError("Exams with submissions cannot be deleted.")
        object_keys = list(locked.revisions.values_list("object_key", flat=True))
        # ``current_revision`` links are PROTECTed; detach them before the
        # template cascade removes versions/revisions.
        TemplateVersion.objects.filter(template=locked).update(current_revision=None)
        locked.current_revision = None
        locked.save(update_fields=["current_revision", "updated_at"])
        assignment.submissions.filter(state=Submission.State.MISSING).delete()
        assignment_id = assignment.pk
        locked.delete()
        Assignment.objects.filter(pk=assignment_id).update(ingestion_mode="lms_submissions")
    # Orphaned objects are also collected by cleanup_private_files; delete
    # eagerly after commit-shaped service completion, matching batch deletion.
    for key in object_keys:
        with contextlib.suppress(Exception):
            default_store.delete(key)


def _leaf_question_ids(assignment: Assignment) -> list[int]:
    """Leaf (non-parent) question IDs on the assignment, in outline order."""
    parent_ids = Question.objects.filter(assignment=assignment, children__isnull=False).values_list(
        "pk", flat=True
    )
    return [
        int(pk)
        for pk in Question.objects.filter(assignment=assignment)
        .exclude(pk__in=parent_ids)
        .order_by("position", "id")
        .values_list("pk", flat=True)
    ]


def _next_version_label(template: ExamTemplate) -> str:
    """Next unused single-letter label (A..Z, then A2, B2, ...)."""
    used = set(template.versions.values_list("label", flat=True))
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        if letter not in used:
            return letter
    n = 2
    while True:
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            candidate = f"{letter}{n}"
            if candidate not in used:
                return candidate
        n += 1


def _version_marker_region(regions: Any) -> dict[str, Any] | None:
    for region in regions or []:
        if isinstance(region, dict) and region.get("kind") == RegionKind.MARKER.value:
            return region
    return None


def version_has_marker(version: TemplateVersion) -> bool:
    """True when the version's current revision marks a marker region
    and the version has expected marker text (ADR 0058)."""
    revision = version.current_revision
    return bool(
        revision is not None
        and _version_marker_region(revision.regions) is not None
        and bool(version.marker_texts)
    )


@transaction.atomic
def update_version_questions(
    *,
    version: TemplateVersion,
    actor: Any,
    expected_revision: int,
    question_ids: Any,
) -> TemplateVersion:
    """Replace a version's applicable-question set (ADR 0058).

    ``question_ids`` must be leaf questions on the assignment. Once any
    affected (version, question) pair has a persisted ``GradingResult``
    the change is rejected — removing a question after grading would
    silently change denominators; adding is always safe but uses the
    same locked path for simplicity once results exist anywhere on the
    version's packets.
    """
    from apps.grading.models import GradingResult

    # Lock the assignment row first — the same lock ``_save_result``
    # holds while it checks question applicability — so a grading save
    # cannot commit between our graded-result check below and the
    # applicable-set update. Lock order is assignment -> version,
    # matching the grading save path.
    version = TemplateVersion.objects.select_related("template").get(pk=version.pk)
    Assignment.objects.select_for_update().get(pk=version.template.assignment_id)
    version = TemplateVersion.objects.select_for_update().get(pk=version.pk)
    template = version.template
    if version.revision != expected_revision:
        raise ConflictError("Version changed since this edit was loaded; reload and retry.")
    if not isinstance(question_ids, list):
        raise TemplateError("question_ids must be a list.")
    leaf_ids = set(_leaf_question_ids(template.assignment))
    cleaned: list[int] = []
    for raw in question_ids:
        try:
            qid = int(str(raw))
        except (TypeError, ValueError):
            raise TemplateError("question_ids must be integers.") from None
        if qid not in leaf_ids:
            raise TemplateError("question_ids must be leaf questions on this assignment.")
        if qid not in cleaned:
            cleaned.append(qid)
    old = {int(q) for q in (version.applicable_questions or [])}
    new = set(cleaned)
    removed = old - new
    if removed:
        # Any graded result on a packet of this version for a removed
        # question blocks the change (PLAN.md §3 lock-after-grading).
        from apps.lms.models import SubmissionVersion

        packet_ids = list(version.exam_packets.values_list("pk", flat=True))
        sv_ids = list(
            SubmissionVersion.objects.filter(exam_packet_id__in=packet_ids).values_list(
                "pk", flat=True
            )
        )
        if (
            sv_ids
            and GradingResult.objects.filter(
                version_id__in=sv_ids, question_id__in=removed
            ).exists()
        ):
            raise ConflictError(
                "Cannot remove questions that already have graded results "
                "on this version's submissions."
            )
    version.applicable_questions = cleaned
    version.revision += 1
    version.save(update_fields=["applicable_questions", "revision", "updated_at"])
    # Applicability changes denominators/review state and grouping
    # universes — invalidate like any other grading-relevant mutation.
    Assignment.objects.filter(pk=template.assignment_id).update(
        grading_revision=F("grading_revision") + 1
    )
    try:
        from apps.grouping import services as grouping_services

        grouping_services.mark_stale_for_assignment(template.assignment, reason="template_version")
    except Exception:
        logger.exception("Grouping staleness marking failed for version %s", version.pk)
    return version


_MARKER_TEXT_RE = re.compile(r"[^0-9a-z]+")


def normalize_marker_text(text: str) -> str:
    """Comparison form for version-marker text: lowercase alphanumerics."""
    return _MARKER_TEXT_RE.sub("", text.casefold())


def normalize_marker_texts(value: Any) -> list[str]:
    """Normalize marker-text expectations to a deduped list (ADR 0079).

    Accepts a single string or a list of strings; each entry is
    normalized like ``normalize_marker_text`` and empties are dropped.
    A version matches a scan when the OCR read equals ANY entry, so
    identical forms that differ only in printed version letter share
    one version.
    """
    if value is None:
        return []
    if isinstance(value, str):
        raw: list[Any] = [value]
    elif isinstance(value, (list, tuple)):
        raw = list(value)
    else:
        raise TemplateError("marker_texts must be a string or list of strings.")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise TemplateError("marker_texts entries must be strings.")
        normalized = normalize_marker_text(item)
        if normalized and normalized not in out:
            out.append(normalized)
    return out


def _require_version_markers(
    template: ExamTemplate, *, extra: TemplateVersion | None = None
) -> None:
    """Every version must carry a marker region + expected text once the
    exam has more than one version (ADR 0058)."""
    versions = list(template.versions.all())
    if extra is not None:
        versions.append(extra)
    if len(versions) < 2:
        return
    missing = [v.label for v in versions if not version_has_marker(v)]
    if missing:
        raise TemplateError(
            "Every exam version needs a marker region and marker text once "
            f"the exam has multiple versions; missing on: {', '.join(missing)}."
        )


def _remap_regions_for_permutation(
    regions: Any, perm: list[int]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Move each region's page through ``perm`` (``perm[new] = source``).

    Returns ``(regions, dropped)`` — question regions whose
    ``question_id`` no longer resolves are kept (validation happens on
    the assignment, not the page), but regions on pages outside the new
    page count are dropped and reported.
    """
    inverse = {src: new for new, src in enumerate(perm)}
    out: list[dict[str, Any]] = []
    dropped: list[str] = []
    for region in regions or []:
        if not isinstance(region, dict):
            continue
        entry = dict(region)
        try:
            src_page = int(entry.get("page", -1))
        except (TypeError, ValueError):
            dropped.append(str(entry.get("kind", "region")))
            continue
        new_page = inverse.get(src_page)
        if new_page is None:
            dropped.append(f"{entry.get('kind', 'region')}@p{src_page}")
            continue
        entry["page"] = new_page
        out.append(entry)
    return out, dropped


def _validate_page_permutation(page_order: Any, page_count: int) -> list[int]:
    if (
        not isinstance(page_order, list)
        or len(page_order) != page_count
        or any(not isinstance(p, int) or isinstance(p, bool) for p in page_order)
        or sorted(page_order) != list(range(page_count))
    ):
        raise TemplateError("page_order must be a permutation of the source page indices.")
    return list(page_order)


def _create_version_shell(
    *,
    template: ExamTemplate,
    actor: Any,
    label: str | None,
    marker_texts: Any = None,
    applicable_questions: list[int] | None,
) -> TemplateVersion:
    """Shared validation + row creation for the version-creation paths."""
    template = ExamTemplate.objects.select_for_update().get(pk=template.pk)
    count = template.versions.count()
    resolved_label = (label or "").strip() or _next_version_label(template)
    if template.versions.filter(label=resolved_label).exists():
        raise TemplateError(f"A version labeled '{resolved_label}' already exists.")
    version = TemplateVersion(
        template=template,
        label=resolved_label,
        position=count,
        marker_texts=normalize_marker_texts(marker_texts),
        applicable_questions=(
            applicable_questions
            if applicable_questions is not None
            else _leaf_question_ids(template.assignment)
        ),
        created_by=actor,
    )
    # Marker requirement applies once the exam will have >1 version:
    # every existing version must already carry marker region + text;
    # the new version's own marker is verified after its first
    # revision exists (``_require_version_markers``).
    existing = list(template.versions.all())
    if len(existing) + 1 > 1:
        for v in existing:
            if not version_has_marker(v):
                raise TemplateError(
                    f"Version '{v.label}' lacks a marker region/text; add one "
                    "before creating additional versions."
                )
    version.save()
    return version


@transaction.atomic
def create_version_reorder(
    *,
    template: ExamTemplate,
    actor: Any,
    source_version_id: int,
    page_order: Any,
    label: str | None = None,
    marker_texts: Any = None,
) -> TemplateVersion:
    """Create a version that is a pure page reorder of ``source_version``.

    The new blank PDF is generated by reordering the source revision's
    pages; every region (identity/question/marker) is remapped through
    the inverse permutation, so no re-marking is needed. The caller
    supplies the new version's marker texts; a marker *region* is
    inherited from the source revision when present.
    """
    template = ExamTemplate.objects.select_for_update().get(pk=template.pk)
    source = get_version(template, source_version_id)
    source_rev = source.current_revision
    if source_rev is None:
        raise TemplateError("Source version has no current revision.")
    perm = _validate_page_permutation(page_order, source_rev.page_count)

    src_pdf = default_store.open(source_rev.object_key).read()
    reordered = extract_packet_pdfs(src_pdf, [perm])
    if len(reordered) != 1:
        raise TemplateError("Page reorder produced an unexpected page count.")
    new_pdf = reordered[0]
    try:
        new_page_count = validate_pdf_bytes(new_pdf)
    except PdfValidationError as exc:
        raise TemplateError(str(exc)) from exc
    new_dims = template_page_dimensions(new_pdf)
    new_regions, dropped = _remap_regions_for_permutation(source_rev.regions, perm)
    if dropped:
        raise TemplateError(f"Region remap dropped entries: {', '.join(dropped)}.")
    new_regions = _validate_regions(new_regions, new_page_count, template.assignment)

    version = _create_version_shell(
        template=template,
        actor=actor,
        label=label,
        marker_texts=marker_texts,
        applicable_questions=list(source.applicable_questions or []),
    )
    object_key, digest = _store_pdf(template.assignment.course_id, template.assignment_id, new_pdf)
    rev = TemplateRevision.objects.create(
        template=template,
        version=version,
        revision=1,
        object_key=object_key,
        sha256=digest,
        page_count=new_page_count,
        page_dimensions=new_dims,
        regions=new_regions,
        settings=dict(source_rev.settings or {}),
        created_by=actor,
    )
    version.current_revision = rev
    version.save(update_fields=["current_revision", "updated_at"])
    _require_version_markers(template, extra=version)
    return version


def get_version(template: ExamTemplate, version_id: int) -> TemplateVersion:
    version = template.versions.filter(pk=version_id).first()
    if version is None:
        raise exceptions.NotFound("Template version not found.")
    return version


@transaction.atomic
def create_version_from_pdf(
    *,
    template: ExamTemplate,
    actor: Any,
    pdf_bytes: bytes,
    source_version_id: int | None = None,
    copy_mode: str = "none",
    page_order: Any = None,
    label: str | None = None,
    marker_texts: Any = None,
    applicable_questions: Any = None,
) -> tuple[TemplateVersion, list[str]]:
    """Create a version from an uploaded blank PDF.

    ``copy_mode``:
    - ``"none"`` — blank start; regions empty.
    - ``"index"`` — copy the source revision's regions by page index;
      entries on out-of-range pages are dropped and reported.
    - ``"permutation"`` — ``page_order`` declares ``perm[new] = source``
      page correspondence with the source version; regions are remapped
      through it (for reordered layouts on a real PDF).

    Returns ``(version, warnings)``.
    """
    template = ExamTemplate.objects.select_for_update().get(pk=template.pk)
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

    warnings: list[str] = []
    regions: list[dict[str, Any]] = []
    settings: dict[str, Any] = {}
    applicable: list[int] | None = None
    if source_version_id is not None:
        source = get_version(template, source_version_id)
        source_rev = source.current_revision
        if source_rev is None:
            raise TemplateError("Source version has no current revision.")
        applicable = list(source.applicable_questions or [])
        settings = dict(source_rev.settings or {})
        if copy_mode == "index":
            kept, dropped = [], []
            for region in source_rev.regions or []:
                if not isinstance(region, dict):
                    continue
                try:
                    page = int(region.get("page", -1))
                except (TypeError, ValueError):
                    dropped.append(str(region.get("kind", "region")))
                    continue
                if 0 <= page < page_count:
                    kept.append(dict(region))
                else:
                    dropped.append(f"{region.get('kind', 'region')}@p{page}")
            regions = _validate_regions(kept, page_count, template.assignment)
            if dropped:
                warnings.append(
                    "Regions on pages outside the new PDF were dropped: " + ", ".join(dropped)
                )
        elif copy_mode == "permutation":
            # ``page_order`` maps each NEW page position to a SOURCE page
            # index (``perm[new] = source``); entries must be unique and
            # within the source revision's page count.
            if (
                not isinstance(page_order, list)
                or len(page_order) != page_count
                or any(not isinstance(p, int) or isinstance(p, bool) for p in page_order)
                or len(set(page_order)) != len(page_order)
                or any(p < 0 or p >= source_rev.page_count for p in page_order)
            ):
                raise TemplateError(
                    "page_order must map each new page to a unique source page index."
                )
            perm = list(page_order)
            remapped, dropped = _remap_regions_for_permutation(source_rev.regions, perm)
            regions = _validate_regions(remapped, page_count, template.assignment)
            if dropped:
                warnings.append(
                    "Regions that could not be mapped were dropped: " + ", ".join(dropped)
                )
        elif copy_mode != "none":
            raise TemplateError("copy_mode must be 'none', 'index', or 'permutation'.")
    elif copy_mode != "none":
        raise TemplateError("copy_mode requires a source_version_id.")

    if applicable_questions is not None:
        applicable = _validate_applicable_questions(template.assignment, applicable_questions)

    version = _create_version_shell(
        template=template,
        actor=actor,
        label=label,
        marker_texts=marker_texts,
        applicable_questions=applicable,
    )
    object_key, digest = _store_pdf(
        template.assignment.course_id, template.assignment_id, pdf_bytes
    )
    rev = TemplateRevision.objects.create(
        template=template,
        version=version,
        revision=1,
        object_key=object_key,
        sha256=digest,
        page_count=page_count,
        page_dimensions=page_dimensions,
        regions=regions,
        settings=settings,
        created_by=actor,
    )
    version.current_revision = rev
    version.save(update_fields=["current_revision", "updated_at"])
    _require_version_markers(template, extra=version)
    return version, warnings


def _validate_applicable_questions(assignment: Assignment, question_ids: Any) -> list[int]:
    if not isinstance(question_ids, list):
        raise TemplateError("applicable_questions must be a list of question ids.")
    leaf_ids = set(_leaf_question_ids(assignment))
    out: list[int] = []
    for raw in question_ids:
        try:
            qid = int(str(raw))
        except (TypeError, ValueError):
            raise TemplateError("applicable_questions must be integers.") from None
        if qid not in leaf_ids:
            raise TemplateError("applicable_questions must be leaf questions on this assignment.")
        if qid not in out:
            out.append(qid)
    return out


@transaction.atomic
def update_version_meta(
    *,
    version: TemplateVersion,
    actor: Any,
    label: Any = None,
    marker_texts: Any = None,
    expected_revision: int | None = None,
) -> TemplateVersion:
    """Update a version's label and/or expected marker texts (ADR 0058/0078)."""
    version = TemplateVersion.objects.select_for_update().get(pk=version.pk)
    template = version.template
    if expected_revision is not None and version.revision != expected_revision:
        raise ConflictError("Version changed since this edit was loaded; reload and retry.")
    update_fields = ["updated_at"]
    if label is not None:
        resolved = str(label).strip()
        if not resolved:
            raise TemplateError("Version label cannot be empty.")
        if template.versions.exclude(pk=version.pk).filter(label=resolved).exists():
            raise TemplateError(f"A version labeled '{resolved}' already exists.")
        version.label = resolved
        update_fields.append("label")
    if marker_texts is not None:
        version.marker_texts = normalize_marker_texts(marker_texts)
        update_fields.append("marker_texts")
    if label is not None or marker_texts is not None:
        version.revision += 1
        update_fields.append("revision")
    version.save(update_fields=update_fields)
    if template.versions.count() > 1:
        _require_version_markers(template)
    return version


def suggest_batch_version(*, template: ExamTemplate, pdf_bytes: bytes) -> dict[str, Any]:
    """Suggest an exam version for an uploaded scan batch (ADR 0058).

    For every version carrying a marker region + expected text, the
    marker crop is lifted from the scan's first-packet page
    (``marker.page`` is a packet-local index; batch page order is
    identity until corrected post-split, so the same index addresses
    the batch scan for packet 0) and OCR'd once. A version is
    ``matched`` when the normalized read equals any of its marker
    texts (ADR 0079). The
    suggestion is returned only when exactly one version matches;
    multiple matches are reported as ambiguous and none match means
    manual selection. Best-effort: per-version OCR failures degrade to
    ``matched=False`` rather than failing the request.
    """
    try:
        scan_page_count = validate_pdf_bytes(pdf_bytes)
    except PdfValidationError as exc:
        raise TemplateError(str(exc)) from exc
    versions = [
        v
        for v in template.versions.select_related("current_revision").all()
        if version_has_marker(v)
    ]
    candidates: list[dict[str, Any]] = []
    for version in versions:
        revision = version.current_revision
        marker = _version_marker_region(revision.regions) if revision else None
        entry: dict[str, Any] = {
            "version_id": version.pk,
            "label": version.label,
            "matched": False,
            "read": "",
        }
        candidates.append(entry)
        if marker is None:
            entry["note"] = "no_marker_region"
            continue
        marker_page = int(marker.get("page", -1))
        if marker_page < 0 or marker_page >= scan_page_count:
            entry["note"] = "marker_page_out_of_range"
            continue
        if revision is None:
            entry["note"] = "no_current_revision"
            continue
        try:
            template_bytes = default_store.open(revision.object_key).read()
            rotation = float((revision.settings or {}).get("rotation_degrees", 0.0))
            pairs = extract_crops(
                pdf_bytes,
                page_index=marker_page,
                regions=[marker],
                rotation_degrees=rotation,
                align_pdf=template_bytes,
                align_page=marker_page,
            )
            png = pairs[0]["png"] if pairs else None
            text = ""
            if png is not None:
                results = ocr.recognize_crops([png], tag="version-marker")
                text = " ".join(str(r.get("text") or "") for r in results)
            entry["read"] = text.strip()[:120]
            expected = {normalize_marker_text(t) for t in version.marker_texts or []}
            entry["matched"] = bool(text.strip()) and (normalize_marker_text(text) in expected)
        except Exception:
            logger.exception("Version-marker OCR failed for version %s", version.pk)
            entry["note"] = "ocr_error"
    matched = [c for c in candidates if c["matched"]]
    return {
        "suggestion": matched[0] if len(matched) == 1 else None,
        "ambiguous": len(matched) > 1,
        "candidates": candidates,
    }


def detect_batch_version(
    *, template: ExamTemplate, pdf_bytes: bytes
) -> tuple[TemplateVersion | None, dict[str, Any]]:
    """Resolve the upload-time version suggestion to a batch decision.

    Returns ``(version, detection)``: ``version`` is set only for a
    unique marker match; otherwise the batch is held for staff
    selection (ADR 0082). ``detection`` is the small persisted/API
    summary — candidate OCR details stay in ``suggest_batch_version``.
    """
    result = suggest_batch_version(template=template, pdf_bytes=pdf_bytes)
    suggestion = result.get("suggestion")
    if suggestion:
        version = template.versions.filter(pk=suggestion.get("version_id")).first()
        if version is not None:
            return version, {
                "status": "detected",
                "version_id": version.pk,
                "label": version.label,
                "read": str(suggestion.get("read") or "")[:120],
                "detail": f"Detected version {version.label}.",
            }
    ambiguous = bool(result.get("ambiguous"))
    return None, {
        "status": "ambiguous" if ambiguous else "not_detected",
        "version_id": None,
        "label": "",
        "read": "",
        "detail": (
            "Version detection was ambiguous." if ambiguous else "No version marker matched."
        ),
    }


@transaction.atomic
def set_batch_version(*, batch: ScanBatch, version: TemplateVersion, actor: Any) -> ScanBatch:
    """(Re)assign a batch's exam version before splitting produces packets.

    Once packets exist they carry page maps and OCR/grading provenance
    tied to the old version's geometry, so version changes are only
    allowed while the batch has no packets (QUEUED or FAILED-before-
    split). The pinned ``packet_size``/``split_revision`` follow the new
    version's current revision.
    """
    batch = ScanBatch.objects.select_for_update().get(pk=batch.pk)
    template = batch.template
    if version.template_id != template.pk:
        raise TemplateError("Version does not belong to this exam.")
    if batch.packets.exists():
        raise TemplateError(
            "Batch already has packets; delete the batch and re-upload "
            "under the correct version instead."
        )
    if batch.status not in (BatchStatus.QUEUED, BatchStatus.FAILED):
        raise TemplateError("Batch version can only change before splitting has started.")
    revision = version.current_revision
    if revision is None:
        raise TemplateError("Template version has no current revision.")
    effective_count = len(batch.effective_page_order())
    page_correction_hold = effective_count == 0 or effective_count % revision.page_count != 0
    if ScanBatch.objects.filter(version=version, sha256=batch.sha256).exclude(pk=batch.pk).exists():
        raise TemplateError("An identical batch already exists for this version.")
    detection = dict(batch.version_detection or {})
    detection.update(
        {
            "status": "manual",
            "version_id": version.pk,
            "label": version.label,
            "detail": f"Version set to {version.label}.",
        }
    )
    batch.version = version
    batch.packet_size = revision.page_count
    batch.split_revision = revision
    batch.version_hold = False
    batch.page_correction_hold = page_correction_hold
    batch.version_detection = detection
    batch.save(
        update_fields=[
            "version",
            "packet_size",
            "split_revision",
            "version_hold",
            "page_correction_hold",
            "version_detection",
        ]
    )
    return batch


@transaction.atomic
def create_revision(
    *,
    version: TemplateVersion | None = None,
    template: ExamTemplate | None = None,
    actor: Any,
    expected_revision_id: int | None = None,
    pdf_bytes: bytes | None = None,
    regions: Any = None,
    settings: Any = None,
) -> TemplateRevision:
    """Create the next immutable revision of ``version`` (ADR 0058).

    ``template`` is a legacy convenience: when ``version`` is omitted the
    template's default version is extended.

    ``pdf_bytes`` replaces the blank PDF; otherwise the current
    revision's object key/checksum/page geometry are carried forward.
    ``regions``/``settings`` fully replace the previous values when
    provided (validated); omitted values carry forward.

    When ``expected_revision_id`` is given, the version row is locked
    and the check re-run inside this transaction, so concurrent
    revisions serialize on the row lock instead of racing to the same
    revision number (unique constraint → 409, not 500).
    """
    if version is None:
        if template is None:
            raise TemplateError("create_revision requires a version or template.")
        version = default_version(template)
        if version is None:
            raise TemplateError("Template has no versions.")
    # Revision creation updates the version and template. Lock in the same
    # assignment → template → version hierarchy as exam deletion so a
    # concurrent delete cannot deadlock behind the version row.
    template_id = version.template_id
    current_template = ExamTemplate.objects.filter(pk=template_id).first()
    if current_template is None:
        raise ConflictError("The exam template was deleted; reload before editing it.")
    Assignment.objects.select_for_update().get(pk=current_template.assignment_id)
    try:
        template = ExamTemplate.objects.select_for_update().get(pk=template_id)
    except ExamTemplate.DoesNotExist as exc:
        raise ConflictError("The exam template was deleted; reload before editing it.") from exc
    version = TemplateVersion.objects.select_for_update().get(pk=version.pk)
    if expected_revision_id is not None and version.current_revision_id != expected_revision_id:
        raise ConflictError(
            "Template version changed since this revision was loaded; reload and retry."
        )
    current = version.current_revision
    if current is None:
        raise TemplateError("Template version has no current revision.")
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

    new_regions = (
        _validate_regions(regions, page_count, template.assignment)
        if regions is not None
        else current.regions
    )
    new_settings = _validate_settings(settings) if settings is not None else dict(current.settings)
    # A version's marker region is required once the exam has multiple
    # versions — a revision may not drop it (ADR 0058).
    if (
        template.versions.count() > 1
        and version.marker_texts
        and _version_marker_region(new_regions) is None
    ):
        raise TemplateError(
            "The version-marker region cannot be removed while the exam has multiple versions."
        )
    rev = TemplateRevision.objects.create(
        template=template,
        version=version,
        revision=current.revision + 1,
        object_key=object_key,
        sha256=digest,
        page_count=page_count,
        page_dimensions=page_dimensions,
        regions=new_regions,
        settings=new_settings,
        created_by=actor,
    )
    version.current_revision = rev
    version.save(update_fields=["current_revision", "updated_at"])
    _sync_template_current_revision(template)
    # The revision pk is material in every packet's enhanced-PDF cache
    # key, so a new revision invalidates all warmed entries — re-warm
    # in the background. Failure must not fail the revision itself.
    try:
        if ExamPacket.objects.filter(assignment=template.assignment).exists():
            enqueue_ink_warm(template.assignment, actor=actor)
    except Exception:
        logger.exception("Ink-warm enqueue failed for template %s", template.pk)
    # Page-render keys pin the revision pk (packet pages always; batch
    # pages for the enhance variant), so a new revision invalidates
    # warmed thumbnails too. Batches without packets yet still serve
    # page renders, so check batches as well as packets.
    try:
        if (
            ScanBatch.objects.filter(template=template).exists()
            or ExamPacket.objects.filter(assignment=template.assignment).exists()
        ):
            enqueue_page_warm(template.assignment, actor=actor)
    except Exception:
        logger.exception("Page-warm enqueue failed for template %s", template.pk)
    # Grouping runs pin the template revision/regions they analyzed —
    # a new revision marks them stale (contract §5). Best-effort like
    # the warm enqueue: never fail the revision itself.
    try:
        from apps.grouping import services as grouping_services

        grouping_services.mark_stale_for_assignment(template.assignment, reason="template_revision")
    except Exception:
        logger.exception("Grouping staleness marking failed for template %s", template.pk)
    return rev


def template_for_assignment(assignment: Assignment) -> ExamTemplate | None:
    return ExamTemplate.objects.filter(assignment=assignment).first()


# --- Template versions (ADR 0058) -----------------------------------------


def default_version(template: ExamTemplate) -> TemplateVersion | None:
    """The template's primary version (lowest position)."""
    return template.versions.order_by("position", "id").first()


def version_current_revision(version: TemplateVersion | None) -> TemplateRevision | None:
    """The revision packets/batches resolve regions and geometry through."""
    return version.current_revision if version is not None else None


def default_current_revision(template: ExamTemplate | None) -> TemplateRevision | None:
    """Current revision of the default version.

    Falls back to the legacy ``ExamTemplate.current_revision`` pointer
    for hand-built/pre-version rows that have no ``TemplateVersion``.
    """
    if template is None:
        return None
    revision = version_current_revision(default_version(template))
    if revision is not None:
        return revision
    return template.current_revision


def batch_version(batch: ScanBatch) -> TemplateVersion | None:
    """The version a batch's packets belong to (legacy rows → default).

    Version-held batches (ADR 0082) have NO determined version — the
    whole point of the hold is that automatic detection could not pick
    one — so they must not resolve through the default version: the
    default's geometry is exactly the wrong answer when the scan turns
    out to be another form. ``None`` callers into fail-closed handling.
    """
    if batch.version_hold:
        return None
    if batch.version_id is not None:
        return batch.version
    return default_version(batch.template)


def packet_version(packet: ExamPacket) -> TemplateVersion | None:
    """The version a packet's pages correspond to (legacy rows → batch's)."""
    if packet.version_id is not None:
        return packet.version
    return batch_version(packet.batch)


def packet_current_revision(packet: ExamPacket) -> TemplateRevision | None:
    """The template revision a packet resolves regions/geometry through.

    Fail-closed resolution: once a version IS determined for the packet
    (pinned, or defaulted for pre-version rows in a versioned template),
    a missing current revision returns ``None`` rather than falling back
    to the template-level pointer. That pointer tracks the DEFAULT
    version (``_sync_template_current_revision``), so falling back would
    resolve a non-default form's regions/geometry through the wrong
    layout — under anonymous grading, redaction rects would then be
    applied to the wrong positions. The template-level fallback is kept
    ONLY for legacy rows in templates that have no versions at all.
    """
    version = packet_version(packet)
    if version is not None:
        return version_current_revision(version)
    if packet.template.versions.exists():
        # The template is versioned but this packet resolves to no
        # version (e.g. a version-held batch) — there is no correct
        # revision to fall back to.
        return None
    return packet.template.current_revision


def batch_current_revision(batch: ScanBatch) -> TemplateRevision | None:
    """The template revision a batch aligns/renders against.

    Same fail-closed rule as ``packet_current_revision``: version-held
    batches have no determined version (``batch_version`` returns
    ``None``) and a pinned/defaulted version missing its current
    revision must not silently resolve through the default form. Only
    templates with no versions at all use the legacy template pointer.
    """
    version = batch_version(batch)
    if version is not None:
        return version_current_revision(version)
    if batch.version_hold or batch.template.versions.exists():
        return None
    return batch.template.current_revision


def sync_applicable_question(*, assignment: Assignment, question_id: int, present: bool) -> None:
    """Keep version applicable-sets in step with outline leaf changes.

    New leaf questions apply to every existing version by default (the
    outline is shared; instructors opt versions out afterwards), and
    deleted leaves are pruned. Outline mutations are only permitted
    before publication — i.e. before any grading exists — so no CAS or
    grading-revision bump is needed here (ADR 0058).
    """
    for version in TemplateVersion.objects.filter(template__assignment=assignment):
        ids = [int(q) for q in (version.applicable_questions or [])]
        if present and question_id in ids:
            continue
        if not present and question_id not in ids:
            continue
        version.applicable_questions = (
            [*ids, question_id] if present else [q for q in ids if q != question_id]
        )
        version.save(update_fields=["applicable_questions", "updated_at"])


def _sync_template_current_revision(template: ExamTemplate) -> None:
    """Keep ``ExamTemplate.current_revision`` on the default version.

    The template-level pointer is a legacy compatibility field; new
    resolution always goes through the packet/batch's version.
    """
    version = default_version(template)
    revision = version.current_revision if version is not None else None
    if template.current_revision_id != (revision.pk if revision else None):
        template.current_revision = revision
        template.save(update_fields=["current_revision", "updated_at"])


# --- Scan batches and packet splitting (P03-03) -------------------------

KIND_BATCH_SPLIT = "exams.batch_split"


def _batch_object_key(course_id: int, assignment_id: int, digest: str) -> str:
    return f"scan-batches/{course_id}/{assignment_id}/{digest[:32]}.pdf"


def _packet_object_key(course_id: int, assignment_id: int, digest: str) -> str:
    return f"exam-packets/{course_id}/{assignment_id}/{digest[:32]}.pdf"


@transaction.atomic
def create_scan_batch(
    *,
    template: ExamTemplate,
    actor: Any,
    pdf_bytes: bytes,
    filename: str = "",
    version: TemplateVersion | None = None,
    hold_for_version: bool = False,
    version_detection: dict[str, Any] | None = None,
    hold_on_version_mismatch: bool = False,
) -> tuple[ScanBatch, bool]:
    """Validate, store, and queue a scan batch for packet splitting.

    ``version`` is the exam form the batch's packets belong to (ADR
    0058); it defaults to the template's primary version. ``hold_for_version``
    stores an unversioned batch for staff selection when marker
    detection cannot pick one version (ADR 0082). Returns
    ``(batch, created)``; ``created=False`` means an identical upload
    already exists and is returned unchanged — re-uploads never
    duplicate batches or packets. Non-divisible batches are stored with
    ``page_correction_hold`` once a version is known so staff can remove
    or reorder source pages explicitly (ADR 0146);
    ``hold_on_version_mismatch`` preserves the ADR 0082 version hold for
    an upload-time *detected* version whose packet size does not divide
    the scan. Version-held batches evaluate divisibility when
    ``set_batch_version`` pins one.
    """
    # Serialize with exam deletion using the parent/child lock hierarchy
    # (assignment before template) also used by delete_exam_template. The
    # deletion either wins before this batch is created or observes the batch
    # and refuses deletion; the ordering cannot deadlock against the final
    # assignment grading-revision write below.
    Assignment.objects.select_for_update().get(pk=template.assignment_id)
    try:
        template = ExamTemplate.objects.select_for_update().get(pk=template.pk)
    except ExamTemplate.DoesNotExist as exc:
        raise ConflictError(
            "The exam template was deleted; reload before uploading scans."
        ) from exc
    resolved_version = version
    if hold_for_version:
        if resolved_version is not None:
            raise TemplateError("A held scan batch cannot pin a version.")
    elif resolved_version is None:
        resolved_version = default_version(template)
    try:
        page_count = validate_pdf_bytes(pdf_bytes)
    except PdfValidationError as exc:
        raise TemplateError(str(exc)) from exc

    packet_size: int | None = None
    split_revision: TemplateRevision | None = None
    page_correction_hold = False
    if not hold_for_version:
        if resolved_version is None or resolved_version.template_id != template.pk:
            raise TemplateError("Scan batch requires a template version of this exam.")
        current_revision = resolved_version.current_revision
        packet_size = current_revision.page_count if current_revision else 0
        if packet_size <= 0:
            raise TemplateError("Template version has no current revision.")
        split_revision = current_revision
        if page_count % packet_size != 0:
            if hold_on_version_mismatch:
                detection = dict(version_detection or {})
                detection.update(
                    {
                        "status": "incompatible",
                        "version_id": resolved_version.pk,
                        "label": resolved_version.label,
                        "detail": (
                            f"Detected version {resolved_version.label}, but the batch has "
                            f"{page_count} pages, which is not a multiple of the version's "
                            f"{packet_size} pages."
                        ),
                    }
                )
                version_detection = detection
                hold_for_version = True
                resolved_version = None
                packet_size = None
                split_revision = None
            else:
                # Extra scanner pages are correctable in the batch-layout
                # editor. Hold the upload before splitting rather than
                # rejecting bytes staff can repair (ADR 0146).
                page_correction_hold = True
    try:
        page_dimensions = template_page_dimensions(pdf_bytes)
    except Exception as exc:
        raise TemplateError("Batch PDF could not be rendered for page geometry.") from exc
    if len(page_dimensions) != page_count:
        raise TemplateError("Batch page geometry is inconsistent.")

    digest = hashlib.sha256(pdf_bytes).hexdigest()
    if hold_for_version:
        existing = ScanBatch.objects.filter(
            template=template, sha256=digest, version_hold=True
        ).first()
        if existing is None:
            # An incompatible detected version is initially held without a
            # version row, but staff may subsequently confirm that same
            # version and move the scan into page-correction hold. A later
            # upload of the identical bytes follows the detection path
            # again; recognize the already-confirmed scan for that detected
            # version rather than creating a duplicate held batch. This
            # does not broaden the deliberate per-version dedup contract
            # for scans explicitly assigned to different versions.
            detected_id = (version_detection or {}).get("version_id")
            if isinstance(detected_id, int) and not isinstance(detected_id, bool):
                existing = ScanBatch.objects.filter(
                    template=template, sha256=digest, version_id=detected_id
                ).first()
    else:
        existing = ScanBatch.objects.filter(version=resolved_version, sha256=digest).first()
    if existing is not None:
        return existing, False

    object_key = _batch_object_key(template.assignment.course_id, template.assignment_id, digest)
    default_store.put(object_key, pdf_bytes)
    batch = ScanBatch.objects.create(
        template=template,
        version=resolved_version,
        uploaded_by=actor,
        object_key=object_key,
        sha256=digest,
        original_filename=filename[:255],
        page_count=page_count,
        page_dimensions=page_dimensions,
        status=BatchStatus.QUEUED,
        packet_size=packet_size,
        split_revision=split_revision,
        version_hold=hold_for_version,
        page_correction_hold=page_correction_hold,
        version_detection=version_detection or {},
    )
    # A new batch reopens match verification and invalidates any review
    # approval/export preview bound to the prior grading revision
    # (PLAN.md §3, P09-02).
    Assignment.objects.filter(pk=template.assignment_id).update(
        grading_revision=F("grading_revision") + 1
    )
    return batch, True


def _batch_split_item_keys(course: Any, lms_connection: Any) -> list[str]:
    """One job item per queued scan batch in the course's templates."""
    if course is None:
        return []
    return [
        str(pk)
        for pk in ScanBatch.objects.filter(
            template__assignment__course=course,
            status=BatchStatus.QUEUED,
            version_hold=False,
            page_correction_hold=False,
        ).values_list("pk", flat=True)
    ]


def _ensure_keyed_item(job: Job, key: str) -> None:
    """Append a JobItem for ``key`` if the job does not already cover it.

    Item-key resolvers only return currently-pending units, so a FAILED
    or newly-appeared unit retried by re-upload needs an explicit item —
    otherwise a fresh job would resolve zero items for it. ``total_items``
    is incremented in the same transaction so the jobs API's progress
    totals stay consistent with the actual item count.
    """
    max_pos = (
        JobItem.objects.filter(job=job)
        .order_by("-position")
        .values_list("position", flat=True)
        .first()
    )
    _item, created = JobItem.objects.get_or_create(
        job=job,
        key=key,
        defaults={"position": (max_pos or 0) + 1},
    )
    if created:
        Job.objects.filter(pk=job.pk).update(total_items=F("total_items") + 1)


def _ensure_batch_item(job: Job, batch: ScanBatch) -> None:
    """Ensure the job covers ``batch`` (see ``_ensure_keyed_item``)."""
    _ensure_keyed_item(job, str(batch.pk))


def enqueue_batch_split(batch: ScanBatch, *, actor: Any) -> Job:
    """Ensure a job covers ``batch``.

    ``create_job`` dedups on kind+course, so uploads share one active
    job per course; ``_ensure_batch_item`` guarantees this batch has an
    item whether it was resolved as QUEUED or appended explicitly as a
    FAILED retry. If the job went terminal between calls, a fresh
    ``create_job`` picks up every still-QUEUED batch and we ensure this
    batch's item there too. Batches held for version selection are
    never enqueued (ADR 0082).
    """
    if batch.version_hold:
        raise TemplateError("Batch is waiting for a version selection.")
    if batch.page_correction_hold:
        raise TemplateError("Batch is waiting for page-layout correction.")
    course = batch.template.assignment.course
    # Each attempt runs in one transaction so a freshly created job's
    # resolver items, the ensured batch item, and the post-commit
    # dispatch publish all commit atomically — the worker can never see
    # a job whose items are not yet committed.
    for _attempt in range(2):
        with transaction.atomic():
            job, _created = create_job(kind=KIND_BATCH_SPLIT, actor=actor, course=course)
            locked = Job.objects.select_for_update().get(pk=job.pk)
            if locked.status in Job.ACTIVE_STATUSES:
                _ensure_batch_item(locked, batch)
                ScanBatch.objects.filter(pk=batch.pk).update(job=locked)
                return locked
    # Both attempts found a terminal job (pathological); return the last
    # job so the caller still gets a record reference.
    ScanBatch.objects.filter(pk=batch.pk).update(job=job)
    return job


def _ensure_not_cancelled(job: Job) -> None:
    if Job.objects.filter(pk=job.pk, status=Job.Status.CANCELLED).exists():
        raise JobAborted()


def split_scan_batch(item: JobItem, job: Job) -> None:
    """Split one queued batch into fixed-size packets (idempotent).

    Packet creation is get-or-create per (batch, packet_index), so a
    retried/redelivered item never duplicates packets. The batch PDF is
    the provenance source; packet PDFs are content-addressed.
    """
    try:
        batch_id = int(item.key)
    except (TypeError, ValueError):
        raise TemplateError("Unrecognized batch-split item key.") from None
    # The batch row lock is held across the QUEUED/FAILED -> PROCESSING
    # transition so a concurrent set_batch_version (same lock, and it
    # rejects PROCESSING batches) cannot swap the version between this
    # read and packet creation — packets would otherwise be pinned to a
    # stale version/packet_size (ADR 0058).
    with transaction.atomic():
        batch = (
            ScanBatch.objects.select_for_update()
            .select_related("template__assignment")
            .filter(pk=batch_id)
            .first()
        )
        if (
            batch is None
            or batch.status == BatchStatus.READY
            or batch.version_hold
            or batch.page_correction_hold
        ):
            return
        template = batch.template
        # packet_size is pinned at upload; the fallback covers rows
        # created before pinning existed.
        packet_size = batch.packet_size or 0
        if packet_size <= 0:
            current = batch_current_revision(batch)
            packet_size = current.page_count if current else 0
        if packet_size <= 0:
            batch.status = BatchStatus.FAILED
            batch.error = "Batch has no pinned packet size and the template has no revision."
            batch.save(update_fields=["status", "error"])
            return
        effective_count = len(batch.effective_page_order())
        if effective_count == 0 or effective_count % packet_size != 0:
            batch.status = BatchStatus.FAILED
            batch.error = (
                f"Batch layout has {effective_count} included pages, which is not a "
                f"positive multiple of the packet size ({packet_size})."
            )
            batch.save(update_fields=["status", "error"])
            return
        batch.status = BatchStatus.PROCESSING
        batch.save(update_fields=["status"])
    try:
        pdf_bytes = default_store.open(batch.object_key).read()
        orders = _chunk_orders(batch.effective_page_order(), packet_size)
        packet_datas = extract_packet_pdfs(pdf_bytes, orders)
        if len(packet_datas) != len(orders):
            raise TemplateError("Packet extraction count mismatch.")
        _ensure_not_cancelled(job)
        course_id = template.assignment.course_id
        assignment_id = template.assignment_id
        for packet_index, data in enumerate(packet_datas):
            _ensure_not_cancelled(job)
            digest = hashlib.sha256(data).hexdigest()
            object_key = _packet_object_key(course_id, assignment_id, digest)
            default_store.put(object_key, data)
            ExamPacket.objects.get_or_create(
                batch=batch,
                packet_index=packet_index,
                defaults={
                    "template": template,
                    "version": batch_version(batch),
                    "assignment": template.assignment,
                    "page_map": orders[packet_index],
                    "object_key": object_key,
                    "sha256": digest,
                    "size_bytes": len(data),
                },
            )
        ScanBatch.objects.filter(pk=batch.pk).update(status=BatchStatus.READY, error="")
    except JobAborted:
        # Leave status PROCESSING? No — revert to QUEUED so a later run
        # (or the sweeper) can resume; packets already written are
        # idempotent get_or_create.
        ScanBatch.objects.filter(pk=batch.pk).update(status=BatchStatus.QUEUED)
        raise
    except Exception as exc:
        ScanBatch.objects.filter(pk=batch.pk).update(
            status=BatchStatus.FAILED, error=str(exc)[:500]
        )
        raise

    # Queue OCR automatically so identity suggestions are ready before
    # staff reach Verify Matches. Reached only on success —
    # both except branches re-raise — and a failure here must not fail
    # the already-split batch.
    try:
        assignment = template.assignment
        if _packets_needing_ocr(assignment.course, assignment=assignment):
            enqueue_ocr(assignment, actor=batch.uploaded_by)
    except Exception:
        logger.exception("OCR enqueue failed for scan batch %s", batch.pk)
    # Same for the ink-enhanced PDF cache: the grading workspace's ink
    # toggle is a ~seconds-per-page cold render per packet otherwise.
    try:
        enqueue_ink_warm(template.assignment, actor=batch.uploaded_by)
    except Exception:
        logger.exception("Ink-warm enqueue failed for scan batch %s", batch.pk)
    # Same for page thumbnails: expanding a batch fires one render
    # request per page per variant, so pre-warm them in the background.
    try:
        enqueue_page_warm(template.assignment, actor=batch.uploaded_by)
    except Exception:
        logger.exception("Page-warm enqueue failed for scan batch %s", batch.pk)


def _chunk_orders(order: list[int], size: int) -> list[list[int]]:
    return [order[start : start + size] for start in range(0, len(order), size)]


def _packet_size(batch: ScanBatch) -> int:
    """Packet size the batch was split at (from existing packets)."""
    first = batch.packets.order_by("packet_index").first()
    if first is not None and first.page_map:
        return len(first.page_map)
    revision = batch_current_revision(batch)
    return revision.page_count if revision else 0


def _validate_page_order(batch: ScanBatch, page_order: Any) -> list[int]:
    if (
        not isinstance(page_order, list)
        or len(page_order) != batch.page_count
        or any(not isinstance(p, int) or isinstance(p, bool) for p in page_order)
        or sorted(page_order) != list(range(batch.page_count))
    ):
        raise TemplateError("page_order must be a permutation of the batch's page indices.")
    return list(page_order)


def _validate_ignored_pages(batch: ScanBatch, ignored_pages: Any) -> list[int]:
    """Validate the explicit source-page exclusion list (ADR 0146)."""
    if (
        not isinstance(ignored_pages, list)
        or any(not isinstance(p, int) or isinstance(p, bool) for p in ignored_pages)
        or len(set(ignored_pages)) != len(ignored_pages)
        or any(p < 0 or p >= batch.page_count for p in ignored_pages)
    ):
        raise TemplateError("ignored_pages must be unique batch page indices.")
    return list(ignored_pages)


def _validate_page_layout(
    batch: ScanBatch, page_order: Any, ignored_pages: Any
) -> tuple[list[int], list[int], list[int]]:
    """Validate a full batch layout; return ``(full, ignored, included)``.

    ``page_order`` always covers every source page exactly once. Ignored
    pages remain in that full order for provenance/interleaving but are
    omitted from the effective order that is chunked into packets.
    """
    full_order = _validate_page_order(batch, page_order)
    ignored = _validate_ignored_pages(batch, ignored_pages)
    ignored_set = set(ignored)
    included = [p for p in full_order if p not in ignored_set]
    packet_size = batch.packet_size or _packet_size(batch)
    if packet_size <= 0:
        raise TemplateError("Batch has no packet size to split against.")
    if not included or len(included) % packet_size != 0:
        raise TemplateError(
            f"After ignoring {len(ignored)} page{'s' if len(ignored) != 1 else ''}, "
            f"{len(included)} page{'s' if len(included) != 1 else ''} remain, which is not a "
            f"positive multiple of the packet size ({packet_size}). Adjust the layout so "
            "only complete fixed-size packets remain."
        )
    return full_order, ignored, included


def _full_order_preserving_ignored(batch: ScanBatch, new_included_order: list[int]) -> list[int]:
    """Merge a new included sequence into the batch's full page order.

    Ignored pages keep their current interleaving positions. Every
    non-ignored slot is filled from ``new_included_order`` in sequence;
    callers must supply a permutation of the current effective order.
    """
    ignored = {int(p) for p in (batch.ignored_pages or [])}
    current_full = [int(p) for p in (batch.page_order or list(range(batch.page_count)))]
    if sorted(new_included_order) != sorted(batch.effective_page_order()):
        raise TemplateError("The included page order must contain the same included pages.")
    remaining = iter(new_included_order)
    merged: list[int] = []
    for page in current_full:
        if page in ignored:
            merged.append(page)
        else:
            merged.append(next(remaining))
    return merged


def _invalidate_rewritten_packet(*, packet: ExamPacket, actor: Any, now: str) -> None:
    """Drop evidence derived from a rewritten packet's old bytes.

    Called inside ``_apply_page_order``'s transaction for each existing
    packet whose PDF changed. Identity reads described the old pixels —
    deleting them re-pends the packet for OCR (including after a later
    unconfirm) — and the stored suggestion is cleared rather than
    recomputed: a zero-read recompute would report "no usable OCR text"
    for evidence we deliberately discarded. ``match_version`` bumps so
    an in-flight confirm/unconfirm conflicts, and the match history
    records the content change. Active submission versions snapshot the
    packet PDF at confirm time, so their file rows are re-pointed at the
    new content-addressed object — grading and learner views must serve
    the corrected pages.
    """
    packet.identity_reads.all().delete()
    packet.suggested_enrollment = None
    packet.suggestion = {}
    history = list(packet.match_history or [])
    history.append(
        {
            "action": "page_reorder",
            "by": getattr(actor, "pk", None),
            "at": now,
        }
    )
    packet.match_history = history
    packet.match_version += 1
    packet.save(
        update_fields=[
            "suggested_enrollment",
            "suggestion",
            "match_history",
            "match_version",
            "updated_at",
        ]
    )
    for version in SubmissionVersion.objects.select_for_update().filter(
        exam_packet=packet, superseded=False
    ):
        # The re-pointed bytes invalidate any completed/in-flight page
        # text extraction: the old extraction described the old page
        # order, so serving it would misalign text with pages — and
        # under anonymous grading the identity page may have moved,
        # leaking name/ID OCR text on an unredacted page (ADR 0066).
        # Resetting to NONE re-arms the lazy extraction path; the
        # provenance-conditional writes in ``extract_and_store`` cover
        # the in-flight race.
        SubmissionFile.objects.filter(
            version=version, status=SubmissionFile.Status.IMPORTED
        ).update(
            object_key=packet.object_key,
            sha256=packet.sha256,
            size_bytes=packet.size_bytes,
            page_count=len(packet.page_map),
            page_texts=[],
            page_text_status=SubmissionFile.PageTextStatus.NONE,
            page_text_dispatched_at=None,
        )


def _apply_page_order(
    *,
    batch: ScanBatch,
    new_order: list[int],
    actor: Any,
    ignored_pages: list[int] | None = None,
    expected_page_order_version: int | None = None,
) -> ScanBatch:
    """Chunk a validated batch layout into fixed packets and regenerate PDFs.

    ``new_order`` is the full permutation of source pages; ``ignored_pages``
    are preserved in that order but omitted before fixed-size chunking
    (ADR 0146). Only packets whose ``page_map`` actually changed are
    rewritten; unchanged packets keep their content-addressed object keys.
    Surplus unconfirmed packets removed by a smaller effective page count
    are deleted inside the same transaction, while confirmed/active work
    blocks the save. Every changed packet gets an append-only history entry,
    and the batch records the prior full layout in ``page_order_history``.
    """
    ignored_input = (
        list(ignored_pages) if ignored_pages is not None else list(batch.ignored_pages or [])
    )
    new_order, ignored_input, included_order = _validate_page_layout(
        batch, new_order, ignored_input
    )
    packet_size = batch.packet_size or _packet_size(batch)
    orders = _chunk_orders(included_order, packet_size)
    pdf_bytes = default_store.open(batch.object_key).read()
    packet_datas = extract_packet_pdfs(pdf_bytes, orders)
    if len(packet_datas) != len(orders):
        raise TemplateError("Packet extraction count mismatch.")
    template = batch.template
    assignment_id = template.assignment_id
    course_id = template.assignment.course_id
    now = timezone.now().isoformat()
    packets_rewritten = False
    confirmed_rewritten = False
    expected_version = (
        expected_page_order_version
        if expected_page_order_version is not None
        else batch.page_order_version
    )
    with transaction.atomic():
        # Lock the batch row first and CAS on page_order_version: staged
        # batch-editor saves may be computed long after the detail load,
        # so a concurrent committed layout must conflict rather than be
        # silently overwritten with its history entry dropped.
        locked_batch = ScanBatch.objects.select_for_update().get(pk=batch.pk)
        if locked_batch.page_order_version != expected_version:
            raise ConflictError(
                "The batch's page order changed since it was loaded; reload and retry."
            )
        batch = locked_batch
        # Assignment row next — the same lock order as confirm_packet
        # and grading saves — so the grading_revision bump below
        # serializes with in-flight grading writes.
        assignment = Assignment.objects.select_for_update().get(pk=assignment_id)
        existing = {
            p.packet_index: p for p in ExamPacket.objects.select_for_update().filter(batch=batch)
        }
        surplus = [p for index, p in existing.items() if index >= len(orders)]
        if surplus:
            surplus_ids = [p.pk for p in surplus]
            active_work = SubmissionVersion.objects.filter(
                exam_packet_id__in=surplus_ids, superseded=False
            ).exists()
            if any(p.status == PacketStatus.CONFIRMED for p in surplus) or active_work:
                raise TemplateError(
                    "This correction removes packets that are confirmed or have active "
                    "submission work. Unconfirm those packets before saving the layout."
                )
            for surplus_packet in surplus:
                # Candidate packets are derived state. Their OCR and grouping
                # rows cascade with the packet; the batch layout history below
                # remains the audit record for why the packet count changed.
                surplus_packet.delete()
            packets_rewritten = True
        rewritten_packets: list[ExamPacket] = []
        for packet_index, (order, data) in enumerate(zip(orders, packet_datas, strict=True)):
            digest = hashlib.sha256(data).hexdigest()
            packet = existing.get(packet_index)
            if packet is not None and packet.page_map == order:
                continue
            packets_rewritten = True
            object_key = _packet_object_key(course_id, assignment_id, digest)
            default_store.put(object_key, data)
            history = list(packet.page_map_history) if packet else []
            if packet is not None:
                history.append(
                    {
                        "page_map": packet.page_map,
                        "page_order_version": packet.page_order_version,
                        "by": getattr(actor, "pk", None),
                        "at": now,
                    }
                )
            if packet is None:
                ExamPacket.objects.create(
                    batch=batch,
                    packet_index=packet_index,
                    template=template,
                    version=batch_version(batch),
                    assignment=template.assignment,
                    page_map=order,
                    page_map_history=history,
                    object_key=object_key,
                    sha256=digest,
                    size_bytes=len(data),
                )
            else:
                packet.page_map = order
                packet.page_map_history = history
                packet.page_order_version += 1
                packet.object_key = object_key
                packet.sha256 = digest
                packet.size_bytes = len(data)
                packet.save(
                    update_fields=[
                        "page_map",
                        "page_map_history",
                        "page_order_version",
                        "object_key",
                        "sha256",
                        "size_bytes",
                        "updated_at",
                    ]
                )
                rewritten_packets.append(packet)
        for packet in rewritten_packets:
            _invalidate_rewritten_packet(packet=packet, actor=actor, now=now)
            if packet.status == PacketStatus.CONFIRMED:
                confirmed_rewritten = True
        history = list(batch.page_order_history or [])
        history.append(
            {
                "page_order": [int(p) for p in (batch.page_order or list(range(batch.page_count)))],
                "ignored_pages": list(batch.ignored_pages or []),
                "page_order_version": batch.page_order_version,
                "by": getattr(actor, "pk", None),
                "at": now,
            }
        )
        batch.page_order = new_order
        batch.ignored_pages = ignored_input
        batch.page_order_history = history
        batch.page_order_version += 1
        batch.save(
            update_fields=[
                "page_order",
                "ignored_pages",
                "page_order_history",
                "page_order_version",
            ]
        )
        if confirmed_rewritten:
            # A confirmed packet's bytes changed — an attempt-content
            # change that must invalidate review approval/export
            # snapshots, same as confirm/unconfirm/identity correction.
            assignment.grading_revision += 1
            assignment.save(update_fields=["grading_revision"])
    if packets_rewritten:
        # Rewritten packets get new content-addressed PDFs (new sha256),
        # which changes their enhanced-PDF cache keys — re-warm in the
        # background; failure must not fail the reorder itself.
        try:
            enqueue_ink_warm(batch.template.assignment, actor=actor)
        except Exception:
            logger.exception("Ink-warm enqueue failed for reordered batch %s", batch.pk)
        # New packet bytes invalidate grouping runs' pinned checksums.
        try:
            from apps.grouping import services as grouping_services

            grouping_services.mark_stale_for_assignment(
                batch.template.assignment, reason="packet_content"
            )
        except Exception:
            logger.exception("Grouping staleness marking failed for batch %s", batch.pk)
        # Rewritten candidate packets lost their identity reads —
        # re-pend them so fresh OCR reflects the corrected pages.
        try:
            if _packets_needing_ocr(assignment.course, assignment=assignment):
                enqueue_ocr(assignment, actor=actor)
        except Exception:
            logger.exception("OCR enqueue failed for reordered batch %s", batch.pk)
    # The batch's page_order_version is material in every enhanced
    # batch-page render key, so any layout correction — even one that left
    # every packet PDF untouched — invalidates those entries. Plain keys
    # are unaffected and the resolver skips already-cached pages.
    try:
        enqueue_page_warm(batch.template.assignment, actor=actor)
    except Exception:
        logger.exception("Page-warm enqueue failed for reordered batch %s", batch.pk)
    return batch


def _save_layout_and_enqueue_split(
    *,
    batch: ScanBatch,
    new_order: list[int],
    ignored_pages: list[int],
    actor: Any,
    expected_page_order_version: int | None,
) -> ScanBatch:
    """Commit a valid pre-split layout and enqueue the normal split job.

    The layout update, hold/status transition, job/item creation, and
    post-commit dispatch intent share one outer transaction: a worker
    cannot observe the batch before its corrected order is committed,
    and a failed enqueue rolls the layout back rather than stranding a
    corrected batch with no processing intent.
    """
    with transaction.atomic():
        locked = ScanBatch.objects.select_for_update().get(pk=batch.pk)
        expected = (
            expected_page_order_version
            if expected_page_order_version is not None
            else batch.page_order_version
        )
        if locked.page_order_version != expected:
            raise ConflictError(
                "The batch's page order changed since it was loaded; reload and retry."
            )
        if locked.version_hold:
            raise TemplateError("Choose the batch version before correcting its page layout.")
        if locked.packets.exists():
            raise TemplateError("Batch already has packets; reload and correct the split batch.")
        if not locked.page_correction_hold and locked.status != BatchStatus.FAILED:
            raise TemplateError(
                "Only a correction-needed or failed pre-split batch can be queued this way."
            )
        full_order, ignored, _included = _validate_page_layout(locked, new_order, ignored_pages)
        now = timezone.now().isoformat()
        history = list(locked.page_order_history or [])
        history.append(
            {
                "page_order": [
                    int(p) for p in (locked.page_order or list(range(locked.page_count)))
                ],
                "ignored_pages": list(locked.ignored_pages or []),
                "page_order_version": locked.page_order_version,
                "by": getattr(actor, "pk", None),
                "at": now,
            }
        )
        locked.page_order = full_order
        locked.ignored_pages = ignored
        locked.page_order_history = history
        locked.page_order_version += 1
        locked.page_correction_hold = False
        locked.status = BatchStatus.QUEUED
        locked.error = ""
        locked.save(
            update_fields=[
                "page_order",
                "ignored_pages",
                "page_order_history",
                "page_order_version",
                "page_correction_hold",
                "status",
                "error",
            ]
        )
        job = enqueue_batch_split(locked, actor=actor)
        locked.job = job
        return locked


def reorder_batch_pages(
    *,
    batch: ScanBatch,
    actor: Any,
    new_page_order: Any,
    ignored_pages: Any = None,
    expected_page_order_version: int | None = None,
) -> ScanBatch:
    """Correct a batch's page layout — including boundaries and ignored pages.

    ``new_page_order`` must be a permutation of ``range(page_count)``;
    ``ignored_pages`` names source pages omitted before fixed-size
    re-chunking (ADR 0146). Ready batches are re-split synchronously
    through the established reorder path. Correction-held or failed
    pre-split batches instead commit the valid layout atomically with
    enqueueing their normal asynchronous split. The original scan bytes
    are never modified.
    """
    batch.refresh_from_db()
    if batch.version_hold:
        raise TemplateError("Choose the batch version before correcting its page layout.")
    if (
        expected_page_order_version is not None
        and batch.page_order_version != expected_page_order_version
    ):
        raise ConflictError("The batch's page order changed since it was loaded; reload and retry.")
    ignored_input = ignored_pages if ignored_pages is not None else list(batch.ignored_pages or [])
    pre_split = batch.page_correction_hold or (
        batch.status == BatchStatus.FAILED and not batch.packets.exists()
    )
    if pre_split:
        # Validation happens inside the row-locked helper so the checked
        # packet size and committed layout cannot diverge.
        if not isinstance(new_page_order, list):
            raise TemplateError("page_order must be a permutation of the batch's page indices.")
        return _save_layout_and_enqueue_split(
            batch=batch,
            new_order=new_page_order,
            ignored_pages=ignored_input,
            actor=actor,
            expected_page_order_version=expected_page_order_version,
        )
    if batch.status != BatchStatus.READY:
        raise TemplateError("Only a processed (ready) batch can be reordered.")
    order, ignored, _included = _validate_page_layout(batch, new_page_order, ignored_input)
    current_full = [int(p) for p in (batch.page_order or list(range(batch.page_count)))]
    if order == current_full and ignored == list(batch.ignored_pages or []):
        return batch
    return _apply_page_order(
        batch=batch,
        new_order=order,
        ignored_pages=ignored,
        actor=actor,
        expected_page_order_version=expected_page_order_version,
    )


def reorder_packet_pages(*, packet: ExamPacket, actor: Any, new_page_map: Any) -> ExamPacket:
    """Permute one packet's page order (in-packet reorder only).

    Implemented as a constrained batch-layout edit: the packet's slice of
    the effective included order is replaced by the permutation, then
    merged back around any ignored pages, so packet membership stays
    fixed. For boundary correction use ``reorder_batch_pages``.
    """
    if (
        not isinstance(new_page_map, list)
        or len(new_page_map) != len(packet.page_map)
        or any(not isinstance(p, int) or isinstance(p, bool) for p in new_page_map)
    ):
        raise TemplateError("page_map must contain the same number of pages.")
    if sorted(new_page_map) != sorted(packet.page_map):
        raise TemplateError("page_map must be a permutation of the current pages.")
    batch = packet.batch
    packet_size = _packet_size(batch)
    included_order = batch.effective_page_order()
    start = packet.packet_index * packet_size
    end = start + packet_size
    if included_order[start:end] != packet.page_map:
        raise TemplateError("Packet page map is inconsistent with the batch order.")
    new_included = included_order[:start] + list(new_page_map) + included_order[end:]
    new_order = _full_order_preserving_ignored(batch, new_included)
    _apply_page_order(
        batch=batch,
        new_order=new_order,
        ignored_pages=list(batch.ignored_pages or []),
        actor=actor,
        expected_page_order_version=batch.page_order_version,
    )
    packet.refresh_from_db()
    return packet


def delete_scan_batch(*, batch: ScanBatch, actor: Any) -> None:
    """Delete a scan batch, its packets, identity reads, and private files.

    Refuses while the batch is actively processing and once any packet
    has been confirmed into a submission — confirmed matches carry
    grading provenance that must not be silently dropped. Queued,
    failed, and ready batches delete cleanly; a queued split job item
    that fires afterwards finds no batch and no-ops.
    """
    batch.refresh_from_db()
    if batch.status == BatchStatus.PROCESSING:
        raise TemplateError("Batch is still processing; wait for it to finish.")
    packets = list(batch.packets.prefetch_related("identity_reads"))
    packet_ids = [p.pk for p in packets]
    # Only an active (non-superseded) version blocks: unconfirming a
    # packet supersedes its version, which stays as audit history
    # while the batch's packets and files are removed.
    if any(p.status == PacketStatus.CONFIRMED for p in packets) or (
        packet_ids
        and SubmissionVersion.objects.filter(
            exam_packet_id__in=packet_ids, superseded=False
        ).exists()
    ):
        raise TemplateError("Batch has confirmed packets; unconfirm them before deleting.")
    object_keys = [batch.object_key]
    for packet in packets:
        object_keys.append(packet.object_key)
        object_keys.extend(
            r.crop_object_key for r in packet.identity_reads.all() if r.crop_object_key
        )
    # Answer-grouping crops are derived student evidence too: collect
    # their keys before the packet cascade removes the recognition rows
    # that reference them (unconfirmed packets may carry prior runs).
    try:
        from apps.grouping.models import AnswerRecognition

        object_keys.extend(
            key
            for key in AnswerRecognition.objects.filter(packet_id__in=packet_ids)
            .exclude(crop_object_key="")
            .values_list("crop_object_key", flat=True)
        )
    except Exception:
        logger.exception("Answer-crop key collection failed for batch %s", batch.pk)
    # Removing packets changes the answer universe — grouping runs for
    # this assignment go stale.
    try:
        from apps.grouping import services as grouping_services

        grouping_services.mark_stale_for_assignment(
            batch.template.assignment, reason="packet_membership"
        )
    except Exception:
        logger.exception("Grouping staleness marking failed for batch %s", batch.pk)
    batch.delete()
    # Orphaned objects are collected by cleanup_private_files.
    for key in object_keys:
        with contextlib.suppress(Exception):
            default_store.delete(key)


from apps.jobs.registry import register_job_kind  # noqa: E402

register_job_kind(KIND_BATCH_SPLIT, split_scan_batch, item_keys=_batch_split_item_keys)


# --- OCR match suggestions (P03-05) ---------------------------------------

KIND_OCR_MATCH = "exams.ocr_match"


def _crop_object_key(course_id: int, assignment_id: int, packet_id: int, digest: str) -> str:
    return f"identity-crops/{course_id}/{assignment_id}/{packet_id}/{digest[:32]}.png"


def _packets_needing_ocr(course: Any, *, assignment: Assignment | None = None) -> list[int]:
    """Candidate packet IDs lacking usable IdentityReads for the revision.

    Reads record the template revision and engine they were produced
    under, so a template change — or an OCR engine upgrade — makes prior
    reads stale and the packet pending again. A packet whose reads all
    carry per-crop errors (e.g. an engine failure) has no usable
    evidence and stays pending for re-OCR.
    """
    qs = ExamPacket.objects.filter(
        assignment__course=course, status=PacketStatus.CANDIDATE
    ).select_related("version__current_revision", "template__current_revision")
    if assignment is not None:
        qs = qs.filter(assignment=assignment)
    pending: list[int] = []
    for packet in qs:
        revision = packet_current_revision(packet)
        if revision is None:
            continue
        revision_id = revision.pk
        if not packet.identity_reads.filter(
            template_revision_id=revision_id, error="", engine=ocr.ENGINE_NAME
        ).exists():
            pending.append(packet.pk)
    return pending


def _ocr_item_keys(course: Any, lms_connection: Any) -> list[str]:
    """One job item per candidate packet needing OCR in the course."""
    if course is None:
        return []
    return [str(pk) for pk in _packets_needing_ocr(course)]


def enqueue_ocr(assignment: Assignment, *, actor: Any) -> tuple[Job, bool]:
    """Ensure an OCR job covers this assignment's pending candidate packets.

    ``create_job`` dedups on kind+course (one active OCR job per course,
    same pattern as batch splits); ``_ensure_keyed_item`` guarantees the
    requested assignment's pending packets have items even when they
    postdate an already-active job's resolver run. Returns ``(job,
    created)``.
    """
    course = assignment.course
    for _attempt in range(2):
        with transaction.atomic():
            job, created = create_job(kind=KIND_OCR_MATCH, actor=actor, course=course)
            locked = Job.objects.select_for_update().get(pk=job.pk)
            if locked.status in Job.ACTIVE_STATUSES:
                for packet_id in _packets_needing_ocr(course, assignment=assignment):
                    _ensure_keyed_item(locked, str(packet_id))
                return locked, created
    return job, created


def _extract_packet_crops(
    *, packet: ExamPacket, revision: TemplateRevision
) -> list[dict[str, Any]]:
    """Cut every marked identity region from the packet's pages.

    Returns crop descriptors in stable order; the packet PDF's page
    ``i`` corresponds to template page ``i`` (same convention as the
    crops preview endpoint).
    """
    pdf_bytes = default_store.open(packet.object_key).read()
    # Align each scan page to its template page before cropping so
    # staff-marked regions track printed content, not raw scan
    # drift (packet PDF page i corresponds to template page i).
    template_pdf = default_store.open(revision.object_key).read()
    rotation = float((revision.settings or {}).get("rotation_degrees", 0.0))
    regions = identity_regions(revision.regions)
    crops: list[dict[str, Any]] = []
    for page_index in range(len(packet.page_map)):
        page_regions = [r for r in regions if int(r.get("page", -1)) == page_index]
        if not page_regions:
            continue
        pairs = extract_crops(
            pdf_bytes,
            page_index=page_index,
            regions=page_regions,
            rotation_degrees=rotation,
            align_pdf=template_pdf,
            align_page=page_index,
        )
        for region, item in zip(page_regions, pairs, strict=True):
            crops.append(
                {
                    "ordinal": len(crops),
                    "region": region,
                    "kind": item["kind"],
                    "page": page_index,
                    "png": item["png"],
                }
            )
    return crops


# --- Template print-noise subtraction -------------------------------------
#
# Identity regions on packet scans contain printed form text (version
# labels, field labels, instructions) in addition to student handwriting.
# The template scan is the same blank form, so OCR-ing its identity
# regions — slightly enlarged to catch text that bleeds into packet
# crops through scan skew — yields a per-revision dictionary of printed
# words. Packet reads have those words subtracted before they are
# stored, so matching and the verify UI see student evidence only.

# The probe covers the union of a page's identity regions plus this
# normalized margin on each side: packet crops pick up printed text
# (version labels, field labels) that bleeds in from just outside the
# marked rects through scan skew, and on real forms that text sits in
# the same header band — e.g. "Version A" a few percent above the name
# field. The margin is deliberately generous but stays clear of the
# question area so distant printed words cannot collide with student
# names.
_NOISE_MARGIN = 0.06
# Probe-algorithm version, mixed into the cache key so a widened probe
# does not reuse tokens learned under an older geometry.
_NOISE_PROBE_VERSION = 2
# Scan→template alignment pipeline version, mixed into the preview
# crop cache key (bump when the estimator/warp changes).
_ALIGN_PIPELINE_VERSION = "scan-align-v1"
# Student-ink enhancement pipeline version, mixed into enhanced-variant
# cache keys only (bump when ink_core changes; plain keys are unaffected).
_INK_PIPELINE_VERSION = ink_core.INK_PIPELINE_VERSION
# Identity-redaction pipeline version, mixed into anon-marked cache
# keys only (bump when the redact geometry/pad semantics change).
_REDACT_PIPELINE_VERSION = "region-redact-v1"
# A packet word is dropped when its normalized form equals a noise
# token exactly (any length — printed single letters like the "C" in
# "Version C" are noise too), or — for words this long or longer —
# fuzzy-matches one (OCR is not deterministic across renders:
# "Version" may read "Versiom").
_NOISE_FUZZY_MIN_LEN = 4
_NOISE_FUZZY_RATIO = 0.8
_NOISE_WORD_RE = re.compile(r"[^0-9a-z]+")


def _noise_word(word: str) -> str:
    """Comparison form for a single word: lowercase alphanumerics only."""
    return _NOISE_WORD_RE.sub("", word.casefold())


def _noise_probe_regions(regions: list[dict[str, Any]], page_count: int) -> list[dict[str, Any]]:
    """One padded union rect per page covering all identity regions."""
    probes: list[dict[str, Any]] = []
    for page_index in range(page_count):
        boxes = [
            [float(v) for v in r["rect"]] for r in regions if int(r.get("page", -1)) == page_index
        ]
        if not boxes:
            continue
        x0 = min(b[0] for b in boxes)
        y0 = min(b[1] for b in boxes)
        x1 = max(b[0] + b[2] for b in boxes)
        y1 = max(b[1] + b[3] for b in boxes)
        nx = max(0.0, x0 - _NOISE_MARGIN)
        ny = max(0.0, y0 - _NOISE_MARGIN)
        probes.append(
            {
                "kind": "probe",
                "page": page_index,
                "rect": [
                    nx,
                    ny,
                    min(1.0, x1 + _NOISE_MARGIN) - nx,
                    min(1.0, y1 + _NOISE_MARGIN) - ny,
                ],
            }
        )
    return probes


def _template_noise_key(revision: TemplateRevision) -> str:
    """Content-addressed cache key for a revision's print-noise tokens."""
    material = f"{_NOISE_PROBE_VERSION}|{revision.pk}|{revision.processing_version}"
    digest = hashlib.sha256(material.encode()).hexdigest()
    return f"template-noise/{digest[:32]}.json"


def _probe_template_noise(*, revision: TemplateRevision) -> frozenset[str]:
    """OCR the template scan's identity band; return printed words."""
    pdf_bytes = default_store.open(revision.object_key).read()
    regions = identity_regions(revision.regions)
    pngs: list[bytes] = []
    probe_regions = _noise_probe_regions(regions, revision.page_count)
    for page_index in range(revision.page_count):
        page_regions = [r for r in probe_regions if int(r.get("page", -1)) == page_index]
        if not page_regions:
            continue
        # The template scan defines the coordinate space — no rotation.
        pairs = extract_crops(
            pdf_bytes,
            page_index=page_index,
            regions=page_regions,
            rotation_degrees=0.0,
        )
        pngs.extend(item["png"] for item in pairs)
    if not pngs:
        return frozenset()
    results = ocr.recognize_crops(pngs, tag="template-noise")
    tokens: set[str] = set()
    for result in results:
        for line in str(result.get("text") or "").splitlines():
            for word in line.split():
                token = _noise_word(word)
                if token:
                    tokens.add(token)
    return frozenset(tokens)


def _template_noise_tokens(*, revision: TemplateRevision) -> frozenset[str]:
    """Printed-word set for a revision, probed once and cached.

    Best-effort: any probe failure yields an empty set so OCR matching
    degrades to unfiltered reads rather than failing the item.
    """
    key = _template_noise_key(revision)
    if default_store.exists(key):
        try:
            return frozenset(json.loads(default_store.open(key).read()))
        except (ValueError, OSError):
            pass
    try:
        tokens = _probe_template_noise(revision=revision)
    except Exception:
        logger.exception("Template print-noise probe failed for revision %s", revision.pk)
        return frozenset()
    with contextlib.suppress(OSError):
        default_store.put(key, json.dumps(sorted(tokens)).encode())
    return tokens


def _is_noise_word(word: str, noise: frozenset[str]) -> bool:
    token = _noise_word(word)
    if not token:
        return False
    if token in noise:
        return True
    if len(token) < _NOISE_FUZZY_MIN_LEN:
        return False
    return any(SequenceMatcher(None, token, known).ratio() >= _NOISE_FUZZY_RATIO for known in noise)


def _strip_print_noise(text: str, noise: frozenset[str]) -> str:
    """Remove printed-form words from engine text, keeping the rest.

    Word-level subtraction handles lines where handwriting and print
    merged; words that merely resemble a noise token are only dropped
    at the fuzzy threshold so student text is not eaten.
    """
    if not noise or not text:
        return text
    kept_lines = []
    for line in text.splitlines():
        kept = [w for w in line.split() if not _is_noise_word(w, noise)]
        if kept:
            kept_lines.append(" ".join(kept))
    return "\n".join(kept_lines)


def _preview_crop_object_key(
    *,
    course_id: int,
    assignment_id: int,
    packet_id: int,
    packet_sha: str,
    revision: TemplateRevision,
    page: int,
    region: dict[str, Any],
    rotation: float,
    ink: str = "",
    anon: bool = False,
) -> str:
    """Content-addressed key for one preview crop PNG.

    The digest covers everything that determines the rendered bytes:
    the packet PDF checksum, the template revision (regions/settings
    are immutable per revision), the page, the region, the rotation,
    the processing pipeline pin, and — for enhanced variants — the ink
    pipeline pin so plain and ``ink=enhance`` crops never collide.
    ``anon`` marks the anonymous-grading blackout variant so redacted
    and readable crops never share a cache entry.
    """
    material = "|".join(
        [
            packet_sha,
            str(revision.pk),
            str(page),
            json.dumps(region, sort_keys=True, default=str),
            repr(rotation),
            revision.processing_version,
            # Scan→template alignment pipeline pin: aligned crops differ
            # from pre-alignment renders even for identical inputs, so
            # the key must version the estimator independently of the
            # template's processing_version.
            _ALIGN_PIPELINE_VERSION,
        ]
        + (["anon", _REDACT_PIPELINE_VERSION] if anon else [])
        + ([ink, _INK_PIPELINE_VERSION] if ink else [])
    )
    digest = hashlib.sha256(material.encode()).hexdigest()
    return f"packet-crops/{course_id}/{assignment_id}/{packet_id}/{digest[:32]}.png"


def _warm_preview_crop(
    *,
    packet: ExamPacket,
    revision: TemplateRevision,
    crop: dict[str, Any],
    rotation: float,
) -> None:
    """Store an already-rendered crop PNG under its preview cache key."""
    key = _preview_crop_object_key(
        course_id=packet.assignment.course_id,
        assignment_id=packet.assignment_id,
        packet_id=packet.pk,
        packet_sha=packet.sha256,
        revision=revision,
        page=int(crop["page"]),
        region=crop["region"],
        rotation=rotation,
    )
    default_store.put(key, crop["png"])


def packet_identity_crops(*, packet: ExamPacket, ink: str = "") -> list[dict[str, Any]]:
    """Identity-region crops for the verify UI, served from a render cache.

    Crop bytes are deterministic per (packet PDF, template revision,
    region, rotation, processing version), so each is rendered at most
    once into a content-addressed private object and read back
    afterwards. OCR runs warm the same keys, so suggested packets are
    usually already cached.

    ``ink="enhance"`` serves the student-ink enhanced variant instead:
    the same crops with handwriting tinted dark red. Enhanced bytes
    are cached under their own content-addressed keys (the key material
    carries the ink pipeline pin), so both variants coexist and the
    plain cache is never overwritten. When the sandbox cannot produce
    an enhanced crop (low alignment confidence, implausible mask) the
    plain bytes are served under the enhanced key — the ink pipeline
    version still busts the cache on any algorithm change.

    Under course anonymous grading every served crop is the blackout
    variant — a solid black image of the same size — cached under its
    own ``anon`` key material so readable and redacted crops never
    share an entry (ADR 0066).
    """
    revision = packet_current_revision(packet)
    if revision is None:
        return []
    rotation = float((revision.settings or {}).get("rotation_degrees", 0.0))
    regions = identity_regions(revision.regions)
    course_id = packet.assignment.course_id
    assignment_id = packet.assignment_id
    enhance = ink == "enhance"
    anon = anonymous_grading(packet.assignment.course)
    pdf_bytes: bytes | None = None
    template_pdf: bytes | None = None
    out: list[dict[str, Any]] = []
    for page_index in range(len(packet.page_map)):
        page_regions = [r for r in regions if int(r.get("page", -1)) == page_index]
        if not page_regions:
            continue
        keys = [
            _preview_crop_object_key(
                course_id=course_id,
                assignment_id=assignment_id,
                packet_id=packet.pk,
                packet_sha=packet.sha256,
                revision=revision,
                page=page_index,
                region=region,
                rotation=rotation,
                ink=ink,
                anon=anon,
            )
            for region in page_regions
        ]
        plain_keys = (
            [
                _preview_crop_object_key(
                    course_id=course_id,
                    assignment_id=assignment_id,
                    packet_id=packet.pk,
                    packet_sha=packet.sha256,
                    revision=revision,
                    page=page_index,
                    region=region,
                    rotation=rotation,
                    anon=anon,
                )
                for region in page_regions
            ]
            if enhance
            else keys
        )
        rendered: list[dict[str, Any]] | None = None
        for idx, (region, key) in enumerate(zip(page_regions, keys, strict=True)):
            if default_store.exists(key):
                png = default_store.open(key).read()
                kind = str(region.get("kind", "region"))
            else:
                if rendered is None:
                    if pdf_bytes is None:
                        pdf_bytes = default_store.open(packet.object_key).read()
                        template_pdf = default_store.open(revision.object_key).read()
                    rendered = extract_crops(
                        pdf_bytes,
                        page_index=page_index,
                        regions=page_regions,
                        rotation_degrees=rotation,
                        align_pdf=template_pdf,
                        align_page=page_index,
                        with_ink=enhance,
                        blackout=anon,
                    )
                item = rendered[idx]
                kind = item["kind"]
                ink_png = item.get("ink_png")
                # Warm the plain-variant cache too when it is missing —
                # the sandbox already produced those bytes.
                if enhance and not default_store.exists(plain_keys[idx]):
                    with contextlib.suppress(OSError):
                        default_store.put(plain_keys[idx], item["png"])
                png = ink_png if enhance and ink_png else item["png"]
                default_store.put(key, png)
            out.append({"kind": kind, "page": page_index, "rect": region.get("rect"), "png": png})
    return out


def ocr_match_packet(item: JobItem, job: Job) -> None:
    """OCR one candidate packet's identity crops and store the suggestion.

    Idempotent: reads are replaced wholesale inside the final
    transaction, so a redelivered item recomputes the same evidence.
    Confirmed packets are skipped — suggestions are only for
    unresolved candidates. OCR failure raises (item FAILED) and leaves
    prior reads and the manual matching path untouched.
    """
    try:
        packet_id = int(item.key)
    except (TypeError, ValueError):
        raise TemplateError("Unrecognized OCR item key.") from None
    packet = (
        ExamPacket.objects.select_related(
            "version__current_revision", "template__current_revision", "assignment__course"
        )
        .filter(pk=packet_id)
        .first()
    )
    if packet is None or packet.status != PacketStatus.CANDIDATE:
        return
    revision = packet_current_revision(packet)
    if revision is None:
        raise TemplateError("Template has no current revision.")
    crops = _extract_packet_crops(packet=packet, revision=revision)
    _ensure_not_cancelled(job)

    # Store crop PNGs and run the engine outside the DB transaction;
    # object puts are content-addressed and idempotent.
    course_id = packet.assignment.course_id
    assignment_id = packet.assignment_id
    stored: list[tuple[dict[str, Any], str, bytes]] = []
    rotation = float((revision.settings or {}).get("rotation_degrees", 0.0))
    for crop in crops:
        digest = hashlib.sha256(crop["png"]).hexdigest()
        object_key = _crop_object_key(course_id, assignment_id, packet.pk, digest)
        default_store.put(object_key, crop["png"])
        # Warm the verify-UI crop cache with the same rendered bytes —
        # except under anonymous grading, where served crops are blacked
        # out under their own keys and this readable entry would never
        # be read.
        if not anonymous_grading(packet.assignment.course):
            _warm_preview_crop(packet=packet, revision=revision, crop=crop, rotation=rotation)
        stored.append((crop, object_key, crop["png"]))
    # Printed form text (version labels, field labels) is not student
    # evidence: probe the blank template once per revision and subtract
    # its words from each read. Cached in the private store; a probe
    # failure degrades to unfiltered reads.
    noise_tokens = _template_noise_tokens(revision=revision)
    results = ocr.recognize_crops([png for _c, _k, png in stored])
    version = ocr.engine_version()
    _ensure_not_cancelled(job)

    with transaction.atomic():
        packet = ExamPacket.objects.select_for_update().get(pk=packet.pk)
        if packet.status != PacketStatus.CANDIDATE:
            return  # confirmed while OCR ran — discard evidence
        IdentityRead.objects.filter(packet=packet).delete()
        for (crop, object_key, _png), result in zip(stored, results, strict=True):
            error = result.get("error")
            raw_text = _strip_print_noise(str(result.get("text") or ""), noise_tokens)
            IdentityRead.objects.create(
                packet=packet,
                ordinal=crop["ordinal"],
                region=crop["region"],
                kind=crop["kind"],
                page=crop["page"],
                crop_object_key=object_key,
                template_revision=revision,
                raw_text=raw_text,
                normalized_text=(
                    ocr.normalize_id(raw_text)
                    if crop["kind"] == "id"
                    else ocr.normalize_name(raw_text)
                )[:500],
                confidence=result.get("confidence"),
                engine=ocr.ENGINE_NAME,
                engine_version=version,
                error=str(error)[:500] if error else "",
            )
        suggestion = matching.compute_packet_suggestion(packet=packet)
        enrollment_id = suggestion.get("enrollment_id")
        packet.suggested_enrollment = (
            Enrollment.objects.filter(pk=enrollment_id).first() if enrollment_id else None
        )
        packet.suggestion = suggestion
        packet.save(update_fields=["suggested_enrollment", "suggestion", "updated_at"])


register_job_kind(KIND_OCR_MATCH, ocr_match_packet, item_keys=_ocr_item_keys, queue="heavy")


def expected_batch_packet_count(batch: ScanBatch) -> int | None:
    """Complete packet count expected from the batch's effective layout.

    ``None`` means the pinned/effective layout cannot form complete
    packets (or no packet size is available), so failed-batch recovery
    accounting must treat the batch as unresolved rather than comparing
    against a misleading raw-page floor.
    """
    packet_size = batch.packet_size or 0
    if packet_size <= 0:
        revision = batch.split_revision or batch_current_revision(batch)
        packet_size = revision.page_count if revision else 0
    effective_count = len(batch.effective_page_order())
    if packet_size <= 0 or effective_count <= 0 or effective_count % packet_size != 0:
        return None
    return effective_count // packet_size


def unresolved_batch_blockers(*, assignment: Assignment) -> list[dict[str, Any]]:
    """Batches whose scans have not yet resolved into packets.

    Queued/processing batches have no packet rows yet, and a failed
    split can leave a partial packet set — both mean matches are still
    outstanding. Individual CANDIDATE packets are *not* blockers:
    unconfirmed matches are ignored for grading (PLAN.md §3).
    """
    blockers: list[dict[str, Any]] = []
    pending_batches = ScanBatch.objects.filter(
        template__assignment=assignment,
        status__in=(BatchStatus.QUEUED, BatchStatus.PROCESSING),
    ).order_by("pk")
    for batch in pending_batches:
        blockers.append(
            {
                "packet_id": None,
                "batch_id": batch.pk,
                "packet_index": None,
                "code": "batch_pending",
                "match_status": batch.status,
            }
        )
    # A failed split leaves its scans unresolved — packets are written
    # individually, so a mid-split failure can leave a partial set.
    # Block until the batch's packet count reaches the expected
    # effective-page/packet-size total (successful retry) or the batch
    # is otherwise resolved. Explicitly ignored pages are not expected
    # packets (ADR 0146); an invalid nonzero remainder always blocks.
    failed_batches = ScanBatch.objects.filter(
        template__assignment=assignment, status=BatchStatus.FAILED
    ).order_by("pk")
    for batch in failed_batches:
        expected = expected_batch_packet_count(batch)
        actual = batch.packets.count()
        if expected is not None and actual >= expected:
            continue
        blockers.append(
            {
                "packet_id": None,
                "batch_id": batch.pk,
                "packet_index": None,
                "code": "batch_failed",
                "match_status": batch.status,
            }
        )
    return blockers


# --- Ink-enhanced PDF warm cache -------------------------------------------
#
# The grading workspace's ink toggle fetches ``?ink=enhance`` on the
# packet file endpoint, which rasterizes every page through the render
# sandbox — seconds per page on a cold cache. ``exams.ink_warm`` renders
# that variant in the background right after packets are created (and
# after events that invalidate the cache: page-order rewrites and
# template revisions) so the toggle is a storage read instead.

KIND_INK_WARM = "exams.ink_warm"


def _packet_pdf_cache_key(*, packet: ExamPacket, revision_pk: int, variant: str) -> str:
    """Content-addressed key for a packet's rasterized PDF variant.

    Key material is exactly what determines the rendered bytes: packet
    PDF checksum, page count, the variant marker (``enhance``/``plain``),
    template revision (also the alignment reference), the align/ink
    pipeline pins, and the anonymous-grading flag — redacted and
    readable variants never share an entry. ``packet_enhanced_pdf``,
    ``packet_redacted_pdf``, and the warm resolver share this so the
    background pass can never drift from the endpoint's keys.
    """
    anon = anonymous_grading(packet.assignment.course)
    material = "|".join(
        [
            packet.sha256,
            str(len(packet.page_map)),
            variant,
            str(revision_pk),
            _ALIGN_PIPELINE_VERSION,
            _INK_PIPELINE_VERSION,
        ]
        + (["anon", _REDACT_PIPELINE_VERSION] if anon else [])
    )
    digest = hashlib.sha256(material.encode()).hexdigest()
    # ``packet-enhanced/`` is the historical prefix — keeping it for the
    # enhance variant preserves every existing non-anon cache entry.
    prefix = "packet-enhanced" if variant == "enhance" else "packet-redacted"
    return (
        f"{prefix}/{packet.assignment.course_id}/"
        f"{packet.assignment_id}/{packet.pk}/{digest[:32]}.pdf"
    )


def _packet_pdf_bytes(
    packet: ExamPacket, revision: TemplateRevision | None
) -> tuple[bytes | None, int]:
    """``(align_pdf, revision_pk)`` shared by the packet PDF variants."""
    align_pdf = None
    revision_pk = 0
    if revision is not None:
        revision_pk = revision.pk
        try:
            align_pdf = default_store.open(revision.object_key).read()
        except Exception:
            align_pdf = None
    return align_pdf, revision_pk


def _cached_packet_pdf(
    *,
    packet: ExamPacket,
    variant: str,
    pdf_bytes: bytes | None,
    enhance: bool,
    redact: list[dict[str, Any]],
) -> bytes:
    """Render + cache one rasterized packet-PDF variant (idempotent)."""
    revision = packet_current_revision(packet)
    align_pdf, revision_pk = _packet_pdf_bytes(packet, revision)
    key = _packet_pdf_cache_key(packet=packet, revision_pk=revision_pk, variant=variant)
    if default_store.exists(key):
        return default_store.open(key).read()
    if pdf_bytes is None:
        pdf_bytes = default_store.open(packet.object_key).read()
    data = render_enhanced_pdf(
        pdf_bytes,
        page_count=len(packet.page_map),
        align_pdf=align_pdf,
        enhance=enhance,
        redact=redact,
    )
    with contextlib.suppress(OSError):
        default_store.put(key, data)
    return data


def packet_enhanced_pdf(*, packet: ExamPacket, pdf_bytes: bytes | None = None) -> bytes:
    """Cached ``?ink=enhance`` PDF bytes for one packet.

    Single code path shared by ``ExamPacketFileView`` and the
    ``exams.ink_warm`` job so the warm pass writes exactly the cache
    entry the endpoint reads. ``pdf_bytes`` may carry an already-read
    packet PDF (the endpoint reads it first for its 404 semantics);
    ``None`` reads the packet's stored object here. Under anonymous
    grading the identity regions are blacked out (ADR 0066). Raises
    ``RenderError`` on render failure; already-cached keys are served
    without re-rendering, which makes re-runs idempotent.
    """
    revision = packet_current_revision(packet)
    anon = anonymous_grading(packet.assignment.course)
    return _cached_packet_pdf(
        packet=packet,
        variant="enhance",
        pdf_bytes=pdf_bytes,
        enhance=True,
        redact=_packet_redact_entries(packet, revision) if anon else [],
    )


def packet_redacted_pdf(*, packet: ExamPacket, pdf_bytes: bytes | None = None) -> bytes:
    """Cached plain (non-ink) packet PDF with identity regions redacted.

    Anonymous-grading substitute for the raw packet file: the original
    PDF cannot be served because its scan pixels contain the student's
    handwritten name/ID, so this variant is the aligned raster render
    — same geometry the ``?ink=enhance`` path produces — with opaque
    black boxes over every marked name/ID region (ADR 0066).
    """
    revision = packet_current_revision(packet)
    return _cached_packet_pdf(
        packet=packet,
        variant="plain",
        pdf_bytes=pdf_bytes,
        enhance=False,
        redact=_packet_redact_entries(packet, revision),
    )


def _packets_needing_ink_warm(course: Any, *, assignment: Assignment | None = None) -> list[int]:
    """Packet IDs whose rasterized PDF cache entries are missing.

    Only packets under a template with a current revision qualify:
    enhancement aligns each scan page to the template PDF, and without
    a revision ``align_pdf`` is ``None`` so the sandbox's ``_enhance_ink``
    returns ``None`` for every page — the "enhanced" PDF would be a
    plain raster re-encode carrying no student-ink signal, so warming
    it is pointless. (Packets cannot exist without a revision in
    practice — batches refuse to split without one — so this guard is
    defensive.) Under anonymous grading the plain packet-file variant
    is itself a cached raster render (``packet_redacted_pdf``), so a
    packet is pending until BOTH variants are warm.
    """
    anon = anonymous_grading(course)
    qs = ExamPacket.objects.filter(assignment__course=course).select_related(
        "version__current_revision",
        "template__current_revision",
        "assignment__course",
    )
    if assignment is not None:
        qs = qs.filter(assignment=assignment)
    pending: list[int] = []
    for packet in qs:
        revision = packet_current_revision(packet)
        if revision is None:
            continue
        if not default_store.exists(
            _packet_pdf_cache_key(packet=packet, revision_pk=revision.pk, variant="enhance")
        ) or (
            anon
            and not default_store.exists(
                _packet_pdf_cache_key(packet=packet, revision_pk=revision.pk, variant="plain")
            )
        ):
            pending.append(packet.pk)
    return pending


def _ink_warm_item_keys(course: Any, lms_connection: Any) -> list[str]:
    """One job item per packet missing its enhanced-PDF cache entry."""
    if course is None:
        return []
    return [str(pk) for pk in _packets_needing_ink_warm(course)]


def enqueue_ink_warm(assignment: Assignment, *, actor: Any) -> tuple[Job, bool]:
    """Ensure an ink-warm job covers this assignment's unwarmed packets.

    Mirrors ``enqueue_ocr``: ``create_job`` dedups on kind+course (one
    active warm job per course) and ``_ensure_keyed_item`` covers
    packets created after an already-active job's resolver ran — e.g. a
    second batch splitting while the first is still warming.
    Returns ``(job, created)``.
    """
    course = assignment.course
    for _attempt in range(2):
        with transaction.atomic():
            job, created = create_job(kind=KIND_INK_WARM, actor=actor, course=course)
            locked = Job.objects.select_for_update().get(pk=job.pk)
            if locked.status in Job.ACTIVE_STATUSES:
                for packet_id in _packets_needing_ink_warm(course, assignment=assignment):
                    _ensure_keyed_item(locked, str(packet_id))
                return locked, created
    return job, created


def warm_packet_ink_pdf(item: JobItem, job: Job) -> None:
    """Render + cache one packet's ink-enhanced PDF (idempotent).

    Shares ``packet_enhanced_pdf`` with the ``?ink=enhance`` endpoint,
    so warming writes exactly the cache entry the grading workspace's
    ink toggle reads. Packets that vanished or lost their template
    revision are skipped; an already-cached key is served without
    re-render; a ``RenderError`` fails only this item — the worker
    records it and continues with the rest of the job.
    """
    try:
        packet_id = int(item.key)
    except (TypeError, ValueError):
        raise TemplateError("Unrecognized ink-warm item key.") from None
    packet = (
        ExamPacket.objects.select_related(
            "version__current_revision", "template__current_revision", "assignment__course"
        )
        .filter(pk=packet_id)
        .first()
    )
    if packet is None or packet_current_revision(packet) is None:
        return
    _ensure_not_cancelled(job)
    packet_enhanced_pdf(packet=packet)
    if anonymous_grading(packet.assignment.course):
        # The plain packet-file endpoint serves the redacted raster
        # variant under anonymous grading — warm it alongside.
        packet_redacted_pdf(packet=packet)


register_job_kind(KIND_INK_WARM, warm_packet_ink_pdf, item_keys=_ink_warm_item_keys, queue="heavy")


# --- Page-render warm cache ---------------------------------------------------
#
# Page thumbnails — the batch page-order strip and the packet card
# renders — rasterize through the same render sandbox as the enhanced
# PDF (~0.2-0.8s per page cold, one sandboxed subprocess each). The
# ``exams.page_warm`` job pre-renders both ink variants in the
# background after the same triggers as ``exams.ink_warm`` (batch split,
# page-order rewrites, template revisions) so first view is a storage
# read instead of a render storm.
#
# Both ``""`` (plain) and ``"enhance"`` variants are warmed: measured
# sandbox cost is ~0.4s plain vs ~0.8s aligned-enhance per page (about
# 2x plain), and the UI exposes the ink toggle on both surfaces. The enhance
# variant is only warmed when the template has a current revision —
# without one there is no alignment reference and the "enhanced" render
# carries no student-ink signal (same rationale as ``ink_warm``); plain
# renders need no revision (packet pages simply render unaligned).
#
# The cache-key computation and produce arguments live here in
# ``cached_*_page_png`` — the render API views call the same helpers —
# so the warm pass can never drift from what the endpoints read/write,
# the same discipline as ``packet_enhanced_pdf``.

KIND_PAGE_WARM = "exams.page_warm"


class _Unset:
    """Marks "caller did not preload" vs an explicit ``None``."""


_UNSET = _Unset()


def _cached_bytes(key: str, produce: Callable[[], bytes]) -> bytes:
    """Content-addressed private PNG cache: read, else render+store."""
    if default_store.exists(key):
        return default_store.open(key).read()
    data = produce()
    with contextlib.suppress(OSError):
        default_store.put(key, data)
    return data


def _render_cache_key(prefix: str, material: list[str], suffix: str = ".png") -> str:
    digest = hashlib.sha256("|".join(material).encode()).hexdigest()
    return f"{prefix}/{digest[:32]}{suffix}"


def _revision_pdf_bytes(revision: TemplateRevision | None) -> bytes | None:
    """Template PDF bytes for page alignment; ``None`` when unreadable."""
    if revision is None:
        return None
    try:
        return default_store.open(revision.object_key).read()
    except Exception:
        return None


def _packet_page_key(*, packet: ExamPacket, page: int, ink: str) -> str:
    """Content-addressed key for one packet page render (plain/enhance).

    Key material is exactly what determines the rendered bytes: packet
    PDF checksum, page index, ink variant, template revision (packet
    pages always align to it when present), the align/ink pipeline
    pins, and — under anonymous grading — the redaction marker so
    blacked-out and readable renders never share an entry. Identical
    to what ``PacketPageRenderView`` has always keyed on, now shared
    so warm and serve cannot drift.
    """
    revision = packet_current_revision(packet)
    anon = anonymous_grading(packet.assignment.course)
    return _render_cache_key(
        f"packet-pages/{packet.assignment.course_id}/{packet.assignment_id}/{packet.pk}",
        [
            packet.sha256,
            str(page),
            ink or "plain",
            str(revision.pk) if revision is not None else "-",
            _ALIGN_PIPELINE_VERSION,
            _INK_PIPELINE_VERSION if ink else "-",
        ]
        + (["anon", _REDACT_PIPELINE_VERSION] if anon else []),
    )


def _batch_page_align(
    batch: ScanBatch, page: int, ink: str, *, anon: bool = False
) -> tuple[int, int, bool]:
    """``(revision_pk, align_page, align_needed)`` for a batch page render.

    Mirrors the endpoint's enhanced-variant logic: the batch's raw scan
    pages map through ``effective_page_order`` to a template page
    (position % packet size) so the ink mask aligns to the right printed
    form. Plain renders never align — except under anonymous grading,
    where identity redaction rects are template-space and alignment is
    required for the black boxes to land on the marked regions. Without
    a revision there is no alignment reference at all.
    """
    if not ink and not anon:
        return 0, 0, False
    revision = batch_current_revision(batch)
    if revision is None:
        return 0, 0, False
    order = batch.effective_page_order()
    packet_size = batch.packet_size or revision.page_count
    if not packet_size or page not in order:
        return revision.pk, 0, False
    return revision.pk, order.index(page) % packet_size, True


def _batch_page_key(*, batch: ScanBatch, page: int, ink: str) -> str:
    """Content-addressed key for one batch page render (plain/enhance).

    Key material matches ``ScanBatchPageRenderView``: batch checksum,
    page index, ink variant, revision pk, mapped align page, the
    batch's ``page_order_version`` (enhance — and anonymous renders,
    which also align), and the pipeline pins plus the anon marker.
    """
    anon = anonymous_grading(batch.template.assignment.course)
    revision_pk, align_page, _needed = _batch_page_align(batch, page, ink, anon=anon)
    return _render_cache_key(
        f"batch-pages/{batch.template.assignment.course_id}/"
        f"{batch.template.assignment_id}/{batch.pk}",
        [
            batch.sha256,
            str(page),
            ink or "plain",
            str(revision_pk),
            str(align_page),
            str(batch.page_order_version) if ink or anon else "-",
            _ALIGN_PIPELINE_VERSION,
            _INK_PIPELINE_VERSION if ink else "-",
        ]
        + (["anon", _REDACT_PIPELINE_VERSION] if anon else []),
    )


def cached_packet_page_png(
    *,
    packet: ExamPacket,
    page: int,
    ink: str = "",
    pdf_bytes: bytes | None = None,
    align_pdf: bytes | _Unset | None = _UNSET,
) -> bytes:
    """Cached render of one packet page — shared by endpoint and warm job.

    ``pdf_bytes``/``align_pdf`` let batch callers (the warm loop, the
    view's 404 pre-check) supply already-read objects instead of
    re-reading storage per page; ``_UNSET`` resolves the template
    revision PDF here. Raises ``RenderError`` on render failure and
    propagates storage errors for a missing packet PDF; already-cached
    keys are served without re-rendering.
    """
    revision = packet_current_revision(packet)
    if pdf_bytes is None:
        pdf_bytes = default_store.open(packet.object_key).read()
    resolved_align_pdf = (
        _revision_pdf_bytes(revision) if isinstance(align_pdf, _Unset) else align_pdf
    )
    anon = anonymous_grading(packet.assignment.course)
    redact = None
    if anon:
        if revision is None:
            # Anonymous but no current revision — no trustworthy marked
            # regions, so the page cannot be proven safe. Fail closed
            # with a full-page blackout rather than risk readable
            # identity pixels.
            redact = [[0.0, 0.0, 1.0, 1.0]]
        else:
            redact = _redact_rects_for_page(revision.regions, page)
    key = _packet_page_key(packet=packet, page=page, ink=ink)
    return _cached_bytes(
        key,
        lambda: render_page_png(
            pdf_bytes,
            page,
            align_pdf=resolved_align_pdf,
            align_page=page,
            ink=ink or None,
            redact=redact,
        ),
    )


def cached_batch_page_png(
    *,
    batch: ScanBatch,
    page: int,
    ink: str = "",
    pdf_bytes: bytes | None = None,
    align_pdf: bytes | _Unset | None = _UNSET,
) -> bytes:
    """Cached render of one batch scan page — shared by endpoint and warm.

    Same contract as ``cached_packet_page_png``; ``align_pdf`` is only
    consulted for the enhanced variant when the page maps onto a
    template page — and for anonymous renders, which align even without
    ink so identity redaction rects land in template space.
    """
    if pdf_bytes is None:
        pdf_bytes = default_store.open(batch.object_key).read()
    anon = anonymous_grading(batch.template.assignment.course)
    revision = batch_current_revision(batch)
    _revision_pk, align_page, align_needed = _batch_page_align(batch, page, ink, anon=anon)
    resolved_align_pdf = None
    if align_needed:
        resolved_align_pdf = (
            _revision_pdf_bytes(revision) if isinstance(align_pdf, _Unset) else align_pdf
        )
    redact = None
    if anon:
        if revision is None:
            # No current revision → no trustworthy marked regions;
            # fail closed with a full-page blackout.
            redact = [[0.0, 0.0, 1.0, 1.0]]
        elif align_needed:
            # Mapped template page: redact its identity regions (``None``
            # when it has none — nothing marked to hide).
            redact = _redact_rects_for_page(revision.regions, align_page)
        else:
            # Anonymous but the page cannot be mapped onto a template
            # page (defensive: bad page order / missing packet size) —
            # fail closed with a full-page blackout rather than risk
            # serving readable identity pixels.
            redact = [[0.0, 0.0, 1.0, 1.0]]
    key = _batch_page_key(batch=batch, page=page, ink=ink)
    return _cached_bytes(
        key,
        lambda: render_page_png(
            pdf_bytes,
            page,
            align_pdf=resolved_align_pdf,
            align_page=align_page,
            ink=ink or None,
            redact=redact,
        ),
    )


def _page_warm_variants(*, has_revision: bool) -> tuple[str, ...]:
    """Ink variants the warm pass produces — must match the worker."""
    return ("", "enhance") if has_revision else ("",)


def _packet_needs_page_warm(packet: ExamPacket) -> bool:
    """True when any of the packet's page-render cache entries is missing."""
    has_revision = packet_current_revision(packet) is not None
    return any(
        not default_store.exists(_packet_page_key(packet=packet, page=page, ink=ink))
        for page in range(len(packet.page_map))
        for ink in _page_warm_variants(has_revision=has_revision)
    )


def _batch_needs_page_warm(batch: ScanBatch) -> bool:
    """True when any of the batch's page-render cache entries is missing."""
    has_revision = batch_current_revision(batch) is not None
    return any(
        not default_store.exists(_batch_page_key(batch=batch, page=page, ink=ink))
        for page in range(batch.page_count)
        for ink in _page_warm_variants(has_revision=has_revision)
    )


def _missing_page_warm_keys(course: Any, *, assignment: Assignment | None = None) -> list[str]:
    """Job item keys (``batch:{pk}``/``packet:{pk}``) with unwarmed pages."""
    batch_qs = ScanBatch.objects.filter(
        template__assignment__course=course, version_hold=False
    ).select_related(
        "version__current_revision",
        "template__current_revision",
        "template__assignment__course",
    )
    packet_qs = ExamPacket.objects.filter(assignment__course=course).select_related(
        "version__current_revision",
        "template__current_revision",
        "template__assignment__course",
        "assignment__course",
    )
    if assignment is not None:
        batch_qs = batch_qs.filter(template__assignment=assignment)
        packet_qs = packet_qs.filter(assignment=assignment)
    keys: list[str] = []
    for batch in batch_qs:
        if _batch_needs_page_warm(batch):
            keys.append(f"batch:{batch.pk}")
    for packet in packet_qs:
        if _packet_needs_page_warm(packet):
            keys.append(f"packet:{packet.pk}")
    return keys


def _page_warm_item_keys(course: Any, lms_connection: Any) -> list[str]:
    """One job item per batch/packet missing page-render cache entries."""
    if course is None:
        return []
    return _missing_page_warm_keys(course)


def enqueue_page_warm(assignment: Assignment, *, actor: Any) -> tuple[Job, bool]:
    """Ensure a page-warm job covers this assignment's unwarmed pages.

    Mirrors ``enqueue_ink_warm``: ``create_job`` dedups on kind+course
    and ``_ensure_keyed_item`` covers scans created after an
    already-active job's resolver ran. Returns ``(job, created)``.
    """
    course = assignment.course
    for _attempt in range(2):
        with transaction.atomic():
            job, created = create_job(kind=KIND_PAGE_WARM, actor=actor, course=course)
            locked = Job.objects.select_for_update().get(pk=job.pk)
            if locked.status in Job.ACTIVE_STATUSES:
                for key in _missing_page_warm_keys(course, assignment=assignment):
                    _ensure_keyed_item(locked, key)
                return locked, created
    return job, created


def warm_scan_pages(item: JobItem, job: Job) -> None:
    """Render + cache one batch's or packet's page thumbnails (idempotent).

    Item keys are ``batch:{pk}`` or ``packet:{pk}``; each covers every
    page in both ink variants through the same ``cached_*_page_png``
    helpers the render endpoints use, so warming writes exactly the
    entries the UI reads. Source PDFs and the alignment reference are
    read once per item. Missing objects are skipped; a ``RenderError``
    or storage failure fails only this item — the worker records it and
    continues with the rest of the job.
    """
    kind, _sep, raw_pk = item.key.partition(":")
    try:
        pk = int(raw_pk)
    except ValueError:
        raise TemplateError("Unrecognized page-warm item key.") from None
    _ensure_not_cancelled(job)
    if kind == "batch":
        batch = (
            ScanBatch.objects.select_related(
                "version__current_revision",
                "template__current_revision",
                "template__assignment__course",
            )
            .filter(pk=pk)
            .first()
        )
        if batch is None:
            return
        pdf_bytes = default_store.open(batch.object_key).read()
        revision = batch_current_revision(batch)
        align_pdf = _revision_pdf_bytes(revision)
        for page in range(batch.page_count):
            _ensure_not_cancelled(job)
            # align_pdf is passed even for the plain variant: anonymous
            # renders align too, and _UNSET would re-read the template
            # PDF from storage once per page.
            cached_batch_page_png(
                batch=batch, page=page, ink="", pdf_bytes=pdf_bytes, align_pdf=align_pdf
            )
            if revision is not None:
                cached_batch_page_png(
                    batch=batch,
                    page=page,
                    ink="enhance",
                    pdf_bytes=pdf_bytes,
                    align_pdf=align_pdf,
                )
        return
    if kind == "packet":
        packet = (
            ExamPacket.objects.select_related(
                "version__current_revision",
                "batch__version__current_revision",
                "template__current_revision",
                "template__assignment__course",
                "assignment__course",
            )
            .filter(pk=pk)
            .first()
        )
        if packet is None:
            return
        pdf_bytes = default_store.open(packet.object_key).read()
        revision = packet_current_revision(packet)
        align_pdf = _revision_pdf_bytes(revision)
        for page in range(len(packet.page_map)):
            _ensure_not_cancelled(job)
            cached_packet_page_png(
                packet=packet, page=page, ink="", pdf_bytes=pdf_bytes, align_pdf=align_pdf
            )
            if revision is not None:
                cached_packet_page_png(
                    packet=packet,
                    page=page,
                    ink="enhance",
                    pdf_bytes=pdf_bytes,
                    align_pdf=align_pdf,
                )
        return
    raise TemplateError("Unrecognized page-warm item key.")


register_job_kind(KIND_PAGE_WARM, warm_scan_pages, item_keys=_page_warm_item_keys, queue="heavy")


def _remap_regions(
    regions: Any, id_map: dict[int, int], leaf_ids: set[int]
) -> list[dict[str, Any]]:
    """Rewrite question-region references onto copied question IDs.

    Question regions pointing at a question that was not copied — or
    that is no longer a leaf on the target — are dropped rather than
    left pointing at another assignment's outline or failing
    validation.
    """
    out: list[dict[str, Any]] = []
    for region in regions or []:
        if not isinstance(region, dict):
            continue
        remapped = dict(region)
        if remapped.get("kind") == RegionKind.QUESTION.value:
            try:
                new_id = id_map.get(int(str(remapped.get("question_id"))))
            except (TypeError, ValueError):
                new_id = None
            if new_id is None or new_id not in leaf_ids:
                continue
            remapped["question_id"] = new_id
        out.append(remapped)
    return out


@transaction.atomic
def duplicate_exam(
    *, source_assignment: Assignment, target_assignment: Assignment, actor: Any
) -> dict[str, Any]:
    """Copy an exam's outline and template setup onto a fresh assignment.

    Duplicates the question outline (including leaf rubrics) and, when
    the source has an uploaded-scan template, every version's current
    revision — region ``question_id`` references and
    ``applicable_questions`` remapped onto the copied outline, and the
    template PDF re-stored under the target assignment. Only current
    setup is copied: no outline publications, configuration revisions,
    scan batches, packets, matches, or grading state. The copy is
    always an unpublished draft.

    Returns a small summary for the API response.
    """
    from apps.assignments import services as outline_services
    from apps.assignments.models import OutlinePublication
    from apps.grading.models import GradingResult

    if source_assignment.pk == target_assignment.pk:
        raise exceptions.ValidationError(
            {"source_assignment_id": "Choose a different source exam."}
        )
    source_template = template_for_assignment(source_assignment)
    if (
        not Question.objects.filter(assignment=source_assignment).exists()
        and source_template is None
    ):
        raise exceptions.ValidationError(
            {"source_assignment_id": "Source assignment has no exam outline or template."}
        )
    if (
        Question.objects.filter(assignment=target_assignment).exists()
        or hasattr(target_assignment, "exam_template")
        or hasattr(target_assignment, "pdf_assignment")
        or hasattr(target_assignment, "quiz")
        or OutlinePublication.objects.filter(assignment=target_assignment).exists()
        or GradingResult.objects.filter(version__submission__assignment=target_assignment).exists()
    ):
        raise ConflictError("Target assignment is already set up as an exam.")
    # Cross-course copies are allowed; only the target course's roster
    # gate applies (same rule as creating a template).
    require_roster_synced(target_assignment.course)

    id_map = outline_services.duplicate_outline(
        source_assignment=source_assignment, target_assignment=target_assignment
    )
    # The assignment row locks taken by duplicate_outline are still held
    # (this transaction has not committed), so re-check the remaining
    # target-clean conditions now — a template/publication created
    # concurrently would otherwise surface as an IntegrityError.
    if (
        ExamTemplate.objects.filter(assignment=target_assignment).exists()
        or hasattr(target_assignment, "pdf_assignment")
        or hasattr(target_assignment, "quiz")
        or OutlinePublication.objects.filter(assignment=target_assignment).exists()
        or GradingResult.objects.filter(version__submission__assignment=target_assignment).exists()
    ):
        raise ConflictError("Target assignment is already set up as an exam.")
    leaf_ids = set(_leaf_question_ids(target_assignment))

    template_copied = False
    versions_copied = 0
    if source_template is not None:
        template = ExamTemplate.objects.create(assignment=target_assignment, created_by=actor)
        source_versions = list(
            source_template.versions.select_related("current_revision").order_by("position", "id")
        )
        for src_version in source_versions:
            applicable: list[int] = []
            for raw_q in src_version.applicable_questions or []:
                try:
                    qid = int(raw_q)
                except (TypeError, ValueError):
                    continue
                if qid in id_map:
                    applicable.append(id_map[qid])
            version = TemplateVersion.objects.create(
                template=template,
                label=src_version.label,
                position=src_version.position,
                marker_texts=list(src_version.marker_texts or []),
                applicable_questions=applicable,
                created_by=actor,
            )
            src_rev = src_version.current_revision
            if src_rev is not None:
                pdf_bytes = default_store.open(src_rev.object_key).read()
                regions = _validate_regions(
                    _remap_regions(src_rev.regions, id_map, leaf_ids),
                    src_rev.page_count,
                    target_assignment,
                )
                object_key, digest = _store_pdf(
                    target_assignment.course_id, target_assignment.pk, pdf_bytes
                )
                rev = TemplateRevision.objects.create(
                    template=template,
                    version=version,
                    revision=1,
                    object_key=object_key,
                    sha256=digest,
                    page_count=src_rev.page_count,
                    page_dimensions=src_rev.page_dimensions,
                    regions=regions,
                    settings=dict(src_rev.settings or {}),
                    processing_version=src_rev.processing_version,
                    created_by=actor,
                )
                version.current_revision = rev
                version.save(update_fields=["current_revision", "updated_at"])
            versions_copied += 1
        _sync_template_current_revision(template)
        Assignment.objects.filter(pk=target_assignment.pk).update(ingestion_mode="uploaded_scans")
        target_assignment.ingestion_mode = "uploaded_scans"
        template_copied = True

    return {
        "assignment_id": target_assignment.pk,
        "questions": len(id_map),
        "template_copied": template_copied,
        "versions": versions_copied,
    }
