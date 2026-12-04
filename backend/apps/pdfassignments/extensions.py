"""PDF-assignment extension services (ADR 0114).

Instructor-managed per-scope due-date grants layered on the
assignment's effective window. Extensions target the same submission
scopes as ADR 0064 — a roster ``Enrollment`` for individual work or a
``PdfAssignmentGroup`` for grouped work — and every mutation
serializes on the ``PdfAssignment`` row lock shared with submission
intake so learners never observe a partially applied grant.

Unlike ``ProjectExtension`` there is no attempt grant: PDF
assignments accept unlimited resubmissions until the deadline, so
``extended_due_at`` is the only grant and is required.
"""

from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Q, QuerySet
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses.models import Course
from apps.lms.models import Enrollment
from apps.pdfassignments import groups
from apps.pdfassignments.models import (
    PdfAssignment,
    PdfAssignmentExtension,
    PdfAssignmentGroup,
    PdfAssignmentGroupMember,
)
from config.exceptions import ConflictError

# API-only target selector: resolves to the learner's *current* submission
# scope — their group when they belong to one, otherwise their individual
# enrollment (ADR 0064 parity).
LEARNER_TARGET_TYPE = "learner"


def _lock_pdf(pdf: PdfAssignment) -> PdfAssignment:
    from apps.pdfassignments import services

    return services._lock(pdf)


def _base_due_at(pdf: PdfAssignment) -> Any:
    """The assignment's effective due date before any extension."""
    return pdf.effective_window()[1]


def _clean_extended_due_at(pdf: PdfAssignment, value: Any) -> Any:
    if value is None:
        raise exceptions.ValidationError({"extended_due_at": "An extended due date is required."})
    base_due = _base_due_at(pdf)
    if base_due is None:
        raise exceptions.ValidationError(
            {"extended_due_at": "This assignment has no due date to extend."}
        )
    if value <= base_due:
        raise exceptions.ValidationError(
            {"extended_due_at": "Must be later than the assignment due date."}
        )
    if value <= timezone.now():
        raise exceptions.ValidationError({"extended_due_at": "Must be in the future."})
    return value


def _validate_grant(pdf: PdfAssignment, extended_due_at: Any, *, validate_due: bool) -> Any:
    # Updates may carry an unchanged ``extended_due_at`` that has since
    # elapsed or fallen behind a moved assignment due date;
    # ``effective_due_at`` already resolves stale values via ``max()``,
    # so only newly supplied values need the later-than/future checks.
    return _clean_extended_due_at(pdf, extended_due_at) if validate_due else extended_due_at


def _resolve_enrollment(pdf: PdfAssignment, target_id: int) -> Enrollment:
    enrollment = (
        Enrollment.objects.filter(pk=target_id, course=pdf.course)
        .select_related("student", "course")
        .first()
    )
    if enrollment is None or enrollment.state != Enrollment.State.ACTIVE:
        raise exceptions.ValidationError({"target_id": "Student not found in this course."})
    return enrollment


def _resolve_target(
    pdf: PdfAssignment, target_type: str, target_id: int
) -> tuple[Enrollment | None, PdfAssignmentGroup | None]:
    if target_type in (PdfAssignmentExtension.TargetKind.STUDENT, LEARNER_TARGET_TYPE):
        enrollment = _resolve_enrollment(pdf, target_id)
        if target_type == LEARNER_TARGET_TYPE:
            group = groups.group_for(pdf, enrollment)
            if group is not None:
                return None, group
        return enrollment, None
    if target_type == PdfAssignmentExtension.TargetKind.GROUP:
        if not pdf.group_submissions:
            raise exceptions.ValidationError(
                {"target_id": "Group submissions are not enabled for this assignment."}
            )
        group = PdfAssignmentGroup.objects.filter(pk=target_id, pdf_assignment=pdf).first()
        if group is None:
            raise exceptions.ValidationError({"target_id": "Group not found in this assignment."})
        return None, group
    raise exceptions.ValidationError({"target_type": "Unknown extension target."})


def create_extension(
    *,
    pdf: PdfAssignment,
    target_type: str,
    target_id: int,
    extended_due_at: Any,
    actor: User | None = None,
) -> PdfAssignmentExtension:
    """Create one extension for a PDF-assignment submission scope."""
    with transaction.atomic():
        locked = _lock_pdf(pdf)
        enrollment, group = _resolve_target(locked, target_type, target_id)
        due_at = _validate_grant(locked, extended_due_at, validate_due=True)
        try:
            with transaction.atomic():
                return PdfAssignmentExtension.objects.create(
                    pdf_assignment=locked,
                    enrollment=enrollment,
                    group=group,
                    extended_due_at=due_at,
                    created_by=actor,
                )
        except IntegrityError as exc:
            raise ConflictError("This target already has an extension.") from exc


def update_extension(
    *,
    extension: PdfAssignmentExtension,
    extended_due_at: Any = None,
    extended_due_at_set: bool = False,
) -> PdfAssignmentExtension:
    """Apply a partial grant edit under the pdf row lock."""
    with transaction.atomic():
        locked_pdf = _lock_pdf(extension.pdf_assignment)
        locked = PdfAssignmentExtension.objects.select_for_update().get(pk=extension.pk)
        merged_due_at = extended_due_at if extended_due_at_set else locked.extended_due_at
        due_changed = extended_due_at_set and merged_due_at != locked.extended_due_at
        due_at = _validate_grant(locked_pdf, merged_due_at, validate_due=due_changed)
        if due_at is None:
            raise exceptions.ValidationError(
                {"extended_due_at": "An extended due date is required."}
            )
        locked.extended_due_at = due_at
        locked.save(update_fields=["extended_due_at", "updated_at"])
    return locked


def delete_extension(*, extension: PdfAssignmentExtension) -> None:
    """Remove an extension; past uploads keep their recorded history."""
    with transaction.atomic():
        _lock_pdf(extension.pdf_assignment)
        PdfAssignmentExtension.objects.filter(pk=extension.pk).delete()


# --- Submission-scope resolution ---


def extension_for_scope(
    pdf: PdfAssignment, enrollment: Enrollment, group: PdfAssignmentGroup | None
) -> PdfAssignmentExtension | None:
    """The extension governing ``enrollment``'s current submission scope."""
    if group is not None:
        return (
            PdfAssignmentExtension.objects.filter(pdf_assignment=pdf, group=group)
            .select_related("pdf_assignment", "enrollment", "group")
            .first()
        )
    return (
        PdfAssignmentExtension.objects.filter(
            pdf_assignment=pdf, enrollment=enrollment, group__isnull=True
        )
        .select_related("pdf_assignment", "enrollment", "group")
        .first()
    )


def extension_for_learner(
    pdf: PdfAssignment, enrollment: Enrollment
) -> PdfAssignmentExtension | None:
    """Scope-resolved extension for one learner (group membership wins)."""
    return extension_for_scope(pdf, enrollment, groups.group_for(pdf, enrollment))


def scope_extensions_by_pdf(
    pdfs: list[PdfAssignment] | QuerySet[PdfAssignment],
    enrollment: Enrollment,
    memberships: dict[int, int] | None = None,
) -> dict[int, PdfAssignmentExtension]:
    """Current-scope extensions keyed by pdf id for one learner.

    ``memberships`` maps ``pdf_id -> group_id`` when the caller already
    resolved group membership (absent ids mean no group); otherwise
    membership is looked up here.
    """
    pdf_list = list(pdfs)
    if not pdf_list:
        return {}
    if memberships is None:
        memberships = {
            row["pdf_assignment_id"]: row["group_id"]
            for row in PdfAssignmentGroupMember.objects.filter(
                pdf_assignment__in=pdf_list, enrollment=enrollment
            ).values("pdf_assignment_id", "group_id")
        }
    scope_q = Q()
    for pdf in pdf_list:
        group_id = memberships.get(pdf.pk)
        if group_id is not None:
            scope_q |= Q(pdf_assignment=pdf, group_id=group_id)
        else:
            scope_q |= Q(pdf_assignment=pdf, enrollment=enrollment, group__isnull=True)
    return {
        ext.pdf_assignment_id: ext
        for ext in PdfAssignmentExtension.objects.filter(scope_q).select_related(
            "pdf_assignment", "enrollment", "group"
        )
    }


def effective_due_at(pdf: PdfAssignment, extension: PdfAssignmentExtension | None) -> Any:
    """Deadline for one scope; extensions can only move it later.

    When the assignment has no effective due at all the extension is
    inert — there is nothing to extend (same rule as projects).
    """
    base_due = _base_due_at(pdf)
    if base_due is None:
        return None
    if extension is not None:
        return max(base_due, extension.extended_due_at)
    return base_due


# --- Staff documents ---


def _group_target_document(group: PdfAssignmentGroup) -> dict[str, Any]:
    members: list[dict[str, Any]] = [
        {"enrollment_id": m.enrollment_id, "name": m.enrollment.display_name}
        for m in group.members.select_related("enrollment__student", "enrollment__course")
    ]
    members.sort(key=lambda m: (str(m["name"]).lower(), int(m["enrollment_id"])))
    return {
        "type": PdfAssignmentExtension.TargetKind.GROUP,
        "id": group.pk,
        "name": f"Group #{group.pk}",
        "members": members,
    }


def _student_target_document(enrollment: Enrollment) -> dict[str, Any]:
    return {
        "type": PdfAssignmentExtension.TargetKind.STUDENT,
        "id": enrollment.pk,
        "name": enrollment.display_name,
        "members": [],
    }


def extension_document(extension: PdfAssignmentExtension) -> dict[str, Any]:
    """Staff-facing extension document (instructor + TA reads)."""
    pdf = extension.pdf_assignment
    if extension.group_id is not None:
        assert extension.group is not None
        target = _group_target_document(extension.group)
    else:
        assert extension.enrollment is not None
        target = _student_target_document(extension.enrollment)
    return {
        "id": extension.id,
        "pdf_assignment_id": pdf.id,
        "pdf_assignment_name": pdf.assignment.name,
        "pdf_assignment_due_at": _base_due_at(pdf),
        "target": target,
        "extended_due_at": extension.extended_due_at,
        "effective_due_at": effective_due_at(pdf, extension),
        "created_by_email": extension.created_by.email if extension.created_by else None,
        "created_at": extension.created_at,
        "updated_at": extension.updated_at,
    }


def course_extensions(course: Course) -> QuerySet[PdfAssignmentExtension]:
    """All extensions in a course, with target/assignment display data."""
    return (
        PdfAssignmentExtension.objects.filter(pdf_assignment__course=course)
        .select_related(
            "pdf_assignment__assignment",
            "pdf_assignment__course",
            "enrollment__student",
            "enrollment__course",
            "group",
            "created_by",
        )
        .prefetch_related(
            "group__members__enrollment__student",
            "group__members__enrollment__course",
        )
        .order_by("pdf_assignment_id", "id")
    )
