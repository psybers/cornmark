"""Quiz auto-grading + manual grade services (P28-01, PLAN.md Phase 28).

Auto-grading is pure-Python ``Decimal`` scoring against the authored
``expected`` config / option keys — no Celery, no external calls:

- ``short_answer``: normalize the learner text per the question's
  ``strip_spaces``/``lowercase`` flags, then match the accepted answers —
  literal matches, or anchored regular expressions when ``regex_enabled``.
- ``numeric``: ``abs(value - expected.value) <= tolerance`` (default 0).
- ``true_false``: exact boolean match.
- ``multiple_choice``: partial credit —
  ``points * max(0, correct_selected - incorrect_selected) / total_correct``,
  so the exact correct set scores full and each wrong pick cancels one
  correct pick (select-one degenerates to all-or-nothing).
- ``ordering``: fraction of positions matching the authored sequence.
- ``matching``: fraction of left→right pairs correct.
- ``essay``/``file_upload`` and any leaf without usable expected config
  return ``None`` → manual grading only.

All fractions quantize half-up to two decimals. ``auto_score`` returns
``None`` for manual-only questions; a missing/unanswered auto-gradable
response scores a real zero (the learner had their window).

Grade rows are per ``(attempt, question)`` and distinguish ``ungraded``
(never zero), ``graded`` (including zero), and ``excluded``. Auto
recomputation is sticky-safe: it never overwrites a ``manual`` grade —
staff own those until they edit or clear them. Every write appends a
``QuizGradeEntry`` audit row and bumps ``Quiz.results_revision``.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.db import transaction
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.penalties import services as penalties_services
from apps.quizzes import extensions as quiz_extensions
from apps.quizzes import services as quiz_services
from apps.quizzes.models import (
    Quiz,
    QuizAnswerGrade,
    QuizAttempt,
    QuizGradeEntry,
    QuizQuestion,
    QuizRelease,
    QuizResponse,
)
from config.exceptions import ConflictError

_POINTS_QUANTUM = Decimal("0.01")
_AUTO_TYPES = {
    QuizQuestion.Type.SHORT_ANSWER,
    QuizQuestion.Type.NUMERIC,
    QuizQuestion.Type.TRUE_FALSE,
    QuizQuestion.Type.MULTIPLE_CHOICE,
    QuizQuestion.Type.ORDERING,
    QuizQuestion.Type.MATCHING,
}
_MANUAL_TYPES = {QuizQuestion.Type.ESSAY, QuizQuestion.Type.FILE_UPLOAD}


def _now() -> datetime:
    return timezone.now()


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_POINTS_QUANTUM, rounding=ROUND_HALF_UP)


def _normalize_text(text: str, *, strip_spaces: bool, lowercase: bool) -> str:
    if strip_spaces:
        text = "".join(text.split())
    if lowercase:
        text = text.lower()
    return text


def _short_answer_correct(question: QuizQuestion, payload: dict[str, Any]) -> bool | None:
    expected = quiz_services.canonical_short_answer_expected(question.expected or {}) or {}
    accepted = expected.get("accepted") or []
    regex_enabled = bool(expected.get("regex_enabled"))
    if not accepted:
        return None  # no key configured → manual
    answer = payload.get("text")
    if not isinstance(answer, str):
        return False
    strip = bool(expected.get("strip_spaces"))
    lower = bool(expected.get("lowercase"))
    norm = _normalize_text(answer, strip_spaces=strip, lowercase=lower)
    for raw in accepted:
        candidate = str(raw)
        if regex_enabled:
            try:
                if re.fullmatch(candidate, norm):
                    return True
            except re.error:
                pass  # invalid regex cannot have been authored; treat as non-match
        elif _normalize_text(candidate, strip_spaces=strip, lowercase=lower) == norm:
            return True
    return False


def _short_answer_score(question: QuizQuestion, payload: dict[str, Any]) -> Decimal | None:
    correct = _short_answer_correct(question, payload)
    if correct is None:
        return None
    return _q2(question.points or Decimal("0")) if correct else Decimal("0.00")


def _numeric_correct(question: QuizQuestion, payload: dict[str, Any]) -> bool | None:
    expected = question.expected or {}
    if "value" not in expected:
        return None
    try:
        given = Decimal(str(payload.get("value")))
        want = Decimal(str(expected["value"]))
        tol = Decimal(str(expected.get("tolerance") or "0"))
    except Exception:
        return False
    return abs(given - want) <= tol


def _numeric_score(question: QuizQuestion, payload: dict[str, Any]) -> Decimal | None:
    correct = _numeric_correct(question, payload)
    if correct is None:
        return None
    return _q2(question.points or Decimal("0")) if correct else Decimal("0.00")


def _true_false_correct(question: QuizQuestion, payload: dict[str, Any]) -> bool | None:
    expected = question.expected or {}
    if "answer" not in expected:
        return None
    return bool(payload.get("answer") == expected["answer"])


def _true_false_score(question: QuizQuestion, payload: dict[str, Any]) -> Decimal | None:
    correct = _true_false_correct(question, payload)
    if correct is None:
        return None
    return _q2(question.points or Decimal("0")) if correct else Decimal("0.00")


def _choice_fraction(question: QuizQuestion, payload: dict[str, Any]) -> Decimal | None:
    options = list(question.options.all())
    if question.question_type == QuizQuestion.Type.ORDERING:
        # Authored order (position) is the key; payload order is the
        # learner's permutation.
        correct_order = [o.id for o in options]
        if not correct_order:
            return Decimal("0")
        submitted = [i for i in (payload.get("option_ids") or [])]
        hits = sum(1 for a, b in zip(correct_order, submitted, strict=False) if a == b)
        return Decimal(hits) / Decimal(len(correct_order))
    correct = {o.id for o in options if o.is_correct}
    if not correct:
        return None
    selected = set(payload.get("option_ids") or [])
    hits = len(selected & correct)
    misses = len(selected - correct)
    return Decimal(max(0, hits - misses)) / Decimal(len(correct))


def _choice_score(question: QuizQuestion, payload: dict[str, Any]) -> Decimal | None:
    fraction = _choice_fraction(question, payload)
    if fraction is None:
        return None
    return _q2((question.points or Decimal("0")) * fraction)


def _matching_fraction(question: QuizQuestion, payload: dict[str, Any]) -> Decimal | None:
    items = list(question.match_items.all())
    if not items:
        return None
    matches = payload.get("matches")
    matches = matches if isinstance(matches, dict) else {}
    hits = sum(1 for m in items if matches.get(str(m.id)) == m.right)
    return Decimal(hits) / Decimal(len(items))


def _matching_score(question: QuizQuestion, payload: dict[str, Any]) -> Decimal | None:
    fraction = _matching_fraction(question, payload)
    if fraction is None:
        return None
    return _q2((question.points or Decimal("0")) * fraction)


def auto_score(question: QuizQuestion, payload: dict[str, Any] | None) -> Decimal | None:
    """Score one leaf response; ``None`` means manual grading required.

    ``payload=None`` (no response row) scores a real zero for
    auto-gradable types and ``None`` for manual types.
    """
    qtype = question.question_type
    if qtype in _MANUAL_TYPES or qtype not in _AUTO_TYPES:
        return None
    if payload is None:
        return Decimal("0.00")
    if qtype == QuizQuestion.Type.SHORT_ANSWER:
        return _short_answer_score(question, payload)
    if qtype == QuizQuestion.Type.NUMERIC:
        return _numeric_score(question, payload)
    if qtype == QuizQuestion.Type.TRUE_FALSE:
        return _true_false_score(question, payload)
    if qtype in (QuizQuestion.Type.MULTIPLE_CHOICE, QuizQuestion.Type.ORDERING):
        return _choice_score(question, payload)
    if qtype == QuizQuestion.Type.MATCHING:
        return _matching_score(question, payload)
    return None


def _answer_fraction(question: QuizQuestion, payload: dict[str, Any] | None) -> Decimal | None:
    """Correctness fraction in ``[0, 1]`` independent of point rounding."""
    safe_payload = payload if isinstance(payload, dict) else {}
    qtype = question.question_type
    if qtype == QuizQuestion.Type.SHORT_ANSWER:
        correct = _short_answer_correct(question, safe_payload)
        return None if correct is None else Decimal(int(correct))
    if qtype == QuizQuestion.Type.NUMERIC:
        correct = _numeric_correct(question, safe_payload)
        return None if correct is None else Decimal(int(correct))
    if qtype == QuizQuestion.Type.TRUE_FALSE:
        correct = _true_false_correct(question, safe_payload)
        return None if correct is None else Decimal(int(correct))
    if qtype in (QuizQuestion.Type.MULTIPLE_CHOICE, QuizQuestion.Type.ORDERING):
        return _choice_fraction(question, safe_payload)
    if qtype == QuizQuestion.Type.MATCHING:
        return _matching_fraction(question, safe_payload)
    return None


def answer_feedback_document(
    question: QuizQuestion, payload: dict[str, Any] | None, *, learner: bool = False
) -> dict[str, Any] | None:
    """Right/wrong markup data for one auto-gradable leaf.

    Returns ``None`` for manual-only leaves and auto types without a
    usable configured key. The document carries the configured key plus
    per-item marks so the UI does not reimplement grading rules. With
    ``learner=True`` option identifiers are ``public_id`` UUID strings —
    the same ids the learner question/response documents expose — so
    sequential ids never leak to learners (ADR 0086).
    """
    qtype = question.question_type
    fraction = _answer_fraction(question, payload)
    if fraction is None:
        return None
    answered = payload is not None and payload != {}
    if not answered:
        status = "unanswered"
    elif fraction == Decimal("1"):
        status = "correct"
    elif fraction == Decimal("0"):
        status = "incorrect"
    else:
        status = "partial"
    return {
        "question_type": qtype,
        "status": status,
        "answered": answered,
        "details": _answer_feedback_details(question, payload, learner=learner),
    }


def _answer_feedback_details(
    question: QuizQuestion, payload: dict[str, Any] | None, *, learner: bool = False
) -> dict[str, Any]:
    qtype = question.question_type
    expected = question.expected or {}
    if qtype == QuizQuestion.Type.SHORT_ANSWER:
        expected = quiz_services.canonical_short_answer_expected(expected) or {}
        return {
            "accepted": expected.get("accepted") or [],
            "regex_enabled": bool(expected.get("regex_enabled")),
            "strip_spaces": bool(expected.get("strip_spaces")),
            "lowercase": bool(expected.get("lowercase")),
        }
    if qtype == QuizQuestion.Type.NUMERIC:
        return {"value": expected.get("value"), "tolerance": expected.get("tolerance")}
    if qtype == QuizQuestion.Type.TRUE_FALSE:
        return {"answer": expected.get("answer")}
    safe_payload = payload if isinstance(payload, dict) else {}
    if qtype == QuizQuestion.Type.MULTIPLE_CHOICE:
        selected = {i for i in (safe_payload.get("option_ids") or []) if isinstance(i, int)}
        options = list(question.options.all())
        return {
            "options": [
                {
                    "id": str(o.public_id) if learner else o.id,
                    "selected": o.id in selected,
                    "correct": o.is_correct,
                }
                for o in options
            ]
        }
    if qtype == QuizQuestion.Type.ORDERING:
        submitted = [i for i in (safe_payload.get("option_ids") or []) if isinstance(i, int)]
        options = list(question.options.all())
        if learner:
            public_ids = {o.id: str(o.public_id) for o in options}
            return {
                "submitted_ids": [public_ids.get(i, str(i)) for i in submitted],
                "correct_ids": [str(o.public_id) for o in options],
            }
        return {
            "submitted_ids": submitted,
            "correct_ids": [o.id for o in options],
        }
    if qtype == QuizQuestion.Type.MATCHING:
        matches = safe_payload.get("matches")
        matches = matches if isinstance(matches, dict) else {}
        return {
            "pairs": [
                {
                    "left_id": m.id,
                    "submitted_right": matches.get(str(m.id)),
                    "correct_right": m.right,
                    "correct": matches.get(str(m.id)) == m.right,
                }
                for m in question.match_items.all()
            ]
        }
    return {}


def answer_feedback_map(
    *, attempt: QuizAttempt, questions: Any = None, learner: bool = False
) -> dict[str, dict[str, Any]]:
    """Auto-grading feedback for every configured leaf on one attempt."""
    questions = questions if questions is not None else leaf_questions(attempt.quiz)
    responses = {r.question_id: r for r in attempt.responses.all()}
    out: dict[str, dict[str, Any]] = {}
    for question in questions:
        if question.quiz_id != attempt.quiz_id:
            continue
        response = responses.get(question.id)
        doc = answer_feedback_document(
            question, response.payload if response is not None else None, learner=learner
        )
        if doc is not None:
            out[str(question.id)] = doc
    return out


def correct_answer_document(question: QuizQuestion) -> dict[str, Any] | None:
    """Answer-key document for one auto-gradable leaf.

    Returns ``None`` for manual-only leaves and auto types without a
    usable configured key. Option ids are ``public_id`` UUIDs so the
    document never exposes the sequential ids that can reconstruct the
    ordering key (ADR 0086); matching maps reuse the left-item ids the
    learner question document already exposes.
    """
    qtype = question.question_type
    if qtype in _MANUAL_TYPES or qtype not in _AUTO_TYPES:
        return None
    expected = question.expected or {}
    if qtype == QuizQuestion.Type.SHORT_ANSWER:
        expected = quiz_services.canonical_short_answer_expected(expected) or {}
        accepted = expected.get("accepted") or []
        if not accepted:
            return None
        return {
            "question_type": qtype,
            "accepted": accepted,
            "strip_spaces": bool(expected.get("strip_spaces")),
            "lowercase": bool(expected.get("lowercase")),
            "regex_enabled": bool(expected.get("regex_enabled")),
        }
    if qtype == QuizQuestion.Type.NUMERIC:
        if "value" not in expected:
            return None
        return {
            "question_type": qtype,
            "value": expected["value"],
            "tolerance": expected.get("tolerance"),
        }
    if qtype == QuizQuestion.Type.TRUE_FALSE:
        if "answer" not in expected:
            return None
        return {"question_type": qtype, "answer": expected["answer"]}
    if qtype in (QuizQuestion.Type.MULTIPLE_CHOICE, QuizQuestion.Type.ORDERING):
        options = list(question.options.all())
        if qtype == QuizQuestion.Type.ORDERING:
            if not options:
                return None
            option_ids = [str(o.public_id) for o in options]
        else:
            option_ids = [str(o.public_id) for o in options if o.is_correct]
            if not option_ids:
                return None
        return {"question_type": qtype, "option_ids": option_ids}
    if qtype == QuizQuestion.Type.MATCHING:
        items = list(question.match_items.all())
        if not items:
            return None
        return {
            "question_type": qtype,
            "matches": {str(m.id): m.right for m in items},
        }
    return None


def correct_answers_document(quiz: Quiz) -> dict[str, dict[str, Any]]:
    """All configured auto-grading keys on a quiz, keyed by question id."""
    out: dict[str, dict[str, Any]] = {}
    for question in leaf_questions(quiz):
        doc = correct_answer_document(question)
        if doc is not None:
            out[str(question.id)] = doc
    return out


def _grade_snapshot(grade: QuizAnswerGrade | None) -> dict[str, Any] | None:
    if grade is None:
        return None
    return {
        "state": grade.state,
        "points": str(grade.points) if grade.points is not None else None,
        "max_points": str(grade.max_points),
        "source": grade.source,
        "comment": grade.comment,
        "revision": grade.revision,
    }


def _response_for(attempt: QuizAttempt, question: QuizQuestion) -> QuizResponse | None:
    return QuizResponse.objects.filter(attempt=attempt, question=question).first()


def leaf_questions(quiz: Quiz) -> Any:
    return (
        QuizQuestion.objects.filter(quiz=quiz, question_type__isnull=False)
        .prefetch_related("options", "match_items")
        .order_by("position", "id")
    )


def recompute_grade(
    *,
    attempt: QuizAttempt,
    question: QuizQuestion,
    actor: User | None = None,
) -> QuizAnswerGrade:
    """Create/update the auto grade for one leaf; manual grades are sticky.

    Call inside the caller's transaction with the attempt row locked.
    Manual-source grades are returned untouched; ungraded manual-type
    leaves get an ``ungraded`` row so staff see the pending state.
    """
    grade, created = QuizAnswerGrade.objects.get_or_create(
        attempt=attempt,
        question=question,
        defaults={
            "max_points": question.points or Decimal("0"),
            "state": QuizAnswerGrade.State.UNGRADED,
        },
    )
    if not created and grade.max_points != (question.points or Decimal("0")):
        grade.max_points = question.points or Decimal("0")
        grade.save(update_fields=["max_points", "updated_at"])
    if grade.source == QuizAnswerGrade.Source.MANUAL:
        return grade  # staff-owned; autosave/submit never overwrites
    response = _response_for(attempt, question)
    payload = response.payload if response is not None else None
    score = auto_score(question, payload)
    if score is None:
        new_state = QuizAnswerGrade.State.UNGRADED
        new_points = None
        new_source = None
    else:
        new_state = QuizAnswerGrade.State.GRADED
        new_points = score
        new_source = QuizAnswerGrade.Source.AUTO
    before = _grade_snapshot(grade)
    if grade.state == new_state and grade.points == new_points and grade.source == new_source:
        return grade
    grade.state = new_state
    grade.points = new_points
    grade.source = new_source
    grade.revision += 1
    grade.save(update_fields=["state", "points", "source", "revision", "updated_at"])
    QuizGradeEntry.objects.create(
        grade=grade,
        actor=actor,
        revision=grade.revision,
        before=before,
        after=_grade_snapshot(grade),
    )
    return grade


def recompute_attempt_grades(*, attempt: QuizAttempt, actor: User | None = None) -> None:
    """Recompute auto grades for every leaf of the attempt's quiz."""
    quiz = attempt.quiz
    for question in leaf_questions(quiz):
        recompute_grade(attempt=attempt, question=question, actor=actor)


def set_manual_grade(
    *,
    quiz: Quiz,
    attempt: QuizAttempt,
    question: QuizQuestion,
    points: Decimal | None,
    points_provided: bool,
    comment: str | None,
    excluded: bool | None,
    expected_revision: int | None,
    actor: User,
) -> QuizAnswerGrade:
    """Staff score/comment/exclude with CAS + audit (Phase 28).

    ``points`` semantics: absent (``points_provided=False``) preserves an
    existing graded score so comment-only edits cannot wipe it; explicit
    ``null`` clears back to ``ungraded`` (still manual-sourced so
    autosave cannot refill it until staff act); a value sets the score.
    ``comment`` semantics: ``None`` preserves the current comment so a
    points-only edit cannot wipe it; a string (including ``""``) replaces
    it. ``excluded`` semantics: ``True`` excludes, ``False`` clears
    exclusion, ``None`` preserves the current exclusion state (bulk apply
    omits the field so a shared comment/score cannot silently un-exclude
    members).
    """
    _ensure_leaf(quiz, question)
    if attempt.quiz_id != quiz.id:
        raise exceptions.NotFound("Attempt not found.")
    clean_comment = None if comment is None else comment[:5000]
    with transaction.atomic():
        # Lock attempt before quiz — same order as every learner write
        # path (save_response/submit_attempt) to avoid deadlock cycles.
        locked_attempt = QuizAttempt.objects.select_for_update().get(pk=attempt.pk)
        locked_quiz = quiz_services._lock(quiz)
        grade, _created = QuizAnswerGrade.objects.get_or_create(
            attempt=locked_attempt,
            question=question,
            defaults={
                "max_points": question.points or Decimal("0"),
                "state": QuizAnswerGrade.State.UNGRADED,
            },
        )
        if excluded or (excluded is None and grade.state == QuizAnswerGrade.State.EXCLUDED):
            new_state = QuizAnswerGrade.State.EXCLUDED
            new_points = None
        elif not points_provided:
            # Comment-only edit: keep an existing graded score; anything
            # else stays/becomes ungraded.
            if grade.state == QuizAnswerGrade.State.GRADED and grade.points is not None:
                new_state = QuizAnswerGrade.State(grade.state)
                new_points = grade.points
            else:
                new_state, new_points = QuizAnswerGrade.State.UNGRADED, None
        elif points is None:
            new_state = QuizAnswerGrade.State.UNGRADED
            new_points = None
        else:
            new_state = QuizAnswerGrade.State.GRADED
            new_points = _q2(points)
            max_points = question.points or Decimal("0")
            if new_points < 0 or new_points > max_points:
                raise exceptions.ValidationError({"points": f"Must be between 0 and {max_points}."})
        if expected_revision is not None and expected_revision != grade.revision:
            raise ConflictError(
                "The grade changed since it was loaded; reload and retry.",
                payload={"revision": grade.revision},
            )
        before = _grade_snapshot(grade)
        grade.state = new_state
        grade.points = new_points
        grade.source = QuizAnswerGrade.Source.MANUAL
        if clean_comment is not None:
            grade.comment = clean_comment
        grade.graded_by = actor
        grade.revision += 1
        grade.save(
            update_fields=[
                "state",
                "points",
                "source",
                "comment",
                "graded_by",
                "revision",
                "updated_at",
            ]
        )
        QuizGradeEntry.objects.create(
            grade=grade,
            actor=actor,
            revision=grade.revision,
            before=before,
            after=_grade_snapshot(grade),
        )
        locked_quiz.results_revision += 1
        locked_quiz.save(update_fields=["results_revision", "updated_at"])
    return grade


def _ensure_leaf(quiz: Quiz, question: QuizQuestion) -> None:
    if question.quiz_id != quiz.id or question.question_type is None:
        raise exceptions.NotFound("Question not found.")


def grade_totals(attempt: QuizAttempt) -> dict[str, Any]:
    """Earned/possible totals; ungraded leaves are incomplete, not zero."""
    grades = list(QuizAnswerGrade.objects.filter(attempt=attempt).select_related("question"))
    earned = Decimal("0")
    possible = Decimal("0")
    ungraded = 0
    for g in grades:
        if g.state == QuizAnswerGrade.State.EXCLUDED:
            continue
        possible += g.max_points
        if g.state == QuizAnswerGrade.State.GRADED and g.points is not None:
            earned += g.points
        else:
            ungraded += 1
    # Leaves with no grade row at all are also ungraded.
    graded_question_ids = {g.question_id for g in grades}
    missing = (
        QuizQuestion.objects.filter(quiz=attempt.quiz, question_type__isnull=False)
        .exclude(id__in=graded_question_ids)
        .count()
    )
    # ADR 0117: the late-submission penalty derives from the attempt's
    # receipt time vs the learner's effective due (scope extension
    # included) plus the policy grace period. ``earned`` stays the raw
    # score; ``adjusted`` is what export/approval carry.
    penalty = penalties_services.compute_penalty(
        policy=attempt.quiz.late_penalty if attempt.quiz.allow_late_submissions else None,
        submitted_at=attempt.submitted_at,
        due_at=quiz_extensions.effective_due_at(attempt.quiz, attempt.enrollment_id),
        earned=earned,
        possible=possible,
    )
    return {
        "earned": str(_q2(earned)),
        "possible": str(_q2(possible)),
        "ungraded": ungraded + missing,
        "complete": ungraded + missing == 0,
        "late": penalty["late"],
        "late_penalty": penalty["penalty"],
        "adjusted": penalty["adjusted"],
        "late_detail": penalty["detail"],
    }


def release_for(quiz: Quiz) -> QuizRelease | None:
    return QuizRelease.objects.filter(quiz=quiz).first()


# --- Per-question grading groups (staff review aid) -------------------------
#
# Typed responses make "same answer" grouping exact: members share a
# canonical key derived from the response payload. Canonicalization is
# deliberately narrow — it only erases representation differences that
# cannot change the graded answer (option-id order for select-many,
# numeric formatting, the short-answer normalization flags). File-upload
# answers are never grouped: bytes are not comparable, so each upload is
# its own group. This is a review/grade-propagation aid only — it never
# scores anything by itself.


def _response_group_key(question: QuizQuestion, response: QuizResponse) -> str | None:
    """Canonical group key for one response; ``None`` = unanswered."""
    payload = response.payload or {}
    if response.file_object_key is not None:
        # File contents are opaque — each upload stands alone.
        return f"file:{response.attempt_id}"
    if not payload:
        return None
    qtype = question.question_type
    canon: dict[str, Any] = dict(payload)
    if qtype == QuizQuestion.Type.MULTIPLE_CHOICE:
        ids = payload.get("option_ids") or []
        canon["option_ids"] = sorted(ids, key=lambda i: (isinstance(i, str), i))
    elif qtype == QuizQuestion.Type.NUMERIC:
        raw = payload.get("value")
        try:
            canon["value"] = format(Decimal(str(raw)).normalize(), "f")
        except Exception:
            canon["value"] = str(raw)
    elif qtype == QuizQuestion.Type.SHORT_ANSWER:
        text = payload.get("text")
        if isinstance(text, str):
            expected = question.expected or {}
            canon["text"] = _normalize_text(
                text,
                strip_spaces=bool(expected.get("strip_spaces")),
                lowercase=bool(expected.get("lowercase")),
            )
    return json.dumps(canon, sort_keys=True, separators=(",", ":"), default=str)


def question_grading_groups(*, quiz: Quiz, question: QuizQuestion) -> dict[str, Any]:
    """Group every attempt's response to one leaf question by identical answer.

    Each group carries the shared response once plus per-member attempt
    identity, grade snapshot, and response entry (same shape as the
    staff attempt document). Groups sort by size descending; the
    unanswered bucket sorts last.
    """
    from apps.quizzes import attempts as attempt_services  # local: avoids cycle
    from apps.quizzes import services as quiz_services

    _ensure_leaf(quiz, question)
    # Prefetch once: the per-group feedback documents below read options
    # and match items for every group.
    question = QuizQuestion.objects.prefetch_related("options", "match_items").get(pk=question.pk)
    attempt_qs = QuizAttempt.objects.filter(quiz=quiz).select_related(
        "enrollment__student", "enrollment__course", "quiz"
    )
    attempts = sorted(
        attempt_qs,
        key=lambda a: (a.enrollment.display_name.casefold(), a.id),
    )
    responses = {
        r.attempt_id: r
        for r in QuizResponse.objects.filter(attempt__in=attempts, question=question)
    }
    grades = {
        g.attempt_id: g
        for g in QuizAnswerGrade.objects.filter(attempt__in=attempts, question=question)
    }
    buckets: dict[str | None, list[dict[str, Any]]] = {}
    for attempt in attempts:
        enrollment = attempt.enrollment
        response = responses.get(attempt.id)
        key = _response_group_key(question, response) if response is not None else None
        member = {
            "attempt_id": attempt.id,
            "enrollment_id": enrollment.id,
            "student_name": enrollment.display_name,
            "anon_id": enrollment.anon_id or "",
            "attempt_state": attempt.state,
            "submitted_at": attempt.submitted_at,
            "response": (
                attempt_services.staff_response_entry(attempt, response)
                if response is not None
                else {
                    "question_id": question.id,
                    "revision": 0,
                    "payload": {},
                    "file": None,
                }
            ),
            "grade": _grade_snapshot(grades.get(attempt.id)),
        }
        buckets.setdefault(key, []).append(member)
    groups: list[dict[str, Any]] = []
    for key, members in buckets.items():
        if key is None:
            label = "No answer"
        elif key.startswith("file:"):
            label = "File upload"
        else:
            label = key
        groups.append({"key": key, "label": label, "members": members})
    groups.sort(key=lambda g: (g["key"] is None, -len(g["members"]), g["label"] or ""))
    # One feedback document per group: members share a canonical answer,
    # so the first member's payload marks the whole group. Manual types
    # and file uploads return ``None`` and render the plain response.
    for group in groups:
        payload = group["members"][0]["response"]["payload"]
        group["answer_feedback"] = answer_feedback_document(
            question, payload if isinstance(payload, dict) else {}
        )
    return {
        "question": {**quiz_services.question_document(question), "depth": 0},
        "correct_answer": correct_answer_document(question),
        "groups": groups,
    }


def apply_group_grade(
    *,
    quiz: Quiz,
    question: QuizQuestion,
    targets: list[dict[str, Any]],
    points: Decimal | None,
    points_provided: bool,
    comment: str | None,
    excluded: bool | None,
    actor: User,
) -> list[dict[str, Any]]:
    """Apply one grade (points/comment/exclude) to many attempts.

    Each target is ``{"attempt_id", "expected_revision"?}`` and goes
    through ``set_manual_grade`` unchanged — per-attempt transactions,
    CAS checks, bounds, and ``QuizGradeEntry`` audit rows are identical
    to the single-grade PUT. A stale/missing/invalid target does not
    abort the rest; results report a per-target status so the client can
    refresh and retry only what failed.
    """
    _ensure_leaf(quiz, question)
    results: list[dict[str, Any]] = []
    for target in targets:
        attempt_id = target.get("attempt_id")
        if not isinstance(attempt_id, int) or isinstance(attempt_id, bool):
            results.append({"attempt_id": attempt_id, "status": "invalid"})
            continue
        try:
            attempt = QuizAttempt.objects.get(pk=attempt_id, quiz=quiz)
        except (QuizAttempt.DoesNotExist, ValueError, TypeError):
            results.append({"attempt_id": attempt_id, "status": "missing"})
            continue
        try:
            grade = set_manual_grade(
                quiz=quiz,
                attempt=attempt,
                question=question,
                points=points,
                points_provided=points_provided,
                comment=comment,
                excluded=excluded,
                expected_revision=target.get("expected_revision"),
                actor=actor,
            )
        except ConflictError as exc:
            revision = (exc.payload or {}).get("revision")
            results.append({"attempt_id": attempt_id, "status": "conflict", "revision": revision})
        except exceptions.ValidationError as exc:
            detail = exc.detail
            results.append(
                {
                    "attempt_id": attempt_id,
                    "status": "invalid",
                    "detail": str(detail)[:500],
                }
            )
        else:
            results.append(
                {
                    "attempt_id": attempt_id,
                    "status": "saved",
                    "grade": _grade_snapshot(grade),
                }
            )
    return results


def release_quiz(*, quiz: Quiz, actor: User) -> QuizRelease:
    """Finalize grade release course-wide (idempotent, permanent-open)."""
    with transaction.atomic():
        # Re-opened extra-time attempts have no deadline until the
        # learner resumes; release is their backstop close. This runs
        # before the quiz lock so the transaction keeps the
        # attempt→quiz lock order every other writer uses, and on every
        # call so stragglers are swept even when a release exists.
        from apps.quizzes import attempts as attempt_services  # local: avoids cycle

        attempt_services.close_reopened_attempts(quiz=quiz, actor=actor)
        # Sweep already-expired timed attempts into the release as well;
        # otherwise a later periodic sweep could surface work that was
        # effectively complete before release. Attempts whose deadline
        # is still future remain frozen and are finalized by the normal
        # system sweep without accepting further learner writes.
        attempt_services.close_expired_attempts(quiz=quiz, actor=actor)
        locked = quiz_services._lock(quiz)
        release = QuizRelease.objects.filter(quiz=locked).first()
        if release is None:
            release = QuizRelease.objects.create(quiz=locked, released_at=_now(), released_by=actor)
            locked.results_revision += 1
            locked.save(update_fields=["results_revision", "updated_at"])
            from apps.notifications import services as notification_services

            notification_services.quiz_grades_released(quiz=locked, actor=actor)
    return release
