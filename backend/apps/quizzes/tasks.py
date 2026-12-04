"""Celery tasks for quizzes."""

from celery import shared_task
from django.utils import timezone

from apps.quizzes import attempts
from apps.quizzes.models import QuizAttempt


@shared_task(name="quizzes.submit_expired_attempts")  # type: ignore[untyped-decorator]
def submit_expired_attempts() -> dict[str, int]:
    """Auto-submit in-progress attempts whose time limit has elapsed.

    Runs on Celery beat so a learner who navigates away still gets
    auto-submitted; learner-facing reads also expire lazily via
    ``attempts.expire_attempt_if_due``. Untimed quizzes are untouched —
    their due date freezes answers without submitting.
    """
    now = timezone.now()
    submitted = 0
    expired = QuizAttempt.objects.filter(
        state=QuizAttempt.State.IN_PROGRESS,
        quiz__time_limit_minutes__isnull=False,
    ).select_related("quiz__assignment")
    for attempt in expired:
        quiz = attempt.quiz
        deadline = attempts.attempt_deadline(quiz, attempt)
        if deadline is not None and now > deadline:
            attempts.auto_submit_attempt(quiz=quiz, attempt=attempt)
            submitted += 1
    return {"submitted": submitted}
