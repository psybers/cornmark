"""Best-attempt selection and review state (P17-02, PLAN.md §3).

The graded attempt per *submission scope* is the *eligible* attempt with
the highest automated-test score under the **current published version**,
tie-broken deterministically (earliest ``attempt_number``, then id),
plus that attempt's manual scores. "Eligible" means ``completed`` —
failed/cancelled attempts produced no gradable automated results and
pending attempts are not yet gradeable.

Selection scopes (ADR 0064): a group submission's scope is its
``ProjectGroup`` — every member shares one best-attempt selection and
the score fans out to each member's export row. An individual
submission's scope is the learner's own ``group``-null attempts. A
scope's export rows cover the group's *current* members unioned with
the enrollments that actually submitted its attempts, so someone who
joined after all submissions still shares the grade while a member who
left after submitting keeps it. A learner can hold completed attempts
in more than one scope (solo plus group, or two groups over time);
``selection_students`` collapses those to one row per enrollment —
review approval and export need exactly one ``ProjectExportItem`` per
learner.

Selection waits for relevant regrades: any eligible attempt lacking
complete current-version ``TestRun`` coverage puts the scope in
``regrade_pending`` — no attempt is selected and approval/export is
blocked until the durable regrade job finishes (or staff retry it).
Only current-version scores count; a missing manual score is never
zero, so a selected attempt whose criteria are ungraded or carried onto
changed criteria stays ``incomplete`` and blocks its own export.
"""

from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from apps.lms.models import Enrollment
from apps.penalties import services as penalties_services
from apps.projects import extensions, regrade, results
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ProjectGroup,
    ProjectVersion,
)

ZERO = Decimal("0")


def _attempt_runs(attempt: CodeAttempt, version: ProjectVersion) -> list[Any]:
    return [r for r in attempt.runs.all() if r.project_version_id == version.id]


def _automated_total(runs: list[Any]) -> Decimal:
    return sum((r.score for r in runs), ZERO)


def _select_for_scope(
    attempts: list[CodeAttempt],
    version: ProjectVersion,
    *,
    project: CodeProject,
    due_at: Any,
) -> dict[str, Any]:
    """Select the graded attempt for one submission scope's attempts."""
    pending = [a for a in attempts if regrade.needs_regrade(a, version)]
    if pending:
        return {
            "state": "regrade_pending",
            "pending_regrade_attempts": len(pending),
            "selected_attempt_id": None,
            "attempt_number": None,
            "automated_total": None,
            "manual_total": None,
            "combined_total": None,
            "complete": False,
            "attempts_considered": len(attempts),
            "late": False,
            "late_penalty": "0.00",
            "adjusted_total": None,
            "late_detail": None,
        }
    best: CodeAttempt | None = None
    best_runs: list[Any] = []
    best_total = ZERO
    for attempt in attempts:
        runs = _attempt_runs(attempt, version)
        total = _automated_total(runs)
        # Highest automated score; deterministic tie-break = earliest
        # attempt (lowest attempt_number, then id) so selection is stable
        # when a student resubmits equivalent work.
        if (
            best is None
            or total > best_total
            or (
                total == best_total
                and (attempt.attempt_number, attempt.id) < (best.attempt_number, best.id)
            )
        ):
            best = attempt
            best_runs = runs
            best_total = total
    assert best is not None  # callers only pass non-empty lists
    scores = results._manual_scores_for(best)
    totals = results._totals(version, best_runs, scores)
    earned = Decimal(str(totals["combined_total"]))
    penalty = penalties_services.compute_penalty(
        # ADR 0118: a staff on-behalf attempt may waive the penalty;
        # ``late`` still reports truthfully.
        policy=(
            project.late_penalty
            if project.allow_late_submissions and not best.late_penalty_exempt
            else None
        ),
        submitted_at=best.submitted_at,
        due_at=due_at,
        earned=earned,
        possible=results._version_points_possible(version),
    )
    return {
        "state": "complete" if totals["complete"] else "incomplete",
        "pending_regrade_attempts": 0,
        "selected_attempt_id": best.id,
        "attempt_number": best.attempt_number,
        "automated_total": totals["automated_total"],
        "manual_total": totals["manual_total"],
        "combined_total": totals["combined_total"],
        "late": penalty["late"],
        "late_penalty": penalty["penalty"],
        "adjusted_total": penalty["adjusted"],
        "late_detail": penalty["detail"],
        "complete": totals["complete"],
        "attempts_considered": len(attempts),
    }


def _scope_attempts_qs(project: CodeProject, attempt: CodeAttempt) -> Any:
    """Completed attempts sharing ``attempt``'s submission scope."""
    qs = CodeAttempt.objects.filter(project=project, state=CodeAttempt.State.COMPLETED)
    if attempt.group_id is not None:
        return qs.filter(group_id=attempt.group_id)
    return qs.filter(enrollment_id=attempt.enrollment_id, group__isnull=True)


def _scope_members(
    project: CodeProject, group: ProjectGroup | None, submitter_ids: set[int]
) -> list[Enrollment]:
    """Enrollments a group scope's score fans out to (ADR 0064).

    Current members plus every enrollment that submitted one of the
    group's attempts — a member who left after submitting keeps their
    grade, while someone added after all submissions still shares it.
    """
    member_ids = set(
        group.members.values_list("enrollment_id", flat=True) if group is not None else ()
    )
    member_ids |= submitter_ids
    if not member_ids:
        return []
    return list(
        Enrollment.objects.filter(pk__in=member_ids, course=project.course)
        .select_related("student", "course")
        .order_by("student__name", "id")
    )


def selection_scope_states_for_projects(*, projects: Iterable[CodeProject]) -> dict[int, list[str]]:
    """Best-attempt selection state for every completed submission scope.

    This is the lightweight batched form of ``selection_students`` for
    callers that only need completion, not learner fanout, totals, or late
    penalties. It uses the same eligible-attempt and ``_select_for_scope``
    rules; the deadline is irrelevant to completion, so no extension lookup
    is needed here.
    """
    project_list = list(projects)
    states: dict[int, list[str]] = {project.pk: [] for project in project_list}
    if not project_list:
        return states

    attempts = (
        CodeAttempt.objects.filter(project__in=project_list, state=CodeAttempt.State.COMPLETED)
        .prefetch_related("runs", "manual_scores")
        .order_by("project_id", "enrollment_id", "attempt_number", "id")
    )
    scopes: dict[tuple[int, str, int], list[CodeAttempt]] = {}
    for attempt in attempts:
        if attempt.group_id is not None:
            key = (attempt.project_id, "group", attempt.group_id)
        else:
            key = (attempt.project_id, "enrollment", attempt.enrollment_id)
        scopes.setdefault(key, []).append(attempt)

    projects_by_id = {project.pk: project for project in project_list}
    for (project_id, _kind, _scope_id), scope_attempts in scopes.items():
        project = projects_by_id[project_id]
        version = project.active_version
        if version is None:
            continue
        selection = _select_for_scope(scope_attempts, version, project=project, due_at=None)
        states[project_id].append(str(selection["state"]))
    return states


def selection_students(project: CodeProject, version: ProjectVersion) -> list[dict[str, Any]]:
    """Per-learner best-attempt selection for one published version.

    One row per enrollment in each submission scope holding at least one
    ``completed`` attempt — individual scopes emit their single learner,
    group scopes fan the shared selection out to every member (ADR
    0064). Scopes with no eligible attempts produce no rows — missing
    work is reported by ``counts``/``students`` length, never silently
    zeroed.
    """
    attempts = (
        CodeAttempt.objects.filter(project=project, state=CodeAttempt.State.COMPLETED)
        .select_related("enrollment__student", "enrollment__course", "group")
        .prefetch_related("runs", "manual_scores", "group__members")
        .order_by("enrollment_id", "attempt_number", "id")
    )
    by_scope: dict[tuple[str, int], list[CodeAttempt]] = {}
    groups: dict[int, ProjectGroup] = {}
    for attempt in attempts:
        if attempt.group_id is not None and attempt.group is not None:
            key: tuple[str, int] = ("group", attempt.group_id)
            groups[attempt.group_id] = attempt.group
        else:
            key = ("enrollment", attempt.enrollment_id)
        by_scope.setdefault(key, []).append(attempt)

    students: list[dict[str, Any]] = []
    for (kind, scope_id), scope_attempts in by_scope.items():
        if kind == "group":
            group = groups[scope_id]
            extension = extensions.extension_for_scope(project, scope_attempts[0].enrollment, group)
        else:
            group = None
            extension = extensions.extension_for_scope(project, scope_attempts[0].enrollment, None)
        scope_due = extensions.effective_due_at(project, extension)
        selection = _select_for_scope(scope_attempts, version, project=project, due_at=scope_due)
        if kind == "group":
            member_enrollments = _scope_members(
                project, group, {a.enrollment_id for a in scope_attempts}
            )
            group_id: int | None = groups[scope_id].pk
        else:
            member_enrollments = [scope_attempts[0].enrollment]
            group_id = None
        for enrollment in member_enrollments:
            student = enrollment.student
            students.append(
                {
                    "enrollment_id": enrollment.pk,
                    "student_name": enrollment.display_name,
                    "provider_user_id": student.provider_user_id,
                    "enrollment_state": enrollment.state,
                    "group_id": group_id,
                    **selection,
                }
            )
    students = _dedupe_students_by_enrollment(students)
    students.sort(key=lambda s: (s["student_name"].lower(), s["enrollment_id"]))
    return students


# One row per enrollment across scopes: blocking states outrank
# exportable ones (an incomplete or regrade-pending scope must still
# stop approval), and among ``complete`` rows the highest combined
# total wins — the same best-score rule selection applies within a
# scope. ``combined_total`` serializes as a decimal string.
_STATE_PRIORITY = {"regrade_pending": 0, "incomplete": 1, "complete": 2}


def _row_priority(row: dict[str, Any]) -> tuple[Any, ...]:
    rank = _STATE_PRIORITY[row["state"]]
    total = row["combined_total"]
    neg_total = -Decimal(str(total)) if rank == 2 and total is not None else ZERO
    return (rank, neg_total, row["selected_attempt_id"] or 0, row["group_id"] or 0)


def _dedupe_students_by_enrollment(students: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse multi-scope rows to one per enrollment (ADR 0064).

    Each scope selects independently, so a learner with completed
    attempts in both a solo scope and a group scope (or in groups they
    have since left) would otherwise produce duplicate review rows and
    duplicate export items — two LMS writes for one learner.
    """
    best: dict[int, dict[str, Any]] = {}
    for row in students:
        current = best.get(row["enrollment_id"])
        if current is None or _row_priority(row) < _row_priority(current):
            best[row["enrollment_id"]] = row
    return list(best.values())


def selected_attempt_ids_from_project_attempts(
    project: CodeProject, attempts: list[CodeAttempt]
) -> set[int]:
    """Review/export selected attempt ids using an already-loaded attempt list.

    Unlike ``selected_attempt_ids_for`` (the learner-facing per-scope helper),
    this applies the same enrollment-level deduplication as review approval,
    the grading matrix, and export: a learner with completed work in multiple
    scopes has only one row, so only that row's backing attempt is marked.
    ``attempts`` must include every attempt for ``project`` with runs, manual
    scores, and group members prefetched.
    """
    version = project.active_version
    if version is None:
        return set()

    completed = [a for a in attempts if a.state == CodeAttempt.State.COMPLETED]
    by_scope: dict[tuple[str, int], list[CodeAttempt]] = {}
    for attempt in completed:
        key = (
            ("group", attempt.group_id)
            if attempt.group_id is not None
            else ("enrollment", attempt.enrollment_id)
        )
        by_scope.setdefault(key, []).append(attempt)

    rows: list[dict[str, Any]] = []
    for (kind, _scope_id), scope_attempts in by_scope.items():
        pending = any(regrade.needs_regrade(a, version) for a in scope_attempts)
        selected_id: int | None = None
        combined_total: str | None = None
        state = "regrade_pending"
        if not pending:
            selected_id = _selected_from_scope_attempts(scope_attempts, version)
            selected = next((a for a in scope_attempts if a.id == selected_id), None)
            if selected is not None:
                totals = results._totals(
                    version,
                    _attempt_runs(selected, version),
                    results._manual_scores_for(selected),
                )
                combined_total = totals["combined_total"]
                state = "complete" if totals["complete"] else "incomplete"

        if kind == "group":
            group = next((a.group for a in scope_attempts if a.group is not None), None)
            enrollment_ids = {a.enrollment_id for a in scope_attempts}
            if group is not None:
                enrollment_ids.update(m.enrollment_id for m in group.members.all())
            group_id: int | None = scope_attempts[0].group_id
        else:
            enrollment_ids = {scope_attempts[0].enrollment_id}
            group_id = None
        for enrollment_id in enrollment_ids:
            rows.append(
                {
                    "enrollment_id": enrollment_id,
                    "state": state,
                    "combined_total": combined_total,
                    "selected_attempt_id": selected_id,
                    "group_id": group_id,
                }
            )

    return {
        int(row["selected_attempt_id"])
        for row in _dedupe_students_by_enrollment(rows)
        if row.get("selected_attempt_id") is not None
    }


def selected_attempt_ids_for_project(project: CodeProject) -> set[int]:
    """Load a project's attempts and return review/export-selected ids."""
    attempts = list(
        CodeAttempt.objects.filter(project=project)
        .select_related("group")
        .prefetch_related("runs", "manual_scores", "group__members")
    )
    return selected_attempt_ids_from_project_attempts(project, attempts)


def selection_counts(students: list[dict[str, Any]]) -> dict[str, int]:
    counts = {"complete": 0, "incomplete": 0, "regrade_pending": 0}
    for s in students:
        counts[s["state"]] = counts.get(s["state"], 0) + 1
    counts["total"] = len(students)
    return counts


def _selected_from_scope_attempts(
    scope_attempts: list[CodeAttempt], version: ProjectVersion
) -> int | None:
    """Selected attempt id within already-loaded scope attempts."""
    if any(regrade.needs_regrade(a, version) for a in scope_attempts):
        return None
    best: CodeAttempt | None = None
    best_total = ZERO
    for a in scope_attempts:
        total = _automated_total(_attempt_runs(a, version))
        if (
            best is None
            or total > best_total
            or (total == best_total and (a.attempt_number, a.id) < (best.attempt_number, best.id))
        ):
            best = a
            best_total = total
    return best.id if best is not None else None


def _scope_attempts(project: CodeProject, attempt: CodeAttempt) -> list[CodeAttempt]:
    return list(
        _scope_attempts_qs(project, attempt)
        .select_related("enrollment")
        .prefetch_related("runs")
        .order_by("attempt_number", "id")
    )


def selected_attempt_id_for(attempt: CodeAttempt) -> int | None:
    """The scope's currently selected attempt id, or None.

    Returns ``None`` when the project is unpublished or any of the
    scope's eligible attempts still awaits regrade coverage — selection
    is not final until relevant regrades finish. For a group attempt the
    scope is the whole group, so every member sees the same selection.
    """
    project = attempt.project
    version = project.active_version
    if version is None or attempt.state != CodeAttempt.State.COMPLETED:
        return None
    return _selected_from_scope_attempts(_scope_attempts(project, attempt), version)


def selected_attempt_ids_for(project: CodeProject, attempts: list[CodeAttempt]) -> set[int]:
    """Selected attempt ids for every submission scope represented.

    The learner attempt list can span multiple scopes (for example solo
    work plus current/past group work). Selection still uses the complete
    scope rather than only the attempts visible to the viewer, matching
    ``selected_attempt_id_for``.
    """
    version = project.active_version
    if version is None:
        return set()
    representatives: dict[tuple[str, int], CodeAttempt] = {}
    for attempt in attempts:
        if attempt.group_id is not None:
            key = ("group", attempt.group_id)
        else:
            key = ("enrollment", attempt.enrollment_id)
        representatives.setdefault(key, attempt)
    selected: set[int] = set()
    for representative in representatives.values():
        selected_id = _selected_from_scope_attempts(
            _scope_attempts(project, representative), version
        )
        if selected_id is not None:
            selected.add(selected_id)
    return selected
