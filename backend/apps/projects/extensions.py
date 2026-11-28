"""Code-project extension services (ADR 0069).

Instructor-managed per-scope grants layered on the project's attempt
limit and due date. Extensions target the same submission scopes as
ADR 0064 — a roster ``Enrollment`` for individual work or a
``ProjectGroup`` for grouped work — and every mutation serializes on
the ``CodeProject`` row lock shared with submission intake so learners
never observe a partially applied grant.
"""

from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Q, QuerySet
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses.models import Course
from apps.lms.models import Enrollment
from apps.projects import groups
from apps.projects.models import CodeProject, ProjectExtension, ProjectGroup, ProjectGroupMember
from config.exceptions import ConflictError

# API-only target selector: resolves to the learner's *current* submission
# scope — their group when grouped submissions are on and they belong to
# one, otherwise their individual enrollment (ADR 0069).
LEARNER_TARGET_TYPE = "learner"


def _lock_project(project: CodeProject) -> CodeProject:
    from apps.projects import services

    return services._lock_project(project)


def _clean_extra_attempts(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise exceptions.ValidationError({"extra_attempts": "Must be a positive integer."})
    return value


def _clean_extended_due_at(project: CodeProject, value: Any) -> Any:
    if value is None:
        return None
    if project.due_at is None:
        raise exceptions.ValidationError(
            {"extended_due_at": "This project has no due date to extend."}
        )
    if value <= project.due_at:
        raise exceptions.ValidationError(
            {"extended_due_at": "Must be later than the project due date."}
        )
    if value <= timezone.now():
        raise exceptions.ValidationError({"extended_due_at": "Must be in the future."})
    return value


def _validate_grants(
    project: CodeProject,
    extra_attempts: int | None,
    extended_due_at: Any,
    *,
    validate_due: bool = True,
) -> tuple[int | None, Any]:
    attempts = _clean_extra_attempts(extra_attempts)
    # Updates may carry an unchanged ``extended_due_at`` that has since
    # elapsed or fallen behind a moved project due date; ``effective_due_at``
    # already resolves stale values via ``max()``, so only newly supplied
    # values need the later-than/future checks.
    due_at = _clean_extended_due_at(project, extended_due_at) if validate_due else extended_due_at
    if attempts is None and due_at is None:
        raise exceptions.ValidationError(
            {"detail": "Provide extra_attempts and/or extended_due_at."}
        )
    return attempts, due_at


def _resolve_enrollment(project: CodeProject, target_id: int) -> Enrollment:
    enrollment = (
        Enrollment.objects.filter(pk=target_id, course=project.course)
        .select_related("student", "course")
        .first()
    )
    if enrollment is None or enrollment.state != Enrollment.State.ACTIVE:
        raise exceptions.ValidationError({"target_id": "Student not found in this course."})
    return enrollment


def _resolve_target(
    project: CodeProject, target_type: str, target_id: int
) -> tuple[Enrollment | None, ProjectGroup | None]:
    if target_type in (ProjectExtension.TargetKind.STUDENT, LEARNER_TARGET_TYPE):
        enrollment = _resolve_enrollment(project, target_id)
        if target_type == LEARNER_TARGET_TYPE and project.group_submissions:
            group = groups.group_for(project, enrollment)
            if group is not None:
                return None, group
        return enrollment, None
    if target_type == ProjectExtension.TargetKind.GROUP:
        if not project.group_submissions:
            raise exceptions.ValidationError(
                {"target_id": "Group submissions are not enabled for this project."}
            )
        group = ProjectGroup.objects.filter(pk=target_id, project=project).first()
        if group is None:
            raise exceptions.ValidationError({"target_id": "Group not found in this project."})
        return None, group
    raise exceptions.ValidationError({"target_type": "Unknown extension target."})


def create_extension(
    *,
    project: CodeProject,
    target_type: str,
    target_id: int,
    extra_attempts: Any = None,
    extended_due_at: Any = None,
    actor: User | None = None,
) -> ProjectExtension:
    """Create one extension for a project submission scope."""
    with transaction.atomic():
        locked = _lock_project(project)
        enrollment, group = _resolve_target(locked, target_type, target_id)
        attempts, due_at = _validate_grants(locked, extra_attempts, extended_due_at)
        try:
            with transaction.atomic():
                return ProjectExtension.objects.create(
                    project=locked,
                    enrollment=enrollment,
                    group=group,
                    extra_attempts=attempts,
                    extended_due_at=due_at,
                    created_by=actor,
                )
        except IntegrityError as exc:
            raise ConflictError("This target already has an extension.") from exc


def update_extension(
    *,
    extension: ProjectExtension,
    extra_attempts: Any = None,
    extra_attempts_set: bool = False,
    extended_due_at: Any = None,
    extended_due_at_set: bool = False,
) -> ProjectExtension:
    """Apply a partial grant edit under the project row lock."""
    with transaction.atomic():
        locked_project = _lock_project(extension.project)
        locked = ProjectExtension.objects.select_for_update().get(pk=extension.pk)
        merged_attempts = extra_attempts if extra_attempts_set else locked.extra_attempts
        merged_due_at = extended_due_at if extended_due_at_set else locked.extended_due_at
        due_changed = extended_due_at_set and merged_due_at != locked.extended_due_at
        attempts, due_at = _validate_grants(
            locked_project, merged_attempts, merged_due_at, validate_due=due_changed
        )
        locked.extra_attempts = attempts
        locked.extended_due_at = due_at
        locked.save(update_fields=["extra_attempts", "extended_due_at", "updated_at"])
    return locked


def delete_extension(*, extension: ProjectExtension) -> None:
    """Remove an extension; past attempts keep their recorded history."""
    with transaction.atomic():
        _lock_project(extension.project)
        ProjectExtension.objects.filter(pk=extension.pk).delete()


# --- Submission-scope resolution ---


def extension_for_scope(
    project: CodeProject, enrollment: Enrollment, group: ProjectGroup | None
) -> ProjectExtension | None:
    """The extension governing ``enrollment``'s current submission scope."""
    if group is not None:
        return (
            ProjectExtension.objects.filter(project=project, group=group)
            .select_related("project", "enrollment", "group")
            .first()
        )
    return (
        ProjectExtension.objects.filter(project=project, enrollment=enrollment, group__isnull=True)
        .select_related("project", "enrollment", "group")
        .first()
    )


def scope_extensions_by_project(
    projects: list[CodeProject] | QuerySet[CodeProject], enrollment: Enrollment
) -> dict[int, ProjectExtension]:
    """Current-scope extensions keyed by project for one learner.

    Mirrors ``submissions._submission_group``: only projects with
    ``group_submissions`` can resolve a group scope, and a grouped
    learner's individual extension does not apply to shared group
    attempts (grant the group instead).
    """
    project_list = list(projects)
    if not project_list:
        return {}
    memberships = {
        row["project_id"]: row["group_id"]
        for row in ProjectGroupMember.objects.filter(
            project__in=[p for p in project_list if p.group_submissions],
            enrollment=enrollment,
        ).values("project_id", "group_id")
    }
    scope_q = Q()
    for project in project_list:
        group_id = memberships.get(project.pk)
        if group_id is not None:
            scope_q |= Q(project=project, group_id=group_id)
        else:
            scope_q |= Q(project=project, enrollment=enrollment, group__isnull=True)
    return {
        ext.project_id: ext
        for ext in ProjectExtension.objects.filter(scope_q).select_related(
            "project", "enrollment", "group"
        )
    }


def effective_attempt_limit(project: CodeProject, extension: ProjectExtension | None) -> int | None:
    """Attempt limit for one scope; ``None`` remains unlimited."""
    if project.attempt_limit is None:
        return None
    return project.attempt_limit + ((extension.extra_attempts or 0) if extension else 0)


def effective_due_at(project: CodeProject, extension: ProjectExtension | None) -> Any:
    """Deadline for one scope; extensions can only move it later."""
    if project.due_at is None:
        return None
    candidates = [project.due_at]
    if extension is not None and extension.extended_due_at is not None:
        candidates.append(extension.extended_due_at)
    return max(candidates)


# --- Staff documents ---


def _group_target_document(group: ProjectGroup) -> dict[str, Any]:
    members: list[dict[str, Any]] = [
        {"enrollment_id": m.enrollment_id, "name": m.enrollment.display_name}
        for m in group.members.select_related("enrollment__student", "enrollment__course")
    ]
    members.sort(key=lambda m: (str(m["name"]).lower(), int(m["enrollment_id"])))
    return {
        "type": ProjectExtension.TargetKind.GROUP,
        "id": group.pk,
        "name": f"Group #{group.pk}",
        "members": members,
    }


def _student_target_document(enrollment: Enrollment) -> dict[str, Any]:
    return {
        "type": ProjectExtension.TargetKind.STUDENT,
        "id": enrollment.pk,
        "name": enrollment.display_name,
        "members": [],
    }


def extension_document(extension: ProjectExtension) -> dict[str, Any]:
    """Staff-facing extension document (instructor + TA reads)."""
    project = extension.project
    if extension.group_id is not None:
        assert extension.group is not None
        target = _group_target_document(extension.group)
    else:
        assert extension.enrollment is not None
        target = _student_target_document(extension.enrollment)
    return {
        "id": extension.id,
        "project_id": project.id,
        "project_name": project.assignment.name,
        "project_due_at": project.due_at,
        "project_attempt_limit": project.attempt_limit,
        "target": target,
        "extra_attempts": extension.extra_attempts,
        "extended_due_at": extension.extended_due_at,
        "effective_attempt_limit": effective_attempt_limit(project, extension),
        "effective_due_at": effective_due_at(project, extension),
        "created_by_email": extension.created_by.email if extension.created_by else None,
        "created_at": extension.created_at,
        "updated_at": extension.updated_at,
    }


def course_extensions(course: Course) -> QuerySet[ProjectExtension]:
    """All extensions in a course, with target/project display data loaded."""
    return (
        ProjectExtension.objects.filter(project__course=course)
        .select_related(
            "project__assignment",
            "enrollment__student",
            "enrollment__course",
            "group",
            "created_by",
        )
        .prefetch_related(
            "group__members__enrollment__student",
            "group__members__enrollment__course",
        )
        .order_by("project_id", "id")
    )
