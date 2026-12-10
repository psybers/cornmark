"""PDF-assignment services (P20-01, PLAN.md M7 / ADR 0073).

Owns the ``PdfAssignment`` lifecycle: creation validates the linked
LMS assignment is free of any other CornMark grading feature (exam
template/outline/submissions, code project, or another PDF
assignment), marks the assignment's ``ingestion_mode`` as
``student_uploads``, and resolves the effective open/due window
(override else LMS-cached ``unlock_at``/``due_at``).

Every mutation serializes on the ``PdfAssignment`` row lock and bumps
``revision``; callers may pass ``expected_revision`` for
compare-and-swap conflict detection — the same pattern as
``apps.projects.services``. Authorization (course membership;
instructors *and* TAs for this domain per the M5 broadening) is
enforced at the API layer.
"""

from datetime import datetime
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import exceptions

from apps.courses import regrade_windows
from apps.courses.models import Course
from apps.lms.models import Assignment, Enrollment, Submission
from apps.pdfassignments.models import PdfAssignment, SubmissionFormat
from apps.penalties import services as penalties_services
from config.exceptions import ConflictError

# Markdown description bound (same as the code-project description).
MAX_DESCRIPTION_CHARS = 20000


def _lock(pdf: PdfAssignment) -> PdfAssignment:
    return PdfAssignment.objects.select_for_update().get(pk=pdf.pk)


def _check_revision(pdf: PdfAssignment, expected_revision: int | None) -> None:
    if expected_revision is not None and expected_revision != pdf.revision:
        raise ConflictError(
            "The assignment changed since it was loaded; reload and retry.",
            payload={"revision": pdf.revision},
        )


def _bump(pdf: PdfAssignment, fields: list[str] | None = None) -> None:
    pdf.revision += 1
    pdf.save(update_fields=[*(fields or []), "revision", "updated_at"])


def _validate_schedule(open_at: Any, due_at: Any) -> None:
    if open_at is not None and due_at is not None and due_at <= open_at:
        raise exceptions.ValidationError({"due_at": "Due date must be after the open date."})


def _validate_late(
    *,
    allow_late: bool,
    cutoff: Any,
    penalty: Any,
    due_override: Any,
    assignment: Assignment,
) -> tuple[bool, Any, dict[str, Any]]:
    """Late-submission settings against the effective due (ADR 0117)."""
    effective_due = due_override if due_override is not None else assignment.due_at
    return penalties_services.validate_late_settings(
        allow_late=allow_late, cutoff=cutoff, penalty=penalty, effective_due=effective_due
    )


def _validate_description(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise exceptions.ValidationError({"description": "Must be text."})
    if len(value) > MAX_DESCRIPTION_CHARS:
        raise exceptions.ValidationError(
            {"description": f"Must be at most {MAX_DESCRIPTION_CHARS} characters."}
        )
    return value


def _validate_group_settings(
    group_submissions: bool, group_max_size: int | None
) -> tuple[bool, int | None]:
    """Group submissions require an explicit max size of at least 2."""
    if group_submissions:
        if group_max_size is None:
            raise exceptions.ValidationError(
                {"group_max_size": "Required when group submissions are enabled."}
            )
        if group_max_size < 2:
            raise exceptions.ValidationError(
                {"group_max_size": "Must be at least 2 for group submissions."}
            )
    return group_submissions, group_max_size


def _assignment_in_use(assignment: Assignment) -> bool:
    """Whether the LMS assignment already carries another CornMark feature.

    Mirrors the staff ``exam_mapped``/project signals: an exam template,
    any outline question, any submission, a code project, or the
    ``uploaded_scans`` ingestion mode all mean the assignment is taken.
    """
    from apps.exams.models import ExamTemplate
    from apps.projects.models import CodeProject

    return (
        assignment.ingestion_mode == "uploaded_scans"
        or ExamTemplate.objects.filter(assignment=assignment).exists()
        or assignment.outline_questions.exists()
        or assignment.submissions.exists()
        or CodeProject.objects.filter(assignment=assignment).exists()
        or hasattr(assignment, "quiz")
    )


def fixed_pdf_for_assignment(assignment: Assignment) -> PdfAssignment | None:
    """The fixed-length PDF profile on a student-upload assignment (ADR 0120).

    ``None`` for every other ingestion mode/kind — variable-length PDF
    assignments have no marked answer regions, so they stay ineligible
    for answer grouping.
    """
    if assignment.ingestion_mode != "student_uploads":
        return None
    return PdfAssignment.objects.filter(
        assignment=assignment, submission_format=SubmissionFormat.FIXED
    ).first()


def supports_answer_groups(assignment: Assignment) -> bool:
    """Whether the assignment kind supports answer grouping.

    Uploaded-scan exams always do; ``student_uploads`` assignments do
    only when the PDF profile is fixed-length (ADR 0120).
    """
    if assignment.ingestion_mode == "uploaded_scans":
        return True
    return fixed_pdf_for_assignment(assignment) is not None


def assignment_has_submission_work(assignment: Assignment) -> bool:
    """Whether the assignment carries real submission history.

    Group membership creates placeholder ``Submission`` rows in the
    ``missing`` state with no versions; those are bookkeeping, not
    graded history, and must not pin the profile. Anything submitted
    or excluded — or holding versions — counts as work.
    """
    submissions = assignment.submissions.all()
    return (
        submissions.exclude(state=Submission.State.MISSING).exists()
        or submissions.filter(versions__isnull=False).exists()
    )


def create_pdf_assignment(
    *,
    course: Course,
    assignment: Assignment,
    open_at: Any = None,
    due_at: Any = None,
    allow_late_submissions: bool = False,
    late_cutoff_at: Any = None,
    late_penalty: Any = None,
    regrade_request_window_days: Any = None,
    regrade_request_window_unlimited: bool = False,
    group_submissions: bool = False,
    group_max_size: int | None = None,
    description: Any = None,
    submission_format: str = SubmissionFormat.VARIABLE,
) -> PdfAssignment:
    """Create a PDF-assignment profile linked to an existing course assignment."""
    _validate_schedule(open_at, due_at)
    if submission_format not in SubmissionFormat.values:
        raise exceptions.ValidationError({"submission_format": "Unknown submission format."})
    allow_late, cutoff, penalty = _validate_late(
        allow_late=allow_late_submissions,
        cutoff=late_cutoff_at,
        penalty=late_penalty,
        due_override=due_at,
        assignment=assignment,
    )
    regrade_request_window_days = regrade_windows.validate_regrade_window_days(
        regrade_request_window_days, field="regrade_request_window_days"
    )
    description = _validate_description(description)
    group_submissions, group_max_size = _validate_group_settings(group_submissions, group_max_size)
    if assignment.course_id != course.id:
        raise exceptions.ValidationError({"assignment_id": "Assignment not found in this course."})
    try:
        with transaction.atomic():
            # Lock the assignment row so the in-use check serializes
            # against exam/project creation claiming it concurrently.
            locked_assignment = Assignment.objects.select_for_update().get(pk=assignment.pk)
            if _assignment_in_use(locked_assignment):
                raise ConflictError("This assignment is already used by another CornMark feature.")
            pdf = PdfAssignment.objects.create(
                course=course,
                assignment=assignment,
                open_at=open_at,
                due_at=due_at,
                allow_late_submissions=allow_late,
                late_cutoff_at=cutoff,
                late_penalty=penalty,
                regrade_request_window_days=regrade_request_window_days,
                regrade_request_window_unlimited=bool(regrade_request_window_unlimited),
                group_submissions=group_submissions,
                group_max_size=group_max_size,
                description=description,
                submission_format=submission_format,
            )
            # The ingestion mode marks the assignment as student-upload
            # work; it is reverted if the profile is deleted before any
            # submission exists.
            Assignment.objects.filter(pk=assignment.pk).update(ingestion_mode="student_uploads")
            assignment.ingestion_mode = "student_uploads"
            return pdf
    except IntegrityError as exc:
        # The exists() race: the assignment OneToOne is the authoritative guard.
        raise ConflictError("This assignment already has a PDF assignment.") from exc


def update_pdf_assignment(
    *,
    pdf: PdfAssignment,
    expected_revision: int | None = None,
    open_at: Any = None,
    open_at_set: bool = False,
    due_at: Any = None,
    due_at_set: bool = False,
    regrade_request_window_days: Any = None,
    regrade_request_window_days_set: bool = False,
    regrade_request_window_unlimited: bool | None = None,
    regrade_request_window_unlimited_set: bool = False,
    group_submissions: bool | None = None,
    group_submissions_set: bool = False,
    group_max_size: int | None = None,
    group_max_size_set: bool = False,
    description: Any = None,
    description_set: bool = False,
    allow_late_submissions: bool | None = None,
    allow_late_submissions_set: bool = False,
    late_cutoff_at: Any = None,
    late_cutoff_at_set: bool = False,
    late_penalty: Any = None,
    late_penalty_set: bool = False,
) -> PdfAssignment:
    """Apply a partial profile edit under the row lock."""
    with transaction.atomic():
        locked = _lock(pdf)
        _check_revision(locked, expected_revision)
        if open_at_set or due_at_set:
            _validate_schedule(
                open_at if open_at_set else locked.open_at,
                due_at if due_at_set else locked.due_at,
            )
        if allow_late_submissions_set or late_cutoff_at_set or late_penalty_set or due_at_set:
            # Late settings validate against the *merged* effective due —
            # a due-date edit in the same request moves the baseline.
            merged_due = due_at if due_at_set else locked.due_at
            effective_due = merged_due if merged_due is not None else locked.assignment.due_at
            allow_late, cutoff, penalty = penalties_services.validate_late_settings(
                allow_late=(
                    bool(allow_late_submissions)
                    if allow_late_submissions_set
                    else locked.allow_late_submissions
                ),
                cutoff=late_cutoff_at if late_cutoff_at_set else locked.late_cutoff_at,
                penalty=late_penalty if late_penalty_set else locked.late_penalty,
                effective_due=effective_due,
            )
        else:
            allow_late, cutoff, penalty = (
                locked.allow_late_submissions,
                locked.late_cutoff_at,
                locked.late_penalty,
            )
        eff_window_days = (
            regrade_windows.validate_regrade_window_days(
                regrade_request_window_days, field="regrade_request_window_days"
            )
            if regrade_request_window_days_set
            else locked.regrade_request_window_days
        )
        eff_group_submissions = (
            bool(group_submissions) if group_submissions_set else locked.group_submissions
        )
        eff_group_max_size = group_max_size if group_max_size_set else locked.group_max_size
        _validate_group_settings(eff_group_submissions, eff_group_max_size)
        fields: list[str] = []
        if open_at_set:
            locked.open_at = open_at
            fields.append("open_at")
        if due_at_set:
            locked.due_at = due_at
            fields.append("due_at")
        if regrade_request_window_days_set:
            locked.regrade_request_window_days = eff_window_days
            fields.append("regrade_request_window_days")
        if regrade_request_window_unlimited_set:
            locked.regrade_request_window_unlimited = bool(regrade_request_window_unlimited)
            fields.append("regrade_request_window_unlimited")
        if group_submissions_set:
            locked.group_submissions = bool(eff_group_submissions)
            fields.append("group_submissions")
        if group_max_size_set:
            locked.group_max_size = eff_group_max_size
            fields.append("group_max_size")
        if description_set:
            locked.description = _validate_description(description)
            fields.append("description")
        if allow_late_submissions_set:
            locked.allow_late_submissions = allow_late
            fields.append("allow_late_submissions")
        if late_cutoff_at_set:
            locked.late_cutoff_at = cutoff
            fields.append("late_cutoff_at")
        if late_penalty_set:
            locked.late_penalty = penalty
            fields.append("late_penalty")
        elif allow_late_submissions_set or late_cutoff_at_set or due_at_set:
            # Keep dormant fields consistent when the window baseline moved.
            locked.late_penalty = penalty
            fields.append("late_penalty")
        _bump(locked, fields)
        return locked


def delete_pdf_assignment(*, pdf: PdfAssignment, expected_revision: int | None = None) -> None:
    """Delete a profile that has no submissions.

    Refuses once any ``Submission`` exists — those pin grading history.
    The outline/rubric draft is left in place (it belongs to the LMS
    assignment, not the profile) and the ingestion mode reverts to
    ``lms_submissions`` so the assignment no longer advertises
    student uploads.
    """
    with transaction.atomic():
        locked = _lock(pdf)
        _check_revision(locked, expected_revision)
        if assignment_has_submission_work(locked.assignment):
            raise ConflictError("PDF assignments with submissions cannot be deleted.")
        # Placeholder group rows (missing state, no versions) would
        # otherwise PROTECT-block the group cascade below.
        locked.assignment.submissions.filter(state=Submission.State.MISSING).delete()
        assignment_id = locked.assignment_id
        locked.delete()
        Assignment.objects.filter(pk=assignment_id).update(ingestion_mode="lms_submissions")


def publish_pdf_assignment(
    *, pdf: PdfAssignment, expected_revision: int | None = None
) -> PdfAssignment:
    """Mark the assignment published so learners can see and submit to it.

    The profile carries no gradable configuration of its own — the
    outline/rubric lives on the shared ``lms.Assignment`` and has its
    own publish flow — so publish is a plain learner-visibility flip
    (ADR 0098). Profile config edits stay allowed while published;
    only learner visibility is gated, and the effective open/due window
    still controls when uploads are accepted.
    """
    with transaction.atomic():
        locked = _lock(pdf)
        _check_revision(locked, expected_revision)
        if locked.state == PdfAssignment.State.PUBLISHED:
            raise ConflictError("The assignment is already published.")
        locked.state = PdfAssignment.State.PUBLISHED
        _bump(locked, ["state"])
    return locked


def unpublish_pdf_assignment(
    *, pdf: PdfAssignment, expected_revision: int | None = None
) -> PdfAssignment:
    """Return a published assignment to draft so learners stop seeing it.

    Blocked once submission work exists — published submissions are part
    of the attempt contract (quiz-attempt parity, ADR 0098). Placeholder
    ``missing`` group rows do not count as work.
    """
    with transaction.atomic():
        locked = _lock(pdf)
        _check_revision(locked, expected_revision)
        if locked.state != PdfAssignment.State.PUBLISHED:
            raise ConflictError("Only a published assignment can be unpublished.")
        if assignment_has_submission_work(locked.assignment):
            raise ConflictError(
                "This assignment has learner submissions and can no longer be unpublished."
            )
        locked.state = PdfAssignment.State.DRAFT
        _bump(locked, ["state"])
    return locked


def pdf_for(course: Course, pdf_id: int) -> PdfAssignment:
    """Course-scoped fetch used by later-phase services."""
    return PdfAssignment.objects.select_related("assignment", "course").get(
        pk=pdf_id, course=course
    )


def submission_window_open(
    pdf: PdfAssignment,
    *,
    now: datetime | None = None,
    enrollment: Enrollment | None = None,
) -> bool:
    """Whether the effective window currently accepts uploads/writes.

    ``now`` is injectable for tests; defaults to the current time. The
    due boundary matches ``uploads._check_upload_window`` and the
    learner ``can_upload`` flag: the window closes only *after* the
    effective due instant. When ``enrollment`` is given, that learner's
    scope extension (ADR 0114) extends the due side of the window.
    """
    from apps.pdfassignments import extensions  # local: extensions locks via this module

    open_at, due_at = pdf.effective_window()
    if enrollment is not None:
        due_at = extensions.effective_due_at(pdf, extensions.extension_for_learner(pdf, enrollment))
    moment = now if now is not None else timezone.now()
    if open_at is not None and moment < open_at:
        return False
    # ADR 0117: the acceptance deadline extends past the due when late
    # submissions are enabled (unbounded without a cutoff).
    deadline = penalties_services.acceptance_deadline(
        due_at, allow_late=pdf.allow_late_submissions, cutoff=pdf.late_cutoff_at
    )
    return deadline is None or moment <= deadline
