"""Per-attempt question page selections (P22-01, ADR 0074).

Learners pick which pages of their uploaded PDF answer each outline
leaf question; staff may override at any time. Selections are display
metadata only — no scoring, review, statistics, or export path reads
them, and every page of the PDF remains reachable regardless.

Writes are serialized on the ``PdfAssignment`` row (the same lock
``submit_pdf`` and group mutations take) and then the
``SubmissionVersion`` row, and always append a ``PageSelectionEntry``
audit row in the same transaction. Student writes re-resolve the
caller's submission subject *inside* the lock so a concurrent upload,
membership change, or deadline update cannot slip a write onto a
just-frozen attempt.
"""

from typing import Any

from django.db import transaction
from django.utils import timezone
from rest_framework import exceptions

from apps.assignments.models import Question
from apps.assignments.services import leaf_questions_in_outline_order
from apps.lms.models import Enrollment, SubmissionFile, SubmissionVersion
from apps.pdfassignments import services as pdf_services
from apps.pdfassignments.models import (
    PageSelectionEntry,
    PdfAssignment,
    PdfAssignmentGradeRelease,
    QuestionPageSelection,
    SubmissionFormat,
)
from config.exceptions import ConflictError


def _version_page_count(version: SubmissionVersion) -> int | None:
    """Page count of the attempt's imported PDF (student uploads: one file)."""
    file = (
        SubmissionFile.objects.filter(version=version, status=SubmissionFile.Status.IMPORTED)
        .order_by("position", "id")
        .first()
    )
    return file.page_count if file is not None else None


def _leaf_question(assignment_id: int, question_id: int) -> Question:
    """The outline leaf question being selected, scoped to the assignment."""
    question = Question.objects.filter(pk=question_id, assignment_id=assignment_id).first()
    if question is None:
        raise LookupError(f"question {question_id} not in assignment {assignment_id}")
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
    from apps.pdfassignments import uploads  # local: uploads imports this module

    return uploads.active_attempt_version(version.submission)


def set_pages(
    *,
    pdf: PdfAssignment,
    version: SubmissionVersion,
    question_id: int,
    pages: Any,
    actor: Any,
    source: str,
    enrollment: Enrollment | None = None,
) -> QuestionPageSelection:
    """Create/update the selection for (version, leaf question) + audit.

    ``source`` is ``PageSelectionEntry.Source.STUDENT`` or ``STAFF``;
    student writes require ``enrollment`` (the caller's roster row) so
    the submission subject can be re-resolved under the pdf lock.
    Student writes additionally require ``version`` to be the subject's
    active attempt, the submission not excluded, and the effective
    window still open (ADR 0074: selections freeze on superseded
    attempts, exclusion, and at the deadline); staff writes are
    unrestricted. Validation failures raise
    ``exceptions.ValidationError``/``LookupError`` for the API layer.
    """
    if source not in PageSelectionEntry.Source.values:
        raise ValueError(f"unknown selection source {source!r}")
    if version.submission.assignment_id != pdf.assignment_id:
        raise LookupError("version does not belong to this PDF assignment")

    with transaction.atomic():
        # Same lock order as uploads/groups: pdf row first, then the
        # version row — freezes, membership changes, and new attempts
        # all serialize here.
        locked_pdf = PdfAssignment.objects.select_for_update().get(pk=pdf.pk)
        locked_version = SubmissionVersion.objects.select_for_update().get(pk=version.pk)

        # ADR 0119: fixed-length pages are defined by the template —
        # per-question page selection does not apply.
        if locked_pdf.submission_format == SubmissionFormat.FIXED:
            raise exceptions.ValidationError(
                {"detail": "Page selection does not apply to fixed-length assignments."}
            )

        if source == PageSelectionEntry.Source.STUDENT:
            if locked_pdf.state != PdfAssignment.State.PUBLISHED:
                raise ConflictError("This assignment is not open for submissions.")
            if enrollment is None:
                raise exceptions.ValidationError({"detail": "Learner scope required."})
            from apps.pdfassignments import uploads  # local: uploads imports this module

            subject = uploads.learner_submission_for(locked_pdf, enrollment)
            if subject is None or locked_version.submission_id != subject.pk:
                raise exceptions.ValidationError(
                    {"detail": "Page selections can only change on your own newest attempt."}
                )
            if _active_version(locked_version) != locked_version:
                raise exceptions.ValidationError(
                    {"detail": "Page selections can only change on the newest attempt."}
                )
            if locked_version.submission.state == locked_version.submission.State.EXCLUDED:
                raise exceptions.ValidationError(
                    {"detail": "This submission was excluded by the course staff."}
                )
            if PdfAssignmentGradeRelease.objects.filter(pdf_assignment=locked_pdf).exists():
                raise ConflictError("Grades have been released; page selections are closed.")
            if not pdf_services.submission_window_open(locked_pdf, enrollment=enrollment):
                raise exceptions.ValidationError(
                    {"detail": "The page-selection deadline has passed."}
                )

        page_count = _version_page_count(locked_version)
        if page_count is None:
            raise exceptions.ValidationError({"detail": "Attempt page count is unknown."})
        try:
            clean = _normalize_pages(pages, page_count=page_count)
        except ValueError as exc:
            raise exceptions.ValidationError({"pages": str(exc)}) from exc
        try:
            question = _leaf_question(locked_pdf.assignment_id, question_id)
        except LookupError as exc:
            raise exceptions.ValidationError({"question_id": "Unknown outline question."}) from exc
        except ValueError as exc:
            raise exceptions.ValidationError({"question_id": str(exc)}) from exc

        selection, created = QuestionPageSelection.objects.get_or_create(
            version=locked_version, question=question
        )
        before = None if created else list(selection.pages)
        if not created and before == clean:
            return selection
        selection.pages = clean
        selection.updated_by = actor
        selection.updated_at = timezone.now()
        selection.save(update_fields=["pages", "updated_by", "updated_at"])
        PageSelectionEntry.objects.create(
            version=locked_version,
            question_id=question.pk,
            question_title=question.title,
            actor=actor,
            source=source,
            before=before,
            after=clean,
        )
    return selection


def _selection_item(question: Question, pages: list[int]) -> dict[str, Any]:
    return {
        "question_id": question.id,
        "title": question.title,
        "points": str(question.points) if question.points is not None else None,
        "pages": pages,
    }


def selection_states_for_versions(
    versions: list[SubmissionVersion],
) -> dict[int, list[dict[str, Any]]]:
    """Every leaf question's selection state per attempt, in outline order.

    Absence of a ``QuestionPageSelection`` row means "whole document"
    (``pages: []``); the list always covers all current leaf questions
    so picker UIs need no second lookup.
    """
    versions = list(versions)
    if not versions:
        return {}
    # Fixed-length assignments have no page selection (ADR 0119).
    assignment_id = versions[0].submission.assignment_id
    if (
        PdfAssignment.objects.filter(assignment_id=assignment_id)
        .values_list("submission_format", flat=True)
        .first()
        == SubmissionFormat.FIXED
    ):
        return {v.pk: [] for v in versions}
    questions = leaf_questions_in_outline_order(assignment_id)
    rows = QuestionPageSelection.objects.filter(version__in=versions).only(
        "version_id", "question_id", "pages"
    )
    by_version: dict[int, dict[int, list[int]]] = {}
    for row in rows:
        by_version.setdefault(row.version_id, {})[row.question_id] = list(row.pages)
    return {
        v.pk: [_selection_item(q, by_version.get(v.pk, {}).get(q.id, [])) for q in questions]
        for v in versions
    }


def selections_for_version(version: SubmissionVersion) -> list[dict[str, Any]]:
    """All leaf questions' selection state on one attempt (see above)."""
    return selection_states_for_versions([version]).get(version.pk, [])
