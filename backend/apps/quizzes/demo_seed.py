"""Deterministic quiz fixture for the offline demo (Phase 29).

``apps.lms.demo.seed_demo`` calls this after courses/assignments exist so
the demo has a published quiz with a mix of auto-graded and manual
questions. No attempts are seeded: the Phase 29 e2e and demo viewers
drive take → auto-grade → staff grade → release → export themselves.
Seeding stays at the service layer and is idempotent.
"""

from django.db import transaction

from apps.accounts.models import User
from apps.courses.models import Course
from apps.lms.models import Assignment
from apps.quizzes import services
from apps.quizzes.models import Quiz, QuizQuestion

_QUIZ_DESCRIPTION = (
    "Synthetic demo quiz covering cell structures. Answer every question "
    "before the deadline; grades stay hidden until the instructor "
    "releases them."
)

# (title, points, kwargs) — leaf totals must equal the assignment's
# points_possible (10.00) for publish.
_QUESTIONS: tuple[tuple[str, str, dict[str, object]], ...] = (
    (
        "Cell structures",
        "4",
        {
            "question_type": QuizQuestion.Type.SHORT_ANSWER,
            "body": "Name the organelle that produces most of a cell's ATP.",
            "expected": {
                "accepted": ["mitochondria", "mitochondrion", "mitochondrial"],
                "lowercase": True,
                "strip_spaces": True,
            },
        },
    ),
    (
        "Osmosis",
        "2",
        {
            "question_type": QuizQuestion.Type.NUMERIC,
            "body": "A cell in a 0.5 M sucrose solution has water potential "
            "-0.7 MPa. What is the solute potential contribution in MPa?",
            "expected": {"value": "0.7", "tolerance": "0.05"},
        },
    ),
    (
        "Membrane transport",
        "2",
        {
            "question_type": QuizQuestion.Type.MULTIPLE_CHOICE,
            "selection_mode": QuizQuestion.SelectionMode.SINGLE,
            "body": "Which process moves molecules across a membrane without energy input?",
            "options": [
                {"text": "Simple diffusion", "is_correct": True},
                {"text": "Active transport", "is_correct": False},
                {"text": "Endocytosis", "is_correct": False},
            ],
        },
    ),
    (
        "Explain osmosis",
        "2",
        {
            "question_type": QuizQuestion.Type.ESSAY,
            "body": "In two or three sentences, explain why water moves "
            "toward higher solute concentration.",
        },
    ),
)


@transaction.atomic
def seed_quiz_demo(
    *,
    course: Course,
    assignment: Assignment,
    actor: User,
) -> dict[str, int]:
    """Idempotently claim ``assignment`` as a published quiz.

    Returns a small summary merged into the demo seed report. Re-running
    is safe: an existing quiz with the seeded questions is left as-is
    (attempts may already exist, so nothing is mutated).
    """
    quiz = Quiz.objects.filter(assignment=assignment).first()
    if quiz is None:
        quiz = services.create_quiz(
            course=course,
            assignment=assignment,
            open_at=assignment.unlock_at,
            due_at=assignment.due_at,
            description=_QUIZ_DESCRIPTION,
        )
    existing_titles = set(quiz.questions.values_list("title", flat=True))
    created = 0
    for title, points, kwargs in _QUESTIONS:
        if title in existing_titles:
            continue
        services.create_question(
            quiz=quiz,
            title=title,
            points=points,
            **kwargs,  # type: ignore[arg-type]
        )
        created += 1
    if quiz.state == Quiz.State.DRAFT and quiz.questions.exists():
        services.publish_quiz(quiz=quiz)
        quiz.refresh_from_db()
    return {
        "quizzes": Quiz.objects.filter(course=course).count(),
        "quiz_questions": quiz.questions.count(),
        "quiz_questions_created": created,
    }
