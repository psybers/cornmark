"""Quiz regrade requests (ADR 0085).

Learner disputes of one released quiz item — a leaf question on the
learner's submitted attempt. Requests pin their target at filing,
carry append-only event history, allow at most one open request per
(attempt, question), and resolve through the existing transactional
``set_manual_grade`` path so revision checks, ``QuizGradeEntry`` audit
rows, and the ``results_revision`` bump behave exactly like any other
score change. Requests never gate grading or export; an ``adjusted``
resolution that changes the learner's total marks their latest
accepted ``QuizExportItem`` ``needs_reexport`` so staff know the LMS
holds a stale score (quiz re-export is a fresh full batch — the mark
is advisory, not a targeted write).
"""

from typing import Any

from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses import regrade_windows
from apps.courses.models import CourseMember
from apps.quizzes import grading
from apps.quizzes.models import (
    Quiz,
    QuizAnswerGrade,
    QuizAttempt,
    QuizQuestion,
    QuizRegradeRequest,
    QuizRegradeRequestEvent,
)
from config.exceptions import ConflictError

_MAX_REASON = 4000
_MAX_NOTE = 4000

# Sentinel for "field not supplied" on resolve — distinct from an
# explicit null/empty value so comment-only or points-only adjustments
# are detectable.
_UNSET = object()


def _clean_text(value: Any, field: str, *, max_length: int) -> str:
    if not isinstance(value, str):
        raise exceptions.ValidationError({field: "Must be text."})
    cleaned = value.strip()
    if not cleaned:
        raise exceptions.ValidationError({field: "This field is required."})
    if len(cleaned) > max_length:
        raise exceptions.ValidationError({field: "Value is too long."})
    return cleaned


def _latest_request(*, attempt: QuizAttempt, question: QuizQuestion) -> QuizRegradeRequest | None:
    return (
        QuizRegradeRequest.objects.filter(attempt=attempt, question=question)
        .order_by("-id")
        .first()
    )


def file_quiz_regrade_request(
    *,
    quiz: Quiz,
    attempt: QuizAttempt,
    enrollment_id: int,
    user: User,
    question: QuizQuestion,
    reason: str,
) -> QuizRegradeRequest:
    """File a learner dispute on their own released quiz item.

    The caller has already verified learner enrollment scope and the
    course-wide grade release. The target must be a leaf question on
    the attempt's quiz with a persisted *decided* grade (``graded`` or
    ``excluded``) — an ``ungraded`` item has no score to dispute yet.
    Any resolved request may be re-disputed as a new request linked
    to the prior request in the sequence; only an open (``pending``)
    request blocks filing.
    """
    reason = _clean_text(reason, "reason", max_length=_MAX_REASON)

    release = grading.release_for(quiz)
    if release is not None:
        regrade_windows.assert_request_window_open(
            released_at=release.released_at,
            course=quiz.course,
            override_unlimited=quiz.regrade_request_window_unlimited,
            override_days=quiz.regrade_request_window_days,
        )

    if attempt.quiz_id != quiz.pk or attempt.state != QuizAttempt.State.SUBMITTED:
        raise exceptions.ValidationError(
            {"detail": "There is no submitted attempt to dispute on this quiz."}
        )
    if attempt.enrollment_id != enrollment_id:
        raise exceptions.ValidationError(
            {"detail": "The attempt does not belong to this enrollment."}
        )
    if question.quiz_id != quiz.pk or question.question_type is None:
        raise exceptions.ValidationError(
            {"question": "Only a leaf question on this quiz can be disputed."}
        )
    grade = QuizAnswerGrade.objects.filter(attempt=attempt, question=question).first()
    if grade is None or grade.state == QuizAnswerGrade.State.UNGRADED:
        raise exceptions.ValidationError({"question": "This question has no grade to dispute."})

    try:
        with transaction.atomic():
            # Re-read inside the transaction so ``previous`` reflects the
            # newest committed request; the one-open constraint below is
            # still the race guard for concurrent filings.
            previous = _latest_request(attempt=attempt, question=question)
            if previous is not None and previous.status == QuizRegradeRequest.Status.PENDING:
                raise ConflictError("An open regrade request already exists for this item.")
            request = QuizRegradeRequest.objects.create(
                quiz=quiz,
                attempt=attempt,
                enrollment_id=enrollment_id,
                question=question,
                previous=previous,
                reason=reason,
            )
            QuizRegradeRequestEvent.objects.create(
                request=request,
                actor=user,
                kind=QuizRegradeRequestEvent.Kind.FILED,
                payload={
                    "reason": reason,
                    "question_id": question.pk,
                    "attempt_id": attempt.pk,
                    "previous_request_id": previous.pk if previous else None,
                },
            )
    except IntegrityError as exc:
        # Lost the one-open-request race: only the partial unique
        # constraint on (attempt, question) WHERE status='pending'
        # maps to a conflict; anything else is a real integrity failure.
        cause = exc.__cause__
        constraint = getattr(getattr(cause, "diag", None), "constraint_name", None)
        if constraint != "unique_open_quiz_regrade_request":
            raise
        raise ConflictError("An open regrade request already exists for this item.") from None
    from apps.notifications import services as notification_services

    notification_services.quiz_regrade_filed(request)
    return request


def _ta_may_resolve(request: QuizRegradeRequest, actor: User) -> bool:
    """TA rule (ADR 0085): only the latest saver of the target grade.

    ``QuizGradeEntry.actor`` is nullable (``SET_NULL``) — a null or
    missing actor means instructor-only. Attempts freeze at submit so
    the target never moves; the read is not under the grade lock, so a
    concurrent grade save can change the latest entry between this
    check and commit — the ``expected_revision`` CAS on the grade still
    catches score mutations for ``adjusted``.
    """
    grade = QuizAnswerGrade.objects.filter(
        attempt=request.attempt, question=request.question
    ).first()
    if grade is None:
        return False
    latest = grade.entries.order_by("-id").first()
    return latest is not None and latest.actor_id == actor.pk


def last_grader_user(request: QuizRegradeRequest) -> User | None:
    """The staff user who last saved the disputed item's grade, if any.

    Mirrors ``_ta_may_resolve``: a null/missing entry actor means
    instructor-only — callers treat ``None`` as "no extra TA recipient".
    """
    grade = QuizAnswerGrade.objects.filter(
        attempt=request.attempt, question=request.question
    ).first()
    if grade is None:
        return None
    latest = grade.entries.order_by("-id").first()
    return latest.actor if latest is not None else None


def resolve_quiz_regrade_request(
    *,
    request: QuizRegradeRequest,
    actor: User,
    membership: CourseMember,
    outcome: str,
    note: str,
    expected_revision: int | None = None,
    points: Any = _UNSET,
    comment: Any = _UNSET,
    excluded: Any = _UNSET,
) -> QuizRegradeRequest:
    """Resolve a pending request as upheld/adjusted/denied.

    ``adjusted`` re-saves the ``QuizAnswerGrade`` for the disputed
    question through ``set_manual_grade`` — the same CAS + audit path
    as the grading UI — so ``expected_revision`` is required and a
    stale save surfaces 409. ``upheld``/``denied`` record the outcome
    without touching scores. A non-empty resolution note is required
    for every outcome and is student-visible.
    """
    with transaction.atomic():
        locked = QuizRegradeRequest.objects.select_for_update().get(pk=request.pk)
        # Resolved-state conflicts take precedence over input validation
        # so a retried resolve always reports 409, never a stale 400.
        if locked.status != QuizRegradeRequest.Status.PENDING:
            raise ConflictError("This regrade request has already been resolved.")

        note = _clean_text(note, "note", max_length=_MAX_NOTE)
        grading_fields = {"points": points, "comment": comment, "excluded": excluded}
        has_grading_input = any(value is not _UNSET for value in grading_fields.values())
        if outcome != QuizRegradeRequest.Status.ADJUSTED:
            if has_grading_input or expected_revision is not None:
                raise exceptions.ValidationError(
                    {"detail": "Grading inputs are only accepted for an adjusted resolution."}
                )
        elif expected_revision is None:
            raise exceptions.ValidationError(
                {"expected_revision": "An adjusted resolution requires expected_revision."}
            )

        if outcome == QuizRegradeRequest.Status.ADJUSTED and not has_grading_input:
            raise exceptions.ValidationError(
                {"detail": "An adjusted resolution requires at least one grading input."}
            )

        if membership.role != CourseMember.Role.INSTRUCTOR and not _ta_may_resolve(locked, actor):
            raise exceptions.PermissionDenied(
                "Only the staff member who last saved this item may resolve it."
            )

        score_before: str | None = None
        score_after: str | None = None
        grade_id: int | None = None
        grade_revision: int | None = None

        if outcome == QuizRegradeRequest.Status.ADJUSTED:
            assert expected_revision is not None
            grade = QuizAnswerGrade.objects.filter(
                attempt=locked.attempt, question=locked.question
            ).first()
            if grade is not None:
                score_before = str(grade.points) if grade.points is not None else None
            saved = grading.set_manual_grade(
                quiz=locked.quiz,
                attempt=locked.attempt,
                question=locked.question,
                points=None if points is _UNSET else points,
                points_provided=points is not _UNSET,
                comment=None if comment is _UNSET else comment,
                excluded=None if excluded is _UNSET else excluded,
                expected_revision=expected_revision,
                actor=actor,
            )
            score_after = str(saved.points) if saved.points is not None else None
            grade_id = saved.pk
            grade_revision = saved.revision
        elif outcome not in (
            QuizRegradeRequest.Status.UPHELD,
            QuizRegradeRequest.Status.DENIED,
        ):
            raise exceptions.ValidationError({"outcome": "Unsupported resolution outcome."})

        locked.status = outcome
        locked.resolution_note = note
        locked.resolved_by = actor
        locked.resolved_at = timezone.now()
        locked.save(
            update_fields=["status", "resolution_note", "resolved_by", "resolved_at", "updated_at"]
        )
        QuizRegradeRequestEvent.objects.create(
            request=locked,
            actor=actor,
            kind=QuizRegradeRequestEvent.Kind.RESOLVED,
            payload={
                "outcome": outcome,
                "note": note,
                "grade_id": grade_id,
                "grade_revision": grade_revision,
                "score_before": score_before,
                "score_after": score_after,
            },
        )
        if outcome == QuizRegradeRequest.Status.ADJUSTED and score_after != score_before:
            # ADR 0085: if this learner's total was already exported to
            # the LMS, flag the accepted export item for re-export. A
            # resolution that nets to the same total marks nothing.
            from apps.quizzes import export as quiz_export  # local: avoids cycle

            quiz_export.mark_reexport_if_changed(quiz=locked.quiz, attempt=locked.attempt)
    from apps.notifications import services as notification_services

    notification_services.quiz_regrade_resolved(locked)
    return locked


def _request_dict(request: QuizRegradeRequest) -> dict[str, Any]:
    """Staff-facing request summary; student identity uses the
    enrollment's display name so anonymous grading keeps working —
    never the learner's login email."""
    return {
        "id": request.pk,
        "status": request.status,
        "reason": request.reason,
        "resolution_note": request.resolution_note,
        "student_label": request.enrollment.display_name,
        "question": {
            "id": request.question_id,
            "title": request.question.title,
            "question_type": request.question.question_type,
        },
        "attempt": {
            "id": request.attempt_id,
            "state": request.attempt.state,
            "submitted_at": request.attempt.submitted_at,
        },
        "previous_request_id": request.previous_id,
        "resolved_by_email": (request.resolved_by.email if request.resolved_by else None),
        "resolved_at": request.resolved_at.isoformat() if request.resolved_at else None,
        "created_at": request.created_at.isoformat(),
        "updated_at": request.updated_at.isoformat(),
    }


def _event_dict(event: QuizRegradeRequestEvent) -> dict[str, Any]:
    return {
        "id": event.pk,
        "kind": event.kind,
        "payload": event.payload,
        "created_at": event.created_at.isoformat(),
    }


def _grade_snapshot(grade: QuizAnswerGrade | None) -> dict[str, Any] | None:
    if grade is None:
        return None
    return {
        "id": grade.pk,
        "state": grade.state,
        "points": str(grade.points) if grade.points is not None else None,
        "max_points": str(grade.max_points),
        "source": grade.source,
        "comment": grade.comment,
        "revision": grade.revision,
        "last_grader_email": grade.graded_by.email if grade.graded_by else None,
    }


def regrade_request_document(
    request: QuizRegradeRequest, *, include_events: bool = False
) -> dict[str, Any]:
    """Full staff document: request plus current grade context.

    ``target`` carries the live grade for the disputed question on the
    pinned attempt — attempts never supersede, so there is no
    ``superseded`` flag like the exam document's.
    """
    doc = _request_dict(request)
    grade = QuizAnswerGrade.objects.filter(
        attempt=request.attempt, question=request.question
    ).first()
    doc["target"] = {
        "attempt_id": request.attempt_id,
        "attempt_state": request.attempt.state,
        "grade": _grade_snapshot(grade),
    }
    if include_events:
        doc["events"] = [_event_dict(e) for e in request.events.order_by("id")]
    return doc


def regrade_request_list(*, quiz: Quiz, status_filter: str | None = None) -> list[dict[str, Any]]:
    """Staff queue for one quiz; pending first, then newest."""
    qs = QuizRegradeRequest.objects.filter(quiz=quiz).select_related(
        "attempt__enrollment__student",
        "attempt__enrollment__course",
        "enrollment__student",
        "enrollment__course",
        "question",
        "attempt",
        "resolved_by",
    )
    if status_filter:
        qs = qs.filter(status=status_filter)
    # Pending requests lead the queue, then newest first. ``status`` is
    # alphabetical in the DB, so ordering happens here on the small
    # per-quiz result set rather than via a CASE annotation.
    rows = sorted(
        qs,
        key=lambda r: (
            0 if r.status == QuizRegradeRequest.Status.PENDING else 1,
            -r.created_at.timestamp(),
            -r.pk,
        ),
    )
    return [_request_dict(r) for r in rows]


def regrade_request_or_404(*, quiz: Quiz, request_id: int) -> QuizRegradeRequest:
    return get_object_or_404(
        QuizRegradeRequest.objects.select_related(
            "attempt__enrollment__student",
            "attempt__enrollment__course",
            "enrollment__student",
            "enrollment__course",
            "question",
            "attempt",
            "resolved_by",
        ),
        pk=request_id,
        quiz=quiz,
    )


def learner_request_summaries(*, attempt: QuizAttempt) -> dict[int, list[dict[str, Any]]]:
    """Full request history per question for the learner's own grade view.

    Returns ``{question_id: [summary, ...]}`` with every request in each
    dispute chain ordered oldest-first, so the quiz page can show the
    complete history — the learner's own request reason, status, and
    student-visible resolution note per request — on next load (no
    notifications, same as exams).
    """
    summaries: dict[int, list[dict[str, Any]]] = {}
    rows = list(
        QuizRegradeRequest.objects.filter(attempt=attempt)
        .order_by("id")
        .only(
            "id",
            "question_id",
            "reason",
            "status",
            "resolution_note",
            "created_at",
            "resolved_at",
        )
    )
    # Latest resolution event per request carries the before/after score
    # pair recorded at resolution time (both null unless the outcome was
    # adjusted). Resolution is terminal, so at most one such event exists
    # per request; the max-id row wins defensively.
    scores: dict[int, dict[str, Any]] = {}
    if rows:
        events = (
            QuizRegradeRequestEvent.objects.filter(
                request_id__in=[row.pk for row in rows],
                kind=QuizRegradeRequestEvent.Kind.RESOLVED,
            )
            .order_by("id")
            .only("request_id", "payload")
        )
        for event in events:
            scores[event.request_id] = {
                "score_before": event.payload.get("score_before"),
                "score_after": event.payload.get("score_after"),
            }
    for row in rows:
        delta = scores.get(row.pk, {})
        summaries.setdefault(row.question_id, []).append(
            {
                "id": row.pk,
                "reason": row.reason,
                "status": row.status,
                "resolution_note": row.resolution_note,
                "created_at": row.created_at.isoformat(),
                "resolved_at": row.resolved_at.isoformat() if row.resolved_at else None,
                "score_before": delta.get("score_before"),
                "score_after": delta.get("score_after"),
            }
        )
    return summaries
