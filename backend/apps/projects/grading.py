"""Staff grading-matrix reads for code projects.

The matrix is an advisory navigation/grading document over the same
best-attempt selection used by review approval and export. It never
creates a zero or synthetic row for missing work: active roster learners
without a selected completed attempt are explicit ``missing`` rows.
"""

from typing import Any

from apps.lms.models import Enrollment
from apps.projects import results, selection
from apps.projects.models import CodeAttempt, CodeProject


def _decimal_str(value: Any) -> str | None:
    return results._decimal_str(value) if value is not None else None


def _specs(version: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if version is None:
        return [], []
    tests = list(results._version_tests(version).values())
    criteria = results._version_criteria(version)
    return tests, criteria


def grading_matrix(project: CodeProject) -> dict[str, Any]:
    """Roster-by-test/criterion grading state for the active version."""
    version = project.active_version
    test_specs, criteria = _specs(version)
    selected_rows = selection.selection_students(project, version) if version is not None else []
    by_enrollment = {int(s["enrollment_id"]): s for s in selected_rows}

    enrollments = list(
        Enrollment.objects.filter(course=project.course)
        .select_related("student", "course")
        .order_by("student__name", "id")
    )
    enrollments = [
        e for e in enrollments if e.state == Enrollment.State.ACTIVE or e.pk in by_enrollment
    ]
    enrollments.sort(key=lambda e: (e.display_name.casefold(), e.pk))

    attempt_ids = {
        int(s["selected_attempt_id"])
        for s in selected_rows
        if s.get("selected_attempt_id") is not None
    }
    attempts = {
        a.pk: a
        for a in CodeAttempt.objects.filter(pk__in=attempt_ids).prefetch_related(
            "runs", "manual_scores"
        )
    }

    rows: list[dict[str, Any]] = []
    summary = {
        "total_rows": 0,
        "active_enrollments": 0,
        "inactive": 0,
        "complete": 0,
        "incomplete": 0,
        "regrade_pending": 0,
        "missing": 0,
        "test_count": len(test_specs),
        "criterion_count": len(criteria),
    }

    for enrollment in enrollments:
        selected = by_enrollment.get(enrollment.pk)
        active = enrollment.state == Enrollment.State.ACTIVE
        summary["total_rows"] += 1
        summary["active_enrollments"] += 1 if active else 0
        summary["inactive"] += 0 if active else 1

        if selected is None:
            state = "missing"
            attempt = None
        else:
            state = str(selected["state"])
            attempt = attempts.get(int(selected["selected_attempt_id"] or 0))

        if state in ("complete", "incomplete", "regrade_pending"):
            summary[state] += 1
        elif state == "missing" and active:
            summary["missing"] += 1

        run_by_ref = (
            {r.test_ref: r for r in attempt.runs.all() if r.project_version_id == version.id}
            if attempt is not None and version is not None
            else {}
        )
        score_by_key = (
            {str(s.criterion_key): s for s in attempt.manual_scores.all()}
            if attempt is not None
            else {}
        )

        test_cells: list[dict[str, Any]] = []
        for spec in test_specs:
            ref = str(spec.get("id"))
            run = run_by_ref.get(ref)
            if state == "missing":
                cell_state = "missing"
            elif state == "regrade_pending":
                cell_state = "regrade_pending"
            elif run is None:
                cell_state = "ungraded"
            else:
                cell_state = "graded"
            test_cells.append(
                {
                    "test_ref": ref,
                    "state": cell_state,
                    "status": run.status if run is not None else None,
                    "score": _decimal_str(run.score) if run is not None else None,
                    "run_id": run.id if run is not None else None,
                }
            )

        manual_cells: list[dict[str, Any]] = []
        for criterion in criteria:
            key = str(criterion["stable_key"])
            score = score_by_key.get(key)
            covers = score is not None and results._score_covers_criterion(score, criterion)
            if state == "missing":
                cell_state = "missing"
            elif state == "regrade_pending":
                cell_state = "regrade_pending"
            elif score is not None and not covers:
                cell_state = "needs_regrade"
            elif score is None or score.score is None:
                cell_state = "ungraded"
            else:
                cell_state = "graded"
            manual_cells.append(
                {
                    "criterion_key": key,
                    "state": cell_state,
                    "score": _decimal_str(score.score) if score is not None else None,
                    "revision": score.revision if score is not None else 0,
                    "needs_regrade": cell_state == "needs_regrade",
                }
            )

        rows.append(
            {
                "enrollment_id": enrollment.pk,
                "student_name": enrollment.display_name,
                "provider_user_id": enrollment.student.provider_user_id,
                "enrollment_state": enrollment.state,
                "group_id": selected.get("group_id") if selected else None,
                "state": state,
                "selected_attempt_id": (selected.get("selected_attempt_id") if selected else None),
                "attempt_number": selected.get("attempt_number") if selected else None,
                "automated_total": selected.get("automated_total") if selected else None,
                "manual_total": selected.get("manual_total") if selected else None,
                "combined_total": selected.get("combined_total") if selected else None,
                "adjusted_total": selected.get("adjusted_total") if selected else None,
                "late": bool(selected.get("late")) if selected else False,
                "late_penalty": selected.get("late_penalty") if selected else "0.00",
                "complete": bool(selected.get("complete")) if selected else False,
                "attempts_considered": (selected.get("attempts_considered") if selected else 0),
                "pending_regrade_attempts": (
                    selected.get("pending_regrade_attempts") if selected else 0
                ),
                "test_cells": test_cells,
                "manual_cells": manual_cells,
            }
        )

    return {
        "project_id": project.pk,
        "results_revision": project.results_revision,
        "version": (
            {"id": version.id, "version": version.version} if version is not None else None
        ),
        "tests": [
            {
                "test_ref": str(t.get("id")),
                "name": str(t.get("name") or "Test"),
                "kind": str(t.get("kind") or ""),
                "points": str(t.get("points") or "0.00"),
                "position": t.get("position"),
            }
            for t in test_specs
        ],
        "criteria": [
            {
                "criterion_key": str(c["stable_key"]),
                "name": str(c.get("name") or "Criterion"),
                "max_points": str(c.get("max_points") or "0.00"),
                "position": c.get("position"),
            }
            for c in criteria
        ],
        "rows": rows,
        "summary": summary,
    }
