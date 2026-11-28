"""Project group membership services (ADR 0064).

Per-project learner groups for code projects with
``CodeProject.group_submissions`` enabled. Membership is a set of roster
``Enrollment`` rows — any active roster student may be added, including
learners without a login account (they simply cannot sign in to see
group work). A learner belongs to at most one group per project
(enforced by ``ProjectGroupMember``'s ``(project, enrollment)`` unique
constraint).

Every mutation runs under the ``CodeProject`` row lock — the same lock
``submit_attempt`` takes — so membership changes serialize with
submissions, and each mutation bumps ``results_revision`` because the
best-attempt selection/export fan-out depends on current membership.
Groups are never deleted once attempts reference them; emptying the
last member leaves the row so pinned ``CodeAttempt.group`` references
stay valid.
"""

from typing import Any

from django.db import transaction
from rest_framework import exceptions

from apps.accounts.models import User
from apps.lms.models import Enrollment
from apps.projects.models import CodeProject, ProjectGroup, ProjectGroupMember
from config.exceptions import ConflictError


def group_for(project: CodeProject, enrollment: Enrollment) -> ProjectGroup | None:
    """The learner's group in ``project``, or None (individual submitter)."""
    group_id = (
        ProjectGroupMember.objects.filter(project=project, enrollment=enrollment)
        .values_list("group_id", flat=True)
        .first()
    )
    if group_id is None:
        return None
    return ProjectGroup.objects.get(pk=group_id)


def group_enabled(project: CodeProject) -> bool:
    return project.group_submissions


def _require_enabled(project: CodeProject) -> None:
    if not project.group_submissions:
        raise exceptions.NotFound()


def _lock_project(project: CodeProject) -> CodeProject:
    from apps.projects import services

    return services._lock_project(project)


def _bump_results(project: CodeProject) -> None:
    """Membership changes alter selection/export fan-out → go stale."""
    from django.db.models import F

    CodeProject.objects.filter(pk=project.pk).update(results_revision=F("results_revision") + 1)


def _member_enrollments(group: ProjectGroup) -> list[Enrollment]:
    return list(
        Enrollment.objects.filter(
            pk__in=ProjectGroupMember.objects.filter(group=group).values("enrollment_id")
        )
        .select_related("student", "course")
        .order_by("student__name", "id")
    )


def _enrollment_or_404(project: CodeProject, enrollment_id: int) -> Enrollment:
    enrollment = (
        Enrollment.objects.filter(pk=enrollment_id, course=project.course)
        .select_related("student")
        .first()
    )
    if enrollment is None or enrollment.state != Enrollment.State.ACTIVE:
        raise exceptions.ValidationError({"enrollment_id": "Student not found in this course."})
    return enrollment


def _check_member_addable(
    project: CodeProject, enrollment: Enrollment, *, current_group: ProjectGroup | None
) -> None:
    """Validate adding ``enrollment`` to ``current_group``'s project scope."""
    existing = group_for(project, enrollment)
    if existing is not None:
        if current_group is not None and existing.pk == current_group.pk:
            raise exceptions.ValidationError({"enrollment_id": "Already a group member."})
        raise ConflictError("This student already belongs to a group in this project.")
    size = (
        ProjectGroupMember.objects.filter(group=current_group).count()
        if current_group is not None
        else 1  # the actor's implicit membership counts toward the max
    )
    if project.group_max_size is not None and size >= project.group_max_size:
        raise exceptions.ValidationError({"detail": "The group is at its maximum size."})


def group_document(group: ProjectGroup | None, *, for_staff: bool = False) -> dict[str, Any] | None:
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
    project: CodeProject, *, exclude_enrollment_id: int | None = None
) -> list[dict[str, Any]]:
    """Active roster enrollments not already in a project group.

    Any active roster student is eligible — including learners without a
    login account (ADR 0064). Already-grouped students are excluded so
    the add-member dropdown cannot offer an invalid choice;
    ``exclude_enrollment_id`` drops the caller (self-add is rejected
    anyway, so offering it would only produce an error).
    """
    grouped = set(
        ProjectGroupMember.objects.filter(project=project).values_list("enrollment_id", flat=True)
    )
    enrollments = Enrollment.objects.filter(
        course=project.course, state=Enrollment.State.ACTIVE
    ).exclude(pk__in=grouped)
    if exclude_enrollment_id is not None:
        enrollments = enrollments.exclude(pk=exclude_enrollment_id)
    enrollments = enrollments.select_related("student").order_by("student__name", "id")
    return [{"enrollment_id": e.pk, "name": e.student.name} for e in enrollments]


def learner_group_document(project: CodeProject, enrollment: Enrollment) -> dict[str, Any]:
    """The caller's group state plus the add-member candidate list."""
    return {
        "enabled": project.group_submissions,
        "group_max_size": project.group_max_size,
        "enrollment_id": enrollment.pk,
        "group": group_document(group_for(project, enrollment)),
        "candidates": (
            candidates_for(project, exclude_enrollment_id=enrollment.pk)
            if project.group_submissions
            else []
        ),
    }


def staff_groups_document(project: CodeProject) -> dict[str, Any]:
    """All project groups plus the full roster for staff editing.

    Empty groups are listed too: a group emptied by staff (or created
    empty) still exists — attempts may pin it — and staff need its id
    to delete or re-populate it.
    """
    groups = list(
        ProjectGroup.objects.filter(project=project)
        .prefetch_related("members__enrollment__student")
        .order_by("id")
    )
    grouped = {
        m.enrollment_id: m.group_id
        for m in ProjectGroupMember.objects.filter(project=project).only(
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
            for e in Enrollment.objects.filter(course=project.course, state=Enrollment.State.ACTIVE)
            .select_related("student", "course")
            .order_by("student__name", "id")
        ],
    }


def _touch(project: CodeProject) -> None:
    _bump_results(project)


def learner_add_member(
    *, project: CodeProject, enrollment: Enrollment, actor: User, target_enrollment_id: int
) -> dict[str, Any]:
    """Add a roster student to the caller's group, creating it if needed.

    The caller is always a member of their own group: the first add
    creates the group containing the caller plus the target. Any current
    member may add members (collaborative groups; staff can correct
    membership afterwards).
    """
    with transaction.atomic():
        locked = _lock_project(project)
        _require_enabled(locked)
        caller_group = group_for(locked, enrollment)
        target = _enrollment_or_404(locked, target_enrollment_id)
        if target.pk == enrollment.pk:
            raise exceptions.ValidationError({"enrollment_id": "You are already in your group."})
        if caller_group is None:
            _check_member_addable(locked, target, current_group=None)
            group = ProjectGroup.objects.create(project=locked, created_by=actor)
            ProjectGroupMember.objects.create(group=group, project=locked, enrollment=enrollment)
            ProjectGroupMember.objects.create(group=group, project=locked, enrollment=target)
        else:
            _check_member_addable(locked, target, current_group=caller_group)
            ProjectGroupMember.objects.create(group=caller_group, project=locked, enrollment=target)
        _touch(locked)
    return {"group": group_document(group_for(project, enrollment))}


def learner_remove_member(
    *, project: CodeProject, enrollment: Enrollment, target_enrollment_id: int
) -> dict[str, Any]:
    """Remove another member from the caller's group.

    Self-removal is not permitted: a member leaves only when another
    member or staff removes them, so a group cannot silently dissolve
    from inside. Removing the last *other* member leaves the caller in
    a one-member group; the group row persists while attempts
    reference it.
    """
    with transaction.atomic():
        locked = _lock_project(project)
        _require_enabled(locked)
        caller_group = group_for(locked, enrollment)
        if caller_group is None:
            raise exceptions.NotFound()
        if target_enrollment_id == enrollment.pk:
            raise exceptions.ValidationError("You cannot remove yourself from the group.")
        row = ProjectGroupMember.objects.filter(
            group=caller_group, enrollment_id=target_enrollment_id
        ).first()
        if row is None:
            raise exceptions.NotFound()
        row.delete()
        _touch(locked)
    return {"group": group_document(group_for(project, enrollment))}


def staff_create_group(
    *, project: CodeProject, member_enrollment_ids: list[int], actor: User | None = None
) -> dict[str, Any]:
    """Create a group with an explicit member roster (staff correction path)."""
    with transaction.atomic():
        locked = _lock_project(project)
        _require_enabled(locked)
        group = ProjectGroup.objects.create(project=locked, created_by=actor)
        _set_members_locked(locked, group, member_enrollment_ids)
        _touch(locked)
    return {"group": group_document(group, for_staff=True)}


def staff_set_members(
    *, project: CodeProject, group: ProjectGroup, member_enrollment_ids: list[int]
) -> dict[str, Any]:
    """Replace a group's member roster (staff correction path).

    The new roster may be empty — the group row persists while attempts
    reference it, preserving attempt attribution and history.
    """
    with transaction.atomic():
        locked = _lock_project(project)
        _require_enabled(locked)
        locked_group = ProjectGroup.objects.select_for_update().get(pk=group.pk, project=locked)
        _set_members_locked(locked, locked_group, member_enrollment_ids)
        _touch(locked)
    return {"group": group_document(locked_group, for_staff=True)}


def _set_members_locked(
    project: CodeProject, group: ProjectGroup, member_enrollment_ids: list[int]
) -> None:
    """Atomically replace ``group``'s roster; caller holds the project lock."""
    ids = list(dict.fromkeys(member_enrollment_ids))
    if len(ids) != len(member_enrollment_ids):
        raise exceptions.ValidationError({"member_enrollment_ids": "Duplicate member ids."})
    if project.group_max_size is not None and len(ids) > project.group_max_size:
        raise exceptions.ValidationError({"detail": "Too many group members."})
    enrollments = {
        e.pk: e
        for e in Enrollment.objects.filter(
            pk__in=ids, course=project.course, state=Enrollment.State.ACTIVE
        )
    }
    if len(enrollments) != len(ids):
        raise exceptions.ValidationError(
            {"member_enrollment_ids": "Every member must be an active student in this course."}
        )
    # A student already in another group cannot move here implicitly —
    # staff must empty the other group first (explicit, auditable).
    conflicts = (
        ProjectGroupMember.objects.filter(project=project, enrollment_id__in=ids)
        .exclude(group=group)
        .values_list("enrollment_id", flat=True)
    )
    if conflicts:
        raise ConflictError("Some students already belong to another group in this project.")
    ProjectGroupMember.objects.filter(group=group).delete()
    ProjectGroupMember.objects.bulk_create(
        [ProjectGroupMember(group=group, project=project, enrollment=enrollments[i]) for i in ids]
    )


def staff_delete_group(*, project: CodeProject, group: ProjectGroup) -> None:
    """Delete a group that has no attempts (staff correction path).

    Runs under the ``CodeProject`` row lock shared with submission
    intake — the same invariant as every other membership mutation —
    so a submit cannot resolve this group mid-delete. Groups referenced
    by attempts are refused: their history must stay attributable, so
    staff empty the roster instead. Unlike the other mutations this
    stays available after ``group_submissions`` is switched off —
    deleting stale groups is cleanup, not group management.
    """
    from apps.projects.models import CodeAttempt

    with transaction.atomic():
        locked = _lock_project(project)
        locked_group = ProjectGroup.objects.select_for_update().get(pk=group.pk, project=locked)
        if CodeAttempt.objects.filter(group=locked_group).exists():
            raise exceptions.ValidationError(
                {
                    "detail": (
                        "Groups with submissions cannot be deleted; empty the member list instead."
                    )
                }
            )
        locked_group.members.all().delete()
        locked_group.delete()
        _touch(locked)
