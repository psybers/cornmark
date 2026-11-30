"""Deterministic grading fixture for the offline exam demo.

``apps.lms.demo.seed_demo`` calls this after materializing the provider
submission so the demo learner has a released, gradable exam item for the
Phase 19 regrade-request walkthrough. The outline is published through the
real services (immutable revision + publish guard); results and the
course-wide release are created idempotently at the service layer.
"""

from decimal import Decimal

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.assignments.models import OutlinePublication, Question, RubricEntry
from apps.grading import services as grading_services
from apps.grading.models import GradingResult, ReviewApproval
from apps.lms.models import Assignment, Enrollment, Submission, SubmissionVersion

_QUESTION_ONE_TITLE = "Question 1 - Setup"
_QUESTION_TWO_TITLE = "Question 2 - Explanation"


def _ensure_outline(*, assignment: Assignment, actor: User) -> None:
    """Publish the two-leaf demo outline once; later seeds keep it."""
    if OutlinePublication.objects.filter(assignment=assignment).exists():
        return
    question_one = outline_services.create_question(
        assignment=assignment,
        title=_QUESTION_ONE_TITLE,
        points=Decimal("60.00"),
        position=0,
    )
    question_two = outline_services.create_question(
        assignment=assignment,
        title=_QUESTION_TWO_TITLE,
        points=Decimal("40.00"),
        position=1,
    )
    outline_services.create_rubric_entry(
        question=question_one,
        kind=RubricEntry.Kind.ITEM,
        title="Partial credit - setup present",
        points=Decimal("45.00"),
    )
    outline_services.create_rubric_entry(
        question=question_one,
        kind=RubricEntry.Kind.ITEM,
        title="Full credit - setup and justification",
        points=Decimal("60.00"),
    )
    outline_services.create_rubric_entry(
        question=question_two,
        kind=RubricEntry.Kind.ITEM,
        title="Complete explanation",
        points=Decimal("40.00"),
    )
    outline_services.publish_outline(assignment=assignment, actor=actor)


def _leaf(assignment: Assignment, title: str) -> Question:
    return Question.objects.get(assignment=assignment, title=title, parent__isnull=True)


def _ensure_result(
    *,
    version: SubmissionVersion,
    question: Question,
    actor: User,
    item_title: str,
    comment: str,
) -> GradingResult:
    existing = GradingResult.objects.filter(version=version, question=question).first()
    if existing is not None:
        return existing
    entry = RubricEntry.objects.get(question=question, title=item_title)
    return grading_services.create_result(
        version=version,
        question=question,
        actor=actor,
        selected_item_ids=[entry.pk],
        comment=comment,
    )


def seed_exam_grading_demo(
    *,
    assignment: Assignment,
    enrollment: Enrollment,
    actor: User,
) -> dict[str, int]:
    """Seed the released exam grade fixture for one learner enrollment.

    Returns counts for the seed summary. Safe to re-run: the outline is
    guarded by ``OutlinePublication``, results are keyed by
    (version, question), and release is idempotent.
    """
    _ensure_outline(assignment=assignment, actor=actor)
    submission = Submission.objects.filter(
        assignment=assignment,
        enrollment=enrollment,
        state=Submission.State.SUBMITTED,
    ).first()
    if submission is None:
        return {"exam_questions": Question.objects.filter(assignment=assignment).count()}
    version = grading_services.active_version(submission)
    if version is None:
        return {"exam_questions": Question.objects.filter(assignment=assignment).count()}

    question_one = _leaf(assignment, _QUESTION_ONE_TITLE)
    question_two = _leaf(assignment, _QUESTION_TWO_TITLE)
    _ensure_result(
        version=version,
        question=question_one,
        actor=actor,
        item_title="Partial credit - setup present",
        comment="Setup is present; justification needs more detail.",
    )
    _ensure_result(
        version=version,
        question=question_two,
        actor=actor,
        item_title="Complete explanation",
        comment="Clear explanation of the observed result.",
    )
    grading_services.release_exam_grades(assignment=assignment, actor=actor)
    if not ReviewApproval.objects.filter(assignment=assignment).exists():
        grading_services.approve_review(assignment=assignment, actor=actor)
    return {
        "exam_questions": Question.objects.filter(assignment=assignment).count(),
        "exam_results": GradingResult.objects.filter(version=version).count(),
        "exam_releases": 1,
    }
