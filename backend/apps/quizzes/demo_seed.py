"""Deterministic quiz fixture for the offline demo (Phase 29).

``apps.lms.demo.seed_demo`` calls this after courses/assignments exist so
the demo has a published quiz with a mix of auto-graded and manual
questions. No attempts are seeded: the Phase 29 e2e and demo viewers
drive take → auto-grade → staff grade → release → export themselves.
Seeding stays at the service layer and is idempotent.
"""

from typing import Any

from django.db import transaction

from apps.courses.models import Course
from apps.lms.models import Assignment
from apps.quizzes import services
from apps.quizzes.models import Quiz, QuizAttempt, QuizQuestion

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
    # Published quizzes reject question writes; a published quiz missing a
    # seeded title means manual tampering — leave it rather than crash.
    for title, points, kwargs in _QUESTIONS if quiz.state == Quiz.State.DRAFT else ():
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


# --- Populated review-demo quiz (course 3) ------------------------------------
#
# ``seed_review_quiz_demo`` fills the surfaces the published-quiz fixture
# leaves empty: seeded attempts across the lifecycle (submitted with
# auto + manual grades, one in-progress), a pending learner regrade
# request, grade release, and the data the on-the-fly answer-grouping
# view reads. Quiz 1 stays untouched so learners can still take it live.

_REVIEW_DESCRIPTION = (
    "Synthetic physiology check quiz. Answers autosave as you go; "
    "grades stay hidden until the instructor releases them."
)

# (title, points, kwargs) — leaf totals must equal the assignment's
# points_possible (12.00) for publish.
_REVIEW_QUESTIONS: tuple[tuple[str, str, dict[str, object]], ...] = (
    (
        "Punnett outcome",
        "4",
        {
            "question_type": QuizQuestion.Type.MULTIPLE_CHOICE,
            "selection_mode": QuizQuestion.SelectionMode.SINGLE,
            "body": "A monohybrid cross of two heterozygotes yields which phenotypic ratio?",
            "options": [
                {"text": "3:1 ratio", "is_correct": False},
                {"text": "1:2:1 ratio", "is_correct": True},
                {"text": "9:3:3:1 ratio", "is_correct": False},
                {"text": "1:1 ratio", "is_correct": False},
            ],
        },
    ),
    (
        "Reading frame",
        "4",
        {
            "question_type": QuizQuestion.Type.NUMERIC,
            "body": "How many codons specify the 20 standard amino acids?",
            "expected": {"value": "64", "tolerance": "0"},
        },
    ),
    (
        "Central dogma",
        "2",
        {
            "question_type": QuizQuestion.Type.SHORT_ANSWER,
            "body": "State the central dogma of molecular biology in order.",
            "expected": {
                "accepted": [
                    "dna to rna to protein",
                    "dna->rna->protein",
                    "dna rna protein",
                    "dna is transcribed into rna which is translated into protein",
                ],
                "lowercase": True,
                "strip_spaces": True,
            },
        },
    ),
    (
        "Explain crossing over",
        "2",
        {
            "question_type": QuizQuestion.Type.ESSAY,
            "body": "In two or three sentences, explain how crossing over "
            "increases genetic diversity.",
        },
    ),
)

# provider_user_id -> response payloads keyed by question title.
# Missing keys mean the question is left unanswered.
_REVIEW_RESPONSES: dict[str, dict[str, dict[str, object]]] = {
    "fake-student-001": {
        "Punnett outcome": {"option_ids": "__correct__"},
        "Reading frame": {"value": "64"},
        "Central dogma": {"text": "DNA to RNA to protein"},
        "Explain crossing over": {
            "text": "Crossing over swaps segments between homologous "
            "chromosomes during prophase I, producing recombinant "
            "chromatids with new allele combinations."
        },
    },
    "fake-student-002": {
        "Punnett outcome": {"option_ids": "__correct__"},
        "Reading frame": {"value": "64"},
        "Central dogma": {"text": "DNA to RNA to protein"},
        "Explain crossing over": {
            "text": "It exchanges pieces of chromatids, making new allele combos."
        },
    },
    "fake-student-004": {
        "Punnett outcome": {"option_ids": "__wrong__"},
        "Reading frame": {"value": "61"},
        "Central dogma": {"text": "RNA to DNA"},
        # Essay deliberately unanswered -> shows the ungraded bucket.
    },
}

# Manual essay grades keyed by provider_user_id -> (points, comment).
_REVIEW_ESSAY_GRADES: dict[str, tuple[str, str]] = {
    "fake-student-001": ("2.00", "Precise mechanism and clear link to diversity."),
    "fake-student-002": ("1.00", "Correct idea; missing the prophase I detail."),
}


def _review_leaf(quiz: Quiz, title: str) -> QuizQuestion:
    return QuizQuestion.objects.get(quiz=quiz, title=title, question_type__isnull=False)


def _review_option_public_id(question: QuizQuestion, *, correct: bool) -> str:
    option = question.options.filter(is_correct=correct).order_by("position").first()
    assert option is not None
    return str(option.public_id)


def _ensure_review_attempt(
    *,
    quiz: Quiz,
    enrollment: Any,
    responses: dict[str, dict[str, object]] | None,
) -> Any:
    """Create + submit one attempt with its canned responses (idempotent)."""
    from apps.quizzes import attempts as quiz_attempts

    attempt, _created = quiz_attempts.get_or_create_attempt(quiz=quiz, enrollment_id=enrollment.pk)
    if responses is None:
        return attempt  # in-progress attempt: no responses, not submitted
    if attempt.state == QuizAttempt.State.SUBMITTED:
        return attempt  # already seeded; submitted responses are frozen
    for title, payload in responses.items():
        question = _review_leaf(quiz, title)
        clean = dict(payload)
        if "option_ids" in clean:
            marker = clean.pop("option_ids")
            correct = marker == "__correct__"
            clean["option_ids"] = [_review_option_public_id(question, correct=correct)]
        quiz_attempts.save_response(
            quiz=quiz,
            attempt=attempt,
            question_id=question.pk,
            payload=clean,
            expected_revision=None,
        )
    return quiz_attempts.submit_attempt(quiz=quiz, attempt=attempt)


def seed_review_quiz_demo(
    *,
    course: Course,
    assignment: Assignment,
    enrollments: dict[tuple[str, str], Any],
    actor: Any,
    learner: Any,
) -> dict[str, int]:
    """Populate the course-3 quiz: attempts, grades, release, regrade.

    ``enrollments`` is the demo seed's ``(course_id, provider_user_id)``
    map; ``learner`` is the demo student User for the regrade filing.
    Idempotent: questions are title-guarded, attempts are unique per
    enrollment, manual grades upsert by CAS-free calls, and the regrade
    request is skipped when a pending one already exists.
    """
    from decimal import Decimal

    from apps.quizzes import grading as quiz_grading
    from apps.quizzes import regrade as quiz_regrade
    from apps.quizzes.models import QuizAnswerGrade, QuizAttempt, QuizRegradeRequest

    quiz = Quiz.objects.filter(assignment=assignment).first()
    if quiz is None:
        quiz = services.create_quiz(
            course=course,
            assignment=assignment,
            open_at=assignment.unlock_at,
            due_at=assignment.due_at,
            description=_REVIEW_DESCRIPTION,
        )
    existing_titles = set(quiz.questions.values_list("title", flat=True))
    # Published quizzes reject question writes; a published quiz missing a
    # seeded title means manual tampering — leave it rather than crash.
    for title, points, kwargs in _REVIEW_QUESTIONS if quiz.state == Quiz.State.DRAFT else ():
        if title in existing_titles:
            continue
        services.create_question(
            quiz=quiz,
            title=title,
            points=points,
            **kwargs,  # type: ignore[arg-type]
        )
    if quiz.state == Quiz.State.DRAFT and quiz.questions.exists():
        services.publish_quiz(quiz=quiz)
        quiz.refresh_from_db()

    course_key = course.external_course_id
    attempts: dict[str, QuizAttempt] = {}
    for provider_user_id in ("fake-student-001", "fake-student-002", "fake-student-004"):
        enrollment = (
            enrollments.get((course_key, provider_user_id)) if course_key is not None else None
        )
        if enrollment is None:
            continue
        attempt = _ensure_review_attempt(
            quiz=quiz,
            enrollment=enrollment,
            responses=_REVIEW_RESPONSES[provider_user_id],
        )
        attempts[provider_user_id] = attempt
    # One in-progress attempt so the staff submissions view shows the
    # not-yet-submitted state alongside graded work.
    drew = enrollments.get((course_key, "fake-student-003")) if course_key is not None else None
    if drew is not None and "fake-student-003" not in attempts:
        attempts["fake-student-003"] = _ensure_review_attempt(
            quiz=quiz, enrollment=drew, responses=None
        )

    essay = _review_leaf(quiz, "Explain crossing over")
    for provider_user_id, (points, comment) in _REVIEW_ESSAY_GRADES.items():
        attempt = attempts.get(provider_user_id)
        if attempt is None or attempt.state != QuizAttempt.State.SUBMITTED:
            continue
        grade = QuizAnswerGrade.objects.filter(attempt=attempt, question=essay).first()
        if grade is not None and grade.state == QuizAnswerGrade.State.GRADED:
            continue
        quiz_grading.set_manual_grade(
            quiz=quiz,
            attempt=attempt,
            question=essay,
            points=Decimal(points),
            points_provided=True,
            comment=comment,
            excluded=None,
            expected_revision=None,
            actor=actor,
        )

    quiz_grading.release_quiz(quiz=quiz, actor=actor)

    blake_attempt = attempts.get("fake-student-001")
    blake_enrollment = (
        enrollments.get((course_key, "fake-student-001")) if course_key is not None else None
    )
    if blake_attempt is not None and blake_enrollment is not None:
        # Re-file only when nothing is on record or the latest request is
        # resolved (any resolution may be re-disputed; a pending one
        # would conflict, so a resolved request must not be re-seeded
        # while still open).
        latest = (
            QuizRegradeRequest.objects.filter(attempt=blake_attempt, question=essay)
            .order_by("-id")
            .first()
        )
        if latest is None or latest.status != QuizRegradeRequest.Status.PENDING:
            quiz_regrade.file_quiz_regrade_request(
                quiz=quiz,
                attempt=blake_attempt,
                enrollment_id=blake_enrollment.pk,
                user=learner,
                question=essay,
                reason="I described the mechanism; please re-check the score.",
            )

    return {
        "review_quiz_attempts": QuizAttempt.objects.filter(quiz=quiz).count(),
        "review_quiz_submitted": QuizAttempt.objects.filter(
            quiz=quiz, state=QuizAttempt.State.SUBMITTED
        ).count(),
    }
