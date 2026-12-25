"""Code-project regrade requests (Phase 19, ADR 0071).

Learner disputes of one automated test or one manual criterion on an
attempt whose results the learner can see (own submissions plus current
group work, ADR 0064). Requests pin the results ``ProjectVersion`` at
filing, carry append-only event history, allow at most one open request
per (attempt, target) via a partial unique constraint, and resolve
through the existing audited paths — ``upsert_manual_score`` for
criterion ``adjusted`` resolutions — so ``results_revision``
invalidation, review-approval staleness, and export eligibility behave
exactly like any other score change. Requests never gate review
approval or export.

Test disputes have no human-graded score to adjust: ``denied``
resolutions record the rejection directly, ``adjusted``/``upheld`` are
rejected (the terminal status is decided by the re-run, not chosen),
and ``reexecute`` triggers the P19-03 forced re-execution — the
request stays pending until the worker settles it from the before/after
score. There is never a manual override of automated scores.
"""

import uuid
from typing import Any

from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses import regrade_windows
from apps.courses.models import CourseMember
from apps.lms.models import Enrollment
from apps.projects import export as project_export
from apps.projects import results as project_results
from apps.projects import test_rerun
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ManualScore,
    ProjectRegradeRequest,
    ProjectRegradeRequestEvent,
    ProjectVersion,
    TestRun,
)
from apps.projects.submissions_api import _attempt_group_summary
from config.exceptions import ConflictError

_MAX_REASON = 4000
_MAX_NOTE = 4000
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


def _latest_request(
    *, attempt: CodeAttempt, target_kind: str, target_ref: str
) -> ProjectRegradeRequest | None:
    return (
        ProjectRegradeRequest.objects.filter(
            attempt=attempt, target_kind=target_kind, target_ref=target_ref
        )
        .order_by("-id")
        .first()
    )


def _target_exists(version: ProjectVersion, target_kind: str, target_ref: str) -> bool:
    """Whether ``target_ref`` names an item in ``version``'s snapshot."""
    if target_kind == ProjectRegradeRequest.TargetKind.CRITERION:
        try:
            key = uuid.UUID(target_ref)
        except (ValueError, AttributeError, TypeError):
            return False
        return any(
            str(c.get("stable_key")) == str(key) for c in project_results._version_criteria(version)
        )
    if target_kind == ProjectRegradeRequest.TargetKind.TEST:
        return target_ref in project_results._version_tests(version)
    return False


def file_project_regrade_request(
    *,
    project: CodeProject,
    attempt: CodeAttempt,
    enrollment: Enrollment,
    user: User,
    target_kind: str,
    target_ref: str,
    reason: str,
) -> ProjectRegradeRequest:
    """File a learner dispute on one item of a visible attempt.

    The caller has already verified learner scope (own submission or
    current group membership, ADR 0064) and the course-wide release.
    The target must be an automated test with a persisted ``TestRun``
    or a manual criterion in the snapshot of the attempt's *current*
    results version — there is no visible outcome to dispute otherwise.
    Any resolved request may be re-disputed as a new request linked to
    the prior request in the sequence; only an open (``pending``)
    request blocks filing.
    """
    reason = _clean_text(reason, "reason", max_length=_MAX_REASON)
    if target_kind not in ProjectRegradeRequest.TargetKind.values:
        raise exceptions.ValidationError({"target_kind": "Must be 'test' or 'criterion'."})
    if not isinstance(target_ref, str) or not target_ref.strip():
        raise exceptions.ValidationError({"target_ref": "This field is required."})
    target_ref = target_ref.strip()

    release = project_results.release_for(project)
    if release is not None:
        regrade_windows.assert_request_window_open(
            released_at=release.released_at,
            course=project.course,
            override_unlimited=project.regrade_request_window_unlimited,
            override_days=project.regrade_request_window_days,
        )

    if attempt.project_id != project.pk or attempt.state != CodeAttempt.State.COMPLETED:
        raise exceptions.ValidationError(
            {"detail": "There is no completed work to dispute on this attempt."}
        )
    version = project_results.results_version(project, attempt)
    if not _target_exists(version, target_kind, target_ref):
        raise exceptions.ValidationError(
            {"target_ref": "This item is not on the attempt's graded version."}
        )
    if target_kind == ProjectRegradeRequest.TargetKind.CRITERION:
        # ``uuid.UUID`` accepts non-canonical spellings (uppercase, braces,
        # no hyphens); canonicalize so the one-open constraint, the
        # ``previous`` chain, and learner summaries all key on one form.
        target_ref = str(uuid.UUID(target_ref))
    if (
        target_kind == ProjectRegradeRequest.TargetKind.TEST
        and not TestRun.objects.filter(
            attempt=attempt, project_version=version, test_ref=target_ref
        ).exists()
    ):
        raise exceptions.ValidationError({"target_ref": "This test has no outcome to dispute."})

    try:
        with transaction.atomic():
            # Re-read inside the transaction so ``previous`` reflects the
            # newest committed request; the one-open constraint below is
            # still the race guard for concurrent filings.
            previous = _latest_request(
                attempt=attempt, target_kind=target_kind, target_ref=target_ref
            )
            if previous is not None and previous.status == ProjectRegradeRequest.Status.PENDING:
                raise ConflictError("An open regrade request already exists for this item.")
            request = ProjectRegradeRequest.objects.create(
                project=project,
                attempt=attempt,
                enrollment=enrollment,
                filed_by=user,
                version=version,
                target_kind=target_kind,
                target_ref=target_ref,
                previous=previous,
                reason=reason,
            )
            ProjectRegradeRequestEvent.objects.create(
                request=request,
                actor=user,
                kind=ProjectRegradeRequestEvent.Kind.FILED,
                payload={
                    "reason": reason,
                    "target_kind": target_kind,
                    "target_ref": target_ref,
                    "version_id": version.pk,
                    "version": version.version,
                    "attempt_id": attempt.pk,
                    "previous_request_id": previous.pk if previous else None,
                },
            )
    except IntegrityError as exc:
        # Lost the one-open-request race: only the partial unique
        # constraint on (attempt, target_kind, target_ref) WHERE
        # status='pending' maps to a conflict; anything else is a real
        # integrity failure.
        cause = exc.__cause__
        constraint = getattr(getattr(cause, "diag", None), "constraint_name", None)
        if constraint != "unique_open_project_regrade_request":
            raise
        raise ConflictError("An open regrade request already exists for this item.") from None
    from apps.notifications import services as notification_services

    notification_services.project_regrade_filed(request)
    return request


def _criterion_key(request: ProjectRegradeRequest) -> uuid.UUID | None:
    if request.target_kind != ProjectRegradeRequest.TargetKind.CRITERION:
        return None
    try:
        return uuid.UUID(request.target_ref)
    except (ValueError, AttributeError, TypeError):
        return None


def _manual_score_for(request: ProjectRegradeRequest) -> ManualScore | None:
    key = _criterion_key(request)
    if key is None:
        return None
    return ManualScore.objects.filter(attempt=request.attempt, criterion_key=key).first()


def _ta_may_resolve(request: ProjectRegradeRequest, actor: User) -> bool:
    """TA rule (ADR 0071): criterion disputes only for the last grader.

    ``ManualScore.last_grader`` is nullable (``SET_NULL``) — a missing
    score row or a null actor means instructor-only. The read is
    unlocked, so a concurrent ``upsert_manual_score`` can flip
    ``last_grader`` between this check and the resolve commit (same
    caveat as the exam-side sibling). Eligibility is attempt-scoped:
    a TA may also resolve a superseded criterion they once graded;
    ``adjusted`` still 409s when the criterion is gone from the current
    version. Test disputes are exempt: automated outcomes have no
    human grader, so any course staff may resolve them (currently only
    ``denied`` — see ``resolve_project_regrade_request``).
    """
    if request.target_kind == ProjectRegradeRequest.TargetKind.TEST:
        return True
    score = _manual_score_for(request)
    return score is not None and score.last_grader_id == actor.pk


def last_grader_user(request: ProjectRegradeRequest) -> User | None:
    """The staff user who last graded the disputed criterion, if any.

    Test disputes have no human grader (automated outcomes) — returns
    ``None``; the notification layer then fans out to all course staff
    since any of them may resolve a test dispute. Mirrors
    ``_ta_may_resolve``: a missing score row or null ``last_grader``
    means instructor-only for criterion disputes.
    """
    if request.target_kind == ProjectRegradeRequest.TargetKind.TEST:
        return None
    score = _manual_score_for(request)
    return score.last_grader if score is not None else None


def _current_criterion(
    request: ProjectRegradeRequest,
) -> tuple[ProjectVersion, dict[str, Any] | None]:
    """(results version, criterion snapshot) the resolution applies to."""
    version = project_results.results_version(request.project, request.attempt)
    key = _criterion_key(request)
    criterion = None
    if key is not None:
        criterion = next(
            (
                c
                for c in project_results._version_criteria(version)
                if str(c.get("stable_key")) == str(key)
            ),
            None,
        )
    return version, criterion


def resolve_project_regrade_request(
    *,
    request: ProjectRegradeRequest,
    actor: User,
    membership: CourseMember,
    outcome: str,
    note: str,
    expected_revision: Any = _UNSET,
    score: Any = _UNSET,
    comment: Any = _UNSET,
) -> ProjectRegradeRequest:
    """Resolve a pending request as upheld/adjusted/denied.

    ``adjusted`` on a criterion dispute re-saves the ``ManualScore``
    through ``upsert_manual_score`` — CAS on ``expected_revision``
    (0 = no row yet), audit entries, and the ``results_revision`` bump
    that invalidates review approval/export apply unchanged.
    ``upheld``/``denied`` record the outcome without touching scores.
    Test disputes reject ``adjusted``/``upheld`` — the terminal status
    is decided by the re-run — and accept ``reexecute`` instead, which
    triggers forced re-execution (P19-03) and leaves the request
    pending for the worker to settle. A non-empty resolution note is
    required for every outcome.
    """
    with transaction.atomic():
        locked = ProjectRegradeRequest.objects.select_for_update().get(pk=request.pk)
        # Resolved-state conflicts take precedence over input validation
        # so a retried resolve always reports 409, never a stale 400.
        if locked.status != ProjectRegradeRequest.Status.PENDING:
            raise ConflictError("This regrade request has already been resolved.")

        note = _clean_text(note, "note", max_length=_MAX_NOTE)
        is_adjusted = outcome == ProjectRegradeRequest.Status.ADJUSTED
        has_grading_input = any(
            value is not _UNSET for value in (expected_revision, score, comment)
        )
        if not is_adjusted:
            if has_grading_input:
                raise exceptions.ValidationError(
                    {"detail": "Grading inputs are only accepted for an adjusted resolution."}
                )
            if (
                outcome == ProjectRegradeRequest.Status.UPHELD
                and locked.target_kind == ProjectRegradeRequest.TargetKind.TEST
            ):
                raise exceptions.ValidationError(
                    {"outcome": "Test disputes resolve via 'reexecute' or 'denied'."}
                )
        else:
            if locked.target_kind == ProjectRegradeRequest.TargetKind.TEST:
                raise exceptions.ValidationError(
                    {"outcome": "Test disputes resolve via 'reexecute' or 'denied'."}
                )
            if expected_revision is _UNSET:
                raise exceptions.ValidationError(
                    {"expected_revision": "An adjusted resolution requires expected_revision."}
                )
            if score is _UNSET:
                raise exceptions.ValidationError(
                    {"score": "An adjusted resolution requires score."}
                )
        _REEXECUTE = "reexecute"
        if outcome == _REEXECUTE and locked.target_kind != ProjectRegradeRequest.TargetKind.TEST:
            raise exceptions.ValidationError(
                {"outcome": "Re-execution is only available for test disputes."}
            )
        _RESOLVABLE = (
            ProjectRegradeRequest.Status.UPHELD,
            ProjectRegradeRequest.Status.ADJUSTED,
            ProjectRegradeRequest.Status.DENIED,
        )
        if outcome != _REEXECUTE and outcome not in _RESOLVABLE:
            raise exceptions.ValidationError({"outcome": "Unsupported resolution outcome."})

        if membership.role != CourseMember.Role.INSTRUCTOR and not _ta_may_resolve(locked, actor):
            raise exceptions.PermissionDenied(
                "Only the staff member who last graded this item may resolve it."
            )

        if outcome == _REEXECUTE:
            # P19-03: staff-triggered forced re-execution. The request
            # stays pending; the worker settles it adjusted/upheld once
            # the re-run persists (or staff deny it outright instead).
            test_rerun.request_test_rerun(request=locked, actor=actor, note=note)
            return locked

        score_before: str | None = None
        score_after: str | None = None
        score_id: int | None = None
        score_revision: int | None = None

        if is_adjusted:
            key = _criterion_key(locked)
            assert key is not None  # test disputes reject adjusted above
            _version, criterion = _current_criterion(locked)
            if criterion is None:
                raise ConflictError(
                    "This criterion is no longer on the graded version; "
                    "deny the request as moot instead."
                )
            existing = _manual_score_for(locked)
            if existing is not None:
                score_before = str(existing.score) if existing.score is not None else None
            # ``comment`` omitted keeps the stored comment (or "" when no
            # score row exists yet) — upsert_manual_score always writes it.
            clean_comment = (
                (existing.comment if existing is not None else "") if comment is _UNSET else comment
            )
            saved = project_results.upsert_manual_score(
                attempt=locked.attempt,
                actor=actor,
                criterion_key=key,
                score=score,
                comment=clean_comment,
                expected_revision=expected_revision,
            )
            score_after = str(saved.score) if saved.score is not None else None
            score_id = saved.pk
            score_revision = saved.revision

        locked.status = outcome
        locked.resolution_note = note
        locked.resolved_by = actor
        locked.resolved_at = timezone.now()
        locked.save(
            update_fields=["status", "resolution_note", "resolved_by", "resolved_at", "updated_at"]
        )
        ProjectRegradeRequestEvent.objects.create(
            request=locked,
            actor=actor,
            kind=ProjectRegradeRequestEvent.Kind.RESOLVED,
            payload={
                "outcome": outcome,
                "note": note,
                "score_id": score_id,
                "score_revision": score_revision,
                "score_before": score_before,
                "score_after": score_after,
            },
        )
        if is_adjusted and score_after != score_before:
            # ADR 0072: flag stale accepted export items for every
            # enrollment in the attempt's scope (group fan-out) when the
            # resolution changed an exported total. Net-same totals
            # mark nothing.
            project_export.mark_reexport_if_changed(project=locked.project, attempt=locked.attempt)
    from apps.notifications import services as notification_services

    notification_services.project_regrade_resolved(locked)
    return locked


# --- Documents ---


def _target_label(request: ProjectRegradeRequest) -> str:
    """Best-effort staff-facing label for the disputed item.

    Resolved from the *pinned* version snapshot so the label stays
    meaningful after the target is superseded; hidden test names are
    fine here — this document is staff-only.
    """
    if request.target_kind == ProjectRegradeRequest.TargetKind.CRITERION:
        key = _criterion_key(request)
        for c in project_results._version_criteria(request.version):
            if str(c.get("stable_key")) == str(key):
                return str(c.get("name") or "")
        return ""
    spec = project_results._version_tests(request.version).get(request.target_ref)
    if spec is not None and spec.get("name"):
        return str(spec["name"])
    run = (
        TestRun.objects.filter(
            attempt=request.attempt, project_version=request.version, test_ref=request.target_ref
        )
        .order_by("-id")
        .first()
    )
    return run.name if run is not None else ""


def _request_dict(request: ProjectRegradeRequest) -> dict[str, Any]:
    """Staff-facing request summary; student identity uses the
    enrollment's staff label so anonymous grading (ADR 0065/0066) keeps
    working — never the learner's login email."""
    return {
        "id": request.pk,
        "status": request.status,
        "reason": request.reason,
        "resolution_note": request.resolution_note,
        "target_kind": request.target_kind,
        "target_ref": request.target_ref,
        "target_label": _target_label(request),
        "student_label": request.attempt.enrollment.display_name,
        "attempt": {
            "id": request.attempt_id,
            "attempt_number": request.attempt.attempt_number,
        },
        "group": _attempt_group_summary(request.attempt),
        "version": {
            "id": request.version_id,
            "version": request.version.version,
        },
        "previous_request_id": request.previous_id,
        "rerun_item_status": (
            request.rerun_item.status if request.rerun_item is not None else None
        ),
        "resolved_by_email": (request.resolved_by.email if request.resolved_by else None),
        "resolved_at": request.resolved_at.isoformat() if request.resolved_at else None,
        "created_at": request.created_at.isoformat(),
        "updated_at": request.updated_at.isoformat(),
    }


def _event_dict(event: ProjectRegradeRequestEvent) -> dict[str, Any]:
    return {
        "id": event.pk,
        "kind": event.kind,
        "payload": event.payload,
        "created_at": event.created_at.isoformat(),
    }


def _target_context(request: ProjectRegradeRequest) -> dict[str, Any]:
    """Current-state resolution context for the staff detail document."""
    version = project_results.results_version(request.project, request.attempt)
    superseded = version.pk != request.version_id
    if request.target_kind == ProjectRegradeRequest.TargetKind.CRITERION:
        key = _criterion_key(request)
        criterion = None
        if key is not None:
            criterion = next(
                (
                    c
                    for c in project_results._version_criteria(version)
                    if str(c.get("stable_key")) == str(key)
                ),
                None,
            )
        score = _manual_score_for(request)
        return {
            "superseded": superseded,
            "version_id": version.pk,
            "version": version.version,
            "criterion_present": criterion is not None,
            "score": (
                {
                    "id": score.pk,
                    "score": str(score.score) if score.score is not None else None,
                    "comment": score.comment,
                    "revision": score.revision,
                    "last_grader_email": (score.last_grader.email if score.last_grader else None),
                }
                if score is not None
                else None
            ),
        }
    run = TestRun.objects.filter(
        attempt=request.attempt, project_version=version, test_ref=request.target_ref
    ).first()
    return {
        "superseded": superseded,
        "version_id": version.pk,
        "version": version.version,
        "test_present": request.target_ref in project_results._version_tests(version),
        "run": (
            {
                "id": run.pk,
                "status": run.status,
                "score": str(run.score),
                "points": str(run.points) if run.points is not None else None,
            }
            if run is not None
            else None
        ),
    }


def regrade_request_document(
    request: ProjectRegradeRequest, *, include_events: bool = False
) -> dict[str, Any]:
    """Full staff document: request plus current resolution context."""
    doc = _request_dict(request)
    doc["target"] = _target_context(request)
    if include_events:
        doc["events"] = [_event_dict(e) for e in request.events.order_by("id")]
    return doc


def regrade_request_list(
    *, project: CodeProject, status_filter: str | None = None
) -> list[dict[str, Any]]:
    """Staff queue for one project; pending first, then newest."""
    qs = (
        ProjectRegradeRequest.objects.filter(project=project)
        .select_related(
            "attempt__enrollment__student",
            "attempt__enrollment__course",
            "attempt__group",
            "version",
            "resolved_by",
            "rerun_item",
        )
        .prefetch_related(
            "attempt__group__members__enrollment__course",
            "attempt__group__members__enrollment__student__connection",
        )
    )
    if status_filter:
        qs = qs.filter(status=status_filter)
    # Pending requests lead the queue, then newest first — same
    # small-set Python ordering as the exam queue.
    rows = sorted(
        qs,
        key=lambda r: (
            0 if r.status == ProjectRegradeRequest.Status.PENDING else 1,
            -r.created_at.timestamp(),
            -r.pk,
        ),
    )
    return [_request_dict(r) for r in rows]


def regrade_request_or_404(*, project: CodeProject, request_id: int) -> ProjectRegradeRequest:
    return get_object_or_404(
        ProjectRegradeRequest.objects.select_related(
            "attempt__enrollment__student",
            "attempt__enrollment__course",
            "attempt__group",
            "version",
            "resolved_by",
            "rerun_item",
        ).prefetch_related("attempt__group__members__enrollment__student__connection"),
        pk=request_id,
        project=project,
    )


def learner_request_summaries(*, attempt: CodeAttempt) -> dict[str, list[dict[str, Any]]]:
    """Full request history per (kind, target) for the learner's grade view.

    Returns ``{"<kind>:<target_ref>": [summary, ...]}`` with every
    request in each dispute chain ordered oldest-first, so the results
    document can show the complete history — the learner's own request
    reason, status, and student-visible resolution note per request —
    on next load (ADR 0071: no notifications).
    """
    summaries: dict[str, list[dict[str, Any]]] = {}
    rows = list(
        ProjectRegradeRequest.objects.filter(attempt=attempt)
        .order_by("id")
        .only(
            "id",
            "target_kind",
            "target_ref",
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
            ProjectRegradeRequestEvent.objects.filter(
                request_id__in=[row.pk for row in rows],
                kind=ProjectRegradeRequestEvent.Kind.RESOLVED,
            )
            .order_by("id")
            .only("request_id", "payload")
        )
        for event in events:
            # Staff-resolved events record ``score_before``/``score_after``;
            # re-execution-settled events (``source: "rerun"``) record the
            # same pair as ``prior_score``/``new_score``. The audit trail is
            # append-only, so read the legacy keys as a fallback when the
            # canonical ones are absent.
            scores[event.request_id] = {
                "score_before": event.payload.get("score_before", event.payload.get("prior_score")),
                "score_after": event.payload.get("score_after", event.payload.get("new_score")),
            }
    for row in rows:
        key = f"{row.target_kind}:{row.target_ref}"
        delta = scores.get(row.pk, {})
        summaries.setdefault(key, []).append(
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


__all__ = [
    "file_project_regrade_request",
    "learner_request_summaries",
    "regrade_request_document",
    "regrade_request_list",
    "regrade_request_or_404",
    "resolve_project_regrade_request",
]
