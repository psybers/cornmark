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


__all__ = ["seed_exam_demo"]
