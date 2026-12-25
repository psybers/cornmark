"""Exam regrade requests (Phase 19, ADR 0071).

Learner disputes of one released exam item — a leaf question on the
learner's active acknowledged submission version. Requests pin their
target at filing, carry append-only event history, allow at most one
open request per (submission, question), and resolve through the
existing transactional ``GradingResult`` save path so revision checks,
audit entries, and review/export invalidation behave exactly like any
other score change. Requests never gate review approval or export.
"""

from typing import Any

from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assignments.models import Question, RubricEntry
from apps.courses import regrade_windows
from apps.courses.models import CourseMember
from apps.grading import services as grading_services
from apps.grading.models import (
    ExamRegradeRequest,
    ExamRegradeRequestEvent,
    GradingResult,
)
from apps.lms.models import Assignment, Enrollment, Submission, SubmissionVersion
from config.exceptions import ConflictError

_MAX_REASON = 4000
_MAX_NOTE = 4000


def _clean_text(value: Any, field: str, *, max_length: int) -> str:
    if not isinstance(value, str):
        raise exceptions.ValidationError({field: "Must be text."})
    cleaned = value.strip()
    if not cleaned:
        raise exceptions.ValidationError({field: "This field is required."})
    if len(cleaned) > max_length:
        raise exceptions.ValidationError({field: "Value is too long."})
    return cleaned


def _latest_request(*, submission: Submission, question: Question) -> ExamRegradeRequest | None:
    return (
        ExamRegradeRequest.objects.filter(submission=submission, question=question)
        .order_by("-id")
        .first()
    )


def file_exam_regrade_request(
    *,
    assignment: Assignment,
    enrollment: Enrollment,
    user: User,
    question: Question,
    reason: str,
) -> ExamRegradeRequest:
    """File a learner dispute on their own released exam item.

    The caller has already verified course membership scope, exam-mapped
    status, active matched work, and the course-wide grade release.
    The target must be a leaf question applicable to the learner's
    *current* active acknowledged
    version with a persisted grading result — there is no grade to
    dispute otherwise. Any resolved request may be re-disputed as a
    new request linked to the prior request in the sequence; only an
    open (``pending``) request blocks filing.
    """
    reason = _clean_text(reason, "reason", max_length=_MAX_REASON)

    release = grading_services.exam_grade_release(assignment=assignment)
    if release is not None:
        regrade_windows.assert_request_window_open(
            released_at=release.released_at,
            course=assignment.course,
            override_unlimited=assignment.regrade_request_window_unlimited,
            override_days=assignment.regrade_request_window_days,
        )

    submission = Submission.objects.filter(assignment=assignment, enrollment=enrollment).first()
    if submission is None or submission.state != Submission.State.SUBMITTED:
        raise exceptions.ValidationError(
            {"detail": "There is no submitted work to dispute on this exam."}
        )
    version = grading_services.active_version(submission)
    if version is None:
        raise exceptions.ValidationError(
            {"detail": "There is no acknowledged attempt to dispute on this exam."}
        )
    if question.assignment_id != assignment.pk or question.children.exists():
        raise exceptions.ValidationError(
            {"question": "Only a leaf question on this exam can be disputed."}
        )
    applicable = grading_services._exam_version_applicable_ids(version)
    if applicable is not None and question.pk not in applicable:
        raise exceptions.ValidationError(
            {"question": "This question is not on the student's exam version."}
        )
    if version.excused:
        raise exceptions.ValidationError({"detail": "Excused work cannot be disputed."})
    if not GradingResult.objects.filter(version=version, question=question).exists():
        raise exceptions.ValidationError({"question": "This question has no grade to dispute."})

    try:
        with transaction.atomic():
            # Re-read inside the transaction so ``previous`` reflects the
            # newest committed request; the one-open constraint below is
            # still the race guard for concurrent filings.
            previous = _latest_request(submission=submission, question=question)
            if previous is not None and previous.status == ExamRegradeRequest.Status.PENDING:
                raise ConflictError("An open regrade request already exists for this item.")
            request = ExamRegradeRequest.objects.create(
                assignment=assignment,
                submission=submission,
                enrollment=enrollment,
                version=version,
                question=question,
                previous=previous,
                reason=reason,
            )
            ExamRegradeRequestEvent.objects.create(
                request=request,
                actor=user,
                kind=ExamRegradeRequestEvent.Kind.FILED,
                payload={
                    "reason": reason,
                    "question_id": question.pk,
                    "version_id": version.pk,
                    "attempt": version.attempt,
                    "previous_request_id": previous.pk if previous else None,
                },
            )
    except IntegrityError as exc:
        # Lost the one-open-request race: only the partial unique
        # constraint on (submission, question) WHERE status='pending'
        # maps to a conflict; anything else is a real integrity failure.
        cause = exc.__cause__
        constraint = getattr(getattr(cause, "diag", None), "constraint_name", None)
        if constraint != "unique_open_exam_regrade_request":
            raise
        raise ConflictError("An open regrade request already exists for this item.") from None
    from apps.notifications import services as notification_services

    notification_services.exam_regrade_filed(request)
    return request


def _resolution_target(
    request: ExamRegradeRequest,
) -> tuple[SubmissionVersion | None, GradingResult | None]:
    """Current-state (version, result) a resolution applies to.

    Requests pin the filing-time version, but staff resolve against
    current state: the submission's active acknowledged version and the
    result for the disputed question on it. ``(None, None)`` means there
    is nothing gradable left to adjust — staff should deny as moot.
    """
    submission = request.submission
    if submission.state != Submission.State.SUBMITTED:
        return None, None
    version = grading_services.active_version(submission)
    if version is None:
        return None, None
    result = GradingResult.objects.filter(version=version, question=request.question).first()
    return version, result


def _ta_may_resolve(request: ExamRegradeRequest, actor: User) -> bool:
    """TA rule (ADR 0071): only the latest saver of the target result.

    ``GradingResultEntry.actor`` is nullable (``SET_NULL``) — a null or
    missing actor means instructor-only. Eligibility is evaluated
    against the submission's *current* active version ("resolve against
    current state"): when that version has no result yet — e.g. the
    pinned version was superseded — no TA has saved the item there, so
    instructors only. The read is not under the result lock, so a
    concurrent grading save can change the latest entry between this
    check and commit; for ``adjusted`` the ``expected_revision`` CAS on
    the result still catches score mutations, leaving only a narrow
    window for ``upheld``/``denied`` status/note resolutions.
    """
    _version, result = _resolution_target(request)
    if result is None:
        return False
    latest = result.entries.order_by("-id").first()
    return latest is not None and latest.actor_id == actor.pk


def last_grader_user(request: ExamRegradeRequest) -> User | None:
    """The staff user who last saved the disputed item's grade, if any.

    Mirrors ``_ta_may_resolve``: eligibility is evaluated against the
    submission's current active version's result, and a null/missing
    entry actor means instructor-only — callers treat ``None`` as
    "no extra TA recipient".
    """
    _version, result = _resolution_target(request)
    if result is None:
        return None
    latest = result.entries.order_by("-id").first()
    return latest.actor if latest is not None else None


def resolve_exam_regrade_request(
    *,
    request: ExamRegradeRequest,
    actor: User,
    membership: CourseMember,
    outcome: str,
    note: str,
    expected_revision: int | None = None,
    selected_item_ids: Any = grading_services._UNSET,
    manual_score: Any = grading_services._UNSET,
    adjustment: Any = grading_services._UNSET,
    comment: Any = grading_services._UNSET,
) -> ExamRegradeRequest:
    """Resolve a pending request as upheld/adjusted/denied.

    ``adjusted`` re-saves the ``GradingResult`` for the disputed question
    on the submission's *current* active version through the existing
    transactional path (``update_result``/``create_result``), so
    expected-revision CAS, audit entries, and the
    ``grading_revision`` bump — which invalidates review approval and
    export eligibility — apply unchanged. ``upheld``/``denied`` record
    the outcome without touching scores. A non-empty resolution note is
    required for every outcome and is student-visible.
    """
    with transaction.atomic():
        locked = ExamRegradeRequest.objects.select_for_update().get(pk=request.pk)
        # Resolved-state conflicts take precedence over input validation
        # so a retried resolve always reports 409, never a stale 400.
        if locked.status != ExamRegradeRequest.Status.PENDING:
            raise ConflictError("This regrade request has already been resolved.")

        note = _clean_text(note, "note", max_length=_MAX_NOTE)
        grading_fields = {
            "selected_item_ids": selected_item_ids,
            "manual_score": manual_score,
            "adjustment": adjustment,
            "comment": comment,
        }
        has_grading_input = any(
            value is not grading_services._UNSET for value in grading_fields.values()
        )
        if outcome != ExamRegradeRequest.Status.ADJUSTED:
            if has_grading_input or expected_revision is not None:
                raise exceptions.ValidationError(
                    {"detail": "Grading inputs are only accepted for an adjusted resolution."}
                )
        elif expected_revision is None:
            raise exceptions.ValidationError(
                {"expected_revision": "An adjusted resolution requires expected_revision."}
            )

        if outcome == ExamRegradeRequest.Status.ADJUSTED and not has_grading_input:
            raise exceptions.ValidationError(
                {"detail": "An adjusted resolution requires at least one grading input."}
            )

        if membership.role != CourseMember.Role.INSTRUCTOR and not _ta_may_resolve(locked, actor):
            raise exceptions.PermissionDenied(
                "Only the staff member who last saved this item may resolve it."
            )

        score_before: str | None = None
        score_after: str | None = None
        result_id: int | None = None
        result_revision: int | None = None

        if outcome == ExamRegradeRequest.Status.ADJUSTED:
            version, result = _resolution_target(locked)
            if version is None:
                raise ConflictError(
                    "There is no active acknowledged attempt to adjust; "
                    "deny the request as moot instead."
                )
            assert expected_revision is not None
            if result is None:
                if expected_revision != 0:
                    raise exceptions.ValidationError(
                        {"expected_revision": "No result exists yet; expected_revision must be 0."}
                    )
                saved = grading_services.create_result(
                    version=version,
                    question=locked.question,
                    actor=actor,
                    expected_revision=0,
                    selected_item_ids=(
                        [] if selected_item_ids is grading_services._UNSET else selected_item_ids
                    ),
                    manual_score=(
                        None if manual_score is grading_services._UNSET else manual_score
                    ),
                    adjustment=(None if adjustment is grading_services._UNSET else adjustment),
                    comment="" if comment is grading_services._UNSET else comment,
                )
            else:
                score_before = str(result.score)
                saved = grading_services.update_result(
                    result=result,
                    actor=actor,
                    expected_revision=expected_revision,
                    selected_item_ids=selected_item_ids,
                    manual_score=manual_score,
                    adjustment=adjustment,
                    comment=comment,
                )
            score_after = str(saved.score)
            result_id = saved.pk
            result_revision = saved.revision
        elif outcome not in (
            ExamRegradeRequest.Status.UPHELD,
            ExamRegradeRequest.Status.DENIED,
        ):
            raise exceptions.ValidationError({"outcome": "Unsupported resolution outcome."})

        locked.status = outcome
        locked.resolution_note = note
        locked.resolved_by = actor
        locked.resolved_at = timezone.now()
        locked.save(
            update_fields=["status", "resolution_note", "resolved_by", "resolved_at", "updated_at"]
        )
        ExamRegradeRequestEvent.objects.create(
            request=locked,
            actor=actor,
            kind=ExamRegradeRequestEvent.Kind.RESOLVED,
            payload={
                "outcome": outcome,
                "note": note,
                "result_id": result_id,
                "result_revision": result_revision,
                "score_before": score_before,
                "score_after": score_after,
            },
        )
        if outcome == ExamRegradeRequest.Status.ADJUSTED and score_after != score_before:
            # ADR 0072: if this student's total was already exported to
            # the LMS, flag the accepted export item for targeted
            # re-export. Net-same totals mark nothing.
            grading_services.mark_reexport_if_changed(
                assignment=locked.submission.assignment, submission=locked.submission
            )
    from apps.notifications import services as notification_services

    notification_services.exam_regrade_resolved(locked)
    return locked


def _request_dict(request: ExamRegradeRequest) -> dict[str, Any]:
    """Staff-facing request summary; student identity uses the
    enrollment's staff label so anonymous grading (ADR 0065/0066) keeps
    working — never the learner's login email."""
    return {
        "id": request.pk,
        "status": request.status,
        "reason": request.reason,
        "resolution_note": request.resolution_note,
        "student_label": request.submission.display_name,
        "question": {
            "id": request.question_id,
            "title": request.question.title,
            "scoring_mode": request.question.scoring_mode,
        },
        "version": {
            "id": request.version_id,
            "attempt": request.version.attempt,
        },
        "previous_request_id": request.previous_id,
        "resolved_by_email": (request.resolved_by.email if request.resolved_by else None),
        "resolved_at": request.resolved_at.isoformat() if request.resolved_at else None,
        "created_at": request.created_at.isoformat(),
        "updated_at": request.updated_at.isoformat(),
    }


def _event_dict(event: ExamRegradeRequestEvent) -> dict[str, Any]:
    return {
        "id": event.pk,
        "kind": event.kind,
        "payload": event.payload,
        "created_at": event.created_at.isoformat(),
    }


def _rubric_items_doc(question: Question, result: GradingResult | None) -> list[dict[str, Any]]:
    """Selectable rubric items for the staff resolution form.

    Only ``item``-kind entries score (groups organize but never do), so
    the document lists items flat with their parent group title for
    context and the currently-selected flag from the live result.
    Manual-mode leaves carry no rubric entries at all.
    """
    if question.scoring_mode == "manual":
        return []
    selected = (
        set(result.selected_items.values_list("pk", flat=True)) if result is not None else set()
    )
    return [
        {
            "id": entry.pk,
            "title": entry.title,
            "points": str(entry.points) if entry.points is not None else None,
            "group": entry.parent.title if entry.parent is not None else None,
            "selected": entry.pk in selected,
        }
        for entry in question.rubric_entries.filter(kind=RubricEntry.Kind.ITEM)
        .select_related("parent")
        .order_by("position", "id")
    ]


def regrade_request_document(
    request: ExamRegradeRequest, *, include_events: bool = False
) -> dict[str, Any]:
    """Full staff document: request plus current resolution context."""
    doc = _request_dict(request)
    version, result = _resolution_target(request)
    doc["superseded"] = version is None or version.pk != request.version_id
    doc["target"] = {
        "version_id": version.pk if version else None,
        "version_attempt": version.attempt if version else None,
        "result_id": result.pk if result else None,
        "score": str(result.score) if result else None,
        "revision": result.revision if result else None,
        "last_grader_email": (
            result.last_grader.email if result is not None and result.last_grader else None
        ),
        "rubric_items": _rubric_items_doc(request.question, result),
    }
    if include_events:
        doc["events"] = [_event_dict(e) for e in request.events.order_by("id")]
    return doc


def regrade_request_list(
    *, assignment: Assignment, status_filter: str | None = None
) -> list[dict[str, Any]]:
    """Staff queue for one assignment; pending first, then newest."""
    qs = ExamRegradeRequest.objects.filter(assignment=assignment).select_related(
        "submission__enrollment__student",
        "submission__enrollment__course",
        "question",
        "version",
        "resolved_by",
    )
    if status_filter:
        qs = qs.filter(status=status_filter)
    # Pending requests lead the queue, then newest first. ``status`` is
    # alphabetical in the DB, so ordering happens here on the small
    # per-assignment result set rather than via a CASE annotation.
    rows = sorted(
        qs,
        key=lambda r: (
            0 if r.status == ExamRegradeRequest.Status.PENDING else 1,
            -r.created_at.timestamp(),
            -r.pk,
        ),
    )
    return [_request_dict(r) for r in rows]


def regrade_request_or_404(*, assignment: Assignment, request_id: int) -> ExamRegradeRequest:
    return get_object_or_404(
        ExamRegradeRequest.objects.select_related(
            "submission__enrollment__student",
            "submission__enrollment__course",
            "question",
            "version",
            "resolved_by",
        ),
        pk=request_id,
        assignment=assignment,
    )


def learner_request_summaries(*, submission: Submission) -> dict[int, list[dict[str, Any]]]:
    """Full request history per question for the learner's own grade view.

    Returns ``{question_id: [summary, ...]}`` with every request in each
    dispute chain ordered oldest-first, so the grade view can show the
    complete history — the learner's own request reason, status, and
    student-visible resolution note per request — on next load
    (ADR 0071: no notifications).
    """
    summaries: dict[int, list[dict[str, Any]]] = {}
    rows = list(
        ExamRegradeRequest.objects.filter(submission=submission)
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
            ExamRegradeRequestEvent.objects.filter(
                request_id__in=[row.pk for row in rows],
                kind=ExamRegradeRequestEvent.Kind.RESOLVED,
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
