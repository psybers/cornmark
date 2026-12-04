"""Celery tasks for quizzes."""

import logging

from celery import shared_task
from django.utils import timezone

from apps.quizzes import attempts
from apps.quizzes.models import QuizAttempt

logger = logging.getLogger(__name__)


@shared_task(name="quizzes.submit_expired_attempts")  # type: ignore[untyped-decorator]
def submit_expired_attempts() -> dict[str, int]:
    """Auto-submit in-progress attempts whose time limit has elapsed.

    Runs on Celery beat so a learner who navigates away still gets
    auto-submitted; learner-facing reads also expire lazily via
    ``attempts.expire_attempt_if_due``. Untimed quizzes are untouched —
    their due date freezes answers without submitting. One failing
    attempt does not abort the sweep; ``submitted`` counts only actual
    in-progress → submitted transitions.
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
        if deadline is None or now <= deadline:
            continue
        try:
            _result, closed = attempts.auto_submit_attempt(quiz=quiz, attempt=attempt)
        except Exception:
            logger.exception("quiz auto-submit failed for attempt %s", attempt.pk)
            continue
        if closed:
            submitted += 1
    return {"submitted": submitted}
