"""Learner PDF submission intake for direct-upload assignments (P20-04).

One accepted upload creates one immutable ``SubmissionVersion``
(``student_upload`` source) plus its private ``SubmissionFile``. The
newest attempt is immediately the active gradable version — last
submission wins, no instructor acknowledgment (ADR 0073). Every
mutation serializes on the ``PdfAssignment`` row lock shared with
group-membership changes, so the submission subject (individual
enrollment vs ``submission_group``) cannot drift mid-upload.

Validation reuses the Phase-2 private-PDF pipeline
(``apps.lms.pdf.validate_pdf_bytes``): signature, byte/page limits,
and encrypted/corrupt rejection run synchronously in the resource-
limited pypdf sandbox — no Celery job is needed at upload bounds.
"""

import hashlib
import uuid
from typing import Any

from django.db import transaction
from django.db.models import F, Max
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.exams.render import PageSize, RenderError
from apps.exams.render import page_sizes as render_page_sizes
from apps.lms.models import (
    Assignment,
    Enrollment,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)
from apps.lms.pdf import PdfValidationError, validate_pdf_bytes
from apps.pdfassignments import groups, selections
from apps.pdfassignments import templates as template_services
from apps.pdfassignments.models import (
    PdfAssignment,
    PdfAssignmentExtension,
    PdfAssignmentGradeRelease,
    PdfAssignmentGroup,
    PdfTemplateRevision,
    SubmissionFormat,
)
from apps.penalties import services as penalties_services
from apps.storage import default_store
from config.exceptions import ConflictError

_SUBJECT_KIND_INDIVIDUAL = "individual"
_SUBJECT_KIND_GROUP = "group"


def _lock_pdf(pdf: PdfAssignment) -> PdfAssignment:
    return PdfAssignment.objects.select_for_update().get(pk=pdf.pk)


def _check_upload_window(
    pdf: PdfAssignment,
    *,
    enrollment: Enrollment | None = None,
    group: PdfAssignmentGroup | None = None,
    staff_override: bool = False,
) -> None:
    """Effective-window enforcement: override else LMS cache.

    Rejections are explicit 400s — the due date never silently drops
    work, and opens/closes are never inferred client-side. When the
    learner's ``enrollment`` (and resolved ``group``) is given, their
    scope extension (ADR 0114) extends the due side of the window.
    ``staff_override`` (ADR 0118) skips only the acceptance deadline —
    staff on-behalf uploads may land after the due/cutoff while the
    open date still applies.
    """
    from apps.pdfassignments import extensions as ext_services

    open_at, due_at = pdf.effective_window()
    if enrollment is not None:
        due_at = ext_services.effective_due_at(
            pdf, ext_services.extension_for_scope(pdf, enrollment, group)
        )
    now = timezone.now()
    if open_at is not None and now < open_at:
        raise exceptions.ValidationError({"detail": "This assignment is not open yet."})
    if not staff_override and PdfAssignmentGradeRelease.objects.filter(pdf_assignment=pdf).exists():
        raise ConflictError("Grades have been released; submissions are closed.")
    if staff_override:
        return
    # ADR 0117: past the effective due, uploads continue while late
    # submissions are enabled and the cutoff (if any) has not passed.
    deadline = penalties_services.acceptance_deadline(
        due_at, allow_late=pdf.allow_late_submissions, cutoff=pdf.late_cutoff_at
    )
    if deadline is not None and now > deadline:
        raise exceptions.ValidationError({"detail": "The submission deadline has passed."})


def _submission_subject(
    pdf: PdfAssignment,
    enrollment: Enrollment,
    group: PdfAssignmentGroup | None = None,
) -> tuple[Submission, PdfAssignmentGroup | None]:
    """Resolve (or create) the learner's submission subject under the pdf lock.

    Membership — not the ``group_submissions`` flag — decides the
    subject: groups persist while the flag is off (staff delete them as
    cleanup), and routing by membership keeps exactly-one-accounting
    intact during that wind-down. ``group`` may be passed pre-resolved
    so the upload window check and subject creation share one lookup.
    """
    if group is None:
        group = groups.group_for(pdf, enrollment)
    if group is not None:
        submission, _ = Submission.objects.get_or_create(
            assignment=pdf.assignment, submission_group=group
        )
    else:
        submission, _ = Submission.objects.get_or_create(
            assignment=pdf.assignment, enrollment=enrollment
        )
    return submission, group


def _latest_version(submission: Submission) -> SubmissionVersion | None:
    # ``superseded`` versions are exam-override history only; student
    # uploads never set it, but keep the same non-superseded semantics
    # as ``grading.services.active_version`` for safety.
    return submission.versions.filter(superseded=False).order_by("-attempt", "-id").first()


def active_attempt_version(submission: Submission) -> SubmissionVersion | None:
    """Public alias of ``_latest_version`` for sibling modules."""
    return _latest_version(submission)


def _sha256_of_latest(submission: Submission) -> str | None:
    latest = _latest_version(submission)
    if latest is None:
        return None
    return (
        SubmissionFile.objects.filter(version=latest, status=SubmissionFile.Status.IMPORTED)
        .values_list("sha256", flat=True)
        .first()
    )


def submit_pdf(
    *,
    pdf: PdfAssignment,
    enrollment: Enrollment,
    data: bytes,
    filename: str,
    actor: User | None = None,
    staff_override: bool = False,
    late_penalty_exempt: bool = False,
) -> tuple[SubmissionVersion, bool]:
    """Accept one learner PDF upload; return ``(version, created)``.

    ``created=False`` marks an idempotent replay: re-uploading bytes
    identical to the newest attempt's file returns that version instead
    of stacking a duplicate (double-submit/race safe — all intake
    serializes on the pdf row lock). ``actor`` is recorded on the version
    for both learner self-uploads (group provenance) and the ADR 0118
    staff on-behalf path; ``staff_override`` + ``late_penalty_exempt``
    implement the on-behalf deadline bypass and penalty waiver.
    """
    # Cheap unlocked pre-check so out-of-window/malformed ordering gives
    # the deadline error without paying sandboxed parse cost; the locked
    # re-check inside the transaction stays authoritative. The learner's
    # current group is resolved here too so group-scoped extensions
    # (ADR 0114) apply on both checks.
    group = groups.group_for(pdf, enrollment)
    _check_upload_window(pdf, enrollment=enrollment, group=group, staff_override=staff_override)
    try:
        page_count = validate_pdf_bytes(data)
    except PdfValidationError as exc:
        raise exceptions.ValidationError({"file": str(exc)}) from exc
    # Fixed-length assignments additionally measure page geometry for
    # the template match (ADR 0119); the authoritative comparison runs
    # under the pdf lock against the then-current revision below.
    sizes: list[PageSize] | None = None
    if pdf.submission_format == SubmissionFormat.FIXED:
        try:
            sizes = render_page_sizes(data)
        except RenderError as exc:
            raise exceptions.ValidationError({"file": str(exc)}) from exc

    sha256 = hashlib.sha256(data).hexdigest()
    with transaction.atomic():
        locked = _lock_pdf(pdf)
        # Draft guard mirrors the learner API scope (ADR 0098); kept here
        # too so no caller can intake against an unpublished profile.
        if locked.state != PdfAssignment.State.PUBLISHED:
            raise ConflictError("This assignment is not open for submissions.")
        # Resolve the submission scope once: the window check (extension
        # due date, ADR 0114) and subject creation share the same group.
        group = groups.group_for(locked, enrollment)
        _check_upload_window(
            locked, enrollment=enrollment, group=group, staff_override=staff_override
        )
        submission, _group = _submission_subject(locked, enrollment, group)
        if submission.state == Submission.State.EXCLUDED:
            raise exceptions.ValidationError(
                {"detail": "This submission was excluded by the course staff."}
            )
        latest = _latest_version(submission)
        if latest is not None and _sha256_of_latest(submission) == sha256:
            return latest, False

        # ADR 0119: fixed-length uploads must match the current template
        # revision's page count and per-page dimensions; the accepted
        # version records the revision it matched.
        template_revision: PdfTemplateRevision | None = None
        if locked.submission_format == SubmissionFormat.FIXED:
            revision = template_services.current_revision_for(locked)
            if revision is None:
                raise exceptions.ValidationError(
                    {"file": "This assignment's template is not configured yet."}
                )
            assert sizes is not None  # computed for fixed format above
            match_error = template_services.template_match_error(
                page_count=page_count, sizes=sizes, revision=revision
            )
            if match_error is not None:
                raise exceptions.ValidationError({"file": match_error})
            template_revision = revision

        upload_id = uuid.uuid4().hex
        attempt = (submission.versions.aggregate(Max("attempt"))["attempt__max"] or 0) + 1
        # ``pending_replacement`` is deliberately never set: the newest
        # student_upload attempt is immediately active (last submission
        # wins, ADR 0073) — the flag only exists for LMS re-imports.
        version = SubmissionVersion.objects.create(
            submission=submission,
            attempt=attempt,
            source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD,
            provider_submission_id=f"cm-upload-{upload_id}",
            submitted_at=timezone.now(),
            # The uploading user is recorded for learner uploads too —
            # group members see which of them uploaded each attempt
            # (``submitted_on_behalf`` still distinguishes the staff
            # override path, ADR 0118).
            submitted_by=actor,
            submitted_on_behalf=staff_override,
            late_penalty_exempt=staff_override and late_penalty_exempt,
            template_revision=template_revision,
        )
        object_key = (
            f"uploads/{locked.course_id}/{locked.assignment_id}/{submission.pk}/{upload_id}.pdf"
        )
        # Same accepted crash window as lms.sync._cache_submission_file:
        # a commit failure after put orphans the uuid-keyed object,
        # which private-store cleanup owns.
        default_store.put(object_key, data)
        SubmissionFile.objects.create(
            version=version,
            position=0,
            provider_file_id=upload_id,
            filename=(filename or "submission.pdf")[:255],
            content_type="application/pdf",
            size_bytes=len(data),
            object_key=object_key,
            sha256=sha256,
            page_count=page_count,
            status=SubmissionFile.Status.IMPORTED,
        )
        # A newly accepted upload immediately becomes the active attempt
        # (last submission wins), so review approval and export freshness
        # must invalidate even though no instructor acknowledgment is
        # required. Identical replays return before this point and do not
        # bump the revision.
        Assignment.objects.filter(pk=locked.assignment_id).update(
            grading_revision=F("grading_revision") + 1
        )
        # The assignment revision update above serializes this upload
        # against instructor exclusion/reinstatement. Re-lock and recheck
        # the submission after that serialization point so an exclusion
        # committed while this transaction waited cannot be overwritten.
        locked_submission = Submission.objects.select_for_update().get(pk=submission.pk)
        if locked_submission.state == Submission.State.EXCLUDED:
            raise exceptions.ValidationError(
                {"detail": "This submission was excluded by the course staff."}
            )
        locked_submission.state = Submission.State.SUBMITTED
        locked_submission.save(update_fields=["state"])
        # ``version.submission`` is the originally resolved instance, so
        # keep it synchronized for callers that inspect the returned
        # version in the same request.
        submission.state = locked_submission.state
        if actor is not None and not staff_override:
            from apps.notifications import services as notification_services

            notification_services.learner_submission_received(
                user=actor,
                submission_kind="PDF",
                item_label=locked.assignment.name,
                source_key=f"pdf-version:{version.pk}",
            )
        return version, True


# --- Read documents -------------------------------------------------------


def _uploader_name(version: SubmissionVersion) -> str:
    """Roster display name of the learner user who uploaded ``version``."""
    if version.submitted_by_id is None or version.submitted_on_behalf:
        return ""
    from apps.courses import services as course_services

    uploader = version.submitted_by
    if uploader is None:
        return ""
    enrollment = course_services.learner_enrollment_for(
        uploader, version.submission.assignment.course
    )
    if enrollment is None:
        return ""
    return enrollment.student.name


def _version_document(
    version: SubmissionVersion,
    selection_state: list[dict[str, Any]] | None = None,
    *,
    for_learner: bool = False,
) -> dict[str, Any]:
    files = [
        {
            "id": f.pk,
            "filename": f.filename,
            "size_bytes": f.size_bytes,
            "page_count": f.page_count,
        }
        for f in version.files.all()
    ]
    return {
        "id": version.pk,
        "attempt": version.attempt,
        "submitted_at": version.submitted_at,
        # ADR 0118: provenance flags; ``submitted_by_email`` is stripped
        # from learner documents by ``_learner_submission_doc``.
        "submitted_on_behalf": version.submitted_on_behalf,
        "late_penalty_exempt": version.late_penalty_exempt,
        # Learner-facing documents never carry login emails (a group
        # member's address is not theirs to see, and ADR 0118 hides the
        # staff actor entirely).
        "submitted_by_email": (
            None
            if for_learner
            else (
                version.submitted_by.email
                if version.submitted_by is not None
                and not version.submission.assignment.course.anonymous_grading
                else None
            )
        ),
        # Roster name of the group member who uploaded this attempt.
        # Empty for LMS imports and staff on-behalf submissions (ADR 0118
        # — learners never see which staff account acted). ADR 0065 hides
        # real names from staff in anonymous-grading courses, but
        # student-facing views always show the real name — group members
        # already see each other in group management.
        "submitted_by_name": (
            _uploader_name(version)
            if for_learner
            else (
                ""
                if version.submission.assignment.course.anonymous_grading
                else _uploader_name(version)
            )
        ),
        "page_count": files[0]["page_count"] if files else None,
        "files": files,
        # ADR 0074: per-leaf-question page picks for this attempt
        # (display metadata only; empty pages = whole document).
        "selections": (
            selection_state
            if selection_state is not None
            else selections.selections_for_version(version)
        ),
    }


def subject_dict(submission: Submission) -> dict[str, Any]:
    if submission.submission_group_id is not None:
        return {"kind": _SUBJECT_KIND_GROUP, "group_id": submission.submission_group_id}
    return {"kind": _SUBJECT_KIND_INDIVIDUAL, "enrollment_id": submission.enrollment_id}


def submission_document(submission: Submission, *, for_learner: bool = False) -> dict[str, Any]:
    """Submission + full attempt history (staff and owner-learner shape)."""
    versions = list(submission.versions.prefetch_related("files").order_by("-attempt", "-id"))
    # One outline load + one selection query for the whole history
    # (selections are per-attempt, ADR 0074).
    selection_map = selections.selection_states_for_versions(versions)
    return {
        "id": submission.pk,
        "state": submission.state,
        "subject": subject_dict(submission),
        "attempt_count": len(versions),
        "versions": [
            _version_document(
                v, selection_state=selection_map.get(v.pk, []), for_learner=for_learner
            )
            for v in versions
        ],
    }


def learner_submission_for(pdf: PdfAssignment, enrollment: Enrollment) -> Submission | None:
    """The learner's own submission subject: their group when grouped,
    else their individual row — matching ``_submission_subject``."""
    group = groups.group_for(pdf, enrollment)
    if group is not None:
        return Submission.objects.filter(assignment=pdf.assignment, submission_group=group).first()
    return Submission.objects.filter(assignment=pdf.assignment, enrollment=enrollment).first()


def submission_summary(submission: Submission, *, attempt_count: int) -> dict[str, Any]:
    """Lightweight subject summary for list surfaces."""
    latest = _latest_version(submission)
    return {
        "id": submission.pk,
        "state": submission.state,
        "attempt_count": attempt_count,
        "last_attempt_at": latest.submitted_at if latest is not None else None,
        "subject": subject_dict(submission),
    }


def learner_assignment_document(
    pdf: PdfAssignment,
    submission: Submission | None,
    *,
    attempt_count: int = 0,
    extension: PdfAssignmentExtension | None = None,
    grade_released: bool = False,
    template_available: bool = False,
) -> dict[str, Any]:
    """Learner-safe assignment card: availability, window, own status.

    ``can_upload`` mirrors the intake window/exclusion/release rules so
    the UI can disable submit without guessing. ``grade_released`` reports
    the ADR 0115 course-wide release so coursework grouping can place
    released work under "Grades released"; the grade document itself is
    served by the dedicated ``grades/`` endpoint. ``extension`` is the
    caller's scope-resolved due-date grant (ADR 0114); it extends the
    effective due shown and enforced for this learner only.
    """
    from apps.pdfassignments import extensions as ext_services

    open_at, _base_due = pdf.effective_window()
    due_at = ext_services.effective_due_at(pdf, extension)
    now = timezone.now()
    deadline = penalties_services.acceptance_deadline(
        due_at, allow_late=pdf.allow_late_submissions, cutoff=pdf.late_cutoff_at
    )
    window_open = (open_at is None or now >= open_at) and (deadline is None or now <= deadline)
    excluded = submission is not None and submission.state == Submission.State.EXCLUDED
    return {
        "id": pdf.id,
        "assignment_id": pdf.assignment_id,
        "name": pdf.assignment.name,
        "points_possible": str(pdf.assignment.points_possible),
        "description": pdf.description,
        "effective_open_at": open_at,
        "effective_due_at": due_at,
        "allow_late_submissions": pdf.allow_late_submissions,
        "late_acceptance_deadline": deadline,
        "group_submissions": pdf.group_submissions,
        "group_max_size": pdf.group_max_size,
        "time_zone": pdf.course.lms_time_zone,
        "grade_released": grade_released,
        # ADR 0119: fixed-length learners download the template PDF and
        # skip page selection; ``template_available`` gates the link.
        "submission_format": pdf.submission_format,
        "template_available": template_available,
        "submission": (
            submission_summary(submission, attempt_count=attempt_count)
            if submission is not None
            else None
        ),
        "can_upload": window_open and not excluded and not grade_released,
    }
