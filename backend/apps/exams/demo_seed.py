"""Deterministic exam-mode demo data for the offline fixture dataset.

Invoked by ``apps.lms.demo.seed_demo`` so the demo environment exercises
the Phase 3 uploaded-exam workflow — template revision with identity
regions, two READY scan batches, and candidate packets awaiting
instructor matching on Verify Matches. Everything is created at the
model layer (no job dispatch, no OCR), so the demo needs no workers;
packets stay ``candidate`` for the walkthrough. Object keys live under
the ``demo/`` prefix so ``reset_demo`` removes them with the rest of
the fixture tree. Idempotent via ``get_or_create`` on natural keys.
"""

import hashlib
from typing import Any

from django.utils import timezone

from apps.courses.models import Course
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
from apps.lms.models import Assignment, Enrollment
from apps.lms.pdf_fixtures import PdfPage, build_pdf
from apps.storage import default_store

# The demo template is a 3-page answer sheet: identity lines on page 1,
# two content pages. Batches are 6 pages → two packets each.
PACKET_PAGE_COUNT = 3
PAGE_GEOMETRY = [{"width_pt": 612.0, "height_pt": 792.0}] * PACKET_PAGE_COUNT
BATCH_PAGE_COUNT = PACKET_PAGE_COUNT * 2

# Normalized [x, y, w, h] regions over the identity lines printed near
# the top of packet page 1 (build_pdf places "Printed Name"/"NUID" text
# at ~x=72pt with baselines ~690/672pt on a 612x792pt page).
DEMO_REGIONS = [
    {"kind": RegionKind.NAME, "page": 0, "rect": [0.07, 0.115, 0.6, 0.045]},
    {"kind": RegionKind.ID, "page": 0, "rect": [0.07, 0.14, 0.6, 0.045]},
]

# Two 6-page batches → four candidate packets total.
_BATCHES = ("batch-a.pdf", "batch-b.pdf")
PACKETS_PER_BATCH = BATCH_PAGE_COUNT // PACKET_PAGE_COUNT


def _packet_pages(batch_label: str, packet_index: int) -> list[PdfPage]:
    tag = f"{batch_label} packet {packet_index + 1}"
    return [
        PdfPage(
            f"Exam 1 - Answer Sheet ({tag})",
            (
                "Printed Name: ______________________________",
                "NUID: _______________________________________",
                "Show all work. Calculators permitted.",
            ),
        ),
        PdfPage(
            f"Exam 1 - Page 2 ({tag})",
            ("Answer all questions in the space provided.",),
        ),
        PdfPage(
            f"Exam 1 - Page 3 ({tag})",
            ("Work may continue on this page.",),
        ),
    ]


def _batch_pdf(batch_label: str) -> bytes:
    pages: list[PdfPage] = []
    for packet_index in range(PACKETS_PER_BATCH):
        pages.extend(_packet_pages(batch_label, packet_index))
    return build_pdf(pages)


def _packet_pdf(batch_label: str, packet_index: int) -> bytes:
    return build_pdf(_packet_pages(batch_label, packet_index))


def _blank_template_pdf() -> bytes:
    return build_pdf(
        [
            PdfPage(
                "Exam 1 - Blank Answer Sheet",
                (
                    "Printed Name: ______________________________",
                    "NUID: _______________________________________",
                ),
            ),
            PdfPage("Exam 1 - Page 2", ("Answer all questions.",)),
            PdfPage("Exam 1 - Page 3", ("Work may continue on this page.",)),
        ]
    )


def _put_demo_pdf(object_key: str, content: bytes) -> tuple[str, int]:
    digest = hashlib.sha256(content).hexdigest()
    default_store.put(object_key, content)
    return digest, len(content)


# OCR-suggestion fixtures per (batch filename, packet index). These are
# deterministic demo rows — engine is honestly labeled ``demo-seed`` —
# so the Verify Matches UI can demonstrate suggestion review, an
# incorrect suggestion, ambiguity, and the unresolved/pending paths
# without running OCR. Applied only to packets still ``candidate`` with
# no suggestion, so instructor resolutions are never overwritten.
_SUGGESTION_FIXTURES = {
    ("batch-a.pdf", 0): "suggested_casey",
    ("batch-a.pdf", 1): "ambiguous",
    ("batch-b.pdf", 0): "unresolved",
    ("batch-b.pdf", 1): "pending",
}

_DEMO_ENGINE = "demo-seed"
_DEMO_ENGINE_VERSION = "fixture"


def _enrollment(course: Course, student_name: str) -> Enrollment:
    return Enrollment.objects.get(course=course, student__name=student_name)


def _write_identity_reads(
    packet: ExamPacket,
    revision: TemplateRevision,
    reads: list[tuple[str, str, str, float]],
) -> None:
    IdentityRead.objects.filter(packet=packet).delete()
    rects = {r["kind"]: r["rect"] for r in DEMO_REGIONS}
    for ordinal, (kind, raw, normalized, confidence) in enumerate(reads):
        IdentityRead.objects.create(
            packet=packet,
            ordinal=ordinal,
            region={"kind": kind, "page": 0, "rect": rects[kind]},
            kind=kind,
            page=0,
            template_revision=revision,
            raw_text=raw,
            normalized_text=normalized,
            confidence=confidence,
            engine=_DEMO_ENGINE,
            engine_version=_DEMO_ENGINE_VERSION,
        )


def _suggestion_blob(
    *,
    status: str,
    basis: str,
    reasons: list[str],
    revision: TemplateRevision,
    enrollment_id: int | None = None,
    reads: int = 0,
) -> dict[str, Any]:
    return {
        "status": status,
        "basis": basis,
        "enrollment_id": enrollment_id,
        "reasons": reasons,
        "template_revision": revision.pk,
        "engine": _DEMO_ENGINE,
        "engine_version": _DEMO_ENGINE_VERSION,
        "reads": reads,
        "low_confidence_reads": 0,
        "stale_reads": 0,
        "computed_at": timezone.now().isoformat(),
    }


def _apply_suggestion_fixtures(
    *,
    packet: ExamPacket,
    course: Course,
    revision: TemplateRevision,
    fixture: str,
) -> None:
    if packet.status != PacketStatus.CANDIDATE or packet.suggestion:
        return
    if fixture == "suggested_casey":
        # Incorrect suggestion: OCR "read" Casey's ID on a packet that is
        # not hers — the walkthrough overrides it to the right student.
        casey = _enrollment(course, "Casey Learner")
        _write_identity_reads(
            packet,
            revision,
            [
                ("name", "Casey Learner", "casey learner", 0.92),
                ("id", "S0001002", "0001002", 0.88),
            ],
        )
        packet.suggested_enrollment = casey
        packet.suggestion = _suggestion_blob(
            status="suggested",
            basis="id",
            reasons=["Demo fixture: ID read matched Casey Learner."],
            revision=revision,
            enrollment_id=casey.pk,
            reads=2,
        )
    elif fixture == "ambiguous":
        _write_identity_reads(
            packet,
            revision,
            [
                ("name", "Casey Learner", "casey learner", 0.81),
                ("id", "", "", 0.4),
            ],
        )
        packet.suggested_enrollment = None
        packet.suggestion = _suggestion_blob(
            status="ambiguous",
            basis="",
            reasons=[
                "Demo fixture: name evidence matches multiple roster students; ID unreadable."
            ],
            revision=revision,
            reads=2,
        )
    elif fixture == "unresolved":
        _write_identity_reads(
            packet,
            revision,
            [
                ("name", "illegible", "illegible", 0.31),
                ("id", "8B3", "8b3", 0.27),
            ],
        )
        packet.suggested_enrollment = None
        packet.suggestion = _suggestion_blob(
            status="unresolved",
            basis="",
            reasons=["Demo fixture: no confident roster match."],
            revision=revision,
            reads=2,
        )
    elif fixture == "pending":
        # No reads at all — the packet awaits an OCR run.
        packet.suggested_enrollment = None
        packet.suggestion = _suggestion_blob(
            status="pending",
            basis="",
            reasons=["Demo fixture: OCR has not run for this packet."],
            revision=revision,
            reads=0,
        )
    else:
        return
    packet.save(update_fields=["suggested_enrollment", "suggestion"])


def seed_exam_demo(*, course: Course, assignment: Assignment, actor: Any) -> dict[str, int]:
    """Create the demo exam template/batches/packets for ``assignment``.

    Returns counts for the seed summary. Safe to re-run: every row is
    ``get_or_create``d on its natural key and PDFs are deterministic.
    """
    template, _ = ExamTemplate.objects.get_or_create(
        assignment=assignment, defaults={"created_by": actor}
    )
    # Every template owns at least one TemplateVersion (ADR 0058); demo
    # data seeds a single default "A" version.
    version = template.versions.order_by("position", "id").first()
    if version is None:
        version = TemplateVersion.objects.create(
            template=template, label="A", position=0, created_by=actor
        )
    if template.current_revision_id is None:
        blank = _blank_template_pdf()
        key = f"demo/exam-templates/{course.pk}/{assignment.pk}/blank-answer-sheet.pdf"
        digest, _size = _put_demo_pdf(key, blank)
        revision = TemplateRevision.objects.create(
            template=template,
            version=version,
            revision=1,
            object_key=key,
            sha256=digest,
            page_count=PACKET_PAGE_COUNT,
            page_dimensions=list(PAGE_GEOMETRY),
            regions=list(DEMO_REGIONS),
            settings={"rotation_degrees": 0.0},
            created_by=actor,
        )
        version.current_revision = revision
        version.save(update_fields=["current_revision", "updated_at"])
        # The demo version administers every leaf question.
        from apps.exams import services as exam_services

        version.applicable_questions = exam_services._leaf_question_ids(assignment)
        version.save(update_fields=["applicable_questions"])
        template.current_revision = revision
        template.save(update_fields=["current_revision", "updated_at"])
        Assignment.objects.filter(pk=assignment.pk).update(ingestion_mode="uploaded_scans")
        assignment.ingestion_mode = "uploaded_scans"

    current = template.current_revision
    assert current is not None  # set above on first seed

    batch_count = 0
    packet_count = 0
    for filename in _BATCHES:
        batch_label = f"Batch {filename.removeprefix('batch-').removesuffix('.pdf').upper()}"
        batch_bytes = _batch_pdf(batch_label)
        batch_key = f"demo/scan-batches/{course.pk}/{assignment.pk}/{filename}"
        batch, _ = ScanBatch.objects.get_or_create(
            template=template,
            sha256=hashlib.sha256(batch_bytes).hexdigest(),
            defaults={
                "uploaded_by": actor,
                "object_key": batch_key,
                "original_filename": filename,
                "page_count": BATCH_PAGE_COUNT,
                "page_dimensions": [dict(PAGE_GEOMETRY[0]) for _ in range(BATCH_PAGE_COUNT)],
                "status": BatchStatus.READY,
                "packet_size": PACKET_PAGE_COUNT,
                "split_revision": current,
                "version": version,
            },
        )
        _put_demo_pdf(batch_key, batch_bytes)
        batch_count += 1

        for packet_index in range(PACKETS_PER_BATCH):
            packet_bytes = _packet_pdf(batch_label, packet_index)
            packet_key = (
                f"demo/exam-packets/{course.pk}/{assignment.pk}/"
                f"{filename.removesuffix('.pdf')}-p{packet_index + 1}.pdf"
            )
            packet, _ = ExamPacket.objects.get_or_create(
                batch=batch,
                packet_index=packet_index,
                defaults={
                    "template": template,
                    "version": version,
                    "assignment": assignment,
                    "page_map": [
                        packet_index * PACKET_PAGE_COUNT + i for i in range(PACKET_PAGE_COUNT)
                    ],
                    "object_key": packet_key,
                    "sha256": hashlib.sha256(packet_bytes).hexdigest(),
                    "size_bytes": len(packet_bytes),
                    "status": PacketStatus.CANDIDATE,
                },
            )
            _put_demo_pdf(packet_key, packet_bytes)
            fixture = _SUGGESTION_FIXTURES.get((filename, packet_index))
            if fixture is not None:
                _apply_suggestion_fixtures(
                    packet=packet, course=course, revision=current, fixture=fixture
                )
            packet_count += 1

    return {
        "exam_templates": 1,
        "exam_batches": batch_count,
        "exam_packets": packet_count,
    }


# --- Populated post-grading demo exam (course 3) ------------------------------
#
# ``seed_rich_exam_demo`` fills the surfaces the Phase-3 walkthrough leaves
# empty: a second exam version (ADR 0058), confirmed packets on both
# versions, a published outline, graded results on every gradable version,
# review approval, grade release, a completed export batch, a succeeded
# answer-grouping run, and exam regrade requests. Everything is created at
# the service/model layer like the rest of this module — no workers, no
# OCR, no live LMS writes (the export batch is a completed record, not a
# dispatched job).

_RICH_PACKET_PAGE_COUNT = 3
_RICH_PAGE_GEOMETRY = [{"width_pt": 612.0, "height_pt": 792.0}] * _RICH_PACKET_PAGE_COUNT
_RICH_BATCH_PAGE_COUNT = _RICH_PACKET_PAGE_COUNT * 2

# (version label, batch filename, packet index) -> roster student name.
# "Gray Retry" intentionally has no packet: his submission stays missing.
_RICH_PACKET_STUDENTS = {
    ("A", "batch-a.pdf", 0): "Blake Student",
    ("A", "batch-a.pdf", 1): "Casey Learner",
    ("A", "batch-b.pdf", 0): "Emery Zero",
    ("A", "batch-b.pdf", 1): None,  # stays candidate for Verify Matches
    ("B", "batch-c.pdf", 0): "Drew Missing",
    ("B", "batch-c.pdf", 1): "Frank Files",
}
_RICH_BATCHES = {"A": ("batch-a.pdf", "batch-b.pdf"), "B": ("batch-c.pdf",)}

# Per-student rubric picks: (q1 entry title, q2 entry title, comment).
_Q1_PARTIAL = "Partial credit - definitions mostly correct"
_Q1_FULL = "Full credit - all definitions"
_Q2_PARTIAL = "Partial credit - application incomplete"
_Q2_FULL = "Full credit - correct application"
_RICH_GRADES = {
    "Blake Student": (_Q1_FULL, _Q2_FULL, "All definitions correct; application is sound."),
    "Casey Learner": (
        _Q1_PARTIAL,
        _Q2_FULL,
        "One definition is imprecise; application is correct.",
    ),
    "Drew Missing": (
        _Q1_FULL,
        _Q2_PARTIAL,
        "Definitions are exact; the application step is missing.",
    ),
    "Emery Zero": (_Q1_FULL, _Q2_FULL, "Complete and well justified."),
    "Frank Files": (_Q1_PARTIAL, _Q2_PARTIAL, "Several definitions are vague."),
}


def _rich_packet_pages(version_label: str, batch_label: str, packet_index: int) -> list[PdfPage]:
    tag = f"{batch_label} packet {packet_index + 1}"
    return [
        PdfPage(
            f"Exam 3 - Answer Sheet ({tag})",
            (
                f"Version {version_label}",
                "Printed Name: ______________________________",
                "NUID: _______________________________________",
            ),
        ),
        PdfPage(
            f"Exam 3 - Page 2 ({tag})",
            ("Question 1 - Definitions: answer in the space below.",),
        ),
        PdfPage(
            f"Exam 3 - Page 3 ({tag})",
            ("Question 2 - Application: show your work.",),
        ),
    ]


def _rich_regions(q1_id: int, q2_id: int) -> list[dict[str, Any]]:
    return [
        {"kind": RegionKind.NAME, "page": 0, "rect": [0.07, 0.115, 0.6, 0.045]},
        {"kind": RegionKind.ID, "page": 0, "rect": [0.07, 0.14, 0.6, 0.045]},
        {"kind": RegionKind.MARKER, "page": 0, "rect": [0.07, 0.92, 0.2, 0.04]},
        {
            "kind": RegionKind.QUESTION,
            "page": 1,
            "question_id": q1_id,
            "rect": [0.07, 0.1, 0.86, 0.7],
        },
        {
            "kind": RegionKind.QUESTION,
            "page": 2,
            "question_id": q2_id,
            "rect": [0.07, 0.1, 0.86, 0.7],
        },
    ]


def _rich_blank_pdf(version_label: str) -> bytes:
    return build_pdf(
        [
            PdfPage(
                f"Exam 3 - Blank Answer Sheet ({version_label})",
                (
                    f"Version {version_label}",
                    "Printed Name: ______________________________",
                    "NUID: _______________________________________",
                ),
            ),
            PdfPage("Exam 3 - Page 2", ("Answer all questions.",)),
            PdfPage("Exam 3 - Page 3", ("Work may continue on this page.",)),
        ]
    )


def _ensure_rich_version(
    *,
    template: ExamTemplate,
    course: Course,
    assignment: Assignment,
    actor: Any,
    label: str,
    position: int,
    marker_text: str,
    question_ids: list[int],
) -> TemplateVersion:
    """One exam version with its own revision chain (ADR 0058)."""
    version = template.versions.filter(label=label).first()
    if version is None:
        version = TemplateVersion.objects.create(
            template=template,
            label=label,
            position=position,
            created_by=actor,
            marker_texts=[marker_text],
        )
    if version.current_revision_id is None:
        regions = _rich_regions(*question_ids)
        blank = _rich_blank_pdf(label)
        key = f"demo/exam-templates/{course.pk}/{assignment.pk}/blank-answer-sheet-v{label}.pdf"
        digest, _size = _put_demo_pdf(key, blank)
        revision = TemplateRevision.objects.create(
            template=template,
            version=version,
            revision=1,
            object_key=key,
            sha256=digest,
            page_count=_RICH_PACKET_PAGE_COUNT,
            page_dimensions=list(_RICH_PAGE_GEOMETRY),
            regions=regions,
            settings={"rotation_degrees": 0.0},
            created_by=actor,
        )
        version.current_revision = revision
        version.applicable_questions = list(question_ids)
        version.marker_texts = [marker_text]
        version.save(
            update_fields=[
                "current_revision",
                "applicable_questions",
                "marker_texts",
                "updated_at",
            ]
        )
    return version


def _rich_batch_label(version_label: str, filename: str) -> str:
    stem = filename.removeprefix("batch-").removesuffix(".pdf").upper()
    return f"Batch {stem} ({version_label})"


def _seed_rich_batch(
    *,
    template: ExamTemplate,
    version: TemplateVersion,
    revision: TemplateRevision,
    course: Course,
    assignment: Assignment,
    filename: str,
) -> ScanBatch:
    version_label = version.label
    batch_label = _rich_batch_label(version_label, filename)
    pages: list[PdfPage] = []
    for packet_index in range(PACKETS_PER_BATCH):
        pages.extend(_rich_packet_pages(version_label, batch_label, packet_index))
    batch_bytes = build_pdf(pages)
    batch_key = f"demo/scan-batches/{course.pk}/{assignment.pk}/v{version_label}/{filename}"
    batch, _ = ScanBatch.objects.get_or_create(
        template=template,
        version=version,
        sha256=hashlib.sha256(batch_bytes).hexdigest(),
        defaults={
            "uploaded_by": None,
            "object_key": batch_key,
            "original_filename": filename,
            "page_count": _RICH_BATCH_PAGE_COUNT,
            "page_dimensions": [
                dict(_RICH_PAGE_GEOMETRY[0]) for _ in range(_RICH_BATCH_PAGE_COUNT)
            ],
            "status": BatchStatus.READY,
            "packet_size": _RICH_PACKET_PAGE_COUNT,
            "split_revision": revision,
        },
    )
    _put_demo_pdf(batch_key, batch_bytes)
    return batch


def _seed_rich_packet(
    *,
    batch: ScanBatch,
    template: ExamTemplate,
    version: TemplateVersion,
    assignment: Assignment,
    course: Course,
    filename: str,
    packet_index: int,
    student_name: str | None,
) -> ExamPacket:
    version_label = version.label
    batch_label = _rich_batch_label(version_label, filename)
    packet_bytes = build_pdf(_rich_packet_pages(version_label, batch_label, packet_index))
    packet_key = (
        f"demo/exam-packets/{course.pk}/{assignment.pk}/v{version_label}/"
        f"{filename.removesuffix('.pdf')}-p{packet_index + 1}.pdf"
    )
    packet, _ = ExamPacket.objects.get_or_create(
        batch=batch,
        packet_index=packet_index,
        defaults={
            "template": template,
            "version": version,
            "assignment": assignment,
            "page_map": [
                packet_index * _RICH_PACKET_PAGE_COUNT + i for i in range(_RICH_PACKET_PAGE_COUNT)
            ],
            "object_key": packet_key,
            "sha256": hashlib.sha256(packet_bytes).hexdigest(),
            "size_bytes": len(packet_bytes),
            "status": PacketStatus.CANDIDATE,
        },
    )
    _put_demo_pdf(packet_key, packet_bytes)
    _apply_rich_suggestion(packet=packet, course=course, student_name=student_name)
    return packet


def _apply_rich_suggestion(*, packet: ExamPacket, course: Course, student_name: str | None) -> None:
    """Demo OCR evidence for one packet; never confirms anything itself."""
    if packet.status != PacketStatus.CANDIDATE or packet.suggestion:
        return
    template_version = packet.version
    revision = template_version.current_revision if template_version else None
    if revision is None:
        return
    if student_name is None:
        # Unread OCR: the packet waits in the pending queue.
        packet.suggested_enrollment = None
        packet.suggestion = _suggestion_blob(
            status="pending",
            basis="",
            reasons=["Demo fixture: OCR has not run for this packet."],
            revision=revision,
            reads=0,
        )
        packet.save(update_fields=["suggested_enrollment", "suggestion"])
        return
    enrollment = _enrollment(course, student_name)
    _write_identity_reads(
        packet,
        revision,
        [
            ("name", student_name, student_name.lower(), 0.9),
            ("id", enrollment.student.sis_user_id or "", "", 0.85),
        ],
    )
    packet.suggested_enrollment = enrollment
    packet.suggestion = _suggestion_blob(
        status="suggested",
        basis="id",
        reasons=[f"Demo fixture: ID read matched {student_name}."],
        revision=revision,
        enrollment_id=enrollment.pk,
        reads=2,
    )
    packet.save(update_fields=["suggested_enrollment", "suggestion"])


def _rich_ensure_outline(*, assignment: Assignment, actor: Any) -> tuple[Any, Any]:
    """Publish the two-leaf demo outline once; return (q1, q2)."""
    from decimal import Decimal

    from apps.assignments import services as outline_services
    from apps.assignments.models import OutlinePublication, Question, RubricEntry

    if OutlinePublication.objects.filter(assignment=assignment).exists():
        q1 = Question.objects.get(
            assignment=assignment, title="Question 1 - Definitions", parent__isnull=True
        )
        q2 = Question.objects.get(
            assignment=assignment, title="Question 2 - Application", parent__isnull=True
        )
        return q1, q2
    q1 = outline_services.create_question(
        assignment=assignment,
        title="Question 1 - Definitions",
        points=Decimal("60.00"),
        position=0,
    )
    q2 = outline_services.create_question(
        assignment=assignment,
        title="Question 2 - Application",
        points=Decimal("40.00"),
        position=1,
    )
    outline_services.create_rubric_entry(
        question=q1,
        kind=RubricEntry.Kind.ITEM,
        title="Partial credit - definitions mostly correct",
        points=Decimal("45.00"),
    )
    outline_services.create_rubric_entry(
        question=q1,
        kind=RubricEntry.Kind.ITEM,
        title="Full credit - all definitions",
        points=Decimal("60.00"),
    )
    outline_services.create_rubric_entry(
        question=q2,
        kind=RubricEntry.Kind.ITEM,
        title="Partial credit - application incomplete",
        points=Decimal("30.00"),
    )
    outline_services.create_rubric_entry(
        question=q2,
        kind=RubricEntry.Kind.ITEM,
        title="Full credit - correct application",
        points=Decimal("40.00"),
    )
    outline_services.publish_outline(assignment=assignment, actor=actor)
    return q1, q2


def _rich_confirm_packets(
    *,
    template: ExamTemplate,
    course: Course,
    assignment: Assignment,
    actor: Any,
) -> list[ExamPacket]:
    """Confirm every mapped packet; returns confirmed packets in order."""
    from apps.exams import matching

    confirmed: list[ExamPacket] = []
    for version in template.versions.order_by("position", "id"):
        for batch in version.scan_batches.order_by("id"):
            for packet in batch.packets.order_by("packet_index"):
                student_name = _RICH_PACKET_STUDENTS.get(
                    (version.label, batch.original_filename, packet.packet_index)
                )
                if student_name is None or packet.status == PacketStatus.CONFIRMED:
                    continue
                enrollment = _enrollment(course, student_name)
                matching.confirm_packet(packet=packet, enrollment=enrollment, actor=actor)
                packet.refresh_from_db()
                confirmed.append(packet)
    return confirmed


def _rich_grade_confirmed(
    *,
    assignment: Assignment,
    course: Course,
    actor: Any,
    q1: Any,
    q2: Any,
) -> dict[int, Any]:
    """Grade every confirmed packet's active version; returns version->packet."""
    from apps.assignments.models import RubricEntry
    from apps.grading import services as grading_services
    from apps.grading.models import GradingResult
    from apps.lms.models import Submission

    graded: dict[int, Any] = {}
    packets = ExamPacket.objects.filter(
        assignment=assignment, status=PacketStatus.CONFIRMED
    ).select_related("enrollment__student")
    for packet in packets:
        assert packet.enrollment is not None
        submission = Submission.objects.filter(
            assignment=assignment, enrollment=packet.enrollment
        ).first()
        if submission is None:
            continue
        version = grading_services.active_version(submission)
        if version is None or version.pk in graded:
            continue
        graded[version.pk] = packet
        student_name = packet.enrollment.student.name
        q1_title, q2_title, comment = _RICH_GRADES[student_name]
        for question, entry_title in (
            (q1, q1_title),
            (q2, q2_title),
        ):
            if GradingResult.objects.filter(version=version, question=question).exists():
                continue
            entry = RubricEntry.objects.get(question=question, title=entry_title)
            grading_services.create_result(
                version=version,
                question=question,
                actor=actor,
                selected_item_ids=[entry.pk],
                comment=comment,
            )
    return graded


def _rich_review_and_export(
    *,
    assignment: Assignment,
    course: Course,
    actor: Any,
    graded_versions: dict[int, Any],
) -> None:
    """Approve review, release grades, and record a completed export batch."""
    from django.db.models import Sum

    from apps.grading import services as grading_services
    from apps.grading.models import (
        ExportBatch,
        ExportItem,
        GradingResult,
        ReviewApproval,
    )
    from apps.lms.models import SubmissionVersion

    approval = ReviewApproval.objects.filter(assignment=assignment).first()
    if approval is None:
        approval = grading_services.approve_review(assignment=assignment, actor=actor)
    grading_services.release_exam_grades(assignment=assignment, actor=actor)

    if ExportBatch.objects.filter(assignment=assignment).exists():
        return
    connection = course.lms_connection
    assert connection is not None
    batch = ExportBatch.objects.create(
        assignment=assignment,
        approval=approval,
        requested_by=actor,
        grading_revision=approval.grading_revision,
        destination={
            "provider": connection.provider,
            "base_url": connection.base_url,
            "external_assignment_id": assignment.external_assignment_id,
        },
    )
    now = timezone.now()
    for position, version_id in enumerate(sorted(graded_versions)):
        version = SubmissionVersion.objects.select_related("submission__enrollment__student").get(
            pk=version_id
        )
        submission = version.submission
        enrollment = submission.enrollment
        assert enrollment is not None
        total = GradingResult.objects.filter(version=version).aggregate(s=Sum("score"))["s"] or 0
        ExportItem.objects.create(
            batch=batch,
            submission=submission,
            position=position,
            student_name=enrollment.student.name,
            provider_user_id=enrollment.student.provider_user_id,
            intended_total=total,
            attempts=1,
            status=ExportItem.Status.ACCEPTED,
            sent_at=now,
            finished_at=now,
        )


def _rich_grouping_run(
    *,
    assignment: Assignment,
    course: Course,
    actor: Any,
    q1: Any,
    graded_versions: dict[int, Any],
) -> None:
    """A succeeded answer-grouping run with fabricated recognition evidence."""
    from apps.grouping import services as grouping_services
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

    if AnswerGroupRun.objects.filter(assignment=assignment, question=q1).exists():
        return
    AnswerQuestionConfig.objects.get_or_create(
        assignment=assignment,
        question=q1,
        defaults={
            "answer_kind": AnswerKind.SHORT_ANSWER,
            "case_policy": CasePolicy.FOLD,
            "recognizer": "rapidocr",
            "updated_by": actor,
        },
    )
    run = grouping_services.create_run(assignment=assignment, question=q1, actor=actor)
    versions = [
        v
        for v in grouping_services.eligible_versions(assignment=assignment)
        if v.pk in graded_versions
    ]
    if not versions:
        run.status = RunStatus.SUCCEEDED
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "finished_at"])
        return

    # Fabricated recognizer outcomes: three identical answers share one
    # machine group, one unique answer stays ungrouped, one read is
    # unreadable. Ungrouped/unreadable answers carry recognition rows only.
    status_by_key = {
        "mitochondria": AnswerStatus.GROUPED,
        "ribosome": AnswerStatus.UNGROUPED,
        "unreadable": AnswerStatus.UNREADABLE,
    }
    revision = assignment.exam_template.current_revision
    region: dict[str, Any] = next(
        (
            r
            for r in (revision.regions if revision else [])
            if r.get("kind") == RegionKind.QUESTION.value
            and int(r.get("question_id") or -1) == q1.pk
        ),
        {},
    )
    answer_keys = ["mitochondria", "mitochondria", "mitochondria", "ribosome", "unreadable"]
    groups: dict[str, AnswerGroup] = {}
    now = timezone.now()
    for index, version in enumerate(versions):
        packet = graded_versions[version.pk]
        key = answer_keys[index % len(answer_keys)]
        status = status_by_key[key]
        checksum = grouping_services._version_checksum(version, version.exam_packet)
        AnswerRecognition.objects.create(
            run=run,
            submission_version=version,
            packet=version.exam_packet,
            question=q1,
            status=status,
            detail="low_confidence" if status == AnswerStatus.UNREADABLE else "",
            raw_text=key if status != AnswerStatus.UNREADABLE else "~illegible~",
            normalized_text=key if status != AnswerStatus.UNREADABLE else "",
            comparison_key=key if status == AnswerStatus.GROUPED else "",
            confidence=0.4 if status == AnswerStatus.UNREADABLE else 0.9,
            engine="demo-seed",
            engine_version="fixture",
            packet_sha256=packet.sha256,
            version_checksum=checksum,
            region=region,
            page=region.get("page") if isinstance(region, dict) else None,
        )
        if status == AnswerStatus.GROUPED:
            group = groups.get(key)
            if group is None:
                group = AnswerGroup.objects.create(
                    run=run,
                    origin=GroupOrigin.MACHINE,
                    machine_key=key,
                    position=len(groups),
                    finalized=False,
                )
                groups[key] = group
            AnswerGroupMember.objects.create(
                run=run,
                group=group,
                submission_version=version,
                packet=version.exam_packet,
                version_checksum=checksum,
                origin=GroupOrigin.MACHINE,
                position=len(group.members.all()),
            )
    first_group = next(iter(groups.values()), None)
    if first_group is not None:
        member_ids = list(
            first_group.members.order_by("position", "id").values_list(
                "submission_version_id", flat=True
            )
        )
        AnswerGroupEdit.objects.create(
            run=run,
            actor=actor,
            action=AnswerGroupEditAction.FINALIZE,
            group_ids=[first_group.pk],
            detail={},
            before={
                "id": first_group.pk,
                "label": first_group.label,
                "finalized": False,
                "origin": first_group.origin,
                "machine_key": first_group.machine_key,
                "members": member_ids,
            },
            after={
                "id": first_group.pk,
                "label": first_group.label,
                "finalized": True,
                "origin": first_group.origin,
                "machine_key": first_group.machine_key,
                "members": member_ids,
            },
        )
        first_group.finalized = True
        first_group.save(update_fields=["finalized"])
    run.status = RunStatus.SUCCEEDED
    run.total_answers = len(versions)
    run.processed_answers = len(versions)
    run.engine = "demo-seed"
    run.engine_version = "fixture"
    run.finished_at = now
    run.save(
        update_fields=[
            "status",
            "total_answers",
            "processed_answers",
            "engine",
            "engine_version",
            "finished_at",
        ]
    )


def _rich_regrade_requests(
    *,
    assignment: Assignment,
    course: Course,
    actor: Any,
    learner: Any,
    q1: Any,
    q2: Any,
) -> None:
    """One pending dispute, one denied-then-redisputed chain (ADR 0071)."""
    from apps.courses.models import CourseMember
    from apps.grading import regrade as exam_regrade
    from apps.grading.models import ExamRegradeRequest
    from apps.lms.models import Submission

    enrollment = _enrollment(course, "Blake Student")
    submission = Submission.objects.filter(assignment=assignment, enrollment=enrollment).first()
    if submission is None:
        return
    membership = CourseMember.objects.filter(course=course, user=actor).first()

    if not ExamRegradeRequest.objects.filter(submission=submission, question=q1).exists():
        exam_regrade.file_exam_regrade_request(
            assignment=assignment,
            enrollment=enrollment,
            user=learner,
            question=q1,
            reason="The mitochondria definition should have earned full credit.",
        )

    latest_q2 = (
        ExamRegradeRequest.objects.filter(submission=submission, question=q2)
        .order_by("-id")
        .first()
    )
    if latest_q2 is None:
        first = exam_regrade.file_exam_regrade_request(
            assignment=assignment,
            enrollment=enrollment,
            user=learner,
            question=q2,
            reason="I believe the application answer was complete.",
        )
        if membership is not None:
            exam_regrade.resolve_exam_regrade_request(
                request=first,
                actor=actor,
                membership=membership,
                outcome=ExamRegradeRequest.Status.DENIED,
                note="The application step is missing from the scanned answer.",
            )
        first.refresh_from_db()
        latest_q2 = first
    if (
        latest_q2 is not None
        and latest_q2.status == ExamRegradeRequest.Status.DENIED
        and not ExamRegradeRequest.objects.filter(
            submission=submission, question=q2, status=ExamRegradeRequest.Status.PENDING
        ).exists()
    ):
        exam_regrade.file_exam_regrade_request(
            assignment=assignment,
            enrollment=enrollment,
            user=learner,
            question=q2,
            reason="Re-dispute: the work continues onto page 3 of my packet.",
        )


def seed_rich_exam_demo(
    *,
    course: Course,
    assignment: Assignment,
    actor: Any,
    learner: Any,
) -> dict[str, int]:
    """Populate the course-3 exam: multi-version, graded, approved, released.

    Idempotent: outline publication, versions/regions, batches/packets,
    packet confirmations, results, approval, release, export batch,
    grouping run, and regrade requests are each guarded by their natural
    keys or existence checks.
    """
    from apps.exams import services as exam_services
    from apps.exams.models import TemplateVersion

    q1, q2 = _rich_ensure_outline(assignment=assignment, actor=actor)
    question_ids = exam_services._leaf_question_ids(assignment)

    template, _ = ExamTemplate.objects.get_or_create(
        assignment=assignment, defaults={"created_by": actor}
    )
    version_a = _ensure_rich_version(
        template=template,
        course=course,
        assignment=assignment,
        actor=actor,
        label="A",
        position=0,
        marker_text="a",
        question_ids=question_ids,
    )
    version_b = _ensure_rich_version(
        template=template,
        course=course,
        assignment=assignment,
        actor=actor,
        label="B",
        position=1,
        marker_text="b",
        question_ids=question_ids,
    )
    # Keep the legacy template pointer on the default (first) version.
    default = template.versions.order_by("position", "id").first()
    if (
        default is not None
        and default.current_revision_id is not None
        and template.current_revision_id != default.current_revision_id
    ):
        template.current_revision = default.current_revision
        template.save(update_fields=["current_revision", "updated_at"])
    if assignment.ingestion_mode != "uploaded_scans":
        Assignment.objects.filter(pk=assignment.pk).update(ingestion_mode="uploaded_scans")
        assignment.ingestion_mode = "uploaded_scans"

    for version in (version_a, version_b):
        revision = version.current_revision
        assert revision is not None
        for filename in _RICH_BATCHES[version.label]:
            batch = _seed_rich_batch(
                template=template,
                version=version,
                revision=revision,
                course=course,
                assignment=assignment,
                filename=filename,
            )
            for packet_index in range(PACKETS_PER_BATCH):
                _seed_rich_packet(
                    batch=batch,
                    template=template,
                    version=version,
                    assignment=assignment,
                    course=course,
                    filename=filename,
                    packet_index=packet_index,
                    student_name=_RICH_PACKET_STUDENTS.get((version.label, filename, packet_index)),
                )

    _rich_confirm_packets(template=template, course=course, assignment=assignment, actor=actor)
    graded_versions = _rich_grade_confirmed(
        assignment=assignment, course=course, actor=actor, q1=q1, q2=q2
    )
    _rich_review_and_export(
        assignment=assignment, course=course, actor=actor, graded_versions=graded_versions
    )
    _rich_grouping_run(
        assignment=assignment,
        course=course,
        actor=actor,
        q1=q1,
        graded_versions=graded_versions,
    )
    _rich_regrade_requests(
        assignment=assignment, course=course, actor=actor, learner=learner, q1=q1, q2=q2
    )

    return {
        "rich_exam_versions": TemplateVersion.objects.filter(template=template).count(),
        "rich_exam_packets_confirmed": ExamPacket.objects.filter(
            assignment=assignment, status=PacketStatus.CONFIRMED
        ).count(),
        "rich_exam_candidates": ExamPacket.objects.filter(
            assignment=assignment, status=PacketStatus.CANDIDATE
        ).count(),
    }


__all__ = ["seed_exam_demo", "seed_rich_exam_demo"]
