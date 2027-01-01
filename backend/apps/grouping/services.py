"""Similar-answer grouping pipeline (P12-01, PLAN.md Phase 12).

Scope: uploaded-scan exams only. One ``AnswerGroupRun`` analyzes a
single leaf question across every answer in the run's universe — the
active acknowledged ``SubmissionVersion`` of each non-excluded
submission, exactly the version grading would read. Each answer is
processed by one JobItem on the ``heavy`` queue: answer-crop extraction
from the confirmed packet page (single-region rule enforced),
blank assessment, local recognition, conservative comparison, and
exactly-once accounting across the six contract states. Answer items are
independent, so the kind opts into bounded intra-job parallelism (ADR
0149); exactly-once accounting remains serialized by the run row lock.

Identity crops are never accessed — only the marked question region of
confirmed packets is read. Recognized text is data: it is never
executed, and equivalence comes only from ``compare.py``'s canonical
keys (no fuzzy similarity, no transitive merging).
"""

import contextlib
import hashlib
import json
import logging
from collections.abc import Callable, Sequence
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone
from rest_framework import exceptions

from apps.assignments.models import Question
from apps.courses.models import CourseMember
from apps.exams import ocr
from apps.exams import services as exam_services
from apps.exams.models import (
    ExamPacket,
    PacketStatus,
    RegionKind,
    TemplateRevision,
)
from apps.exams.render import DEFAULT_DPI, extract_crops
from apps.grading import services as grading_services
from apps.grading.models import GradingResult
from apps.grading.services import active_version
from apps.grouping import compare, marks, marks_core, option_labels
from apps.grouping.models import (
    AnswerGroup,
    AnswerGroupEdit,
    AnswerGroupEditAction,
    AnswerGroupMember,
    AnswerGroupRun,
    AnswerKind,
    AnswerQuestionConfig,
    AnswerRecognition,
    AnswerStatus,
    CasePolicy,
    GroupOrigin,
    RunStatus,
)
from apps.jobs.models import Job, JobItem
from apps.jobs.registry import register_job_kind
from apps.jobs.services import create_job, request_cancel
from apps.jobs.tasks import JobAborted
from apps.lms.models import (
    Assignment,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)
from apps.pdfassignments.models import (
    PdfAssignment,
    PdfTemplate,
    PdfTemplateRevision,
    SubmissionFormat,
)
from apps.storage import default_store
from config.exceptions import ConflictError

logger = logging.getLogger(__name__)

KIND_GROUPING_RUN = "grouping.answer_run"

# Pipeline pin recorded on every run (recognizer/processing versions,
# contract §5). Bump when crop extraction, blank assessment, noise
# subtraction, mark measurement, or comparison semantics change.
# v2: multiple-choice answers resolve via configured option mark-regions
# (ADR 0050) instead of OCR option-set resolution.
# v3: short-answer recognition uses the student-ink-masked crop in
# recognition-only mode (ADR 0052) instead of the plain crop +
# detect/classify/recognize pipeline.
# v4: short-answer comparison keys derive from the stated result after
# a trailing "=" (ADR 0056) so "work = answer" reads group with plain
# answers of the same value.
GROUPING_PIPELINE_VERSION = "grouping-v4"

# Pipeline versions that recognize short answers from masked
# recognition-only crops. Runs pinned to older versions keep the
# plain-crop full-pipeline behavior their pin records.
_MASKED_LINE_VERSIONS = frozenset({"grouping-v3", "grouping-v4"})

# Pipeline versions that key short answers on the stated post-"="
# result when it parses as math.
_STATED_ANSWER_VERSIONS = frozenset({"grouping-v4"})

# Cache-key version for the per-region print-noise probe.
_ANSWER_NOISE_PROBE_VERSION = "answer-noise-v1"
# Printed-form bleed margin around the marked answer region, matching
# the identity probe's geometry.
_NOISE_MARGIN = exam_services._NOISE_MARGIN
_NOISE_WORD_RE = exam_services._NOISE_WORD_RE

# Roles permitted to run/view/edit grouping (contract §6): instructors
# and course TAs. Students and non-members have no access.
ANALYSIS_ROLES = (CourseMember.Role.INSTRUCTOR, CourseMember.Role.TA)


class GroupingError(exceptions.APIException):
    status_code = 400
    default_detail = "Invalid answer-grouping request."
    default_code = "grouping_error"


def _ensure_not_cancelled(job: Job) -> None:
    if Job.objects.filter(pk=job.pk, status=Job.Status.CANCELLED).exists():
        raise JobAborted()


def analysis_membership(course: Any, user: Any) -> CourseMember | None:
    """The user's course membership when it grants grouping access.

    Instructors and TAs may run analyses and edit groups (contract §6);
    everyone else — including learners — gets None so API layers can
    answer 404/403 per their conventions.
    """
    from apps.courses import services as course_services

    membership = course_services.membership_for(user, course)
    if membership is None or membership.role not in ANALYSIS_ROLES:
        return None
    return membership


# --- Eligibility ------------------------------------------------------------


def eligible_versions(*, assignment: Assignment) -> list[SubmissionVersion]:
    """The run's answer universe: active acknowledged versions.

    One answer per non-excluded submission — the same version grading
    reads (``grading.services.active_version``). Versions awaiting
    acknowledgment, superseded versions, missing submissions, and
    excluded submissions are not answers and are accounted by the
    existing submission states, not by grouping statuses.
    """
    fixed_pdf = _fixed_pdf_profile(assignment)
    if assignment.ingestion_mode != "uploaded_scans" and fixed_pdf is None:
        return []
    submissions = Submission.objects.filter(assignment=assignment).exclude(
        state__in=(Submission.State.MISSING, Submission.State.EXCLUDED)
    )
    versions: list[SubmissionVersion] = []
    for submission in submissions:
        version = active_version(submission)
        # Excused attempts carry no gradable answer (same exclusion as
        # ``grading.services._version_ineligibility``).
        if version is None or version.excused:
            continue
        # ADR 0120: fixed-length PDF answers are the student-upload
        # versions themselves; every other kind keeps its packet rule.
        if fixed_pdf is not None and (
            version.source_type != SubmissionVersion.SourceType.STUDENT_UPLOAD
        ):
            continue
        versions.append(version)
    return versions


def _fixed_pdf_profile(assignment: Assignment) -> PdfAssignment | None:
    """The fixed-length PDF profile making ``assignment`` groupable."""
    if assignment.ingestion_mode != "student_uploads":
        return None
    return PdfAssignment.objects.filter(
        assignment=assignment, submission_format=SubmissionFormat.FIXED
    ).first()


def _question_applicable_to_version(version: SubmissionVersion, question_id: int) -> bool:
    """Whether ``question_id`` is administered on the packet's exam
    version (ADR 0058). Packet-less and unversioned packets apply every
    question; an explicit applicable set excludes the rest from the
    run universe entirely — they were never administered."""
    packet = version.exam_packet
    if packet is None:
        return True
    template_version = exam_services.packet_version(packet)
    if template_version is None:
        return True
    return question_id in {int(q) for q in (template_version.applicable_questions or [])}


def _run_versions(*, assignment: Assignment, question_id: int) -> list[SubmissionVersion]:
    """Eligible answers for one run: universe minus inapplicable pairs."""
    return [
        v
        for v in eligible_versions(assignment=assignment)
        if _question_applicable_to_version(v, question_id)
    ]


def _version_region_pins(template: Any, question_id: int) -> dict[str, Any]:
    """Per-version region pins for a run (ADR 0058).

    Maps ``str(template_version_id)`` to the pinned revision id and
    resolved question region (or the unsupported reason) so each
    packet's answer resolves against its own exam version's layout.
    """
    pins: dict[str, Any] = {}
    if template is None:
        return pins
    for tv in template.versions.select_related("current_revision"):
        revision = tv.current_revision
        region, region_error = _region_for_question(revision, question_id)
        pins[str(tv.pk)] = {
            "revision_id": revision.pk if revision is not None else None,
            "region": region,
            "region_error": region_error,
            "processing_version": revision.processing_version if revision else "",
        }
    return pins


def _pdf_version_region_pins(versions: list[SubmissionVersion], question_id: int) -> dict[str, Any]:
    """Per-version region pins for fixed-length PDF answers (ADR 0120).

    Same shape as ``_version_region_pins`` but keyed by the template
    revision id pinned on each ``SubmissionVersion`` at intake — the
    student's PDF *is* the answer document, so there is no exam-version
    indirection. Versions without a pin (pre-pin data) fall back to the
    run's single-revision keys at evaluation time.
    """
    pins: dict[str, Any] = {}
    revision_ids = {v.template_revision_id for v in versions if v.template_revision_id is not None}
    revisions = {r.pk: r for r in PdfTemplateRevision.objects.filter(pk__in=revision_ids)}
    for revision_id, revision in revisions.items():
        region, region_error = _region_for_question(revision, question_id)
        pins[str(revision_id)] = {
            "revision_id": revision.pk,
            "region": region,
            "region_error": region_error,
            "processing_version": revision.processing_version,
        }
    return pins


def leaf_question(assignment: Assignment, question: Question) -> Question:
    leaf = (
        Question.objects.filter(assignment=assignment, pk=question.pk)
        .exclude(children__isnull=False)
        .first()
    )
    if leaf is None:
        raise exceptions.NotFound("Question not found on this assignment.")
    return leaf


def _region_for_question(
    revision: TemplateRevision | PdfTemplateRevision | None, question_id: int
) -> tuple[dict[str, Any] | None, str]:
    """The single marked question region, or the unsupported reason.

    The single-region rule (contract §1): zero or multiple marked
    regions for the question means every answer is ``unsupported`` —
    recorded, never guessed.
    """
    if revision is None:
        return None, "no_template_revision"
    regions = [
        r
        for r in (revision.regions or [])
        if r.get("kind") == RegionKind.QUESTION.value
        and int(r.get("question_id") or -1) == question_id
    ]
    if not regions:
        return None, "no_marked_region"
    if len(regions) > 1:
        return None, "multiple_marked_regions"
    return regions[0], ""


def _config_snapshot(config: AnswerQuestionConfig | None) -> dict[str, Any]:
    """The pinned configuration values a run depends on."""
    if config is None:
        return {
            "answer_kind": AnswerKind.SHORT_ANSWER,
            "options": [],
            "option_regions": [],
            "allow_multiple": False,
            "case_policy": CasePolicy.FOLD,
            "recognizer": "rapidocr",
            "config_revision": 0,
        }
    return {
        "answer_kind": config.answer_kind,
        "options": list(config.options or []),
        "option_regions": list(config.option_regions or []),
        "allow_multiple": bool(config.allow_multiple),
        "case_policy": config.case_policy,
        "recognizer": config.recognizer,
        "config_revision": config.revision,
    }


def _version_checksum(
    version: SubmissionVersion,
    packet: ExamPacket | None,
    *,
    file_sha256: str | None = None,
) -> str:
    """Pin identifying the exact submission version + content read.

    Exam answers pin the packet's sha256; fixed-length PDF answers
    (ADR 0120) have no packet, so the submission file's sha256 stands
    in as the content pin.
    """
    material = "|".join(
        [
            str(version.pk),
            str(version.attempt),
            "1" if version.superseded else "0",
            packet.sha256 if packet is not None else (file_sha256 or "-"),
        ]
    )
    return hashlib.sha256(material.encode()).hexdigest()


# --- Run creation ------------------------------------------------------------


@transaction.atomic
def create_run(*, assignment: Assignment, question: Question, actor: Any) -> AnswerGroupRun:
    """Create a pinned analysis run for (assignment, leaf question).

    Uploaded-scan ingestion and fixed-length PDF assignments are
    supported (ADR 0120) — every other kind has no answer universe and
    is rejected rather than approximated.
    """
    fixed_pdf = _fixed_pdf_profile(assignment)
    if assignment.ingestion_mode != "uploaded_scans" and fixed_pdf is None:
        raise exceptions.ValidationError(
            {
                "detail": (
                    "Answer grouping supports uploaded-scan exams and fixed-length PDF assignments."
                )
            }
        )
    leaf = leaf_question(assignment, question)
    config = AnswerQuestionConfig.objects.filter(assignment=assignment, question=leaf).first()
    snapshot = _config_snapshot(config)
    versions = _run_versions(assignment=assignment, question_id=leaf.pk)
    default_revision: TemplateRevision | PdfTemplateRevision | None
    if fixed_pdf is not None:
        # ADR 0120: the answer universe is the students' own PDFs; the
        # template revision supplies the marked question regions and
        # each version's intake pin selects its revision.
        pdf_template = (
            PdfTemplate.objects.filter(pdf=fixed_pdf).select_related("current_revision").first()
        )
        default_revision = pdf_template.current_revision if pdf_template is not None else None
        version_pins = _pdf_version_region_pins(versions, leaf.pk)
        template_source = "pdf_template"
    else:
        template = exam_services.template_for_assignment(assignment)
        default_revision = exam_services.default_current_revision(template)
        # Per-version region pins (ADR 0058): each packet resolves the
        # question region against its own exam version's current revision.
        version_pins = _version_region_pins(template, leaf.pk)
        template_source = "exam"
    region, region_error = _region_for_question(default_revision, leaf.pk)
    pins = {
        "answer_kind": snapshot["answer_kind"],
        "options": snapshot["options"],
        "option_regions": snapshot["option_regions"],
        "allow_multiple": snapshot["allow_multiple"],
        "case_policy": snapshot["case_policy"],
        "recognizer": snapshot["recognizer"],
        "config_revision": snapshot["config_revision"],
        # Legacy single-revision keys mirror the default version so
        # pre-versioning consumers keep working; ``version_regions`` is
        # authoritative for multi-version exams.
        "template_revision_id": (default_revision.pk if default_revision is not None else None),
        "region": region,
        "region_error": region_error,
        "version_regions": version_pins,
        # ``"exam"`` (default for pre-ADR-0120 runs) or ``"pdf_template"``
        # selects which resolution path ``_evaluate_answer`` takes.
        "template_source": template_source,
        "processing_version": GROUPING_PIPELINE_VERSION,
        "template_processing_version": (
            default_revision.processing_version if default_revision is not None else ""
        ),
    }
    now = timezone.now()
    if not versions:
        # Nothing to analyze: the run completes immediately with zero
        # answers rather than dispatching an empty job.
        return AnswerGroupRun.objects.create(
            assignment=assignment,
            question=leaf,
            status=RunStatus.SUCCEEDED,
            pins=pins,
            total_answers=0,
            processed_answers=0,
            finished_at=now,
            requested_by=actor if getattr(actor, "is_authenticated", False) else None,
        )
    return AnswerGroupRun.objects.create(
        assignment=assignment,
        question=leaf,
        status=RunStatus.QUEUED,
        pins=pins,
        total_answers=len(versions),
        requested_by=actor if getattr(actor, "is_authenticated", False) else None,
    )


def _pending_keys_for_run(
    run: AnswerGroupRun, *, versions: list[SubmissionVersion] | None = None
) -> list[str]:
    """Item keys for the run's eligible answers lacking a recognition."""
    done = set(
        AnswerRecognition.objects.filter(run=run).values_list("submission_version_id", flat=True)
    )
    if versions is None:
        versions = _run_versions(assignment=run.assignment, question_id=run.question_id)
    return [f"{run.pk}:{version.pk}" for version in versions if version.pk not in done]


def _ensure_keyed_item(job: Job, key: str) -> None:
    """Append a JobItem for ``key`` if the job does not already cover it.

    Same contract as ``apps.exams.services._ensure_keyed_item``: item-key
    resolvers only return currently-pending units, so answers created
    after an active job's resolver ran need an explicit item.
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


def enqueue_analysis(run: AnswerGroupRun, *, actor: Any) -> tuple[Job, bool]:
    """Ensure a heavy-queue job covers this run's unanswered answers.

    Mirrors ``enqueue_ocr``/``enqueue_ink_warm``: ``create_job`` dedups
    on kind+course and ``_ensure_keyed_item`` covers answers that
    postdate an already-active job's resolver run.
    """
    course = run.assignment.course
    for _attempt in range(2):
        with transaction.atomic():
            job, created = create_job(kind=KIND_GROUPING_RUN, actor=actor, course=course)
            locked_job = Job.objects.select_for_update().get(pk=job.pk)
            if locked_job.status in Job.ACTIVE_STATUSES:
                locked_run = AnswerGroupRun.objects.select_for_update().get(pk=run.pk)
                # The answer universe is pinned at dispatch, not at run
                # creation: eligibility may have changed in between, and
                # ``total_answers`` must equal the versions this job can
                # actually account for or the run could never finish.
                versions = _run_versions(
                    assignment=locked_run.assignment, question_id=locked_run.question_id
                )
                locked_run.total_answers = len(versions)
                if locked_run.status == RunStatus.QUEUED:
                    locked_run.status = RunStatus.RUNNING
                for key in _pending_keys_for_run(locked_run, versions=versions):
                    _ensure_keyed_item(locked_job, key)
                if locked_run.processed_answers >= locked_run.total_answers:
                    # Universe shrank below what is already accounted
                    # (or was empty at dispatch): terminal, not stuck.
                    locked_run.status = RunStatus.SUCCEEDED
                    locked_run.finished_at = timezone.now()
                locked_run.save(update_fields=["status", "total_answers", "finished_at"])
                AnswerGroupRun.objects.filter(pk=locked_run.pk).update(job=locked_job)
                return locked_job, created
    return job, created


def start_analysis(*, assignment: Assignment, question: Question, actor: Any) -> AnswerGroupRun:
    """Create a run and dispatch its analysis job (contract entry point)."""
    run = create_run(assignment=assignment, question=question, actor=actor)
    if run.status == RunStatus.QUEUED:
        enqueue_analysis(run, actor=actor)
        run.refresh_from_db()
    return run


TERMINAL_RUN_STATUSES = (RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELLED)


@transaction.atomic
def cancel_run(*, run: AnswerGroupRun) -> AnswerGroupRun:
    """Cancel a queued/running run (P12-02 API lifecycle).

    The run row is marked ``cancelled`` under its lock so in-flight
    ``_persist_outcome`` writes stop landing; the backing job is then
    cancelled cooperatively (workers stop between items) — but only when
    no other active run shares it. Jobs dedup per course+kind, so one
    job can carry items for several runs; cancelling it unconditionally
    would abandon every sibling run's pending items. When siblings
    exist the job stays active: this run's remaining items simply
    early-return against its terminal status. A job that finished on
    its own between the status check and the cancel call is fine — the
    run was still non-terminal and stays cancelled.
    """
    locked = AnswerGroupRun.objects.select_for_update().get(pk=run.pk)
    if locked.status in TERMINAL_RUN_STATUSES:
        raise ConflictError("This run has already finished.")
    job = locked.job
    locked.status = RunStatus.CANCELLED
    locked.finished_at = timezone.now()
    locked.save(update_fields=["status", "finished_at"])
    if job is not None and job.status in Job.ACTIVE_STATUSES:
        # ``locked`` is already cancelled, so any active run still
        # pointing at this job is a sibling this cancel must not kill.
        has_sibling = AnswerGroupRun.objects.filter(
            job=job, status__in=(RunStatus.QUEUED, RunStatus.RUNNING)
        ).exists()
        if not has_sibling:
            # The job may have finished between our status check and
            # this call; the run is already cancelled either way.
            with contextlib.suppress(ConflictError):
                request_cancel(job)
    return locked


def retry_run(*, run: AnswerGroupRun, actor: Any) -> AnswerGroupRun:
    """Retry a failed/cancelled run as a NEW run (contract §5).

    Re-running never mutates the prior run: a fresh ``AnswerGroupRun``
    is pinned against current configuration and dispatched, preserving
    the failed run's partial accounting for review.
    """
    if run.status not in (RunStatus.FAILED, RunStatus.CANCELLED):
        raise ConflictError("Only failed or cancelled runs can be retried.")
    return start_analysis(assignment=run.assignment, question=run.question, actor=actor)


# --- Per-answer processing ---------------------------------------------------


def _answer_crop_key(course_id: int, assignment_id: int, version_id: int, digest: str) -> str:
    return f"answer-crops/{course_id}/{assignment_id}/{version_id}/{digest[:32]}.png"


def answer_ink_crop_key(crop_object_key: str) -> str:
    """Storage key for the ink-enhanced variant of a stored answer crop.

    Derived deterministically from the plain crop key so the crop
    endpoint can locate the variant without a schema change; runs
    processed before enhanced crops were stored simply have no object
    at this key and the endpoint falls back to the plain crop.
    """
    if crop_object_key.endswith(".png"):
        return f"{crop_object_key[:-4]}.ink.png"
    return f"{crop_object_key}.ink"


def _noise_key(revision: TemplateRevision | PdfTemplateRevision, region: dict[str, Any]) -> str:
    material = "|".join(
        [
            _ANSWER_NOISE_PROBE_VERSION,
            str(revision.pk),
            json.dumps(region, sort_keys=True, default=str),
        ]
    )
    return f"answer-noise/{hashlib.sha256(material.encode()).hexdigest()[:32]}.json"


def _probe_region(rect: list[float]) -> list[float]:
    x, y, w, h = (float(v) for v in rect)
    nx = max(0.0, x - _NOISE_MARGIN)
    ny = max(0.0, y - _NOISE_MARGIN)
    return [
        nx,
        ny,
        min(1.0, x + w + _NOISE_MARGIN) - nx,
        min(1.0, y + h + _NOISE_MARGIN) - ny,
    ]


# Cache-key version for the blank-template question-region render used
# by MC mark measurement (baseline coverage) and the region editor.
_TEMPLATE_REGION_VERSION = "answer-region-v1"


def _template_region_key(
    revision: TemplateRevision | PdfTemplateRevision, region: dict[str, Any], dpi: float
) -> str:
    material = "|".join(
        [
            _TEMPLATE_REGION_VERSION,
            str(revision.pk),
            revision.sha256,
            str(dpi),
            json.dumps(region, sort_keys=True, default=str),
        ]
    )
    return f"answer-region/{hashlib.sha256(material.encode()).hexdigest()[:32]}.png"


def template_region_png(
    revision: TemplateRevision | PdfTemplateRevision,
    region: dict[str, Any],
    *,
    dpi: float = DEFAULT_DPI,
) -> bytes:
    """Render the marked question region from the blank template PDF.

    Cached per (template revision, region, dpi) in private storage — the
    same bytes serve the region editor's preview, option detection,
    and the per-answer mark baseline. Student scans are never involved:
    this is template content only (contract §10). ``dpi`` defaults to
    the pipeline render DPI; the editor preview requests a higher DPI
    so tiny option boxes stay crisp when scaled up.
    """
    key = _template_region_key(revision, region, dpi)
    if default_store.exists(key):
        return default_store.open(key).read()
    pdf_bytes = default_store.open(revision.object_key).read()
    page = int(region.get("page", 0))
    pairs = extract_crops(
        pdf_bytes,
        page_index=page,
        regions=[region],
        rotation_degrees=0.0,
        dpi=dpi,
    )
    if not pairs:
        raise GroupingError("The question region could not be rendered.")
    png: bytes = pairs[0]["png"]
    with contextlib.suppress(OSError):
        default_store.put(key, png)
    return png


def question_region_context(
    *, assignment: Assignment, question: Question
) -> tuple[TemplateRevision | PdfTemplateRevision, dict[str, Any]]:
    """Resolve the current template revision and the question's single region.

    Fixed-length PDF assignments resolve against the PDF template's
    current revision (ADR 0120); exams use the exam template as before.
    Raises ``ValidationError`` when no template, no current revision, or
    the single-region rule fails — the same conditions that make MC
    mark analysis impossible.
    """
    revision: TemplateRevision | PdfTemplateRevision | None
    fixed_pdf = _fixed_pdf_profile(assignment)
    if fixed_pdf is not None:
        pdf_template = (
            PdfTemplate.objects.filter(pdf=fixed_pdf).select_related("current_revision").first()
        )
        revision = pdf_template.current_revision if pdf_template is not None else None
    else:
        template = exam_services.template_for_assignment(assignment)
        revision = exam_services.default_current_revision(template)
    region, region_error = _region_for_question(revision, question.pk)
    if revision is None or region is None:
        raise exceptions.ValidationError({"detail": region_error or "no_marked_region"})
    return revision, region


def question_region_png(
    *,
    assignment: Assignment,
    question: Question,
    dpi: float = DEFAULT_DPI,
) -> tuple[TemplateRevision | PdfTemplateRevision, dict[str, Any], bytes]:
    """The question's template region render for the editor/preview."""
    revision, region = question_region_context(assignment=assignment, question=question)
    return revision, region, template_region_png(revision, region, dpi=dpi)


def _option_label_identifiers(label_crops: list[bytes | None]) -> list[str | None]:
    """Best-effort OCR identifiers from template label strips.

    ``label_crops`` is aligned with the detected regions; ``None`` marks
    a region with no usable strip. An OCR sandbox failure degrades to
    all-``None`` so region detection still succeeds with generated
    identifiers. Per-crop engine errors surface as empty text and are
    handled by ``option_labels.option_identifier`` like any other miss.
    """
    detected: list[str | None] = [None] * len(label_crops)
    indexed = [(index, crop) for index, crop in enumerate(label_crops) if crop]
    if not indexed:
        return detected
    try:
        results = ocr.recognize_crops(
            [crop for _index, crop in indexed],
            tag="option-labels",
            mode="line",
        )
    except ocr.OcrError:
        logger.warning("Option-label OCR failed; falling back to generated identifiers")
        return detected
    for position, (index, _crop) in enumerate(indexed):
        if position >= len(results):
            break
        result = results[position]
        detected[index] = option_labels.option_identifier(str(result.get("text") or ""))
    return detected


def detect_option_suggestions(*, assignment: Assignment, question: Question) -> dict[str, Any]:
    """Auto-detect option mark-regions and suggest option identifiers.

    Returns ``{"regions": [{"rect": [x, y, w, h]}, ...], "options":
    [...], "detected_options": n}`` normalized within the question
    region, in reading order (= ``options`` order). Region rects and a
    complete identifier list are always returned — OCR only fills
    ``options`` where a label strip produced a plausible identifier;
    remaining slots get generated placeholders. A suggestion only —
    the instructor reviews and saves via the config endpoint; nothing
    is persisted here.
    """
    _revision, _region, png = question_region_png(assignment=assignment, question=question)
    layout = marks.detect_option_layout(png)
    regions = [{"rect": [round(float(v), 6) for v in rect]} for rect in layout["regions"]]
    detected = _option_label_identifiers(layout["label_crops"])
    options, detected_count = option_labels.complete_option_identifiers(detected, len(regions))
    return {
        "regions": regions,
        "options": options,
        "detected_options": detected_count,
    }


def _answer_noise_tokens(
    *, revision: TemplateRevision | PdfTemplateRevision, region: dict[str, Any]
) -> frozenset[str]:
    """Printed words inside/near the answer region on the blank template.

    Same technique as identity print-noise subtraction: OCR the template
    page's probed region once per (revision, region), cache the token
    set, and subtract it from packet reads so printed option labels and
    question text cannot become student evidence. A probe failure
    degrades to unfiltered reads.
    """
    key = _noise_key(revision, region)
    if default_store.exists(key):
        try:
            return frozenset(json.loads(default_store.open(key).read()))
        except (ValueError, OSError):
            pass
    try:
        pdf_bytes = default_store.open(revision.object_key).read()
        page = int(region.get("page", 0))
        probe = {
            "kind": "probe",
            "page": page,
            "rect": _probe_region([float(v) for v in region["rect"]]),
        }
        pairs = extract_crops(
            pdf_bytes,
            page_index=page,
            regions=[probe],
            rotation_degrees=0.0,
        )
        tokens: set[str] = set()
        if pairs:
            results = ocr.recognize_crops([pairs[0]["png"]], tag="answer-noise")
            for result in results:
                for line in str(result.get("text") or "").splitlines():
                    for word in line.split():
                        token = exam_services._noise_word(word)
                        if token:
                            tokens.add(token)
        with contextlib.suppress(OSError):
            default_store.put(key, json.dumps(sorted(tokens)).encode())
        return frozenset(tokens)
    except Exception:
        logger.exception("Answer print-noise probe failed for revision %s", revision.pk)
        return frozenset()


def _version_still_eligible(version: SubmissionVersion) -> bool:
    """Re-check the run-universe rule at processing time.

    Item keys are issued for versions eligible at dispatch, but
    eligibility can change before the item runs (superseded attempt,
    exclusion, acknowledgment of a replacement). The contract pins the
    universe to the active acknowledged version grading would read, so
    a version that lost eligibility is recorded ``unsupported`` —
    visible, never grouped — rather than analyzed.
    """
    submission = version.submission
    if submission.state in (Submission.State.MISSING, Submission.State.EXCLUDED):
        return False
    if version.superseded or version.excused:
        return False
    active = active_version(submission)
    return active is not None and active.pk == version.pk


def _evaluate_answer(run: AnswerGroupRun, version: SubmissionVersion) -> dict[str, Any]:
    """Compute one answer's outcome: crop, assess, recognize, compare.

    Returns a field dict for ``AnswerRecognition``. Raises only for
    operational failures the caller records as ``failed``.
    """
    packet = version.exam_packet
    pins = run.pins or {}
    # ADR 0120: fixed-length PDF answers read the student's own upload
    # instead of a confirmed packet; runs pin ``template_source`` at
    # creation, with pre-ADR runs defaulting to the exam path.
    pdf_mode = str(pins.get("template_source") or "exam") == "pdf_template"
    submission_file: SubmissionFile | None = None
    if pdf_mode:
        submission_file = (
            version.files.filter(status=SubmissionFile.Status.IMPORTED).order_by("-pk").first()
        )

    def base(status: str, detail: str = "", **fields: Any) -> dict[str, Any]:
        return {
            "status": status,
            "detail": detail[:200],
            "packet": packet,
            "packet_sha256": packet.sha256 if packet is not None else "",
            "version_checksum": _version_checksum(
                version,
                packet,
                file_sha256=(submission_file.sha256 if submission_file is not None else None),
            ),
            **fields,
        }

    # --- eligibility guards (universe membership, single-region rule) ---
    if not _version_still_eligible(version):
        return base(AnswerStatus.UNSUPPORTED, "no_longer_eligible")
    if pdf_mode:
        if version.source_type != SubmissionVersion.SourceType.STUDENT_UPLOAD:
            return base(AnswerStatus.UNSUPPORTED, "not_student_upload")
        if submission_file is None or not submission_file.object_key:
            return base(AnswerStatus.UNSUPPORTED, "no_submission_file")
    else:
        if version.source_type != SubmissionVersion.SourceType.UPLOADED_EXAM or packet is None:
            return base(AnswerStatus.UNSUPPORTED, "no_exam_packet")
        if packet.status != PacketStatus.CONFIRMED:
            return base(AnswerStatus.UNSUPPORTED, "packet_not_confirmed")
    # Per-version resolution: exam packets pin their exam version's
    # revision (ADR 0058); fixed-length PDF versions pin the template
    # revision recorded at intake (ADR 0120). Runs created before
    # versioning carry only the legacy single-revision keys, and
    # unpinned PDF versions fall back to them too.
    version_pins = pins.get("version_regions") or {}
    if pdf_mode:
        pinned_revision_id = version.template_revision_id
        vp = version_pins.get(str(pinned_revision_id)) if pinned_revision_id is not None else None
        if pinned_revision_id is not None and version_pins and vp is None:
            return base(AnswerStatus.UNSUPPORTED, "version_not_pinned")
        revision_model: Any = PdfTemplateRevision
    else:
        assert packet is not None  # guaranteed by the exam guards above
        template_version = exam_services.packet_version(packet)
        vp = version_pins.get(str(template_version.pk)) if template_version is not None else None
        if version_pins and vp is None:
            return base(AnswerStatus.UNSUPPORTED, "version_not_pinned")
        revision_model = TemplateRevision
    if not _question_applicable_to_version(version, run.question_id):
        return base(AnswerStatus.UNSUPPORTED, "question_not_applicable")
    if vp is not None:
        region = vp.get("region")
        region_error = vp.get("region_error") or ""
        revision = revision_model.objects.filter(pk=int(vp.get("revision_id") or -1)).first()
    else:
        region = pins.get("region")
        region_error = pins.get("region_error") or ""
        revision = revision_model.objects.filter(
            pk=int(pins.get("template_revision_id") or -1)
        ).first()
    if region_error or not isinstance(region, dict):
        return base(AnswerStatus.UNSUPPORTED, region_error or "no_marked_region")
    if revision is None:
        return base(AnswerStatus.FAILED, "template_revision_missing")
    try:
        page = int(region.get("page", -1))
    except (TypeError, ValueError):
        page = -1
    # Page bounds: packet pages come from the split map; a fixed-length
    # upload's pages are the document's own pages.
    if pdf_mode:
        assert submission_file is not None
        page_total = submission_file.page_count or 0
    else:
        assert packet is not None
        page_total = len(packet.page_map or [])
    if page < 0 or page >= page_total:
        return base(AnswerStatus.UNSUPPORTED, "region_page_out_of_range")

    # Masked recognition-only input is only computed for pipeline
    # versions that use it — the mask costs a full-page ink pass plus a
    # per-region trim inside the render sandbox.
    answer_kind = str(pins.get("answer_kind") or AnswerKind.SHORT_ANSWER)
    use_masked_line = (
        answer_kind == AnswerKind.SHORT_ANSWER
        and str(pins.get("processing_version") or "") in _MASKED_LINE_VERSIONS
    )

    # --- answer-crop extraction (question region only; never identity) ---
    if pdf_mode:
        assert submission_file is not None and submission_file.object_key
        pdf_bytes = default_store.open(submission_file.object_key).read()
        answer_assignment = version.submission.assignment
    else:
        assert packet is not None
        pdf_bytes = default_store.open(packet.object_key).read()
        answer_assignment = packet.assignment
    template_pdf = default_store.open(revision.object_key).read()
    rotation = float((revision.settings or {}).get("rotation_degrees", 0.0))
    pairs = extract_crops(
        pdf_bytes,
        page_index=page,
        regions=[region],
        rotation_degrees=rotation,
        align_pdf=template_pdf,
        align_page=page,
        with_ink=True,
        with_mask=use_masked_line,
    )
    if not pairs:
        return base(AnswerStatus.FAILED, "crop_empty")
    crop = pairs[0]
    png = crop["png"]
    ink_png = crop.get("ink_png")
    digest = hashlib.sha256(png).hexdigest()
    crop_key = _answer_crop_key(
        answer_assignment.course_id,
        answer_assignment.pk,
        version.pk,
        digest,
    )
    default_store.put(crop_key, png)
    if isinstance(ink_png, bytes) and ink_png:
        default_store.put(answer_ink_crop_key(crop_key), ink_png)

    # --- blank assessment BEFORE recognition (contract §3) ---
    # Prefer the student-ink enhanced variant: its red-ink coverage
    # isolates student marks from printed form text. Plain crops fall
    # back to dark-pixel coverage.
    assess_png = ink_png if isinstance(ink_png, bytes) and ink_png else png
    assessment = ocr.assess_crops([assess_png])[0]
    if compare.assessment_is_blank(assessment, ink_enhanced=assess_png is not png):
        return base(
            AnswerStatus.BLANK,
            "no_response_detected",
            crop_object_key=crop_key,
            region=region,
            page=page,
        )

    # --- multiple-choice: mark-region analysis, no OCR (ADR 0050) ---
    if str(pins.get("answer_kind") or "") == AnswerKind.MULTIPLE_CHOICE:
        return _evaluate_mc_marks(
            base=base,
            pins=pins,
            revision=revision,
            region=region,
            page=page,
            png=png,
            ink_png=ink_png,
            crop_key=crop_key,
        )

    # --- recognition ---
    # Masked-line runs prefer the student-ink-masked crop in
    # recognition-only mode: the marked region's printed content (box
    # borders, labels, printed digits) otherwise contaminates both
    # detection and recognition — the Phase 11 benchmark showed
    # masked+rec-only roughly doubles short-answer coverage and triples
    # recall. Without a trustworthy mask the plain crop falls back to
    # the full pipeline.
    recognize_png = png
    recognize_mode = "full"
    mask_png = crop.get("mask_png")
    if use_masked_line and isinstance(mask_png, bytes) and mask_png:
        recognize_png = mask_png
        recognize_mode = "line"
    results = ocr.recognize_crops([recognize_png], tag="answer-grouping", mode=recognize_mode)
    result = results[0] if results else {"error": "no_result"}
    # A masked line read that comes back empty gets one bounded retry on
    # the plain crop: the ink mask can drop faint strokes the plain crop
    # would have read. Only a non-empty retry replaces the result — an
    # empty or failed retry keeps the conservative unreadable outcome.
    if (
        recognize_mode == "line"
        and not result.get("error")
        and not str(result.get("text") or "").strip()
    ):
        retry = ocr.recognize_crops([png], tag="answer-grouping", mode="full")
        retry_result = retry[0] if retry else {"error": "no_result"}
        if str(retry_result.get("text") or "").strip():
            result = retry_result
    if result.get("error"):
        return base(
            AnswerStatus.FAILED,
            "engine_error",
            crop_object_key=crop_key,
            region=region,
            page=page,
        )
    raw_text = str(result.get("text") or "").strip()
    if not raw_text:
        return base(
            AnswerStatus.UNREADABLE,
            "empty_recognition",
            crop_object_key=crop_key,
            region=region,
            page=page,
        )

    # --- print-noise subtraction, then conservative comparison ---
    noise = _answer_noise_tokens(revision=revision, region=region)
    clean_text = compare.strip_print_noise(raw_text, noise).strip()
    engine_version = ocr.engine_version()
    if not clean_text:
        return base(
            AnswerStatus.UNREADABLE,
            "printed_text_only",
            raw_text=compare.normalize_recognition_text(raw_text),
            crop_object_key=crop_key,
            engine=ocr.ENGINE_NAME,
            engine_version=engine_version,
            confidence=result.get("confidence"),
            region=region,
            page=page,
        )
    key_source = clean_text
    if (
        answer_kind == AnswerKind.SHORT_ANSWER
        and str(pins.get("processing_version") or "") in _STATED_ANSWER_VERSIONS
    ):
        key_source = compare.stated_answer_text(clean_text)
    key, normalized = compare.comparison_key_for(
        answer_kind=answer_kind,
        text=key_source,
        options=list(pins.get("options") or []),
        allow_multiple=bool(pins.get("allow_multiple")),
        case_policy=str(pins.get("case_policy") or CasePolicy.FOLD),
    )
    common = {
        "raw_text": compare.normalize_recognition_text(raw_text),
        "normalized_text": normalized[:1000],
        "crop_object_key": crop_key,
        "engine": ocr.ENGINE_NAME,
        "engine_version": engine_version,
        "confidence": result.get("confidence"),
        "region": region,
        "page": page,
    }
    if key is None:
        return base(AnswerStatus.UNREADABLE, "unresolvable_answer", **common)
    return base(
        AnswerStatus.UNGROUPED,  # refined by group recompute
        "",
        comparison_key=key,
        **common,
    )


def _evaluate_mc_marks(
    *,
    base: Callable[..., dict[str, Any]],
    pins: dict[str, Any],
    revision: TemplateRevision | PdfTemplateRevision,
    region: dict[str, Any],
    page: int,
    png: bytes,
    ink_png: bytes | None,
    crop_key: str,
) -> dict[str, Any]:
    """Resolve a multiple-choice answer from option mark-regions.

    The pinned ``option_regions`` (normalized rects inside the marked
    question region, aligned to ``options`` order) are scored against
    the student crop and the blank template region render — no OCR.
    ``blank`` was already decided by ink coverage upstream; here an
    answer with ink but no marked option is ``unreadable``, multiple
    marks on a single-choice question are ``unreadable`` evidence for
    the reviewer, and a clean selection yields the ``mc:``
    comparison key shared by every answer selecting the same set.
    """
    options = [str(o) for o in (pins.get("options") or [])]
    raw_regions = pins.get("option_regions") or []
    rects: list[list[float]] = []
    for entry in raw_regions:
        rect = entry.get("rect") if isinstance(entry, dict) else None
        if isinstance(rect, list) and len(rect) == 4:
            try:
                rects.append([float(v) for v in rect])
            except (TypeError, ValueError):
                continue
    common_evidence = {
        "crop_object_key": crop_key,
        "engine": "mark-regions",
        "engine_version": marks_core.MARK_PIPELINE_VERSION,
        "region": region,
        "page": page,
    }
    if not rects:
        return base(
            AnswerStatus.UNSUPPORTED,
            "no_option_regions",
            **common_evidence,
        )
    if not options or len(rects) != len(options):
        return base(
            AnswerStatus.UNSUPPORTED,
            "option_region_mismatch",
            **common_evidence,
        )
    measured = marks.measure_marks(
        student_png=png,
        ink_png=ink_png if isinstance(ink_png, bytes) else None,
        template_png=template_region_png(revision, region),
        rects=rects,
    )
    scores = [float(s.get("score") or 0.0) for s in measured.get("scores") or []]
    if len(scores) != len(rects):
        return base(
            AnswerStatus.FAILED,
            "measure_inconsistent",
            **common_evidence,
        )
    marked = marks.marked_indices(scores)
    allow_multiple = bool(pins.get("allow_multiple"))
    marked_options = [options[i] for i in marked]
    confidence = round(max(scores), 6) if scores else 0.0
    if not marked:
        return base(
            AnswerStatus.UNREADABLE,
            "no_option_marked",
            raw_text="",
            normalized_text="",
            confidence=confidence,
            **common_evidence,
        )
    if not allow_multiple and len(marked) > 1:
        selected = ",".join(marked_options)
        return base(
            AnswerStatus.UNREADABLE,
            "multiple_marks",
            raw_text=selected[:1000],
            normalized_text=selected[:1000],
            confidence=confidence,
            **common_evidence,
        )
    # normalized_text lists selected options in option order (not mark
    # order) so the evidence string matches the configured choice set.
    selected_set = {options[i] for i in marked}
    ordered = [o for o in options if o in selected_set]
    normalized = ",".join(ordered)
    return base(
        AnswerStatus.UNGROUPED,
        "",
        comparison_key=compare.bounded_key("mc:" + ",".join(sorted(selected_set))),
        raw_text=normalized[:1000],
        normalized_text=normalized[:1000],
        confidence=confidence,
        **common_evidence,
    )


# AnswerRecognition fields persisted from each outcome dict. Every
# field is rewritten on each processing attempt so a reprocessed answer
# never retains evidence from a previous outcome.
_OUTCOME_FIELDS = (
    "detail",
    "raw_text",
    "normalized_text",
    "comparison_key",
    "confidence",
    "engine",
    "engine_version",
    "crop_object_key",
    "region",
    "page",
    "packet_sha256",
    "version_checksum",
)


def _persist_outcome(
    run: AnswerGroupRun, version: SubmissionVersion, outcome: dict[str, Any]
) -> None:
    """Write the recognition row and refresh machine groups atomically.

    Exactly-once: one ``AnswerRecognition`` per (run, version); the
    processed counter only advances when the row is first created, so
    redelivered items never double-count. Group recompute runs under the
    run row lock, serializing concurrent items on the same run.
    """
    with transaction.atomic():
        locked_run = AnswerGroupRun.objects.select_for_update().get(pk=run.pk)
        if locked_run.status in (
            RunStatus.SUCCEEDED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
        ):
            return
        packet = outcome.get("packet")
        defaults: dict[str, Any] = {
            "detail": "",
            "raw_text": "",
            "normalized_text": "",
            "comparison_key": "",
            "confidence": None,
            "engine": "",
            "engine_version": "",
            "crop_object_key": "",
            "region": {},
            "page": None,
            "packet_sha256": packet.sha256 if packet is not None else "",
            "version_checksum": _version_checksum(version, packet),
        }
        for field in _OUTCOME_FIELDS:
            if field in outcome:
                defaults[field] = outcome[field]
        rec = AnswerRecognition.objects.filter(run=locked_run, submission_version=version).first()
        created = rec is None
        if rec is None:
            rec = AnswerRecognition.objects.create(
                run=locked_run,
                submission_version=version,
                question=locked_run.question,
                packet=packet,
                status=outcome["status"],
                **defaults,
            )
        else:
            rec.packet = packet
            rec.status = outcome["status"]
            for field, value in defaults.items():
                setattr(rec, field, value)
            rec.save()
        if created:
            # Row lock on the run serializes the counter; in-memory
            # increment + save is exact (no F() needed under the lock).
            locked_run.processed_answers += 1
        if outcome.get("engine_version") and not locked_run.engine_version:
            locked_run.engine = str(outcome.get("engine") or ocr.ENGINE_NAME)
            locked_run.engine_version = str(outcome["engine_version"])
        _recompute_machine_groups(locked_run)
        if (
            locked_run.total_answers > 0
            and locked_run.processed_answers >= locked_run.total_answers
            and locked_run.status in (RunStatus.QUEUED, RunStatus.RUNNING)
        ):
            locked_run.status = RunStatus.SUCCEEDED
            locked_run.finished_at = timezone.now()
        locked_run.save()


def _suggested_group_label(machine_key: str) -> str:
    """Reviewer-facing label suggestion derived from a comparison key.

    ``mc:``/``text:``/``math:`` keys carry the comparable value after the
    scheme prefix, so the suggestion is that value (truncated to the
    label column). ``math:`` values are exact ``num/den`` rationals —
    integers serialize with denominator 1 and display as the bare
    numerator (``math:2/1`` suggests ``2``). ``sha256:`` digest keys
    have no recoverable text and stay blank rather than showing a
    meaningless hash.
    """
    for prefix in ("mc:", "text:", "math:"):
        if machine_key.startswith(prefix):
            value = machine_key[len(prefix) :]
            if prefix == "math:":
                numerator, sep, denominator = value.partition("/")
                if sep and denominator == "1" and numerator.lstrip("-").isdigit():
                    return numerator[:200]
            return value[:200]
    return ""


def _recompute_machine_groups(run: AnswerGroupRun) -> None:
    """Repartition the run's comparable answers into machine groups.

    Machine groups are proposals rebuilt from canonical comparison keys:
    answers sharing a key (>=2) form a group; singletons stay
    ``ungrouped``. Because equivalence is key equality, no fuzzy or
    transitive merge is possible. Manual groups and finalized machine
    groups are never touched — their members keep ``grouped`` status
    and are excluded from repartitioning, preserving reviewed structure
    across reprocessing (contract §5/§7, #133 groundwork).
    """
    # Drop only unfinalized machine proposals; manual/finalized survive.
    AnswerGroup.objects.filter(run=run, origin=GroupOrigin.MACHINE, finalized=False).delete()
    protected = set(
        AnswerGroupMember.objects.filter(run=run).values_list("submission_version_id", flat=True)
    )
    comparable = list(
        AnswerRecognition.objects.filter(run=run, comparison_key__gt="")
        .exclude(submission_version_id__in=protected)
        .exclude(
            status__in=(
                AnswerStatus.BLANK,
                AnswerStatus.UNREADABLE,
                AnswerStatus.UNSUPPORTED,
                AnswerStatus.FAILED,
            )
        )
        .order_by("id")
    )
    # Every non-protected comparable answer defaults to ungrouped; keys
    # with >=2 members are then promoted into machine groups.
    AnswerRecognition.objects.filter(run=run).exclude(submission_version_id__in=protected).exclude(
        status__in=(
            AnswerStatus.BLANK,
            AnswerStatus.UNREADABLE,
            AnswerStatus.UNSUPPORTED,
            AnswerStatus.FAILED,
        )
    ).update(status=AnswerStatus.UNGROUPED)
    # Keys already claimed by surviving groups (manual lineage or
    # finalized machine proposals) cannot be re-proposed: the partial
    # unique constraint on (run, machine_key) would reject the insert.
    # Those answers stay ``ungrouped`` for the reviewer instead of
    # crashing the worker.
    held_keys = set(
        AnswerGroup.objects.filter(run=run)
        .exclude(machine_key="")
        .values_list("machine_key", flat=True)
    )
    by_key: dict[str, list[AnswerRecognition]] = {}
    for rec in comparable:
        by_key.setdefault(rec.comparison_key, []).append(rec)
    position = AnswerGroup.objects.filter(run=run).count()
    for key in sorted(by_key):
        members = by_key[key]
        if len(members) < 2 or key in held_keys:
            continue
        group = AnswerGroup.objects.create(
            run=run,
            origin=GroupOrigin.MACHINE,
            machine_key=key,
            label=_suggested_group_label(key),
            position=position,
        )
        position += 1
        for index, rec in enumerate(members):
            AnswerGroupMember.objects.create(
                run=run,
                group=group,
                submission_version=rec.submission_version,
                packet=rec.packet,
                version_checksum=rec.version_checksum,
                origin=GroupOrigin.MACHINE,
                position=index,
            )
            rec.status = AnswerStatus.GROUPED
            rec.save(update_fields=["status", "updated_at"])


def process_answer_item(item: JobItem, job: Job) -> None:
    """Process one answer (JobItem ``"<run_id>:<version_id>"``).

    Idempotent under at-least-once delivery: the recognition row is
    upserted by (run, version) and the processed counter only advances
    on first creation. Per-answer failures are recorded as ``failed``
    rows — an item only raises for job-level aborts or truly unexpected
    errors, which the jobs framework records per item.
    """
    try:
        run_id_raw, version_id_raw = str(item.key).split(":", 1)
        run_id, version_id = int(run_id_raw), int(version_id_raw)
    except (ValueError, AttributeError):
        raise GroupingError("Unrecognized answer-grouping item key.") from None
    run = AnswerGroupRun.objects.filter(pk=run_id).first()
    if run is None or run.status in (
        RunStatus.SUCCEEDED,
        RunStatus.FAILED,
        RunStatus.CANCELLED,
    ):
        return
    version = (
        SubmissionVersion.objects.select_related("submission__enrollment", "exam_packet__template")
        .filter(pk=version_id)
        .first()
    )
    if version is None:
        return
    # Defense in depth: item keys are server-generated, but a version
    # outside this run's assignment must never enter its accounting.
    if version.submission.assignment_id != run.assignment_id:
        return
    _ensure_not_cancelled(job)
    try:
        outcome = _evaluate_answer(run, version)
    except JobAborted:
        raise
    except Exception as exc:
        # Operational failure for THIS answer only: record ``failed``
        # (retryable via a later run) and let sibling items proceed.
        logger.exception("Answer grouping failed for run %s version %s", run_id, version_id)
        packet = version.exam_packet
        outcome = {
            "status": AnswerStatus.FAILED,
            "detail": f"processing_error:{type(exc).__name__}"[:200],
            "packet": packet,
            "packet_sha256": packet.sha256 if packet is not None else "",
            "version_checksum": _version_checksum(version, packet),
        }
    _persist_outcome(run, version, outcome)


# --- Staleness ---------------------------------------------------------------


def compute_stale_reasons(run: AnswerGroupRun) -> list[str]:
    """Live staleness check: what changed since the run's pins.

    Covers the contract §5 triggers: submission-version/membership
    changes, template revision or question-region changes, and
    configuration edits. Returns sorted reason codes; empty = current.
    """
    reasons: set[str] = set()
    pins = run.pins or {}
    assignment = run.assignment
    question = run.question

    # Question must still be a leaf on this assignment.
    if not (
        Question.objects.filter(pk=question.pk, assignment=assignment)
        .exclude(children__isnull=False)
        .exists()
    ):
        reasons.add("question")

    # Configuration drift (answer kind/options/case policy/recognizer).
    config = AnswerQuestionConfig.objects.filter(assignment=assignment, question=question).first()
    current_cfg = _config_snapshot(config)
    for field in (
        "answer_kind",
        "options",
        "option_regions",
        "allow_multiple",
        "case_policy",
        "recognizer",
    ):
        if current_cfg.get(field) != pins.get(field):
            reasons.add("config")
            break
    if int(current_cfg.get("config_revision") or 0) != int(pins.get("config_revision") or 0):
        reasons.add("config")

    # Template revision / marked region drift. A run pinned before any
    # template existed (``template_revision_id=None``) is only stale once
    # a revision actually appears — absence on both sides is not drift.
    # Versioned runs (``version_regions``) compare every pinned version;
    # legacy runs compare the default version's revision as before.
    if str(pins.get("template_source") or "") == "pdf_template":
        # ADR 0120: fixed-length runs compare the PDF template's current
        # revision. Per-version pins reference immutable revisions, so
        # their regions cannot drift — only a missing revision can.
        pdf_template = (
            PdfTemplate.objects.filter(
                pdf__assignment=assignment,
                pdf__submission_format=SubmissionFormat.FIXED,
            )
            .select_related("current_revision")
            .first()
        )
        pdf_revision = pdf_template.current_revision if pdf_template is not None else None
        pdf_pinned_id = pins.get("template_revision_id")
        if pdf_revision is None and pdf_pinned_id is None:
            pass
        elif pdf_revision is None or pdf_revision.pk != pdf_pinned_id:
            reasons.add("template_revision")
        else:
            region, region_error = _region_for_question(pdf_revision, question.pk)
            if region_error or region != pins.get("region"):
                reasons.add("question_region")
        for vp in (pins.get("version_regions") or {}).values():
            if not PdfTemplateRevision.objects.filter(pk=int(vp.get("revision_id") or -1)).exists():
                reasons.add("template_revision")
                break
    else:
        template = exam_services.template_for_assignment(assignment)
        version_pins = pins.get("version_regions") or {}
        if version_pins:
            current_revisions = (
                {tv.pk: tv.current_revision for tv in template.versions.all()}
                if template is not None
                else {}
            )
            for vid, vp in version_pins.items():
                revision = current_revisions.get(int(vid))
                pinned_revision_id = vp.get("revision_id")
                if revision is None and pinned_revision_id is None:
                    continue
                if revision is None or revision.pk != pinned_revision_id:
                    reasons.add("template_revision")
                    break
                region, region_error = _region_for_question(revision, question.pk)
                if region_error != (vp.get("region_error") or "") or region != vp.get("region"):
                    reasons.add("question_region")
                    break
        else:
            revision = exam_services.default_current_revision(template)
            pinned_revision_id = pins.get("template_revision_id")
            if revision is None and pinned_revision_id is None:
                pass
            elif revision is None or revision.pk != pinned_revision_id:
                reasons.add("template_revision")
            else:
                region, region_error = _region_for_question(revision, question.pk)
                if region_error or region != pins.get("region"):
                    reasons.add("question_region")

    # Per-answer provenance drift: packet bytes or active version.
    recognitions = list(
        run.recognitions.select_related("packet", "submission_version__submission").all()
    )
    if recognitions:
        submission_ids = {r.submission_version.submission_id for r in recognitions}
        active_by_submission: dict[int, int | None] = {}
        submissions = {s.pk: s for s in Submission.objects.filter(pk__in=submission_ids)}
        for sid in submission_ids:
            sub = submissions.get(sid)
            active = active_version(sub) if sub is not None else None
            active_by_submission[sid] = active.pk if active is not None else None
        for rec in recognitions:
            version = rec.submission_version
            if (
                rec.packet_id is not None
                and rec.packet is not None
                and rec.packet.sha256 != rec.packet_sha256
            ):
                reasons.add("packet_content")
                break
            if version.superseded or active_by_submission.get(version.submission_id) != version.pk:
                reasons.add("submission_version")
                break
    return sorted(reasons)


def refresh_run_stale(run: AnswerGroupRun) -> AnswerGroupRun:
    """Persist the computed staleness flag on ``run`` when reasons exist."""
    reasons = compute_stale_reasons(run)
    if reasons and not run.stale:
        run.stale = True
        run.stale_reason = ",".join(reasons)[:500]
        run.save(update_fields=["stale", "stale_reason"])
    return run


def mark_stale_for_assignment(assignment: Assignment, *, reason: str) -> int:
    """Mark every run for the assignment stale (membership-level change)."""
    return AnswerGroupRun.objects.filter(assignment=assignment, stale=False).update(
        stale=True, stale_reason=reason[:500]
    )


def mark_stale_for_question(assignment: Assignment, question: Question, *, reason: str) -> int:
    """Mark runs for one question stale (region/config-level change)."""
    return AnswerGroupRun.objects.filter(
        assignment=assignment, question=question, stale=False
    ).update(stale=True, stale_reason=reason[:500])


# --- Per-question configuration ----------------------------------------------

# Bounds for configured MC option mark-regions (normalized within the
# marked question region): one entry per option box; generous cap so a
# dense option grid still fits while absurd payloads are rejected.
_MAX_OPTION_REGIONS = 60


def _validate_option_regions(raw: Any) -> list[dict[str, Any]]:
    """Normalize + validate option mark-region payloads.

    Stored shape: ``[{"rect": [x, y, w, h]}, ...]`` with 0-1
    coordinates inside the question region. Rejects malformed entries
    with ``ValidationError``; returns the canonical list to persist.
    """
    if not isinstance(raw, list):
        raise exceptions.ValidationError({"option_regions": "Expected a list of region objects."})
    if len(raw) > _MAX_OPTION_REGIONS:
        raise exceptions.ValidationError(
            {"option_regions": f"At most {_MAX_OPTION_REGIONS} regions are allowed."}
        )
    clean: list[dict[str, Any]] = []
    for i, entry in enumerate(raw):
        rect = entry.get("rect") if isinstance(entry, dict) else None
        if not isinstance(rect, list) or len(rect) != 4:
            raise exceptions.ValidationError(
                {"option_regions": f"Region {i + 1} must be an object with a 4-value rect."}
            )
        try:
            x, y, w, h = (float(v) for v in rect)
        except (TypeError, ValueError):
            raise exceptions.ValidationError(
                {"option_regions": f"Region {i + 1} rect values must be numeric."}
            ) from None
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0 and 0.0 < w <= 1.0 and 0.0 < h <= 1.0):
            raise exceptions.ValidationError(
                {"option_regions": f"Region {i + 1} rect is out of bounds."}
            )
        if x + w > 1.000001 or y + h > 1.000001:
            raise exceptions.ValidationError(
                {"option_regions": f"Region {i + 1} rect extends outside the region."}
            )
        clean.append({"rect": [round(x, 6), round(y, 6), round(w, 6), round(h, 6)]})
    return clean


def update_config(
    *,
    assignment: Assignment,
    question: Question,
    actor: Any,
    expected_revision: int | None = None,
    answer_kind: str | None = None,
    options: list[str] | None = None,
    allow_multiple: bool | None = None,
    case_policy: str | None = None,
    option_regions: list[dict[str, Any]] | None = None,
) -> AnswerQuestionConfig:
    """Create/update the per-question answer configuration (CAS).

    Any change marks the question's runs stale — runs pin the config
    they were analyzed under (contract §5).
    """
    leaf = leaf_question(assignment, question)
    with transaction.atomic():
        config = (
            AnswerQuestionConfig.objects.select_for_update()
            .filter(assignment=assignment, question=leaf)
            .first()
        )
        if config is None:
            # CAS on first write: the client must have observed "no
            # config" (revision 0) before creating one.
            if expected_revision not in (None, 0):
                raise ConflictError("Configuration changed; reload and retry.")
            try:
                # Savepoint: a concurrent first write wins the unique
                # constraint and this caller must see a conflict, not a
                # 500 (select_for_update cannot lock a missing row).
                with transaction.atomic():
                    config = AnswerQuestionConfig.objects.create(
                        assignment=assignment,
                        question=leaf,
                        updated_by=(actor if getattr(actor, "is_authenticated", False) else None),
                    )
            except IntegrityError:
                raise ConflictError("Configuration changed; reload and retry.") from None
        elif expected_revision is not None and config.revision != expected_revision:
            raise ConflictError("Configuration changed; reload and retry.")
        changed = False
        if answer_kind is not None and answer_kind != config.answer_kind:
            if answer_kind not in AnswerKind.values:
                raise exceptions.ValidationError({"answer_kind": "Unknown answer kind."})
            config.answer_kind = answer_kind
            changed = True
        if options is not None:
            clean = [str(o).strip() for o in options if str(o).strip()]
            if config.answer_kind == AnswerKind.MULTIPLE_CHOICE and not clean:
                raise exceptions.ValidationError(
                    {"options": "Multiple-choice questions require option identifiers."}
                )
            if clean != list(config.options or []):
                config.options = clean
                changed = True
        if allow_multiple is not None and allow_multiple != config.allow_multiple:
            config.allow_multiple = allow_multiple
            changed = True
        if case_policy is not None and case_policy != config.case_policy:
            if case_policy not in CasePolicy.values:
                raise exceptions.ValidationError({"case_policy": "Unknown case policy."})
            config.case_policy = case_policy
            changed = True
        if option_regions is not None:
            clean_regions = _validate_option_regions(option_regions)
            # Regions only make sense for MC in the final state; a
            # region count equal to the option count is required so
            # array position maps unambiguously to options order.
            if clean_regions:
                if config.answer_kind != AnswerKind.MULTIPLE_CHOICE:
                    raise exceptions.ValidationError(
                        {
                            "option_regions": "Option regions apply to "
                            "multiple-choice questions only."
                        }
                    )
                option_count = len(list(config.options or []))
                if len(clean_regions) != option_count:
                    raise exceptions.ValidationError(
                        {
                            "option_regions": "Region count must match the number "
                            f"of options ({len(clean_regions)} regions vs "
                            f"{option_count} options)."
                        }
                    )
            if clean_regions != list(config.option_regions or []):
                config.option_regions = clean_regions
                changed = True
        # Multiple-choice resolution needs at least one configured
        # option in the FINAL state — switching kind without options
        # would leave every answer unresolvable.
        if config.answer_kind == AnswerKind.MULTIPLE_CHOICE and not any(
            str(o).strip() for o in (config.options or [])
        ):
            raise exceptions.ValidationError(
                {"options": "Multiple-choice questions require option identifiers."}
            )
        # Orphaned regions: the kind is no longer MC, or the stored
        # region count no longer matches the option count (options were
        # edited without resending regions). Clear rather than leave
        # every MC answer unsupported until regions are re-saved.
        if config.option_regions and (
            config.answer_kind != AnswerKind.MULTIPLE_CHOICE
            or len(config.option_regions) != len(list(config.options or []))
        ):
            config.option_regions = []
            changed = True
        if changed:
            config.revision = F("revision") + 1
            config.updated_by = (
                actor if getattr(actor, "is_authenticated", False) else config.updated_by
            )
            config.save()
    if changed:
        mark_stale_for_question(assignment, leaf, reason="config")
    config.refresh_from_db()
    return config


# --- Manual group edits (P13-01, contract §6/§7) ------------------------------
#
# Instructors and TAs may merge, split, move, label, create, finalize, and
# delete groups. Every mutation runs in one transaction under the run row lock —
# the same lock ``_persist_outcome``/``_recompute_machine_groups`` hold —
# and only once the run is terminal: editing while items are still being
# processed would let the next recompute silently re-propose reviewed
# structure (or collide a retained ``machine_key`` with the per-run
# uniqueness constraint). Revision-checked saves: each op names every
# existing group it modifies and the client must supply each group's
# current ``revision``; a stale
# or missing revision raises ``ConflictError`` (409) and never silently
# overwrites (contract §7, PLAN.md §3).
#
# Structure rules:
# - Any membership change converts the affected groups to
#   ``origin=manual`` and clears ``machine_key`` so a later machine
#   recompute can neither delete nor collide with the reviewed structure.
# - Label edits also convert to ``manual`` (the label is reviewed work a
#   re-run must not silently drop) but keep ``machine_key`` for lineage —
#   membership is unchanged so no same-key machine group can reappear.
# - Finalize/unfinalize touches only ``finalized``; a finalized machine
#   group already survives recompute, an unfinalized one intentionally
#   returns to proposal state.
# - Groups left with zero members are deleted; ``AnswerRecognition``
#   statuses are re-synced so ``grouped`` ⇔ membership holds exactly.

# Membership edits serialize on the run row; ``_lock_run_for_edit``
# rejects queued/running runs. Non-comparable answers (blank/
# unreadable/unsupported/failed) may be placed into groups by explicit
# reviewer action — single move, bulk move, or manual create — as a
# machine-outcome override (contract §6); their ``grouped`` status then
# reflects membership like any other answer.


def _lock_run(run: AnswerGroupRun) -> AnswerGroupRun:
    return AnswerGroupRun.objects.select_for_update().get(pk=run.pk)


def _lock_run_for_edit(run: AnswerGroupRun) -> AnswerGroupRun:
    """Run row lock plus a terminal-state guard for manual group edits.

    Mutations serialize with ``_persist_outcome``/``_recompute_machine_groups``
    on this lock, but the lock alone cannot protect a mid-run edit: the next
    processed item repartitions every unprotected comparable answer, which
    would silently re-propose a reviewer's move-to-ungrouped and could even
    collide a retained ``machine_key`` with ``unique_machine_group_key_per_run``.
    Proposals are only meaningful once the run is terminal, so edits wait
    for ``succeeded``/``failed``/``cancelled``.
    """
    locked = _lock_run(run)
    if locked.status in (RunStatus.QUEUED, RunStatus.RUNNING):
        raise ConflictError("Wait for the analysis to finish before editing groups.")
    return locked


def _group_in_run(run: AnswerGroupRun, group_id: int) -> AnswerGroup:
    group = AnswerGroup.objects.filter(run=run, pk=group_id).first()
    if group is None:
        raise exceptions.NotFound("Group not found in this run.")
    return group


def parse_expected_revisions(raw: Any) -> dict[int, int]:
    """Parse ``{"<group_id>": <revision>}`` into int-keyed expectations."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise exceptions.ValidationError({"expected_revisions": "Must be an object."})
    result: dict[int, int] = {}
    for key, value in raw.items():
        try:
            result[int(key)] = int(value)
        except (TypeError, ValueError):
            raise exceptions.ValidationError(
                {"expected_revisions": "Group ids and revisions must be integers."}
            ) from None
    return result


def _check_group_revisions(touched: Sequence[AnswerGroup], expected: dict[int, int]) -> None:
    """Every touched group must carry the revision the client based on."""
    for group in touched:
        want = expected.get(group.pk)
        if want is None or want != group.revision:
            raise ConflictError("Groups changed since you loaded them; reload and retry.")


def _member_version_ids(group: AnswerGroup) -> list[int]:
    return list(
        group.members.order_by("position", "id").values_list("submission_version_id", flat=True)
    )


def _snapshot_group(group: AnswerGroup) -> dict[str, Any]:
    return {
        "id": group.pk,
        "label": group.label,
        "finalized": group.finalized,
        "origin": group.origin,
        "machine_key": group.machine_key,
        "members": _member_version_ids(group),
    }


def _next_group_position(run: AnswerGroupRun) -> int:
    top = (
        AnswerGroup.objects.filter(run=run)
        .order_by("-position")
        .values_list("position", flat=True)
        .first()
    )
    return (top or 0) + 1


def _write_group_edit(
    *,
    run: AnswerGroupRun,
    actor: Any,
    action: str,
    group_ids: Sequence[int],
    before: dict[str, Any],
    after: dict[str, Any],
    detail: dict[str, Any] | None = None,
) -> None:
    AnswerGroupEdit.objects.create(
        run=run,
        actor=actor if getattr(actor, "is_authenticated", False) else None,
        action=action,
        group_ids=[int(g) for g in group_ids],
        detail=detail or {},
        before=before,
        after=after,
    )


def _sync_grouped_statuses(run: AnswerGroupRun, version_ids: set[int]) -> None:
    """Re-derive ``grouped``/``ungrouped`` for the touched answers.

    Only the two membership states are ever flipped — blank, unreadable,
    unsupported, and failed outcomes are untouched.
    """
    if not version_ids:
        return
    member_vids = set(
        AnswerGroupMember.objects.filter(
            run=run, submission_version_id__in=version_ids
        ).values_list("submission_version_id", flat=True)
    )
    for rec in AnswerRecognition.objects.filter(run=run, submission_version_id__in=version_ids):
        if rec.submission_version_id in member_vids:
            if rec.status != AnswerStatus.GROUPED:
                rec.status = AnswerStatus.GROUPED
                rec.save(update_fields=["status", "updated_at"])
        elif rec.status == AnswerStatus.GROUPED:
            rec.status = AnswerStatus.UNGROUPED
            rec.save(update_fields=["status", "updated_at"])


def _reseat_members(group: AnswerGroup) -> None:
    """Re-number a group's member positions 0..n after membership edits."""
    for position, member in enumerate(group.members.order_by("position", "id")):
        if member.position != position:
            member.position = position
            member.save(update_fields=["position"])


def _mark_human_structure(group: AnswerGroup) -> None:
    """Membership changed: preserve the group and drop the machine key."""
    group.origin = GroupOrigin.MANUAL
    group.machine_key = ""
    group.revision = F("revision") + 1
    group.save(update_fields=["origin", "machine_key", "revision", "updated_at"])


def _recognition_in_run(run: AnswerGroupRun, version_id: int) -> AnswerRecognition:
    rec = (
        AnswerRecognition.objects.filter(run=run, submission_version_id=version_id)
        .select_related("packet", "submission_version")
        .first()
    )
    if rec is None:
        raise exceptions.NotFound("Answer not found in this run.")
    return rec


@transaction.atomic
def create_manual_group(
    *,
    run: AnswerGroupRun,
    actor: Any,
    submission_version_ids: Sequence[int],
    label: str = "",
) -> AnswerGroup:
    """Create a manual group from answers not already in a group (§6).

    Manual groups need no machine suggestion and need not be comparable:
    like an explicit move, seeding a group may include blank/unreadable/
    unsupported/failed answers as a reviewer override of the machine
    outcome. Every member must be an answer in this run that belongs to
    no group yet. Concurrent creators serialize on the run lock, and the
    second sees the answers already grouped → 409.
    """
    locked = _lock_run_for_edit(run)
    vids: list[int] = []
    for vid in submission_version_ids:
        if vid not in vids:
            vids.append(int(vid))
    if not vids:
        raise exceptions.ValidationError({"submission_version_ids": "Select at least one answer."})
    recs = {
        rec.submission_version_id: rec
        for rec in AnswerRecognition.objects.filter(
            run=locked, submission_version_id__in=vids
        ).select_related("packet")
    }
    missing = [vid for vid in vids if vid not in recs]
    if missing:
        raise exceptions.NotFound("Answer not found in this run.")
    for vid in vids:
        if AnswerGroupMember.objects.filter(run=locked, submission_version_id=vid).exists():
            raise ConflictError("Answers already belong to a group; reload and retry.")
    group = AnswerGroup.objects.create(
        run=locked,
        origin=GroupOrigin.MANUAL,
        label=label.strip()[:200],
        position=_next_group_position(locked),
    )
    for position, vid in enumerate(vids):
        rec = recs[vid]
        AnswerGroupMember.objects.create(
            run=locked,
            group=group,
            submission_version_id=vid,
            packet=rec.packet,
            version_checksum=rec.version_checksum,
            origin=GroupOrigin.MANUAL,
            position=position,
        )
    _sync_grouped_statuses(locked, set(vids))
    _write_group_edit(
        run=locked,
        actor=actor,
        action=AnswerGroupEditAction.CREATE,
        group_ids=[group.pk],
        before={},
        after={str(group.pk): _snapshot_group(group)},
        detail={"submission_version_ids": vids},
    )
    return group


@transaction.atomic
def update_group(
    *,
    run: AnswerGroupRun,
    group_id: int,
    actor: Any,
    expected_revision: int,
    label: str | None = None,
    finalized: bool | None = None,
) -> AnswerGroup:
    """Label and/or finalize a group (contract §7/§9).

    ``finalized`` marks the unit the grading workspace will present;
    ``label`` is a reviewer annotation. A label edit converts the group
    to ``origin=manual`` so machine recompute preserves it; finalize
    alone leaves machine proposals finalized-but-machine.
    """
    if label is None and finalized is None:
        raise exceptions.ValidationError({"detail": "Provide a label and/or finalized flag."})
    locked = _lock_run_for_edit(run)
    group = _group_in_run(locked, group_id)
    if group.revision != expected_revision:
        raise ConflictError("Group changed since you loaded it; reload and retry.")
    before = {str(group.pk): _snapshot_group(group)}
    if label is not None:
        group.label = label.strip()[:200]
        # A label is reviewed work: convert to manual so machine recompute
        # preserves it. machine_key stays for lineage (membership is
        # unchanged, so no same-key machine group can reappear).
        group.origin = GroupOrigin.MANUAL
    if finalized is not None:
        group.finalized = bool(finalized)
    group.revision = F("revision") + 1
    group.save(update_fields=["label", "finalized", "origin", "revision", "updated_at"])
    group.refresh_from_db()
    _write_group_edit(
        run=locked,
        actor=actor,
        action=(
            AnswerGroupEditAction.LABEL if label is not None else AnswerGroupEditAction.FINALIZE
        ),
        group_ids=[group.pk],
        before=before,
        after={str(group.pk): _snapshot_group(group)},
    )
    return group


@transaction.atomic
def merge_groups(
    *,
    run: AnswerGroupRun,
    actor: Any,
    group_ids: Sequence[int],
    expected_revisions: dict[int, int],
    label: str | None = None,
) -> AnswerGroup:
    """Merge two or more groups into the earliest-positioned survivor.

    All members move into the survivor (which becomes ``origin=manual``
    with no ``machine_key``); absorbed groups are deleted. Every listed
    group must appear in ``expected_revisions``.
    """
    locked = _lock_run_for_edit(run)
    ids: list[int] = []
    for gid in group_ids:
        if int(gid) not in ids:
            ids.append(int(gid))
    if len(ids) < 2:
        raise exceptions.ValidationError({"group_ids": "Select at least two groups to merge."})
    groups = [_group_in_run(locked, gid) for gid in ids]
    _check_group_revisions(groups, expected_revisions)
    survivor = min(groups, key=lambda g: (g.position, g.pk))
    absorbed = [g for g in groups if g.pk != survivor.pk]
    before = {str(g.pk): _snapshot_group(g) for g in groups}
    for group in absorbed:
        for member in list(group.members.order_by("position", "id")):
            member.group = survivor
            member.origin = GroupOrigin.MANUAL
            member.save(update_fields=["group", "origin"])
        group.delete()
    _mark_human_structure(survivor)
    if label is not None:
        survivor.label = label.strip()[:200]
        survivor.save(update_fields=["label", "updated_at"])
    _reseat_members(survivor)
    survivor.refresh_from_db()
    _write_group_edit(
        run=locked,
        actor=actor,
        action=AnswerGroupEditAction.MERGE,
        group_ids=ids,
        before=before,
        after={str(survivor.pk): _snapshot_group(survivor)},
    )
    return survivor


@transaction.atomic
def split_group(
    *,
    run: AnswerGroupRun,
    group_id: int,
    actor: Any,
    expected_revision: int,
    member_version_ids: Sequence[int],
    label: str = "",
) -> tuple[AnswerGroup | None, AnswerGroup]:
    """Move selected members of a group into a new manual group.

    Returns ``(source_or_none, new_group)`` — the source is ``None``
    when every member moved out and the emptied group was deleted.
    """
    locked = _lock_run_for_edit(run)
    group = _group_in_run(locked, group_id)
    if group.revision != expected_revision:
        raise ConflictError("Group changed since you loaded it; reload and retry.")
    vids: list[int] = []
    for vid in member_version_ids:
        if int(vid) not in vids:
            vids.append(int(vid))
    if not vids:
        raise exceptions.ValidationError(
            {"submission_version_ids": "Select at least one answer to split off."}
        )
    member_vids = set(_member_version_ids(group))
    unknown = [vid for vid in vids if vid not in member_vids]
    if unknown:
        raise exceptions.ValidationError(
            {"submission_version_ids": "Answers must belong to this group."}
        )
    before = {str(group.pk): _snapshot_group(group)}
    new_group = AnswerGroup.objects.create(
        run=locked,
        origin=GroupOrigin.MANUAL,
        label=label.strip()[:200],
        position=_next_group_position(locked),
    )
    for position, vid in enumerate(vids):
        AnswerGroupMember.objects.filter(run=locked, group=group, submission_version_id=vid).update(
            group=new_group, origin=GroupOrigin.MANUAL, position=position
        )
    _reseat_members(group)
    source_survives = AnswerGroupMember.objects.filter(group=group).exists()
    source_pk = group.pk
    if source_survives:
        _mark_human_structure(group)
        group.refresh_from_db()
    else:
        group.delete()
    _write_group_edit(
        run=locked,
        actor=actor,
        action=AnswerGroupEditAction.SPLIT,
        group_ids=[gid for gid in (source_pk, new_group.pk) if gid],
        before=before,
        after={
            **(
                {str(source_pk): _snapshot_group(group)}
                if source_survives
                else {str(source_pk): {"id": source_pk, "deleted": True}}
            ),
            str(new_group.pk): _snapshot_group(new_group),
        },
        detail={"submission_version_ids": vids},
    )
    return (group if source_survives else None), new_group


@transaction.atomic
def move_answer(
    *,
    run: AnswerGroupRun,
    actor: Any,
    submission_version_id: int,
    target_group_id: int | None,
    expected_revisions: dict[int, int],
) -> AnswerGroup | None:
    """Move one answer into another group, a new position, or ungrouped.

    ``target_group_id=None`` removes the answer from its group
    (``ungrouped``). Both the source and target groups — every existing
    group whose membership changes — must appear in
    ``expected_revisions``. Unlike create/merge, an explicit move may
    place even a non-comparable answer (blank/unreadable/unsupported/
    failed) into a group: the reviewer can see what the machine could
    not and override it (contract §7 manual edits).
    """
    locked = _lock_run_for_edit(run)
    version_id = int(submission_version_id)
    rec = _recognition_in_run(locked, version_id)
    source_member = (
        AnswerGroupMember.objects.filter(run=locked, submission_version_id=version_id)
        .select_related("group")
        .first()
    )
    target = _group_in_run(locked, int(target_group_id)) if target_group_id is not None else None
    if source_member is not None and target is not None and source_member.group_id == target.pk:
        raise exceptions.ValidationError(
            {"target_group_id": "The answer already belongs to this group."}
        )
    if source_member is None and target is None:
        raise exceptions.ValidationError({"detail": "Nothing to move: the answer is ungrouped."})
    touched: list[AnswerGroup] = []
    seen: set[int] = set()
    for group in (
        source_member.group if source_member is not None else None,
        target,
    ):
        if group is not None and group.pk not in seen:
            seen.add(group.pk)
            touched.append(group)
    _check_group_revisions(touched, expected_revisions)
    before = {str(g.pk): _snapshot_group(g) for g in touched}
    if source_member is not None:
        source_member.delete()
    if target is not None:
        position = (
            AnswerGroupMember.objects.filter(group=target)
            .order_by("-position")
            .values_list("position", flat=True)
            .first()
        )
        AnswerGroupMember.objects.create(
            run=locked,
            group=target,
            submission_version_id=version_id,
            packet=rec.packet,
            version_checksum=rec.version_checksum,
            origin=GroupOrigin.MANUAL,
            position=(position or 0) + 1,
        )
    _sync_grouped_statuses(locked, {version_id})
    touched_ids = [g.pk for g in touched]
    after: dict[str, Any] = {}
    for group in touched:
        group_pk = group.pk
        if AnswerGroupMember.objects.filter(group=group).exists():
            _mark_human_structure(group)
            _reseat_members(group)
            group.refresh_from_db()
            after[str(group_pk)] = _snapshot_group(group)
        else:
            group.delete()
            after[str(group_pk)] = {"id": group_pk, "deleted": True}
    _write_group_edit(
        run=locked,
        actor=actor,
        action=AnswerGroupEditAction.MOVE,
        group_ids=touched_ids,
        before=before,
        after=after,
        detail={"submission_version_id": version_id},
    )
    if target is not None:
        target.refresh_from_db()
        return target
    return None


@transaction.atomic
def delete_group(
    *,
    run: AnswerGroupRun,
    group_id: int,
    actor: Any,
    expected_revision: int,
) -> None:
    """Delete one group and return every member to ``ungrouped``.

    Membership rows are removed with the group; the recognition statuses
    are then resynced so the answers appear under "Other answers" for
    manual regrouping. Existing per-answer grading results are untouched.
    """
    locked = _lock_run_for_edit(run)
    group = _group_in_run(locked, group_id)
    if group.revision != expected_revision:
        raise ConflictError("Group changed since you loaded it; reload and retry.")
    before = {str(group.pk): _snapshot_group(group)}
    group_pk = group.pk
    version_ids = set(_member_version_ids(group))
    group.delete()
    _sync_grouped_statuses(locked, version_ids)
    _write_group_edit(
        run=locked,
        actor=actor,
        action=AnswerGroupEditAction.DELETE,
        group_ids=[group_pk],
        before=before,
        after={str(group_pk): {"id": group_pk, "deleted": True}},
    )


@transaction.atomic
def move_answers(
    *,
    run: AnswerGroupRun,
    actor: Any,
    submission_version_ids: Sequence[int],
    target_group_id: int | None,
    expected_revisions: dict[int, int],
) -> AnswerGroup | None:
    """Move several answers into a group (or back to ungrouped) at once.

    Bulk form of :func:`move_answer` for the "Move selected to" group
    action: one transaction, one revision check across every touched
    group, one audit entry. Answers already in the target group are
    skipped; ungrouped answers with no target contribute nothing.
    """
    locked = _lock_run_for_edit(run)
    vids: list[int] = []
    for raw in submission_version_ids:
        vid = int(raw)
        if vid not in vids:
            vids.append(vid)
    if not vids:
        raise exceptions.ValidationError({"submission_version_ids": "Select at least one answer."})
    target = _group_in_run(locked, int(target_group_id)) if target_group_id is not None else None
    recs = {vid: _recognition_in_run(locked, vid) for vid in vids}
    sources = {
        m.submission_version_id: m.group_id
        for m in AnswerGroupMember.objects.filter(run=locked, submission_version_id__in=vids)
    }
    target_id = target.pk if target is not None else None
    # Effective moves only: skip answers already in the target and
    # ungrouped answers when no target was chosen.
    effective = [
        vid
        for vid in vids
        if sources.get(vid) != target_id and not (vid not in sources and target is None)
    ]
    if not effective:
        raise exceptions.ValidationError({"detail": "Nothing to move."})
    group_ids = {sources[vid] for vid in effective if vid in sources}
    if target is not None:
        group_ids.add(target.pk)
    touched = [_group_in_run(locked, gid) for gid in sorted(group_ids)]
    _check_group_revisions(touched, expected_revisions)
    before = {str(g.pk): _snapshot_group(g) for g in touched}

    source_members = {
        m.submission_version_id: m
        for m in AnswerGroupMember.objects.filter(run=locked, submission_version_id__in=effective)
    }
    for vid in effective:
        member = source_members.get(vid)
        if member is not None:
            member.delete()
    if target is not None:
        position = (
            AnswerGroupMember.objects.filter(group=target)
            .order_by("-position")
            .values_list("position", flat=True)
            .first()
        )
        next_position = (position or 0) + 1
        for vid in effective:
            rec = recs[vid]
            AnswerGroupMember.objects.create(
                run=locked,
                group=target,
                submission_version_id=vid,
                packet=rec.packet,
                version_checksum=rec.version_checksum,
                origin=GroupOrigin.MANUAL,
                position=next_position,
            )
            next_position += 1
    _sync_grouped_statuses(locked, set(effective))
    touched_ids = [g.pk for g in touched]
    after: dict[str, Any] = {}
    for group in touched:
        group_pk = group.pk
        if AnswerGroupMember.objects.filter(group=group).exists():
            _mark_human_structure(group)
            _reseat_members(group)
            group.refresh_from_db()
            after[str(group_pk)] = _snapshot_group(group)
        else:
            group.delete()
            after[str(group_pk)] = {"id": group_pk, "deleted": True}
    _write_group_edit(
        run=locked,
        actor=actor,
        action=AnswerGroupEditAction.MOVE,
        group_ids=touched_ids,
        before=before,
        after=after,
        detail={
            "submission_version_ids": effective,
            "target_group_id": target_id,
        },
    )
    if target is not None:
        target.refresh_from_db()
        return target
    return None


# --- Group grading (P13-02, contract §9, PLAN.md §3/§5) ------------------------
#
# A finalized group is the unit the grading workspace presents.
# Applying a grade fans out to every member's own ``GradingResult``
# through the standard transactional save path (``grading.services``):
# each member gets its own result row and append-only audit entries —
# there is no group-level score, and groups never affect review approval
# or export eligibility. The grade inputs come from the request, never
# copied from a member's existing result. Every member result remains
# independently editable afterwards, and later membership edits never
# rewrite already-saved scores. Ungrouped answers are simply absent
# here and grade individually through the normal result endpoints.


def _group_members(group: AnswerGroup) -> list[AnswerGroupMember]:
    """A group's members in display order with student/version provenance."""
    return list(
        AnswerGroupMember.objects.filter(group=group)
        .select_related(
            "submission_version__submission__enrollment__student",
            "submission_version__submission__enrollment__course",
        )
        .order_by("position", "id")
    )


def _result_documents_for(
    members: Sequence[AnswerGroupMember], question: Question
) -> dict[int, dict[str, Any]]:
    """Current grading result documents keyed by submission-version id."""
    version_ids = [m.submission_version_id for m in members]
    if not version_ids:
        return {}
    return {
        result.version_id: grading_services.result_document(result)
        for result in GradingResult.objects.filter(version_id__in=version_ids, question=question)
    }


def _grading_group_payload(
    run: AnswerGroupRun,
    group: AnswerGroup,
    *,
    members: Sequence[AnswerGroupMember] | None = None,
    result_docs: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """One finalized group's grading payload: members + current results.

    This is the "preview of affected answers" (contract §9): the grading
    workspace lists exactly these members before applying a grade, and
    each member's existing result (id/revision/score) so the reviewer
    sees what will be overwritten.
    """
    if members is None:
        members = _group_members(group)
    if result_docs is None:
        result_docs = _result_documents_for(members, run.question)
    return {
        "run_id": run.pk,
        "run_status": run.status,
        "run_stale": run.stale,
        "run_stale_reason": run.stale_reason,
        "group": {
            "id": group.pk,
            "label": group.label,
            "origin": group.origin,
            "position": group.position,
            "finalized": group.finalized,
            "revision": group.revision,
        },
        "member_count": len(members),
        "members": [
            {
                "submission_version_id": member.submission_version_id,
                "submission_id": member.submission_version.submission_id,
                "student_name": member.submission_version.submission.display_name,
                "result": result_docs.get(member.submission_version_id),
            }
            for member in members
        ],
    }


def finalized_grading_groups(
    *,
    assignment: Assignment,
    question: Question,
    version_id: int | None = None,
) -> list[dict[str, Any]]:
    """Finalized groups for a leaf question, newest run first.

    The grading workspace uses this to present finalized groups as
    units; ``version_id`` narrows to the group containing that answer
    (a version sits in at most one group per run). Only ``finalized``
    groups appear — proposals are not gradable units (contract §9).
    Stale runs stay listed with their stale flags so the UI can warn.
    """
    leaf = leaf_question(assignment, question)
    groups = list(
        AnswerGroup.objects.filter(run__assignment=assignment, run__question=leaf, finalized=True)
        .select_related("run")
        .order_by("-run__created_at", "-run__id", "position", "id")
    )
    if not groups:
        return []
    members = list(
        AnswerGroupMember.objects.filter(group__in=groups)
        .select_related(
            "submission_version__submission__enrollment__student",
            "submission_version__submission__enrollment__course",
        )
        .order_by("group_id", "position", "id")
    )
    by_group: dict[int, list[AnswerGroupMember]] = {}
    for member in members:
        by_group.setdefault(member.group_id, []).append(member)
    all_members = [m for group_members in by_group.values() for m in group_members]
    result_docs = _result_documents_for(all_members, leaf)
    payloads: list[dict[str, Any]] = []
    for group in groups:
        group_members = by_group.get(group.pk, [])
        if version_id is not None and all(
            m.submission_version_id != version_id for m in group_members
        ):
            continue
        payloads.append(
            _grading_group_payload(group.run, group, members=group_members, result_docs=result_docs)
        )
    return payloads


def group_grade_preview(*, run: AnswerGroupRun, group_id: int) -> dict[str, Any]:
    """The affected-answers preview for one finalized group (contract §9)."""
    group = _group_in_run(run, group_id)
    if not group.finalized:
        raise exceptions.ValidationError({"detail": "Finalize the group before grading it."})
    return _grading_group_payload(run, group)


@transaction.atomic
def apply_group_grade(
    *,
    run: AnswerGroupRun,
    group_id: int,
    actor: Any,
    selected_item_ids: Sequence[int] = (),
    manual_score: Any = None,
    adjustment: Any = None,
    comment: str = "",
) -> dict[str, Any]:
    """Apply one grade to every member of a finalized group (contract §9).

    The run row lock serializes against group edits and in-flight
    analysis; the group must be ``finalized``. Each member's result is
    written through ``grading.services`` create/update — points
    validation, leaf-only scoring, eligibility re-checks, per-result
    audit entries, and the assignment ``grading_revision`` bump all
    apply unchanged. Member results that already exist are updated
    under their current revision inside this transaction: a concurrent
    per-answer save that lands first makes the CAS fail and the whole
    apply rolls back (409), never a partial fan-out. A member whose
    locked result already exactly matches the supplied inputs and
    recomputed score is returned unchanged instead of being rewritten,
    so grading one answer and then applying that same grade to its
    group does not append a duplicate no-op audit entry. The supplied
    inputs fully specify each member's grade — the group grade is not
    derived from any member's prior result.

    Lock order matters: the assignment row is taken BEFORE the run row.
    Every grading save and submission-state mutation roots on the
    assignment lock, and ``_mark_grouping_stale`` updates run rows while
    holding it — taking the run lock first would invert that order and
    deadlock against exclusion/acknowledgment.
    """
    Assignment.objects.select_for_update().get(pk=run.assignment_id)
    locked = _lock_run_for_edit(run)
    if locked.question.assignment_id != locked.assignment_id:
        raise exceptions.ValidationError(
            {"detail": "The run's question does not belong to this assignment."}
        )
    group = _group_in_run(locked, group_id)
    if not group.finalized:
        raise exceptions.ValidationError({"detail": "Finalize the group before grading it."})
    members = _group_members(group)
    if not members:
        raise exceptions.ValidationError({"detail": "The group has no answers to grade."})
    question = locked.question
    item_ids = [int(i) for i in selected_item_ids]
    results: list[dict[str, Any]] = []
    for member in members:
        version = member.submission_version
        existing = GradingResult.objects.filter(version=version, question=question).first()
        if existing is None:
            result = grading_services.create_result(
                version=version,
                question=question,
                actor=actor,
                expected_revision=0,
                selected_item_ids=item_ids,
                manual_score=manual_score,
                adjustment=adjustment,
                comment=comment,
            )
        else:
            result = grading_services.update_result(
                result=existing,
                actor=actor,
                expected_revision=existing.revision,
                selected_item_ids=item_ids,
                manual_score=manual_score,
                adjustment=adjustment,
                comment=comment,
                skip_if_unchanged=True,
            )
        results.append(grading_services.result_document(result))
    return {
        "group": _grading_group_payload(locked, group)["group"],
        "member_count": len(results),
        "results": results,
    }


# --- Job plumbing ------------------------------------------------------------


def _grouping_item_keys(course: Any, lms_connection: Any) -> list[str]:
    """One job item per unanswered eligible answer across active runs."""
    if course is None:
        return []
    keys: list[str] = []
    runs = AnswerGroupRun.objects.filter(
        assignment__course=course,
        status__in=(RunStatus.QUEUED, RunStatus.RUNNING),
    ).select_related("assignment")
    for run in runs:
        keys.extend(_pending_keys_for_run(run))
    return keys


def _grouping_items_abandoned(job: Job, keys: Sequence[str], reason: str) -> None:
    """Terminal-mark runs whose pending items were skipped.

    Cancelled jobs leave their runs ``cancelled``; revoked jobs (the
    requester lost access) fail them — either way the run reaches a
    terminal state instead of dangling ``running`` forever.
    """
    run_ids: set[int] = set()
    for key in keys:
        try:
            run_ids.add(int(str(key).split(":", 1)[0]))
        except (ValueError, IndexError):
            continue
    if not run_ids:
        return
    terminal = RunStatus.CANCELLED if reason == "cancelled" else RunStatus.FAILED
    AnswerGroupRun.objects.filter(
        pk__in=run_ids, status__in=(RunStatus.QUEUED, RunStatus.RUNNING)
    ).update(
        status=terminal,
        finished_at=timezone.now(),
        error="" if reason == "cancelled" else "Requester is no longer authorized.",
    )


register_job_kind(
    KIND_GROUPING_RUN,
    process_answer_item,
    item_keys=_grouping_item_keys,
    queue="heavy",
    on_abandoned=_grouping_items_abandoned,
    member_roles=(CourseMember.Role.INSTRUCTOR, CourseMember.Role.TA),
    item_parallelism=settings.GROUPING_ITEM_PARALLELISM,
)
