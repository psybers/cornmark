"""PDF-assignment group membership services (P20-02, ADR 0073/0064).

Per-assignment learner groups for PDF assignments with
``PdfAssignment.group_submissions`` enabled. Membership is a set of
roster ``Enrollment`` rows — any active roster student may be added,
including learners without a login account (they simply cannot sign in
to see group work). A learner belongs to at most one group per
assignment (enforced by ``PdfAssignmentGroupMember``'s
``(pdf_assignment, enrollment)`` unique constraint).

Every mutation runs under the ``PdfAssignment`` row lock — the same
lock submission intake will take (P20-04) — so membership changes
serialize with uploads, and each mutation bumps ``results_revision``
because group-aware submission/review fan-out depends on current
membership (kept separate from the config ``revision`` CAS, matching
``CodeProject.results_revision``).
Groups are never deleted once submissions reference them; emptying the
last member leaves the row so pinned ``Submission.submission_group``
references stay valid.
"""

from typing import Any

from django.db import transaction
from django.db.models import F
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.lms.models import Assignment, Enrollment, Submission
from apps.pdfassignments.models import (
    PdfAssignment,
    PdfAssignmentGroup,
    PdfAssignmentGroupMember,
)
from config.exceptions import ConflictError


def group_for(pdf: PdfAssignment, enrollment: Enrollment) -> PdfAssignmentGroup | None:
    """The learner's group in ``pdf``, or None (individual submitter)."""
    group_id = (
        PdfAssignmentGroupMember.objects.filter(pdf_assignment=pdf, enrollment=enrollment)
        .values_list("group_id", flat=True)
        .first()
    )
    if group_id is None:
        return None
    return PdfAssignmentGroup.objects.get(pk=group_id)


def group_enabled(pdf: PdfAssignment) -> bool:
    return pdf.group_submissions


def _require_enabled(pdf: PdfAssignment) -> None:
    if not pdf.group_submissions:
        raise exceptions.NotFound()


def _lock_pdf(pdf: PdfAssignment) -> PdfAssignment:
    return PdfAssignment.objects.select_for_update().get(pk=pdf.pk)


def _bump(pdf: PdfAssignment) -> None:
    """Membership changes alter submission grouping AND export fan-out.

    ``results_revision`` tracks the change for pdf-scoped consumers;
    ``Assignment.grading_revision`` additionally invalidates review
    approval/export currency so an approved snapshot can never silently
    re-scope its group fan-out to a changed roster (ADR 0073).
    """
    PdfAssignment.objects.filter(pk=pdf.pk).update(
        results_revision=F("results_revision") + 1, updated_at=timezone.now()
    )
    Assignment.objects.filter(pk=pdf.assignment_id).update(
        grading_revision=F("grading_revision") + 1
    )


def _ensure_group_submission(pdf: PdfAssignment, group: PdfAssignmentGroup) -> None:
    """Every group gets a ``Submission`` row (subject = group) so missing
    group work is accounted in review exactly like individual work."""
    Submission.objects.get_or_create(assignment=pdf.assignment, submission_group=group)


def _member_enrollments(group: PdfAssignmentGroup) -> list[Enrollment]:
    return list(
        Enrollment.objects.filter(
            pk__in=PdfAssignmentGroupMember.objects.filter(group=group).values("enrollment_id")
        )
        .select_related("student", "course")
        .order_by("student__name", "id")
    )


def _enrollment_or_404(pdf: PdfAssignment, enrollment_id: int) -> Enrollment:
    enrollment = (
        Enrollment.objects.filter(pk=enrollment_id, course=pdf.course)
        .select_related("student")
        .first()
    )
    if enrollment is None or enrollment.state != Enrollment.State.ACTIVE:
        raise exceptions.ValidationError({"enrollment_id": "Student not found in this course."})
    return enrollment


def _check_no_individual_work(pdf: PdfAssignment, enrollment_ids: list[int]) -> None:
    """Reject group membership for learners holding individual submission work.

    A roster learner is accounted exactly once per assignment (ADR 0073):
    an individual ``Submission`` with versions conflicts with group
    membership — joining would give one LMS row two different totals
    at export. Version-less rows (missing, never uploaded) and excluded
    submissions carry no gradable work and do not block.
    """
    conflicted = (
        Submission.objects.filter(
            assignment=pdf.assignment,
            enrollment_id__in=enrollment_ids,
        )
        .exclude(state=Submission.State.EXCLUDED)
        .filter(versions__isnull=False)
        .values_list("enrollment_id", flat=True)
        .distinct()
    )
    if conflicted:
        raise ConflictError("Some students already have individual submissions in this assignment.")


def _check_member_addable(
    pdf: PdfAssignment,
    enrollment: Enrollment,
    *,
    current_group: PdfAssignmentGroup | None,
) -> None:
    """Validate adding ``enrollment`` to ``current_group``'s assignment scope."""
    existing = group_for(pdf, enrollment)
    if existing is not None:
        if current_group is not None and existing.pk == current_group.pk:
            raise exceptions.ValidationError({"enrollment_id": "Already a group member."})
        raise ConflictError("This student already belongs to a group in this assignment.")
    _check_no_individual_work(pdf, [enrollment.pk])
    size = (
        PdfAssignmentGroupMember.objects.filter(group=current_group).count()
        if current_group is not None
        else 1  # the actor's implicit membership counts toward the max
    )
    if pdf.group_max_size is not None and size >= pdf.group_max_size:
        raise exceptions.ValidationError({"detail": "The group is at its maximum size."})


def group_document(
    group: PdfAssignmentGroup | None, *, for_staff: bool = False
) -> dict[str, Any] | None:
    """API shape for one group: id + ordered member rows.

    ``for_staff`` renders each member's ``display_name`` (the anon id
    while the course anonymizes grading, ADR 0065); learner payloads
    always show real names.
    """
    if group is None:
        return None
    members = _member_enrollments(group)
    return {
        "id": group.pk,
        "members": [
            {
                "enrollment_id": e.pk,
                "name": e.display_name if for_staff else e.student.name,
            }
            for e in members
        ],
    }


def candidates_for(
    pdf: PdfAssignment, *, exclude_enrollment_id: int | None = None
) -> list[dict[str, Any]]:
    """Active roster enrollments not already in an assignment group.

    Any active roster student is eligible — including learners without
    a login account (ADR 0064). Already-grouped students are excluded so
    the add-member dropdown cannot offer an invalid choice;
    ``exclude_enrollment_id`` drops the caller (self-add is rejected
    anyway, so offering it would only produce an error).
    """
    grouped = set(
        PdfAssignmentGroupMember.objects.filter(pdf_assignment=pdf).values_list(
            "enrollment_id", flat=True
        )
    )
    enrollments = Enrollment.objects.filter(
        course=pdf.course, state=Enrollment.State.ACTIVE
    ).exclude(pk__in=grouped)
    if exclude_enrollment_id is not None:
        enrollments = enrollments.exclude(pk=exclude_enrollment_id)
    enrollments = enrollments.select_related("student").order_by("student__name", "id")
    return [{"enrollment_id": e.pk, "name": e.student.name} for e in enrollments]


def learner_group_document(pdf: PdfAssignment, enrollment: Enrollment) -> dict[str, Any]:
    """The caller's group state plus the add-member candidate list."""
    return {
        "enabled": pdf.group_submissions,
        "group_max_size": pdf.group_max_size,
        "enrollment_id": enrollment.pk,
        "group": group_document(group_for(pdf, enrollment)),
        "candidates": (
            candidates_for(pdf, exclude_enrollment_id=enrollment.pk)
            if pdf.group_submissions
            else []
        ),
    }


def staff_groups_document(pdf: PdfAssignment) -> dict[str, Any]:
    """All assignment groups plus the full roster for staff editing.

    Empty groups are listed too: a group emptied by staff (or created
    empty) still exists — submissions may pin it — and staff need its
    id to delete or re-populate it.
    """
    groups = list(
        PdfAssignmentGroup.objects.filter(pdf_assignment=pdf)
        .prefetch_related("members__enrollment__student")
        .order_by("id")
    )
    grouped = {
        m.enrollment_id: m.group_id
        for m in PdfAssignmentGroupMember.objects.filter(pdf_assignment=pdf).only(
            "enrollment_id", "group_id"
        )
    }
    return {
        "groups": [group_document(g, for_staff=True) for g in groups],
        "students": [
            {
                "enrollment_id": e.pk,
                "name": e.display_name,
                "group_id": grouped.get(e.pk),
            }
            for e in Enrollment.objects.filter(course=pdf.course, state=Enrollment.State.ACTIVE)
            .select_related("student", "course")
            .order_by("student__name", "id")
        ],
    }


def learner_add_member(
    *, pdf: PdfAssignment, enrollment: Enrollment, actor: User, target_enrollment_id: int
) -> dict[str, Any]:
    """Add a roster student to the caller's group, creating it if needed.

    The caller is always a member of their own group: the first add
    creates the group containing the caller plus the target. Any current
    member may add members (collaborative groups; staff can correct
    membership afterwards).
    """
    with transaction.atomic():
        locked = _lock_pdf(pdf)
        _require_enabled(locked)
        # Defense in depth mirroring submit_pdf (ADR 0098): the API
        # scope 404s drafts, but an in-flight request must not mutate
        # membership after an unpublish lands.
        if locked.state != PdfAssignment.State.PUBLISHED:
            raise ConflictError("This assignment is not open for submissions.")
        caller_group = group_for(locked, enrollment)
        target = _enrollment_or_404(locked, target_enrollment_id)
        if target.pk == enrollment.pk:
            raise exceptions.ValidationError({"enrollment_id": "You are already in your group."})
        if caller_group is None:
            _check_member_addable(locked, target, current_group=None)
            _check_no_individual_work(locked, [enrollment.pk])
            group = PdfAssignmentGroup.objects.create(pdf_assignment=locked, created_by=actor)
            PdfAssignmentGroupMember.objects.create(
                group=group, pdf_assignment=locked, enrollment=enrollment
            )
            PdfAssignmentGroupMember.objects.create(
                group=group, pdf_assignment=locked, enrollment=target
            )
            _ensure_group_submission(locked, group)
        else:
            _check_member_addable(locked, target, current_group=caller_group)
            PdfAssignmentGroupMember.objects.create(
                group=caller_group, pdf_assignment=locked, enrollment=target
            )
            # Idempotent heal for groups created before Submission rows
            # existed for group subjects.
            _ensure_group_submission(locked, caller_group)
        _bump(locked)
    return {"group": group_document(group_for(pdf, enrollment))}


def learner_remove_member(
    *, pdf: PdfAssignment, enrollment: Enrollment, target_enrollment_id: int
) -> dict[str, Any]:
    """Remove another member from the caller's group.

    Self-removal is not permitted: a member leaves only when another
    member or staff removes them, so a group cannot silently dissolve
    from inside. Removing the last *other* member leaves the caller in
    a one-member group; the group row persists while submissions
    reference it.
    """
    with transaction.atomic():
        locked = _lock_pdf(pdf)
        _require_enabled(locked)
        if locked.state != PdfAssignment.State.PUBLISHED:
            raise ConflictError("This assignment is not open for submissions.")
        caller_group = group_for(locked, enrollment)
        if caller_group is None:
            raise exceptions.NotFound()
        if target_enrollment_id == enrollment.pk:
            raise exceptions.ValidationError("You cannot remove yourself from the group.")
        row = PdfAssignmentGroupMember.objects.filter(
            group=caller_group, enrollment_id=target_enrollment_id
        ).first()
        if row is None:
            raise exceptions.NotFound()
        row.delete()
        _bump(locked)
    return {"group": group_document(group_for(pdf, enrollment))}


def staff_create_group(
    *, pdf: PdfAssignment, member_enrollment_ids: list[int], actor: User | None = None
) -> dict[str, Any]:
    """Create a group with an explicit member roster (staff correction path)."""
    with transaction.atomic():
        locked = _lock_pdf(pdf)
        _require_enabled(locked)
        group = PdfAssignmentGroup.objects.create(pdf_assignment=locked, created_by=actor)
        _set_members_locked(locked, group, member_enrollment_ids)
        _ensure_group_submission(locked, group)
        _bump(locked)
    return {"group": group_document(group, for_staff=True)}


def staff_set_members(
    *, pdf: PdfAssignment, group: PdfAssignmentGroup, member_enrollment_ids: list[int]
) -> dict[str, Any]:
    """Replace a group's member roster (staff correction path).

    The new roster may be empty — the group row persists while
    submissions reference it, preserving submission attribution and
    history.
    """
    with transaction.atomic():
        locked = _lock_pdf(pdf)
        _require_enabled(locked)
        locked_group = PdfAssignmentGroup.objects.select_for_update().get(
            pk=group.pk, pdf_assignment=locked
        )
        _set_members_locked(locked, locked_group, member_enrollment_ids)
        _ensure_group_submission(locked, locked_group)
        _bump(locked)
    return {"group": group_document(locked_group, for_staff=True)}


def _set_members_locked(
    pdf: PdfAssignment, group: PdfAssignmentGroup, member_enrollment_ids: list[int]
) -> None:
    """Atomically replace ``group``'s roster; caller holds the pdf lock."""
    ids = list(dict.fromkeys(member_enrollment_ids))
    if len(ids) != len(member_enrollment_ids):
        raise exceptions.ValidationError({"member_enrollment_ids": "Duplicate member ids."})
    if pdf.group_max_size is not None and len(ids) > pdf.group_max_size:
        raise exceptions.ValidationError({"detail": "Too many group members."})
    enrollments = {
        e.pk: e
        for e in Enrollment.objects.filter(
            pk__in=ids, course=pdf.course, state=Enrollment.State.ACTIVE
        )
    }
    if len(enrollments) != len(ids):
        raise exceptions.ValidationError(
            {"member_enrollment_ids": "Every member must be an active student in this course."}
        )
    # A student already in another group cannot move here implicitly —
    # staff must empty the other group first (explicit, auditable).
    conflicts = (
        PdfAssignmentGroupMember.objects.filter(pdf_assignment=pdf, enrollment_id__in=ids)
        .exclude(group=group)
        .values_list("enrollment_id", flat=True)
    )
    if conflicts:
        raise ConflictError("Some students already belong to another group in this assignment.")
    # Exactly-one-accounting (ADR 0073): members already in this group
    # keep their subject; only newly added ids are checked for
    # conflicting individual submission work.
    staying = set(
        PdfAssignmentGroupMember.objects.filter(group=group).values_list("enrollment_id", flat=True)
    )
    _check_no_individual_work(pdf, [i for i in ids if i not in staying])
    PdfAssignmentGroupMember.objects.filter(group=group).delete()
    PdfAssignmentGroupMember.objects.bulk_create(
        [
            PdfAssignmentGroupMember(group=group, pdf_assignment=pdf, enrollment=enrollments[i])
            for i in ids
        ]
    )


def staff_delete_group(*, pdf: PdfAssignment, group: PdfAssignmentGroup) -> None:
    """Delete a group that has no submissions (staff correction path).

    Runs under the ``PdfAssignment`` row lock shared with submission
    intake — the same invariant as every other membership mutation —
    so an upload cannot resolve this group mid-delete. Groups
    referenced by submissions are refused: their history must stay
    attributable, so staff empty the roster instead. Unlike the other
    mutations this stays available after ``group_submissions`` is
    switched off — deleting stale groups is cleanup, not group
    management.
    """
    with transaction.atomic():
        locked = _lock_pdf(pdf)
        locked_group = PdfAssignmentGroup.objects.select_for_update().get(
            pk=group.pk, pdf_assignment=locked
        )
        submission = Submission.objects.filter(submission_group=locked_group).first()
        if submission is not None and submission.versions.exists():
            raise exceptions.ValidationError(
                {
                    "detail": (
                        "Groups with submissions cannot be deleted; empty the member list instead."
                    )
                }
            )
        if submission is not None:
            # Only a never-uploaded submission row exists (no versions).
            # A version-less row can still carry an exclusion audit;
            # deleting it is accepted because the group itself is being
            # removed and members return to individual accounting.
            submission.delete()
        locked_group.members.all().delete()
        locked_group.delete()
        _bump(locked)
