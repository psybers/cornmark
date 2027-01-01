"""Cross-assessment workflow-completion aggregation.

The assignment list/detail contract needs one grading-completion signal even
though exams/PDF assignments, quizzes, and code projects store gradable work
in different domain models. This module deliberately delegates to each
domain's authoritative review/selection rules instead of duplicating their
eligibility logic in SQL fragments.
"""

from collections.abc import Iterable

from apps.grading import services as grading_services
from apps.lms.models import Assignment
from apps.projects import selection as project_selection
from apps.projects.models import CodeProject
from apps.quizzes import review as quiz_review
from apps.quizzes.models import Quiz


def grading_completion_for_assignments(*, assignments: Iterable[Assignment]) -> dict[int, bool]:
    """Return whether grading is finished for each assignment.

    "Finished" means every currently gradable submitted work item is resolved
    under the same rules used by review/export:

    - unified exam/PDF/LMS submissions: every eligible active version has all
      applicable scored leaves graded (missing/excluded work is not gradable);
    - quizzes: every submitted active-roster attempt has every leaf graded or
      explicitly excluded;
    - code projects: every selected completed submission scope is complete
      under the active published version.

    The result is false while no gradable submission exists. Review remains
    gated separately by ``has_grades`` so staff can inspect partial progress.
    """
    assignment_list = list(assignments)
    completion = {assignment.pk: False for assignment in assignment_list}
    if not assignment_list:
        return completion

    assignment_ids = [assignment.pk for assignment in assignment_list]
    projects = list(
        CodeProject.objects.filter(assignment_id__in=assignment_ids).select_related(
            "active_version"
        )
    )
    quizzes = list(Quiz.objects.filter(assignment_id__in=assignment_ids).select_related("course"))
    project_assignment_ids = {project.assignment_id for project in projects}
    quiz_assignment_ids = {
        quiz.assignment_id for quiz in quizzes if quiz.assignment_id not in project_assignment_ids
    }
    unified = [
        assignment
        for assignment in assignment_list
        if assignment.pk not in project_assignment_ids and assignment.pk not in quiz_assignment_ids
    ]

    unified_counts = grading_services.review_completion_counts_for_assignments(assignments=unified)
    for assignment in unified:
        counts = unified_counts[assignment.pk]
        completion[assignment.pk] = counts["eligible"] > 0 and counts["incomplete"] == 0

    quiz_readiness = quiz_review.review_readiness_for_quizzes(quizzes=quizzes)
    for quiz in quizzes:
        if quiz.assignment_id in project_assignment_ids:
            continue
        counts = quiz_readiness[quiz.pk]
        completion[quiz.assignment_id] = (
            counts["submitted_attempts"] > 0 and counts["incomplete_submitted_attempts"] == 0
        )

    project_scope_states = project_selection.selection_scope_states_for_projects(projects=projects)
    for project in projects:
        states = project_scope_states[project.pk]
        completion[project.assignment_id] = (
            project.active_version is not None
            and bool(states)
            and all(state == "complete" for state in states)
        )

    return completion
