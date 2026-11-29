"""Per-attempt question page selections (P22-01, ADR 0074).

Learners pick which pages of their uploaded PDF answer each outline
leaf question; staff may override at any time. Selections are display
metadata only — no scoring, review, statistics, or export path reads
them, and every page of the PDF remains reachable regardless.

Writes are serialized on the ``SubmissionVersion`` row and always
append a ``PageSelectionEntry`` audit row in the same transaction.
"""

from typing import Any

from django.db import transaction
from django.utils import timezone
from rest_framework import exceptions

from apps.assignments.models import Question
from apps.assignments.services import leaf_questions_in_outline_order
from apps.lms.models import SubmissionFile, SubmissionVersion
from apps.pdfassignments import services as pdf_services
from apps.pdfassignments.models import (
    PageSelectionEntry,
    PdfAssignment,
    QuestionPageSelection,
)


def _version_page_count(version: SubmissionVersion) -> int | None:
    """Page count of the attempt's imported PDF (student uploads: one file)."""
    file = (
        SubmissionFile.objects.filter(version=version, status=SubmissionFile.Status.IMPORTED)
        .order_by("position", "id")
        .first()
    )
    return file.page_count if file is not None else None


def _leaf_question(pdf: PdfAssignment, question_id: int) -> Question:
    """The outline leaf question being selected, scoped to this assignment."""
    question = Question.objects.filter(pk=question_id, assignment=pdf.assignment).first()
    if question is None:
        raise LookupError(f"question {question_id} not in assignment {pdf.assignment_id}")
    if Question.objects.filter(parent=question).exists():
        raise ValueError(f"question {question_id} is not a leaf")
    return question


def _normalize_pages(pages: Any, *, page_count: int) -> list[int]:
    """Ordered 1-based page numbers, deduplicated, bounded by page_count."""
    if not isinstance(pages, list):
        raise ValueError("pages must be a list of page numbers")
    seen: set[int] = set()
    out: list[int] = []
    for raw in pages:
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ValueError("pages must be integers")
        if raw < 1 or raw > page_count:
            raise ValueError(f"page {raw} is outside the document's {page_count} pages")
        if raw not in seen:
            seen.add(raw)
            out.append(raw)
    return out


def _active_version(version: SubmissionVersion) -> SubmissionVersion | None:
    return version.submission.versions.filter(superseded=False).order_by("-attempt", "-id").first()


def set_pages(
    *,
    pdf: PdfAssignment,
    version: SubmissionVersion,
    question_id: int,
    pages: Any,
    actor: Any,
    source: str,
) -> QuestionPageSelection:
    """Create/update the selection for (version, leaf question) + audit.

    ``source`` is ``PageSelectionEntry.Source.STUDENT`` or ``STAFF``.
    Student writes additionally require ``version`` to be the subject's
    active attempt and the effective window to still be open (ADR 0074:
    selections freeze on superseded attempts and at the deadline); staff
    writes are unrestricted. All validation failures raise
    ``exceptions.ValidationError``/``ValueError``/``LookupError`` for
    the API layer to map.
    """
    if version.submission.assignment_id != pdf.assignment_id:
        raise LookupError("version does not belong to this PDF assignment")
    # Fresh row: the window check must see the latest open/due overrides.
    pdf = PdfAssignment.objects.get(pk=pdf.pk)
    if source == PageSelectionEntry.Source.STUDENT:
        if _active_version(version) != version:
            raise exceptions.ValidationError(
                {"detail": "Page selections can only change on the newest attempt."}
            )
        if not pdf_services.submission_window_open(pdf):
            raise exceptions.ValidationError({"detail": "The page-selection deadline has passed."})
    page_count = _version_page_count(version)
    if page_count is None:
        raise exceptions.ValidationError({"detail": "Attempt page count is unknown."})
    try:
        clean = _normalize_pages(pages, page_count=page_count)
    except ValueError as exc:
        raise exceptions.ValidationError({"pages": str(exc)}) from exc
    try:
        question = _leaf_question(pdf, question_id)
    except LookupError as exc:
        raise exceptions.ValidationError({"question_id": "Unknown outline question."}) from exc
    except ValueError as exc:
        raise exceptions.ValidationError({"question_id": str(exc)}) from exc

    with transaction.atomic():
        locked = SubmissionVersion.objects.select_for_update().get(pk=version.pk)
        selection, _created = QuestionPageSelection.objects.get_or_create(
            version=locked, question=question
        )
        before = list(selection.pages)
        if before == clean:
            return selection
        selection.pages = clean
        selection.updated_by = actor
        selection.updated_at = timezone.now()
        selection.save(update_fields=["pages", "updated_by", "updated_at"])
        PageSelectionEntry.objects.create(
            version=locked,
            question=question,
            actor=actor,
            source=source,
            before=before or None,
            after=clean,
        )
    return selection


def selections_for_version(version: SubmissionVersion) -> list[dict[str, Any]]:
    """All selections on one attempt in outline order, for read surfaces."""
    by_question = {
        row.question_id: row
        for row in QuestionPageSelection.objects.filter(version=version).select_related("question")
    }
    if not by_question:
        return []
    ordered_ids = [q.id for q in leaf_questions_in_outline_order(version.submission.assignment_id)]
    return [
        {
            "question_id": row.question_id,
            "title": row.question.title,
            "points": str(row.question.points) if row.question.points is not None else None,
            "pages": list(row.pages),
        }
        for qid in ordered_ids
        if (row := by_question.get(qid)) is not None
    ]
