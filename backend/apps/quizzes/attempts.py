"""Quiz attempt/response services (P27-01, PLAN.md Phase 27).

Learner-side invariants:

- One ``QuizAttempt`` per ``(quiz, enrollment)``; the enrollment is the
  roster-linked approved identity resolved by the API layer.
- Attempts are created only while the quiz is published and the
  effective window is open (never after the effective due time);
  autosave/submit are rejected once the effective due time has passed
  (deadline freeze), the optional per-attempt time limit has elapsed
  (auto-submit), or the attempt is submitted.
- Responses exist only for leaf questions of the same quiz; payloads
  are validated per ``question_type`` against the authored options /
  match items so a learner cannot submit ids from another question.
- ``file_upload`` answers store bytes in the private object store
  under ``quiz-answer-files/<attempt>/<question>/<uuid>`` and are
  served only through the authenticated staff/owner routes.

No grading happens here — responses are drafts until Phase 28 adds
scores; nothing in these payloads may expose ``expected`` or
``is_correct`` to learners (the API layer serializes a learner-safe
question document).
"""

from __future__ import annotations

import contextlib
import random
import uuid
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses import regrade_windows
from apps.penalties import services as penalties_services
from apps.quizzes import extensions as quiz_extensions
from apps.quizzes import grading
from apps.quizzes import regrade as regrade_services
from apps.quizzes import services as quiz_services
from apps.quizzes.models import (
    Quiz,
    QuizAttempt,
    QuizQuestion,
    QuizQuestionOption,
    QuizResponse,
)
from apps.storage import UnsafeObjectKeyError, default_store
from config.exceptions import ConflictError

MAX_TEXT_ANSWER_CHARS = 20000
MAX_ESSAY_CHARS = 50000
MAX_FILE_UPLOAD_BYTES = 10 * 1024 * 1024
# Generous accommodation bound — one week — that also keeps the
# accumulated grant far inside the integer column's range.
MAX_EXTRA_TIME_MINUTES = 10_080
_FILE_UPLOAD_EXTENSIONS = {
    "pdf",
    "png",
    "jpg",
    "jpeg",
    "gif",
    "webp",
    "csv",
    "txt",
    "md",
    "docx",
    "xlsx",
    "pptx",
}
_FILE_MAGIC = {
    "pdf": (b"%PDF",),
    "png": (b"\x89PNG",),
    "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",),
    "gif": (b"GIF8",),
}

_FILE_TYPES = ("file_upload",)
_TEXT_TYPES = ("short_answer", "essay")
_NUMERIC_TYPES = ("numeric",)
_BOOL_TYPES = ("true_false",)
_OPTION_TYPES = ("multiple_choice", "ordering")
_MATCH_TYPES = ("matching",)


def attempt_for(quiz: Quiz, enrollment_id: int) -> QuizAttempt | None:
    return QuizAttempt.objects.filter(quiz=quiz, enrollment_id=enrollment_id).first()


def _now() -> datetime:
    return timezone.now()


def _acceptance_deadline(quiz: Quiz, due_at: datetime | None) -> datetime | None:
    """Latest instant attempts/submissions are accepted (ADR 0117).

    ``None`` means unbounded — late submissions enabled with no cutoff.
    """
    return penalties_services.acceptance_deadline(
        due_at, allow_late=quiz.allow_late_submissions, cutoff=quiz.late_cutoff_at
    )


def _ensure_quiz_takeable(quiz: Quiz, *, require_open: bool) -> None:
    """Published + (optionally) past the effective open; callers 404 drafts."""
    if quiz.state != Quiz.State.PUBLISHED:
        raise ConflictError("This quiz is not open for attempts.")
    open_at, _due = quiz.effective_window()
    if require_open and open_at is not None and _now() < open_at:
        raise ConflictError("This quiz has not opened yet.")


def attempt_deadline(quiz: Quiz, attempt: QuizAttempt) -> datetime | None:
    """Auto-submit instant for a timed attempt (ADR 0112/0113).

    Never-submitted attempts count ``time_limit_minutes`` from
    ``attempt.started_at`` (set when the learner starts the quiz; rows
    predating the field fall back to ``created_at``, which is the same
    instant), clamped to the effective due time, plus any staff-granted
    ``extra_time_minutes`` — the extension is added after the clamp, so
    it may run past the due date for that attempt.

    Attempts re-opened by an extra-time grant (``reopened_at`` set)
    instead get the accumulated extension counted from ``resumed_at``
    — the instant the learner next opens the attempt — extension
    minutes only, never a fresh full limit. Until then there is no
    deadline: the attempt stays open (due-date freeze only) until grade
    release closes it.

    ``None`` for untimed quizzes — the due date alone freezes answers
    but never auto-submits.
    """
    if quiz.time_limit_minutes is None:
        return None
    extra = timedelta(minutes=attempt.extra_time_minutes)
    if attempt.reopened_at is not None:
        if attempt.resumed_at is None:
            return None
        deadline = attempt.resumed_at + extra
        # A reopen may not outlive the acceptance deadline (ADR 0117):
        # the late cutoff is the hard bound even for granted extra time.
        due = quiz_extensions.effective_due_at(quiz, attempt.enrollment_id)
        accept = _acceptance_deadline(quiz, due)
        if accept is not None and accept < deadline:
            deadline = accept
        return deadline
    started = attempt.started_at or attempt.created_at
    if started is None:
        return None
    deadline = started + timedelta(minutes=quiz.time_limit_minutes)
    # The learner's scope extension (ADR 0114) extends the due clamp
    # for this attempt only; everyone else's deadline is unchanged.
    # ADR 0117: the clamp is the *acceptance* deadline — the late
    # cutoff when enabled, unbounded without one.
    due = quiz_extensions.effective_due_at(quiz, attempt.enrollment_id)
    accept = _acceptance_deadline(quiz, due)
    if accept is not None and accept < deadline:
        deadline = accept
    return deadline + extra


def _mark_resumed(locked_attempt: QuizAttempt) -> None:
    """Start the reopened-attempt clock on first learner contact.

    A reopened attempt has no deadline until the learner opens it
    again; the first attempt read or write stamps ``resumed_at`` and
    the extension window counts from that instant (ADR 0113).
    """
    if (
        locked_attempt.reopened_at is not None
        and locked_attempt.resumed_at is None
        and locked_attempt.state == QuizAttempt.State.IN_PROGRESS
    ):
        locked_attempt.resumed_at = _now()
        locked_attempt.save(update_fields=["resumed_at", "updated_at"])


def mark_attempt_resumed(*, attempt: QuizAttempt) -> QuizAttempt:
    """Public wrapper for learner attempt reads (GET/POST attempt).

    A single conditional UPDATE — no read-then-write race with a
    concurrent grant/reopen, and idempotent across tabs.
    """
    now = _now()
    updated = QuizAttempt.objects.filter(
        pk=attempt.pk,
        state=QuizAttempt.State.IN_PROGRESS,
        reopened_at__isnull=False,
        resumed_at__isnull=True,
    ).update(resumed_at=now, updated_at=now)
    if updated:
        attempt.resumed_at = now
        attempt.updated_at = now
    return attempt


def _ensure_writable(quiz: Quiz, attempt: QuizAttempt) -> None:
    """Deadline freeze + submission freeze for autosave/file writes.

    A timed attempt's deadline already encodes the due clamp plus any
    granted extension, so it alone governs writability — an extension
    may legitimately keep the attempt writable past the due date. Only
    untimed attempts (no deadline) fall back to the due-date freeze.
    """
    if attempt.state == QuizAttempt.State.SUBMITTED:
        raise ConflictError("This attempt has already been submitted.")
    if grading.release_for(quiz) is not None:
        raise ConflictError("Grades have been released; answers are frozen.")
    _mark_resumed(attempt)
    deadline = attempt_deadline(quiz, attempt)
    if deadline is not None:
        if _now() > deadline:
            raise ConflictError("The time limit has passed; answers are frozen.")
        return
    accept = _acceptance_deadline(
        quiz, quiz_extensions.effective_due_at(quiz, attempt.enrollment_id)
    )
    if accept is not None and _now() > accept:
        raise ConflictError("The deadline has passed; answers are frozen.")


def _ensure_submittable(quiz: Quiz, attempt: QuizAttempt) -> None:
    """Submission freeze for the explicit submit endpoint.

    Timed quizzes are exempt from the time freeze: submitting at or past
    the attempt deadline performs the auto-submit itself, so it must not
    be rejected. Untimed quizzes keep the due-date freeze.
    """
    if attempt.state == QuizAttempt.State.SUBMITTED:
        raise ConflictError("This attempt has already been submitted.")
    if grading.release_for(quiz) is not None:
        raise ConflictError("Grades have been released; this quiz can no longer be submitted.")
    _mark_resumed(attempt)
    if attempt_deadline(quiz, attempt) is not None:
        # Reopened attempts clamp their deadline to the acceptance
        # deadline, but the extra-time tail can still land past it —
        # a manual submit after the acceptance instant is frozen even
        # though the auto-submit sweep may close it (ADR 0117).
        if attempt.reopened_at is not None:
            accept = _acceptance_deadline(
                quiz, quiz_extensions.effective_due_at(quiz, attempt.enrollment_id)
            )
            if accept is not None and _now() > accept:
                raise ConflictError("The deadline has passed; answers are frozen.")
        return
    accept = _acceptance_deadline(
        quiz, quiz_extensions.effective_due_at(quiz, attempt.enrollment_id)
    )
    if accept is not None and _now() > accept:
        raise ConflictError("The deadline has passed; answers are frozen.")


def get_or_create_attempt(*, quiz: Quiz, enrollment_id: int) -> tuple[QuizAttempt, bool]:
    """Return the learner's attempt, creating an in-progress one if needed.

    Creation requires the published state and an open window; a second
    call returns the existing row (the unique constraint is the backstop
    for races — a loser retries as a read).
    """
    _ensure_quiz_takeable(quiz, require_open=True)
    existing = attempt_for(quiz, enrollment_id)
    if existing is not None:
        return existing, False
    if grading.release_for(quiz) is not None:
        raise ConflictError("Grades have been released; this quiz can no longer be started.")
    try:
        with transaction.atomic():
            locked = quiz_services._lock(quiz)
            _ensure_quiz_takeable(locked, require_open=True)
            if grading.release_for(locked) is not None:
                raise ConflictError(
                    "Grades have been released; this quiz can no longer be started."
                )
            accept = _acceptance_deadline(
                locked, quiz_extensions.effective_due_at(locked, enrollment_id)
            )
            if accept is not None and _now() > accept:
                raise ConflictError("The due time has passed; this quiz cannot be started.")
            attempt = QuizAttempt.objects.create(
                quiz=locked, enrollment_id=enrollment_id, started_at=_now()
            )
            locked.results_revision += 1
            locked.save(update_fields=["results_revision", "updated_at"])
    except IntegrityError:
        # Unique-constraint race: another request created it first.
        existing = attempt_for(quiz, enrollment_id)
        if existing is not None:
            return existing, False
        raise
    return attempt, True


def _close_attempt(
    locked_quiz: Quiz,
    locked_attempt: QuizAttempt,
    *,
    preserve_submitted_at: bool = False,
    actor: User | None = None,
) -> None:
    """Freeze an in-progress attempt and recompute its grades.

    ``preserve_submitted_at`` keeps the existing timestamp for system
    closes where no new submission occurred (a re-opened attempt the
    learner never resumed, closed at grade release).
    """
    locked_attempt.state = QuizAttempt.State.SUBMITTED
    if not preserve_submitted_at:
        locked_attempt.submitted_at = _now()
    locked_attempt.reopened_at = None
    locked_attempt.resumed_at = None
    locked_attempt.save(
        update_fields=[
            "state",
            "submitted_at",
            "reopened_at",
            "resumed_at",
            "updated_at",
        ]
    )
    grading.recompute_attempt_grades(attempt=locked_attempt, actor=actor)
    locked_quiz.results_revision += 1
    locked_quiz.save(update_fields=["results_revision", "updated_at"])


def submit_attempt(*, quiz: Quiz, attempt: QuizAttempt) -> QuizAttempt:
    """Finalize the attempt; frozen afterwards.

    Past the effective due time this is rejected for untimed quizzes;
    for timed quizzes a submit at/past the attempt deadline is the
    auto-submit landing and is allowed.
    """
    _ensure_quiz_takeable(quiz, require_open=False)
    with transaction.atomic():
        locked_attempt = QuizAttempt.objects.select_for_update().get(pk=attempt.pk)
        locked_quiz = quiz_services._lock(quiz)
        _ensure_submittable(locked_quiz, locked_attempt)
        if locked_attempt.state == QuizAttempt.State.SUBMITTED:
            return locked_attempt
        _close_attempt(locked_quiz, locked_attempt)
    return locked_attempt


def auto_submit_attempt(*, quiz: Quiz, attempt: QuizAttempt) -> tuple[QuizAttempt, bool]:
    """System-initiated close for a deadline-expired attempt (idempotent).

    Unlike ``submit_attempt`` this performs no open/due window checks:
    it runs *because* the deadline passed, so it must still work
    afterwards. The deadline itself is revalidated under the row locks
    so a limit change or extended due between the caller's precheck and
    the lock cannot submit an attempt that is no longer expired.
    Returns ``(attempt, closed)`` — ``closed`` is True only when this
    call performed the in-progress → submitted transition.
    """
    with transaction.atomic():
        locked_attempt = QuizAttempt.objects.select_for_update().get(pk=attempt.pk)
        locked_quiz = quiz_services._lock(quiz)
        if locked_attempt.state == QuizAttempt.State.SUBMITTED:
            return locked_attempt, False
        deadline = attempt_deadline(locked_quiz, locked_attempt)
        if deadline is None or _now() <= deadline:
            return locked_attempt, False
        _close_attempt(locked_quiz, locked_attempt)
    return locked_attempt, True


def adjust_extra_time(
    *, quiz: Quiz, attempt: QuizAttempt, minutes: int, actor: User | None = None
) -> QuizAttempt:
    """Grant (positive) or revoke (negative) extra minutes on a timed quiz.

    Grants accumulate on ``extra_time_minutes`` and extend the attempt
    deadline — including past the effective due date for that attempt.
    A positive adjustment to a ``submitted`` attempt re-opens it: the
    learner keeps their responses and gets only the accumulated
    extension counted from the instant they next open the attempt
    (``resumed_at``); ``submitted_at`` is preserved as the last
    submission time. Negative adjustments never re-open — they only
    reduce the stored total (and are still allowed after the quiz's
    time limit is cleared, so stale grants stay remediable). Revoking
    down to zero on a re-opened attempt re-closes it as ``submitted``
    with its preserved responses. Adjustments are rejected once grades
    are released and on untimed quizzes for positive amounts.
    """
    if (
        isinstance(minutes, bool)
        or not isinstance(minutes, int)
        or minutes == 0
        or abs(minutes) > MAX_EXTRA_TIME_MINUTES
    ):
        raise exceptions.ValidationError(
            {
                "minutes": (
                    "Enter a nonzero whole number of minutes "
                    f"from -{MAX_EXTRA_TIME_MINUTES} to {MAX_EXTRA_TIME_MINUTES}."
                )
            }
        )
    with transaction.atomic():
        locked_attempt = QuizAttempt.objects.select_for_update().get(pk=attempt.pk)
        locked_quiz = quiz_services._lock(quiz)
        if locked_quiz.time_limit_minutes is None and minutes > 0:
            raise ConflictError("This quiz has no time limit; extra time does not apply.")
        if grading.release_for(locked_quiz) is not None:
            raise ConflictError("Grades have been released; extra time can no longer be adjusted.")
        new_extra = locked_attempt.extra_time_minutes + minutes
        if new_extra < 0:
            raise exceptions.ValidationError(
                {"minutes": "Cannot revoke more extra time than was granted."}
            )
        reopened = (
            locked_attempt.reopened_at is not None
            and locked_attempt.state == QuizAttempt.State.IN_PROGRESS
        )
        if new_extra == 0 and reopened:
            # Full revoke of a re-opened attempt: re-close it. Responses
            # may have changed during the reopened window, so grades are
            # recomputed; ``submitted_at`` keeps the original submission
            # instant rather than stamping the revoke time.
            locked_attempt.extra_time_minutes = 0
            locked_attempt.state = QuizAttempt.State.SUBMITTED
            locked_attempt.reopened_at = None
            locked_attempt.resumed_at = None
            locked_attempt.save(
                update_fields=[
                    "extra_time_minutes",
                    "state",
                    "reopened_at",
                    "resumed_at",
                    "updated_at",
                ]
            )
            grading.recompute_attempt_grades(attempt=locked_attempt, actor=actor)
            locked_quiz.results_revision += 1
            locked_quiz.save(update_fields=["results_revision", "updated_at"])
            return locked_attempt
        locked_attempt.extra_time_minutes = new_extra
        fields = ["extra_time_minutes", "updated_at"]
        if locked_attempt.state == QuizAttempt.State.SUBMITTED and minutes > 0:
            # Only a positive adjustment re-opens; revokes on a
            # submitted attempt just correct the stored total.
            locked_attempt.state = QuizAttempt.State.IN_PROGRESS
            locked_attempt.reopened_at = _now()
            locked_attempt.resumed_at = None
            fields += ["state", "reopened_at", "resumed_at"]
        locked_attempt.save(update_fields=fields)
        locked_quiz.results_revision += 1
        locked_quiz.save(update_fields=["results_revision", "updated_at"])
    return locked_attempt


def close_reopened_attempts(*, quiz: Quiz, actor: User | None = None) -> int:
    """System-close every re-opened in-progress attempt (grade release).

    A re-opened attempt the learner never resumed has no deadline and
    would otherwise stay ``in_progress`` forever; grade release is the
    backstop that finalizes it (and any resumed window still running)
    with its preserved responses. Attempt rows are locked before the
    quiz row to match the attempt→quiz ordering used by every other
    writer. Never-resumed attempts keep their original ``submitted_at``
    — no new submission occurred. Returns the number closed.
    """
    closed = 0
    with transaction.atomic():
        candidates = list(
            QuizAttempt.objects.select_for_update()
            .filter(
                quiz=quiz,
                state=QuizAttempt.State.IN_PROGRESS,
                reopened_at__isnull=False,
            )
            .order_by("id")
        )
        if not candidates:
            return 0
        locked_quiz = quiz_services._lock(quiz)
        for attempt in candidates:
            _close_attempt(
                locked_quiz,
                attempt,
                preserve_submitted_at=attempt.resumed_at is None,
                actor=actor,
            )
            closed += 1
    return closed


def close_expired_attempts(*, quiz: Quiz, actor: User | None = None) -> int:
    """System-close every already-expired timed in-progress attempt.

    Grade release uses this sweep so work whose deadline elapsed before
    release is finalized as part of the release boundary instead of
    depending on a later periodic sweep. Attempt rows are locked before
    the quiz row to preserve the attempt→quiz ordering used by every
    other writer. Unexpired attempts are left in progress; since release
    freezes learner writes, their later deadline close can only finalize
    the pre-release snapshot rather than accept new learner work.
    Returns the number closed.
    """
    closed = 0
    with transaction.atomic():
        candidates = list(
            QuizAttempt.objects.select_for_update()
            .filter(quiz=quiz, state=QuizAttempt.State.IN_PROGRESS)
            .order_by("id")
        )
        if not candidates:
            return 0
        locked_quiz = quiz_services._lock(quiz)
        now = _now()
        for attempt in candidates:
            deadline = attempt_deadline(locked_quiz, attempt)
            if deadline is None or now <= deadline:
                continue
            _close_attempt(locked_quiz, attempt, actor=actor)
            closed += 1
    return closed


def expire_attempt_if_due(*, quiz: Quiz, attempt: QuizAttempt) -> QuizAttempt:
    """Auto-submit an in-progress attempt whose time-limit deadline passed."""
    if attempt.state != QuizAttempt.State.IN_PROGRESS:
        return attempt
    deadline = attempt_deadline(quiz, attempt)
    if deadline is None or _now() <= deadline:
        return attempt
    updated_attempt, _did_close = auto_submit_attempt(quiz=quiz, attempt=attempt)
    return updated_attempt


def _leaf_question(quiz: Quiz, question_id: int) -> QuizQuestion:
    question = (
        QuizQuestion.objects.filter(quiz=quiz, pk=question_id)
        .prefetch_related("options", "match_items")
        .first()
    )
    if question is None or question.question_type is None:
        raise exceptions.NotFound("Question not found.")
    return question


def _decimal_string(value: Any, field: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise exceptions.ValidationError({field: "Must be a decimal number."})
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise exceptions.ValidationError({field: "Must be a decimal number."}) from None
    if not dec.is_finite():
        raise exceptions.ValidationError({field: "Must be a decimal number."})
    return str(dec)


def _validate_payload(question: QuizQuestion, payload: Any) -> dict[str, Any]:
    """Validate + normalize one response payload for its question type."""
    if not isinstance(payload, dict):
        raise exceptions.ValidationError({"payload": "Must be an object."})
    qtype = question.question_type
    if qtype in _TEXT_TYPES:
        allowed = {"text"}
        if set(payload) - allowed:
            raise exceptions.ValidationError({"payload": "Unknown keys."})
        text = payload.get("text")
        limit = MAX_ESSAY_CHARS if qtype == "essay" else MAX_TEXT_ANSWER_CHARS
        if not isinstance(text, str) or len(text) > limit:
            raise exceptions.ValidationError(
                {"payload": {"text": f"Must be a string of at most {limit} characters."}}
            )
        return {"text": text}
    if qtype in _NUMERIC_TYPES:
        if set(payload) - {"value"}:
            raise exceptions.ValidationError({"payload": "Unknown keys."})
        if "value" not in payload or payload["value"] in (None, ""):
            raise exceptions.ValidationError({"payload": {"value": "A decimal value is required."}})
        return {"value": _decimal_string(payload["value"], "payload.value")}
    if qtype in _BOOL_TYPES:
        if set(payload) - {"answer"}:
            raise exceptions.ValidationError({"payload": "Unknown keys."})
        answer = payload.get("answer")
        if not isinstance(answer, bool):
            raise exceptions.ValidationError({"payload": {"answer": "Must be true or false."}})
        return {"answer": answer}
    if qtype in _OPTION_TYPES:
        if set(payload) - {"option_ids"}:
            raise exceptions.ValidationError({"payload": "Unknown keys."})
        raw_ids = payload.get("option_ids")
        options = list(question.options.all())
        by_public: dict[uuid.UUID, int] = {o.public_id: o.id for o in options}
        valid_ids = set(by_public.values())
        if not (isinstance(raw_ids, list) and raw_ids and all(isinstance(i, str) for i in raw_ids)):
            raise exceptions.ValidationError(
                {"payload": {"option_ids": "Must be option ids belonging to this question."}}
            )
        try:
            parsed = [uuid.UUID(i) for i in raw_ids]
        except (ValueError, AttributeError, TypeError):
            raise exceptions.ValidationError(
                {"payload": {"option_ids": "Must be option ids belonging to this question."}}
            ) from None
        resolved: list[int] = []
        for public in parsed:
            real = by_public.get(public)
            if real is None:
                raise exceptions.ValidationError(
                    {"payload": {"option_ids": "Must be option ids belonging to this question."}}
                )
            resolved.append(real)
        ids = list(dict.fromkeys(resolved))
        if qtype == "multiple_choice" and question.selection_mode == "single" and len(ids) != 1:
            raise exceptions.ValidationError(
                {"payload": {"option_ids": "Select-one questions take exactly one option."}}
            )
        if qtype == "ordering" and sorted(ids) != sorted(valid_ids):
            raise exceptions.ValidationError(
                {"payload": {"option_ids": "Ordering requires every option exactly once."}}
            )
        return {"option_ids": ids}
    if qtype in _MATCH_TYPES:
        if set(payload) - {"matches"}:
            raise exceptions.ValidationError({"payload": "Unknown keys."})
        matches = payload.get("matches")
        items = {m.id: m for m in question.match_items.all()}
        right_values = {m.right for m in items.values()}
        if not isinstance(matches, dict) or set(matches) != {str(i) for i in items}:
            raise exceptions.ValidationError(
                {"payload": {"matches": "Must map every match item to a right-hand value."}}
            )
        clean: dict[str, str] = {}
        seen_rights: set[str] = set()
        for item_id, right in matches.items():
            if not isinstance(right, str) or right not in right_values:
                raise exceptions.ValidationError(
                    {"payload": {"matches": "Each match must be one of the right-hand values."}}
                )
            if right in seen_rights:
                raise exceptions.ValidationError(
                    {"payload": {"matches": "Each right-hand value can be used only once."}}
                )
            seen_rights.add(right)
            clean[str(int(item_id))] = right
        return {"matches": clean}
    raise exceptions.ValidationError({"payload": "Unsupported question type."})


def save_response(
    *,
    quiz: Quiz,
    attempt: QuizAttempt,
    question_id: int,
    payload: Any,
    expected_revision: int | None,
) -> QuizResponse:
    """Autosave one leaf response with per-response CAS."""
    _ensure_quiz_takeable(quiz, require_open=False)
    question = _leaf_question(quiz, question_id)
    if question.question_type in _FILE_TYPES:
        raise exceptions.ValidationError(
            {"payload": "File-upload answers use the file upload endpoint."}
        )
    clean = _validate_payload(question, payload)
    with transaction.atomic():
        locked_attempt = QuizAttempt.objects.select_for_update().get(pk=attempt.pk)
        locked_quiz = quiz_services._lock(quiz)
        _ensure_writable(locked_quiz, locked_attempt)
        response = QuizResponse.objects.filter(attempt=locked_attempt, question=question).first()
        if response is None:
            if expected_revision not in (None, 0):
                raise ConflictError("The response changed since it was loaded; reload and retry.")
            response = QuizResponse.objects.create(
                attempt=locked_attempt, question=question, payload=clean
            )
        else:
            if expected_revision is not None and expected_revision != response.revision:
                raise ConflictError(
                    "The response changed since it was loaded; reload and retry.",
                    payload={"revision": response.revision},
                )
            response.payload = clean
            response.revision += 1
            response.save(update_fields=["payload", "revision", "updated_at"])
        grading.recompute_grade(attempt=locked_attempt, question=question)
        locked_quiz.results_revision += 1
        locked_quiz.save(update_fields=["results_revision", "updated_at"])
    return response


def _file_extension(filename: str, content_type: str) -> str:
    name = (filename or "").rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    if "." in name:
        ext = name.rsplit(".", 1)[-1].lower()
        if ext in _FILE_UPLOAD_EXTENSIONS:
            return ext
    if content_type == "application/pdf":
        return "pdf"
    ct_map = {
        "image/png": "png",
        "image/jpeg": "jpg",
        "image/gif": "gif",
        "image/webp": "webp",
        "text/csv": "csv",
        "text/plain": "txt",
    }
    return ct_map.get(content_type, "")


def save_response_file(
    *,
    quiz: Quiz,
    attempt: QuizAttempt,
    question_id: int,
    data: bytes,
    filename: str,
    content_type: str,
) -> QuizResponse:
    """Store a file-upload answer in private storage and link the response."""
    _ensure_quiz_takeable(quiz, require_open=False)
    if len(data) > MAX_FILE_UPLOAD_BYTES:
        raise exceptions.ValidationError(
            {"file": f"File exceeds the {MAX_FILE_UPLOAD_BYTES}-byte limit."}
        )
    question = _leaf_question(quiz, question_id)
    if question.question_type != "file_upload":
        raise exceptions.ValidationError({"file": "This question does not accept file uploads."})
    ext = _file_extension(filename, content_type)
    if not ext:
        raise exceptions.ValidationError(
            {"file": "Unsupported file type. Allowed: PDF, images, CSV, text, Office docs."}
        )
    # Per-question allowlist (ADR 0111): narrows the global catalog; the
    # detected type — not the claimed filename — is what is checked.
    allowed = question.allowed_file_types
    if allowed:
        token = quiz_services.file_type_token(ext)
        if token not in allowed:
            raise exceptions.ValidationError(
                {"file": (f"This question accepts only these file types: {', '.join(allowed)}.")}
            )
    # Verify magic bytes for binary formats; text-like types pass through.
    if ext in _FILE_MAGIC:
        if not data.startswith(_FILE_MAGIC[ext]):
            raise exceptions.ValidationError({"file": "File content does not match its type."})
    elif ext == "pdf" and not data.startswith(b"%PDF"):
        raise exceptions.ValidationError({"file": "File content does not match its type."})
    object_key = (
        f"quiz-answer-files/{quiz.course_id}/{quiz.id}/{attempt.id}/{question.id}/"
        f"{uuid.uuid4().hex}.{ext}"
    )
    with transaction.atomic():
        # Lock + writability check BEFORE storing bytes so rejected
        # writes (deadline, submitted) never orphan objects.
        locked_attempt = QuizAttempt.objects.select_for_update().get(pk=attempt.pk)
        locked_quiz = quiz_services._lock(quiz)
        _ensure_writable(locked_quiz, locked_attempt)
        prior_key = (
            QuizResponse.objects.filter(attempt=locked_attempt, question=question)
            .values_list("file_object_key", flat=True)
            .first()
        )
        default_store.put(object_key, data)
        response, created = QuizResponse.objects.update_or_create(
            attempt=locked_attempt,
            question=question,
            defaults={
                "payload": {},
                "file_object_key": object_key,
                "file_content_type": (content_type or "application/octet-stream")[:64],
                "file_filename": (filename or "")[:255],
                "file_size": len(data),
            },
        )
        if not created:
            response.revision += 1
        response.save(update_fields=["revision", "updated_at"])
        if prior_key and prior_key != object_key:
            with contextlib.suppress(FileNotFoundError, UnsafeObjectKeyError):
                default_store.delete(prior_key)
        grading.recompute_grade(attempt=locked_attempt, question=question)
        locked_quiz.results_revision += 1
        locked_quiz.save(update_fields=["results_revision", "updated_at"])
    return response


def clear_response_file(*, quiz: Quiz, attempt: QuizAttempt, question_id: int) -> QuizResponse:
    """Remove a stored file answer (keeps the response row, clears the file)."""
    _ensure_quiz_takeable(quiz, require_open=False)
    question = _leaf_question(quiz, question_id)
    with transaction.atomic():
        locked_attempt = QuizAttempt.objects.select_for_update().get(pk=attempt.pk)
        locked_quiz = quiz_services._lock(quiz)
        _ensure_writable(locked_quiz, locked_attempt)
        response = QuizResponse.objects.filter(attempt=locked_attempt, question=question).first()
        if response is None or response.file_object_key is None:
            raise exceptions.NotFound("No file answer for this question.")
        key = response.file_object_key
        response.payload = {}
        response.file_object_key = None
        response.file_content_type = None
        response.file_filename = None
        response.file_size = None
        response.revision += 1
        response.save()
        with contextlib.suppress(FileNotFoundError, UnsafeObjectKeyError):
            default_store.delete(key)
        grading.recompute_grade(attempt=locked_attempt, question=question)
        locked_quiz.results_revision += 1
        locked_quiz.save(update_fields=["results_revision", "updated_at"])
    return response


def _learner_grades(attempt: QuizAttempt, *, released: bool) -> dict[str, Any]:
    """Post-release per-question grades; empty dict pre-release."""
    if not released:
        return {}
    out: dict[str, Any] = {}
    for g in attempt.grades.select_related("question"):
        out[str(g.question_id)] = {
            "state": g.state,
            "points": str(g.points) if g.points is not None else None,
            "max_points": str(g.max_points),
            "comment": g.comment,
        }
    return out


def _learner_correct_answers(quiz: Quiz, *, released: bool) -> dict[str, dict[str, Any]]:
    """Post-release answer keys for auto-gradable leaves only."""
    if not released:
        return {}
    return grading.correct_answers_document(quiz)


def learner_attempt_document(quiz: Quiz, attempt: QuizAttempt | None) -> dict[str, Any]:
    """Learner-safe attempt view: keys only after release + submit.

    Scores, configured auto-grading answers, and per-item answer marks
    exist only after ``QuizRelease`` on a submitted attempt — pre-release
    the ``grades``, ``correct_answers``, and ``answer_feedback`` maps are
    empty and no score/key field appears anywhere in the payload.
    """
    if attempt is None:
        return {"attempt": None}
    open_at, _base_due = quiz.effective_window()
    # The learner's scope extension (ADR 0114) moves the due shown and
    # enforced for this attempt window only.
    due_at = quiz_extensions.effective_due_at(quiz, attempt.enrollment_id)
    now = _now()
    deadline = attempt_deadline(quiz, attempt)
    release = grading.release_for(quiz)
    # Mirrors _ensure_writable: a timed attempt's deadline (acceptance
    # clamp + granted extension) governs alone, so an extension may keep
    # the attempt writable past the due date; untimed attempts freeze at
    # the acceptance deadline (ADR 0117 extends it when late is allowed).
    accept = _acceptance_deadline(quiz, due_at)
    writable = (
        attempt.state == QuizAttempt.State.IN_PROGRESS
        and release is None
        and (now <= deadline if deadline is not None else accept is None or now <= accept)
    )
    option_public_ids: dict[int, str] | None = None
    responses: dict[int, dict[str, Any]] = {}
    for r in attempt.responses.select_related("question"):
        payload = r.payload
        if isinstance(payload, dict) and isinstance(payload.get("option_ids"), list):
            if option_public_ids is None:
                option_public_ids = {
                    oid: str(pid)
                    for oid, pid in QuizQuestionOption.objects.filter(
                        question__quiz=quiz
                    ).values_list("id", "public_id")
                }
            payload = {
                **payload,
                # ``str`` keeps the learner contract string-only even for
                # orphaned stored ids (options replaced after the save).
                "option_ids": [str(option_public_ids.get(i, i)) for i in payload["option_ids"]],
            }
        responses[r.question_id] = {
            "question_id": r.question_id,
            "revision": r.revision,
            "payload": payload,
            "has_file": r.file_object_key is not None,
            "file_filename": r.file_filename,
        }
    # Grades are learner-visible only for submitted attempts: an
    # in-progress attempt would otherwise get a live correctness oracle
    # (autosave -> see auto-score -> edit -> repeat) after release.
    released = release is not None and attempt.state == QuizAttempt.State.SUBMITTED
    grades = _learner_grades(attempt, released=released)
    # Full regrade-request history per question (ADR 0085) — post-release
    # only, same gate as grades so dispute state never leaks pre-release.
    regrade_requests = (
        regrade_services.learner_request_summaries(attempt=attempt) if released else {}
    )
    window = regrade_windows.window_document(
        released_at=release.released_at if released and release is not None else None,
        course=quiz.course,
        override_unlimited=quiz.regrade_request_window_unlimited,
        override_days=quiz.regrade_request_window_days,
    )
    return {
        "attempt": {
            "id": attempt.id,
            "state": attempt.state,
            "submitted_at": attempt.submitted_at,
            "created_at": attempt.created_at,
            "writable": writable,
            "opens_at": open_at,
            "due_at": due_at,
            "acceptance_deadline": accept,
            "started_at": attempt.started_at,
            "auto_submit_at": deadline,
            "extra_time_minutes": attempt.extra_time_minutes,
            "responses": responses,
            "released": released,
            "grades": grades,
            "correct_answers": _learner_correct_answers(quiz, released=released),
            # Per-item right/wrong marks ride the same release gate as the
            # grades/key — pre-release they would be a live correctness oracle.
            "answer_feedback": (
                grading.answer_feedback_map(attempt=attempt, learner=True) if released else {}
            ),
            "grade_totals": grading.grade_totals(attempt) if released else None,
            "regrade_requests": {str(k): v for k, v in regrade_requests.items()},
            "regrade_requests_enabled": window["regrade_requests_enabled"],
            "regrade_request_deadline": window["regrade_request_deadline"],
            "time_zone": quiz.course.lms_time_zone,
        }
    }


def _top_level_segments(
    document: list[dict[str, Any]],
) -> list[list[dict[str, Any]]]:
    """Split a preorder question document into top-level node subtrees."""
    segments: list[list[dict[str, Any]]] = []
    for node in document:
        if node.get("depth") == 0 or not segments:
            segments.append([node])
        else:
            segments[-1].append(node)
    return segments


def _order_for_learner(
    document: list[dict[str, Any]], *, quiz: Quiz, shuffle_seed: str | None
) -> list[dict[str, Any]]:
    """Apply the quiz's top-level shuffle without disturbing subtrees."""
    if not quiz.shuffle_questions:
        return document
    segments = _top_level_segments(document)
    if shuffle_seed is None:
        # Staff preview has no learner identity; show one random order.
        random.SystemRandom().shuffle(segments)
    else:
        # Stable per learner: the same seed reproduces the same order on
        # every quiz load while the published tree stays fixed.
        random.Random(f"{quiz.id}:{shuffle_seed}").shuffle(segments)
    return [node for segment in segments for node in segment]


def learner_questions_document(
    quiz: Quiz, *, shuffle_seed: str | None = None
) -> list[dict[str, Any]]:
    """Question tree for learners: strips expected answers and keys.

    Multiple-choice/ordering options lose ``is_correct``; matching items
    are split into unpaired left/right lists so the correct pairing is
    not derivable from the payload. When ``Quiz.shuffle_questions`` is
    enabled, top-level nodes (groups and ungrouped questions) are
    reordered while each group's descendants keep authored order;
    ``shuffle_seed`` makes the order stable per learner.
    """
    doc = _order_for_learner(
        quiz_services.questions_document(quiz), quiz=quiz, shuffle_seed=shuffle_seed
    )
    out: list[dict[str, Any]] = []
    for node in doc:
        node = dict(node)
        node["expected"] = None
        node["points"] = None  # points are grading data; hidden pre-release
        if node["question_type"] == "matching":
            items = node.pop("match_items")
            node["match_lefts"] = [{"id": m["id"], "text": m["left"]} for m in items]
            node["match_rights"] = sorted({m["right"] for m in items})
        else:
            node.pop("match_items", None)
            # Options carry the opaque ``public_id`` UUID, never the
            # sequential DB ``id`` — for ordering questions the authored
            # order IS the key, and ids bulk-created in that order would
            # let a learner sort by id to recover it (ADR 0086).
            options = [{"id": o["public_id"], "text": o["text"]} for o in node["options"]]
            if node["question_type"] == "ordering" or (
                node["question_type"] == "multiple_choice" and node.get("randomize_options")
            ):
                # Ordering's authored order IS the key — always shuffle and
                # drop position so neither array order nor rank leaks it.
                # Multiple-choice shuffles only when the author opted in;
                # either way public ids (not positions) carry the response.
                random.SystemRandom().shuffle(options)
            node["options"] = options
        out.append(node)
    return out


def staff_response_entry(attempt: QuizAttempt, response: QuizResponse) -> dict[str, Any]:
    """One staff-facing response payload (payload + authenticated file link)."""
    return {
        "question_id": response.question_id,
        "revision": response.revision,
        "payload": response.payload,
        "file": (
            {
                "filename": response.file_filename,
                "content_type": response.file_content_type,
                "size": response.file_size,
                "url": f"/api/v1/courses/{attempt.quiz.course_id}/quizzes/"
                f"{attempt.quiz_id}/attempts/{attempt.id}/responses/"
                f"{response.question_id}/file/",
            }
            if response.file_object_key
            else None
        ),
    }


def staff_attempt_document(
    attempt: QuizAttempt, *, feedback_questions: Any = None
) -> dict[str, Any]:
    """Staff view of one attempt — payloads, files, grades, and answer marks.

    Staff see auto/manual scores, comments, and totals regardless of
    release state; only learner surfaces are release-gated. Auto-gradable
    leaves also carry per-item right/wrong markup for review.
    """
    enrollment = attempt.enrollment
    grades = {
        str(g.question_id): {
            "state": g.state,
            "points": str(g.points) if g.points is not None else None,
            "max_points": str(g.max_points),
            "source": g.source,
            "comment": g.comment,
            "revision": g.revision,
        }
        for g in attempt.grades.all()
    }
    return {
        "id": attempt.id,
        "state": attempt.state,
        "submitted_at": attempt.submitted_at,
        "created_at": attempt.created_at,
        "enrollment_id": enrollment.id,
        "student_name": enrollment.display_name,
        "anon_id": enrollment.anon_id or "",
        "extra_time_minutes": attempt.extra_time_minutes,
        # The deadline only matters while the attempt can still
        # auto-submit; a submitted attempt's past deadline is noise.
        "auto_submit_at": (
            attempt_deadline(attempt.quiz, attempt)
            if attempt.state != QuizAttempt.State.SUBMITTED
            else None
        ),
        "responses": [
            staff_response_entry(attempt, r)
            for r in attempt.responses.select_related("question").order_by("question__position")
        ],
        "grades": grades,
        "grade_totals": grading.grade_totals(attempt),
        "answer_feedback": grading.answer_feedback_map(
            attempt=attempt, questions=feedback_questions
        ),
    }


def answer_file_for(attempt: QuizAttempt, question_id: int) -> tuple[QuizResponse, bytes]:
    """Load stored answer bytes for an authorized caller (staff or owner)."""
    response = QuizResponse.objects.filter(attempt=attempt, question_id=question_id).first()
    if response is None or response.file_object_key is None:
        raise exceptions.NotFound("No file answer for this question.")
    try:
        data = default_store.open(response.file_object_key).read()
    except (FileNotFoundError, UnsafeObjectKeyError) as exc:
        raise exceptions.NotFound("Stored file is missing.") from exc
    return response, data
