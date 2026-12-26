"""Code-project services (P15-01, PLAN.md §3 "Code projects").

Owns the draft/publish invariants for ``CodeProject``: project fields
validate against the linked LMS assignment and operator limits;
``ProjectTest``/``ManualCriterion`` rows are the mutable draft
configuration; ``publish_project`` validates the combined points total
against the LMS assignment's ``points_possible`` and appends an
immutable ``ProjectVersion`` snapshot (tests, criteria with stable
identities, configuration, and operator environment info).

Every mutation serializes on the ``CodeProject`` row lock and bumps
``project.revision``; callers may pass ``expected_revision`` for
compare-and-swap conflict detection (409 on mismatch). Authorization
(course membership; instructors *and* TAs for this domain) is enforced
at the API layer — learners hold no ``CourseMember`` row and never
reach these services.
"""

import hashlib
import json
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses import regrade_windows
from apps.courses.models import Course
from apps.lms.assignment_points import update_unlinked_assignment_points_possible
from apps.lms.models import Assignment
from apps.penalties import services as penalties_services
from apps.projects import case_validation, languages
from apps.projects.languages import ProjectLanguage
from apps.projects.models import (
    CodeProject,
    ManualCriterion,
    ProjectTest,
    ProjectVersion,
)
from config.exceptions import ConflictError
from cornmark_runner import requirements as runner_requirements

POINT_QUANTUM = Decimal("0.01")
MAX_POINTS = Decimal("999999.99")
ZERO = Decimal("0")
# Markdown project description bound (rendered to students verbatim).
MAX_PROJECT_DESCRIPTION_CHARS = 20000


def _decimal(value: Any, field: str) -> Decimal:
    """Bounded two-decimal nonnegative-or-positive Decimal input."""
    if isinstance(value, str):
        try:
            value = Decimal(value)
        except InvalidOperation:
            raise exceptions.ValidationError({field: "Points must be a decimal number."}) from None
    if not isinstance(value, Decimal) or not value.is_finite():
        raise exceptions.ValidationError({field: "Points must be a decimal number."})
    if value != value.quantize(POINT_QUANTUM):
        raise exceptions.ValidationError({field: "Points allow at most two decimal places."})
    if abs(value) > MAX_POINTS:
        raise exceptions.ValidationError({field: "Points exceed the supported maximum."})
    return value.quantize(POINT_QUANTUM)


def _lock_project(project: CodeProject) -> CodeProject:
    return CodeProject.objects.select_for_update().get(pk=project.pk)


def _check_revision(project: CodeProject, expected_revision: int | None) -> None:
    if expected_revision is not None and expected_revision != project.revision:
        raise ConflictError(
            "The project changed since it was loaded; reload and retry.",
            payload={"revision": project.revision},
        )


def _bump(project: CodeProject, fields: list[str] | None = None) -> None:
    project.revision += 1
    project.save(update_fields=[*(fields or []), "revision", "updated_at"])


def _validate_schedule(open_at: Any, due_at: Any) -> tuple[Any, Any]:
    if open_at is not None and due_at is not None and due_at <= open_at:
        raise exceptions.ValidationError({"due_at": "Due date must be after the open date."})
    return open_at, due_at


def _validate_packages(packages: Any, lang: ProjectLanguage) -> list[str]:
    if packages is None:
        return []
    if not isinstance(packages, list):
        raise exceptions.ValidationError({"required_packages": "Must be a list of package names."})
    if len(packages) > settings.CODE_PROJECT_MAX_PACKAGE_REQUIREMENTS:
        raise exceptions.ValidationError({"required_packages": "Too many package requirements."})
    clean: list[str] = []
    for item in packages:
        if (
            not isinstance(item, str)
            or not item.strip()
            or len(item) > 200
            or "\n" in item
            or "\r" in item
        ):
            raise exceptions.ValidationError(
                {"required_packages": "Each requirement must be a non-empty string."}
            )
        clean.append(item.strip())
    # Dependency policy is language-specific (pip requirements, Maven
    # coordinates, or "no external packages" for C/C++). Validate at
    # authoring time so a bad manifest fails the edit — not every
    # submission at intake and the version's env build at publish.
    try:
        lang.validate_dependencies("\n".join(clean))
    except runner_requirements.RequirementsError as exc:
        raise exceptions.ValidationError({"required_packages": str(exc)}) from exc
    return clean


def _validate_description(value: Any) -> str:
    """Normalize the optional Markdown project description."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise exceptions.ValidationError({"description": "Must be text."})
    if len(value) > MAX_PROJECT_DESCRIPTION_CHARS:
        raise exceptions.ValidationError(
            {"description": f"Must be at most {MAX_PROJECT_DESCRIPTION_CHARS} characters."}
        )
    return value


def _environment_info(project: CodeProject) -> dict[str, Any]:
    """Operator environment snapshot recorded into every published version.

    Phase 16 pins execution details (runner, approved package index);
    these bounds are the authoring-side environment contract available
    now. ``language``/``runtime_version`` come from the project's
    registered language adapter.
    """
    lang = languages.get_language(project.language)
    return {
        "language": lang.name,
        "runtime_version": lang.runtime_version(),
        "default_test_timeout_seconds": settings.CODE_PROJECT_DEFAULT_TEST_TIMEOUT_SECONDS,
        "max_test_timeout_seconds": settings.CODE_PROJECT_MAX_TEST_TIMEOUT_SECONDS,
        "max_tests": settings.CODE_PROJECT_MAX_TESTS,
        "max_criteria": settings.CODE_PROJECT_MAX_CRITERIA,
        "max_test_cases": settings.CODE_PROJECT_MAX_TEST_CASES,
    }


# --- Project CRUD ---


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


def create_project(
    *,
    course: Course,
    assignment: Assignment,
    language: str | None = None,
    open_at: Any = None,
    due_at: Any = None,
    allow_late_submissions: bool = False,
    late_cutoff_at: Any = None,
    late_penalty: Any = None,
    regrade_request_window_days: Any = None,
    regrade_request_window_unlimited: bool = False,
    attempt_limit: int | None = None,
    cooldown: Any = None,
    required_packages: Any = None,
    allow_student_dependencies: bool = False,
    description: Any = None,
    group_submissions: bool = False,
    group_max_size: int | None = None,
) -> CodeProject:
    """Create a draft code project linked to an existing course assignment."""
    lang = languages.get_language(language)
    if lang.name not in languages.enabled_language_names():
        raise exceptions.ValidationError(
            {"language": f"Language {lang.name!r} is not enabled for new projects."}
        )
    _validate_schedule(open_at, due_at)
    # Projects keep their own due date (LMS sync copies it via prompts);
    # there is no LMS-cache fallback like the other profiles (ADR 0117).
    allow_late, cutoff, penalty = penalties_services.validate_late_settings(
        allow_late=allow_late_submissions,
        cutoff=late_cutoff_at,
        penalty=late_penalty,
        effective_due=due_at,
    )
    regrade_request_window_days = regrade_windows.validate_regrade_window_days(
        regrade_request_window_days, field="regrade_request_window_days"
    )
    packages = _validate_packages(required_packages, lang)
    description = _validate_description(description)
    group_submissions, group_max_size = _validate_group_settings(group_submissions, group_max_size)
    if attempt_limit is not None and attempt_limit < 1:
        raise exceptions.ValidationError({"attempt_limit": "Must be at least 1."})
    if cooldown is not None and cooldown <= timedelta(0):
        raise exceptions.ValidationError({"cooldown": "Must be a positive duration."})
    if assignment.course_id != course.id:
        raise exceptions.ValidationError({"assignment_id": "Assignment not found in this course."})
    if CodeProject.objects.filter(assignment=assignment).exists():
        raise ConflictError("This assignment already has a code project.")
    if hasattr(assignment, "pdf_assignment"):
        raise ConflictError("This assignment already has a PDF assignment.")
    if hasattr(assignment, "quiz"):
        raise ConflictError("This assignment already has a quiz.")
    try:
        return CodeProject.objects.create(
            course=course,
            assignment=assignment,
            language=lang.name,
            open_at=open_at,
            due_at=due_at,
            allow_late_submissions=allow_late,
            late_cutoff_at=cutoff,
            late_penalty=penalty,
            regrade_request_window_days=regrade_request_window_days,
            regrade_request_window_unlimited=bool(regrade_request_window_unlimited),
            attempt_limit=attempt_limit,
            cooldown=cooldown,
            required_packages=packages,
            allow_student_dependencies=allow_student_dependencies,
            description=description,
            group_submissions=group_submissions,
            group_max_size=group_max_size,
        )
    except IntegrityError as exc:
        # The exists() check above races a concurrent create; the
        # assignment OneToOne is the authoritative guard.
        raise ConflictError("This assignment already has a code project.") from exc


def duplicate_project(
    *,
    source: CodeProject,
    course: Course,
    assignment: Assignment,
) -> CodeProject:
    """Clone a project's draft configuration into a new project.

    Copies the live settings (schedule, limits, packages, description,
    group rules, language) plus every draft ``ProjectTest`` and
    ``ManualCriterion`` row — including tests, per the feature request.
    Manual criteria get fresh ``stable_key`` identities: they belong to
    the new project's own version history, not the source's. Nothing
    else carries over: the copy is always an unpublished draft with no
    ``ProjectVersion`` rows, attempts, scores, groups, extensions, or
    review/export state.
    """
    with transaction.atomic():
        project = create_project(
            course=course,
            assignment=assignment,
            language=source.language,
            open_at=source.open_at,
            due_at=source.due_at,
            regrade_request_window_days=source.regrade_request_window_days,
            regrade_request_window_unlimited=source.regrade_request_window_unlimited,
            attempt_limit=source.attempt_limit,
            cooldown=source.cooldown,
            required_packages=source.required_packages,
            allow_student_dependencies=source.allow_student_dependencies,
            description=source.description,
            group_submissions=source.group_submissions,
            group_max_size=source.group_max_size,
        )
        tests = [
            ProjectTest(
                project=project,
                name=t.name,
                kind=t.kind,
                points=t.points,
                visibility=t.visibility,
                timeout_seconds=t.timeout_seconds,
                source=t.source,
                cases=t.cases,
                target_function=t.target_function,
                revealed_fields=t.revealed_fields,
                position=t.position,
            )
            for t in source.tests.all()
        ]
        ProjectTest.objects.bulk_create(tests)
        criteria = [
            ManualCriterion(
                project=project,
                name=c.name,
                max_points=c.max_points,
                position=c.position,
            )
            for c in source.manual_criteria.all()
        ]
        ManualCriterion.objects.bulk_create(criteria)
    return project


def update_project(
    *,
    project: CodeProject,
    expected_revision: int | None = None,
    open_at: Any = None,
    open_at_set: bool = False,
    due_at: Any = None,
    due_at_set: bool = False,
    regrade_request_window_days: Any = None,
    regrade_request_window_days_set: bool = False,
    regrade_request_window_unlimited: bool | None = None,
    regrade_request_window_unlimited_set: bool = False,
    attempt_limit: int | None = None,
    attempt_limit_set: bool = False,
    cooldown: Any = None,
    cooldown_set: bool = False,
    required_packages: Any = None,
    required_packages_set: bool = False,
    allow_student_dependencies: bool | None = None,
    allow_student_dependencies_set: bool = False,
    description: Any = None,
    description_set: bool = False,
    group_submissions: bool | None = None,
    group_submissions_set: bool = False,
    group_max_size: int | None = None,
    group_max_size_set: bool = False,
    language: str | None = None,
    language_set: bool = False,
    confirm_language_change: bool = False,
    allow_late_submissions: bool | None = None,
    allow_late_submissions_set: bool = False,
    late_cutoff_at: Any = None,
    late_cutoff_at_set: bool = False,
    points_possible: Any = None,
    points_possible_set: bool = False,
    late_penalty: Any = None,
    late_penalty_set: bool = False,
) -> CodeProject:
    """Apply a partial project-config edit under the project row lock."""
    with transaction.atomic():
        locked = _lock_project(project)
        _check_revision(locked, expected_revision)
        new_language: str | None = None
        if language_set:
            if not language or not str(language).strip():
                raise exceptions.ValidationError({"language": "This field is required."})
            lang = languages.get_language(language)
            if lang.name != locked.language:
                if locked.attempts.exists():
                    raise ConflictError(
                        "The language cannot be changed after the project has submissions."
                    )
                # Intake validates uploads against ``project.language``
                # while attempts execute the pinned version's snapshot
                # language — changing under a published version would
                # split the two. Unpublish first (attempts still block).
                if locked.active_version_id is not None:
                    raise ConflictError("Unpublish the project before changing its language.")
                if lang.name not in languages.enabled_language_names():
                    raise exceptions.ValidationError(
                        {"language": f"Language {lang.name!r} is not enabled."}
                    )
                if locked.tests.exists() and not confirm_language_change:
                    raise exceptions.ValidationError(
                        {
                            "language": (
                                "Changing the language deletes all project tests; "
                                "resend with confirm_language_change to proceed."
                            )
                        }
                    )
                new_language = lang.name
        effective_language = new_language or locked.language
        if open_at_set or due_at_set:
            _validate_schedule(
                open_at if open_at_set else locked.open_at,
                due_at if due_at_set else locked.due_at,
            )
        if allow_late_submissions_set or late_cutoff_at_set or late_penalty_set or due_at_set:
            # Late settings validate against the *merged* due — a
            # due-date edit in the same request moves the baseline.
            merged_due = due_at if due_at_set else locked.due_at
            allow_late, cutoff, penalty = penalties_services.validate_late_settings(
                allow_late=(
                    bool(allow_late_submissions)
                    if allow_late_submissions_set
                    else locked.allow_late_submissions
                ),
                cutoff=late_cutoff_at if late_cutoff_at_set else locked.late_cutoff_at,
                penalty=late_penalty if late_penalty_set else locked.late_penalty,
                effective_due=merged_due,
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
        if attempt_limit_set and attempt_limit is not None and attempt_limit < 1:
            raise exceptions.ValidationError({"attempt_limit": "Must be at least 1."})
        if cooldown_set and cooldown is not None and cooldown <= timedelta(0):
            raise exceptions.ValidationError({"cooldown": "Must be a positive duration."})
        if points_possible_set:
            updated_assignment = update_unlinked_assignment_points_possible(
                assignment=locked.assignment,
                points_possible=points_possible,
            )
            locked.assignment.points_possible = updated_assignment.points_possible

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
        if attempt_limit_set:
            locked.attempt_limit = attempt_limit
            fields.append("attempt_limit")
        if cooldown_set:
            locked.cooldown = cooldown
            fields.append("cooldown")
        if required_packages_set:
            locked.required_packages = _validate_packages(
                required_packages, languages.get_language(effective_language)
            )
            fields.append("required_packages")
        if allow_student_dependencies_set:
            locked.allow_student_dependencies = bool(allow_student_dependencies)
            fields.append("allow_student_dependencies")
        if description_set:
            locked.description = _validate_description(description)
            fields.append("description")
        if group_submissions_set:
            locked.group_submissions = bool(eff_group_submissions)
            fields.append("group_submissions")
        if group_max_size_set:
            locked.group_max_size = eff_group_max_size
            fields.append("group_max_size")
        if new_language is not None:
            locked.language = new_language
            fields.append("language")
            # Dependency manifests are language-specific; the old list is
            # meaningless (and often invalid) under the new language.
            # An explicit required_packages edit in the same PATCH was
            # already validated against the new language — keep it.
            if not required_packages_set:
                locked.required_packages = []
                fields.append("required_packages")
            # Test sources/cases/target functions are authored per
            # language — none carry over. Confirmed by the caller via
            # ``confirm_language_change`` when tests exist.
            locked.tests.all().delete()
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


def delete_project(*, project: CodeProject, expected_revision: int | None = None) -> None:
    """Delete a project that has no submissions.

    Published ``ProjectVersion`` history does not block deletion — it
    cascades with the project. Attempts do: they pin versions and
    test-run evidence, so a project with any submission is refused.
    """
    with transaction.atomic():
        locked = _lock_project(project)
        _check_revision(locked, expected_revision)
        if locked.attempts.exists():
            raise ConflictError("Projects with submissions cannot be deleted.")
        locked.delete()


# --- Draft tests and criteria ---


def _validate_revealed_fields(kind: str, value: Any) -> list[str]:
    """Validate ``revealed_fields`` against the per-kind vocabulary (ADR 0046)."""
    if value is None:
        return []
    allowed = ProjectTest.REVEALED_FIELDS.get(kind, ())
    if not isinstance(value, list):
        raise exceptions.ValidationError({"revealed_fields": "Must be a list of field names."})
    if len(value) > len(allowed):
        raise exceptions.ValidationError({"revealed_fields": "Too many fields."})
    clean: list[str] = []
    for item in value:
        if not isinstance(item, str) or item not in allowed:
            raise exceptions.ValidationError(
                {"revealed_fields": f"Unknown reveal field for {kind} tests: {item!r}."}
            )
        if item not in clean:
            clean.append(item)
    return clean


def _validate_test_fields(
    *,
    lang: ProjectLanguage,
    name: str,
    kind: str,
    points: Any,
    visibility: str,
    timeout_seconds: int,
    source: str,
    cases: Any,
    target_function: str,
    revealed_fields: Any = None,
) -> tuple[Decimal, list[Any], list[str]]:
    target_function = target_function or ""
    if not name.strip():
        raise exceptions.ValidationError({"name": "Name is required."})
    if kind not in ProjectTest.Kind.values:
        raise exceptions.ValidationError({"kind": "Unknown test kind."})
    if visibility not in ProjectTest.Visibility.values:
        raise exceptions.ValidationError({"visibility": "Unknown visibility."})
    clean_points = _decimal(points, "points")
    if clean_points < ZERO:
        raise exceptions.ValidationError({"points": "Points cannot be negative."})
    max_timeout = settings.CODE_PROJECT_MAX_TEST_TIMEOUT_SECONDS
    if not 1 <= timeout_seconds <= max_timeout:
        raise exceptions.ValidationError(
            {"timeout_seconds": f"Must be between 1 and {max_timeout} seconds."}
        )
    if kind == ProjectTest.Kind.UNIT_TEST:
        if not source.strip():
            raise exceptions.ValidationError({"source": "Unit tests require source."})
        if cases:
            raise exceptions.ValidationError(
                {"cases": "Cases are only used by CLI and function tests."}
            )
        cases = []
    else:
        if not isinstance(cases, list) or not cases:
            raise exceptions.ValidationError(
                {"cases": "CLI and function tests require at least one case."}
            )
        if source.strip():
            raise exceptions.ValidationError({"source": "Source is only used by unit tests."})
        # Structured case schema: literal args/expected outputs, matcher
        # expressions, NaN/Infinity guard (see case_validation.py).
        cases = case_validation.validate_cases(kind, cases, language=lang.name)
    if kind == ProjectTest.Kind.FUNCTION:
        # PLAN.md §3: function tests name a target function discovered
        # across submitted files; the language adapter defines what a
        # valid target name looks like (a Python identifier today).
        if not lang.is_valid_target_function(target_function):
            raise exceptions.ValidationError(
                {"target_function": "Function tests require a valid target function name."}
            )
    elif target_function.strip():
        raise exceptions.ValidationError(
            {"target_function": "Target function is only used by function tests."}
        )
    clean_revealed = _validate_revealed_fields(kind, revealed_fields)
    return clean_points, cases, clean_revealed


def _next_position(queryset: Any) -> int:
    last = queryset.order_by("-position").values_list("position", flat=True).first()
    return (last if last is not None else -1) + 1


def create_test(
    *,
    project: CodeProject,
    expected_revision: int | None = None,
    name: str,
    kind: str,
    points: Any,
    visibility: str = ProjectTest.Visibility.HIDDEN,
    timeout_seconds: int = 60,
    source: str = "",
    cases: Any = None,
    target_function: str = "",
    revealed_fields: Any = None,
) -> ProjectTest:
    """Create a draft test under the project lock; bumps project revision."""
    with transaction.atomic():
        locked = _lock_project(project)
        _check_revision(locked, expected_revision)
        # Validate inside the lock: a concurrent language change deletes
        # tests and must not leave a test authored against the old
        # language's rules on the project.
        clean_points, clean_cases, clean_revealed = _validate_test_fields(
            lang=languages.get_language(locked.language),
            name=name,
            kind=kind,
            points=points,
            visibility=visibility,
            timeout_seconds=timeout_seconds,
            source=source,
            cases=cases if cases is not None else [],
            target_function=target_function,
            revealed_fields=revealed_fields,
        )
        if locked.tests.count() >= settings.CODE_PROJECT_MAX_TESTS:
            raise exceptions.ValidationError({"detail": "Too many tests on this project."})
        test = ProjectTest.objects.create(
            project=locked,
            name=name.strip(),
            kind=kind,
            points=clean_points,
            visibility=visibility,
            timeout_seconds=timeout_seconds,
            source=source,
            cases=clean_cases,
            target_function=(target_function or "").strip(),
            revealed_fields=clean_revealed,
            position=_next_position(locked.tests.all()),
        )
        _bump(locked)
    return test


def update_test(
    *,
    test: ProjectTest,
    expected_revision: int | None = None,
    name: str | None = None,
    kind: str | None = None,
    points: Any = None,
    points_set: bool = False,
    visibility: str | None = None,
    timeout_seconds: int | None = None,
    source: str | None = None,
    source_set: bool = False,
    cases: Any = None,
    cases_set: bool = False,
    target_function: str | None = None,
    target_function_set: bool = False,
    revealed_fields: Any = None,
    revealed_fields_set: bool = False,
) -> ProjectTest:
    """Apply a partial test edit; re-validates the merged configuration."""
    with transaction.atomic():
        project = _lock_project(test.project)
        _check_revision(project, expected_revision)
        test.refresh_from_db()
        eff = {
            "name": name if name is not None else test.name,
            "kind": kind if kind is not None else test.kind,
            "points": points if points_set else test.points,
            "visibility": visibility if visibility is not None else test.visibility,
            "timeout_seconds": (
                timeout_seconds if timeout_seconds is not None else test.timeout_seconds
            ),
            "source": source if source_set else test.source,
            "cases": cases if cases_set else test.cases,
            "target_function": (
                (target_function if target_function_set else test.target_function) or ""
            ),
            "revealed_fields": (revealed_fields if revealed_fields_set else test.revealed_fields),
        }
        clean_points, clean_cases, clean_revealed = _validate_test_fields(
            lang=languages.get_language(project.language), **eff
        )
        test.name = eff["name"].strip()
        test.kind = eff["kind"]
        test.points = clean_points
        test.visibility = eff["visibility"]
        test.timeout_seconds = eff["timeout_seconds"]
        test.source = eff["source"]
        test.cases = clean_cases
        test.target_function = eff["target_function"].strip()
        test.revealed_fields = clean_revealed
        test.save()
        _bump(project)
    return test


def _reorder(
    *,
    project: CodeProject,
    ordered_ids: list[int],
    related_name: str,
    expected_revision: int | None,
) -> None:
    """Assign dense positions 0..n-1 in ``ordered_ids`` order.

    ``ordered_ids`` must be a permutation of the project's existing row
    ids. Positions are shifted by ``len(rows)`` first so the unique
    ``(project, position)`` constraint never sees a transient collision.
    Rows are read *after* the project lock is held so the permutation
    check and the rewrite see the same committed set — reading them
    earlier would race with concurrent create/delete (which also bump
    ``revision`` but are optional to guard via ``expected_revision``).
    """
    with transaction.atomic():
        locked = _lock_project(project)
        _check_revision(locked, expected_revision)
        rows = list(getattr(locked, related_name).order_by("position", "id"))
        if (
            len(ordered_ids) != len(rows)
            or len(set(ordered_ids)) != len(ordered_ids)
            or set(ordered_ids) != {row.id for row in rows}
        ):
            raise exceptions.ValidationError({"ids": "Must list every existing id exactly once."})
        offset = len(rows)
        for row in rows:
            if row.position < offset:
                row.position += offset
                row.save(update_fields=["position"])
        by_id = {row.id: row for row in rows}
        for position, row_id in enumerate(ordered_ids):
            row = by_id[row_id]
            if row.position != position:
                row.position = position
                row.save(update_fields=["position"])
        _bump(locked)


def reorder_tests(
    *,
    project: CodeProject,
    ordered_ids: list[int],
    expected_revision: int | None = None,
) -> None:
    """Reorder draft tests; ``ordered_ids`` is the desired position order."""
    _reorder(
        project=project,
        ordered_ids=ordered_ids,
        related_name="tests",
        expected_revision=expected_revision,
    )


def reorder_criteria(
    *,
    project: CodeProject,
    ordered_ids: list[int],
    expected_revision: int | None = None,
) -> None:
    """Reorder manual criteria without touching ``stable_key`` identities."""
    _reorder(
        project=project,
        ordered_ids=ordered_ids,
        related_name="manual_criteria",
        expected_revision=expected_revision,
    )


def delete_test(*, test: ProjectTest, expected_revision: int | None = None) -> None:
    with transaction.atomic():
        project = _lock_project(test.project)
        _check_revision(project, expected_revision)
        siblings = list(project.tests.exclude(pk=test.pk).order_by("position", "id"))
        test.delete()
        for i, sibling in enumerate(siblings):
            if sibling.position != i:
                sibling.position = i
                sibling.save(update_fields=["position"])
        _bump(project)


def create_criterion(
    *,
    project: CodeProject,
    expected_revision: int | None = None,
    name: str,
    max_points: Any,
) -> ManualCriterion:
    """Create a manual criterion; ``stable_key`` is assigned once, here."""
    clean_max = _decimal(max_points, "max_points")
    if clean_max <= ZERO:
        raise exceptions.ValidationError({"max_points": "Must be greater than zero."})
    if not name.strip():
        raise exceptions.ValidationError({"name": "Name is required."})
    with transaction.atomic():
        locked = _lock_project(project)
        _check_revision(locked, expected_revision)
        if locked.manual_criteria.count() >= settings.CODE_PROJECT_MAX_CRITERIA:
            raise exceptions.ValidationError({"detail": "Too many criteria on this project."})
        criterion = ManualCriterion.objects.create(
            project=locked,
            name=name.strip(),
            max_points=clean_max,
            position=_next_position(locked.manual_criteria.all()),
        )
        _bump(locked)
    return criterion


def update_criterion(
    *,
    criterion: ManualCriterion,
    expected_revision: int | None = None,
    name: str | None = None,
    max_points: Any = None,
    max_points_set: bool = False,
) -> ManualCriterion:
    """Edit name/max_points; ``stable_key`` never changes on edit."""
    with transaction.atomic():
        project = _lock_project(criterion.project)
        _check_revision(project, expected_revision)
        criterion.refresh_from_db()
        if name is not None:
            if not name.strip():
                raise exceptions.ValidationError({"name": "Name is required."})
            criterion.name = name.strip()
        if max_points_set:
            clean_max = _decimal(max_points, "max_points")
            if clean_max <= ZERO:
                raise exceptions.ValidationError({"max_points": "Must be greater than zero."})
            criterion.max_points = clean_max
        criterion.save()
        _bump(project)
    return criterion


def delete_criterion(*, criterion: ManualCriterion, expected_revision: int | None = None) -> None:
    with transaction.atomic():
        project = _lock_project(criterion.project)
        _check_revision(project, expected_revision)
        siblings = list(project.manual_criteria.exclude(pk=criterion.pk).order_by("position", "id"))
        criterion.delete()
        for i, sibling in enumerate(siblings):
            if sibling.position != i:
                sibling.position = i
                sibling.save(update_fields=["position"])
        _bump(project)


# --- Totals, snapshot, publish ---


def _decimal_str(value: Decimal | None) -> str | None:
    return str(value.quantize(POINT_QUANTUM)) if value is not None else None


def configuration_totals(project: CodeProject) -> dict[str, Any]:
    """Derived points totals and publish blockers for the draft config.

    The combined total (test points + manual-criterion maxima) must equal
    the assignment's ``points_possible`` — the same publish rule as the
    outline's leaf-total/assignment-maximum match (PLAN.md
    §3 invariant 3 applied to the code-project score scale).
    """
    # Materialize once: with prefetch_related this stays query-free and
    # avoids per-project exists() round-trips in list views.
    tests = list(project.tests.all())
    criteria = list(project.manual_criteria.all())
    test_total = sum((t.points for t in tests), ZERO)
    criteria_total = sum((c.max_points for c in criteria), ZERO)
    combined = test_total + criteria_total
    possible = project.assignment.points_possible
    blockers: list[str] = []
    if not tests and not criteria:
        blockers.append("the project has no tests or manual criteria")
    elif combined != possible:
        maximum_label = "LMS maximum points" if project.assignment.lms_linked else "maximum points"
        blockers.append(
            f"combined points {combined} do not match the {maximum_label} {_decimal_str(possible)}"
        )
    return {
        "test_total": _decimal_str(test_total),
        "criteria_total": _decimal_str(criteria_total),
        "combined_total": _decimal_str(combined),
        "points_possible": _decimal_str(possible),
        "points_match": combined == possible,
        "publish_blockers": blockers,
    }


def _test_snapshot(test: ProjectTest) -> dict[str, Any]:
    return {
        "id": test.id,
        "name": test.name,
        "kind": test.kind,
        "points": _decimal_str(test.points),
        "visibility": test.visibility,
        "timeout_seconds": test.timeout_seconds,
        "source": test.source,
        "cases": test.cases,
        "target_function": test.target_function,
        "revealed_fields": test.revealed_fields,
        "position": test.position,
    }


def _criterion_snapshot(criterion: ManualCriterion) -> dict[str, Any]:
    return {
        "stable_key": str(criterion.stable_key),
        "name": criterion.name,
        "max_points": _decimal_str(criterion.max_points),
        "position": criterion.position,
    }


def configuration_snapshot(project: CodeProject) -> dict[str, Any]:
    """Self-contained JSON snapshot of the project's full configuration.

    Captures project configuration, every draft test and manual
    criterion (with stable identities), derived totals, and the operator
    environment — the authoritative configuration Phase 16 pins attempts
    to and Phase 17 regrades against. Built only at publish time;
    stored immutably on ``ProjectVersion``.
    """
    totals = configuration_totals(project)
    return {
        "project_id": project.id,
        "course_id": project.course_id,
        "assignment_id": project.assignment_id,
        "language": languages.get_language(project.language).name,
        "configuration": {
            "open_at": project.open_at.isoformat() if project.open_at else None,
            "due_at": project.due_at.isoformat() if project.due_at else None,
            "attempt_limit": project.attempt_limit,
            "cooldown_seconds": (project.cooldown.total_seconds() if project.cooldown else None),
            "required_packages": project.required_packages,
            "allow_student_dependencies": project.allow_student_dependencies,
            "description": project.description,
            "group_submissions": project.group_submissions,
            "group_max_size": project.group_max_size,
        },
        "tests": [_test_snapshot(t) for t in project.tests.all()],
        "manual_criteria": [_criterion_snapshot(c) for c in project.manual_criteria.all()],
        "totals": totals,
        "environment": _environment_info(project),
    }


def _checksum(snapshot: dict[str, Any]) -> str:
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def publish_project(
    *,
    project: CodeProject,
    actor: User,
    expected_revision: int | None = None,
) -> ProjectVersion:
    """Validate and publish an immutable configuration version.

    Whole-project validation runs under the project row lock: the
    combined test + criterion points must equal the linked LMS
    assignment's maximum. Each publish appends a ``ProjectVersion``
    snapshot (never updated or deleted), points ``active_version`` at
    it, and flips the project to ``published``. Draft edits stay
    mutable afterwards — a later publish simply appends the next
    version; Phase 17 wires the automatic regrade trigger. Prior
    approvals/exports are invalidated per the existing rules once those
    surfaces exist (no project export exists yet).
    """
    with transaction.atomic():
        locked = _lock_project(project)
        _check_revision(locked, expected_revision)
        # Re-validate package requirements: rows written before
        # authoring-time validation (or outside the services) must not
        # publish a version whose env build is guaranteed to fail.
        _validate_packages(locked.required_packages, languages.get_language(locked.language))
        totals = configuration_totals(locked)
        if totals["publish_blockers"]:
            raise exceptions.ValidationError(
                {"detail": "Cannot publish project: " + "; ".join(totals["publish_blockers"]) + "."}
            )
        snapshot = configuration_snapshot(locked)
        last = (
            ProjectVersion.objects.filter(project=locked)
            .order_by("-version")
            .values_list("version", flat=True)
            .first()
        )
        version = ProjectVersion.objects.create(
            project=locked,
            version=(last or 0) + 1,
            snapshot=snapshot,
            checksum=_checksum(snapshot),
            published_at=timezone.now(),
            published_by=actor,
        )
        locked.state = CodeProject.State.PUBLISHED
        locked.active_version = version
        locked.results_revision += 1
        _bump(locked, ["state", "active_version", "results_revision"])
        # P17-02: publishing a new version automatically regrades every
        # retained eligible attempt. The durable job + items commit with
        # the publish and dispatch only after commit.
        from apps.projects import envbuild, regrade

        regrade.enqueue_regrade(locked, actor=actor)
        # ADR 0044: kick off the version's prebuilt environment image;
        # attempts that arrive before it finishes fail refunded
        # (dependency_resolution) and lazily re-enqueue via the same job.
        envbuild.enqueue_env_build(version, actor=actor)
    return version


def unpublish_project(*, project: CodeProject, expected_revision: int | None = None) -> None:
    """Return the project to draft so submissions stop being accepted.

    Published versions are retained as immutable history; the project
    simply has no active version until the next publish. Phase 17 must
    re-check this against regrade/attempt state before tightening the
    rule (PLAN.md locks exam setup after grading; project regrades are
    automatic, so the analogous restriction is decided there).
    """
    with transaction.atomic():
        locked = _lock_project(project)
        _check_revision(locked, expected_revision)
        locked.state = CodeProject.State.DRAFT
        locked.active_version = None
        locked.results_revision += 1
        _bump(locked, ["state", "active_version", "results_revision"])


def versions_for(project: CodeProject) -> Any:
    return ProjectVersion.objects.filter(project=project).select_related("published_by")


def project_for(course: Course, project_id: int) -> CodeProject:
    return CodeProject.objects.select_related(
        "assignment", "active_version", "active_version__published_by"
    ).get(pk=project_id, course=course)
