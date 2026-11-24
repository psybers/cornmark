"""Best-attempt selection and review state (P17-02, PLAN.md §3).

The graded attempt per learner is the *eligible* attempt with the
highest automated-test score under the **current published version**,
tie-broken deterministically (earliest ``attempt_number``, then id),
plus that attempt's manual scores. "Eligible" means ``completed`` —
failed/cancelled attempts produced no gradable automated results and
pending attempts are not yet gradeable.

Selection waits for relevant regrades: any eligible attempt lacking
complete current-version ``TestRun`` coverage puts the learner in
``regrade_pending`` — no attempt is selected and approval/export is
blocked until the durable regrade job finishes (or staff retry it).
Only current-version scores count; a missing manual score is never
zero, so a selected attempt whose criteria are ungraded or carried onto
changed criteria stays ``incomplete`` and blocks its own export.
"""

from decimal import Decimal
from typing import Any

from apps.projects import regrade, results
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ProjectVersion,
)

ZERO = Decimal("0")


def _attempt_runs(attempt: CodeAttempt, version: ProjectVersion) -> list[Any]:
    return [r for r in attempt.runs.all() if r.project_version_id == version.id]


def _automated_total(runs: list[Any]) -> Decimal:
    return sum((r.score for r in runs), ZERO)


def _select_for_enrollment(attempts: list[CodeAttempt], version: ProjectVersion) -> dict[str, Any]:
    """Select the graded attempt for one learner's eligible attempts."""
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
    return {
        "state": "complete" if totals["complete"] else "incomplete",
        "pending_regrade_attempts": 0,
        "selected_attempt_id": best.id,
        "attempt_number": best.attempt_number,
        "automated_total": totals["automated_total"],
        "manual_total": totals["manual_total"],
        "combined_total": totals["combined_total"],
        "complete": totals["complete"],
        "attempts_considered": len(attempts),
    }


def selection_students(project: CodeProject, version: ProjectVersion) -> list[dict[str, Any]]:
    """Per-learner best-attempt selection for one published version.

    One row per enrollment holding at least one ``completed`` attempt,
    ordered by student name. Learners with no eligible attempts produce
    no row — missing work is reported by ``counts``/``students`` length,
    never silently zeroed.
    """
    attempts = (
        CodeAttempt.objects.filter(project=project, state=CodeAttempt.State.COMPLETED)
        .select_related("enrollment__student")
        .prefetch_related("runs", "manual_scores")
        .order_by("enrollment_id", "attempt_number", "id")
    )
    by_enrollment: dict[int, list[CodeAttempt]] = {}
    enrollments: dict[int, Any] = {}
    for attempt in attempts:
        by_enrollment.setdefault(attempt.enrollment_id, []).append(attempt)
        enrollments[attempt.enrollment_id] = attempt.enrollment

    students: list[dict[str, Any]] = []
    for enrollment_id, group in by_enrollment.items():
        enrollment = enrollments[enrollment_id]
        student = enrollment.student
        selection = _select_for_enrollment(group, version)
        students.append(
            {
                "enrollment_id": enrollment_id,
                "student_name": student.name,
                "provider_user_id": student.provider_user_id,
                "enrollment_state": enrollment.state,
                **selection,
            }
        )
    students.sort(key=lambda s: (s["student_name"].lower(), s["enrollment_id"]))
    return students


def selection_counts(students: list[dict[str, Any]]) -> dict[str, int]:
    counts = {"complete": 0, "incomplete": 0, "regrade_pending": 0}
    for s in students:
        counts[s["state"]] = counts.get(s["state"], 0) + 1
    counts["total"] = len(students)
    return counts


def selected_attempt_id_for(attempt: CodeAttempt) -> int | None:
    """The learner's currently selected attempt id, or None.

    Returns ``None`` when the project is unpublished or any of the
    learner's eligible attempts still awaits regrade coverage —
    selection is not final until relevant regrades finish.
    """
    project = attempt.project
    version = project.active_version
    if version is None or attempt.state != CodeAttempt.State.COMPLETED:
        return None
    group = list(
        CodeAttempt.objects.filter(
            project=project,
            enrollment_id=attempt.enrollment_id,
            state=CodeAttempt.State.COMPLETED,
        )
        .prefetch_related("runs")
        .order_by("attempt_number", "id")
    )
    if any(regrade.needs_regrade(a, version) for a in group):
        return None
    best: CodeAttempt | None = None
    best_total = ZERO
    for a in group:
        total = _automated_total(_attempt_runs(a, version))
        if (
            best is None
            or total > best_total
            or (total == best_total and (a.attempt_number, a.id) < (best.attempt_number, best.id))
        ):
            best = a
            best_total = total
    return best.id if best is not None else None
