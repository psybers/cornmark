"""LMS grade export and responses CSV for quizzes (P29-01, PLAN.md Phase 29).

Mirrors the code-project export discipline (ADR 0035/0036) adapted to the
quiz domain: an explicit action by staff permitted under the course
grade-export policy (ADR 0136) creates a ``QuizExportBatch``
bound to the quiz's ``results_revision``, LMS destination, and a
per-enrollment ``snapshot`` accounting for every active roster learner
(exported total / no submitted attempt / incomplete grading). The
``quizzes.export`` job re-verifies binding, release, membership, and
the item's approved total before EVERY remote write, records ``SENT``
before dispatch so worker loss leaves an auditable ambiguous state, and
reconciles ``UNCERTAIN`` items by provider read-back — never blindly
rewriting.

Differences from the project export: ``QuizRelease`` is permanent-open
(ProjectRelease parity), so there is no approval snapshot to go stale —
``results_revision`` equality subsumes every post-export grade change
because each grade write bumps it atomically. Learners without a
submitted attempt produce no item and are never silently zeroed;
submitted attempts with incomplete grading block the export until staff
finish manual review.
"""

import csv
import io
import json
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.db import transaction
from django.db.models import Count, F
from django.utils import timezone

from apps.accounts.models import User
from apps.courses.models import CourseMember
from apps.jobs.models import Job, JobItem
from apps.jobs.registry import register_job_kind
from apps.lms.models import Enrollment
from apps.penalties import services as penalties_services
from apps.quizzes import extensions as quiz_extensions
from apps.quizzes import grading
from apps.quizzes import services as quiz_services
from apps.quizzes.models import (
    Quiz,
    QuizAnswerGrade,
    QuizAttempt,
    QuizExportBatch,
    QuizExportItem,
    QuizQuestion,
    QuizResponse,
)
from config.exceptions import ConflictError

KIND_EXPORT = "quizzes.export"


def _export_destination(quiz: Quiz) -> dict[str, Any] | None:
    """The LMS write target an export batch binds to.

    Identity is provider + connection base URL + external course id +
    the linked assignment's external id — the fields that determine
    where totals would be written. Unlike the project/grading version
    this also binds ``external_course_id`` so a course relink to a
    different LMS course on the same connection is detected.
    """
    course = quiz.course
    connection = course.lms_connection
    if connection is None or not quiz.assignment.lms_linked:
        return None
    return {
        "provider": connection.provider,
        "base_url": connection.base_url,
        "external_course_id": course.external_course_id,
        "external_assignment_id": quiz.assignment.external_assignment_id,
    }


def export_state(quiz: Quiz) -> dict[str, Any]:
    """Release flag, results revision, and LMS destination for the UI."""
    destination = _export_destination(quiz)
    return {
        "released": grading.release_for(quiz) is not None,
        "results_revision": quiz.results_revision,
        "destination": (
            {**destination, "name": quiz.assignment.name} if destination is not None else None
        ),
    }


_POINTS_QUANTUM = Decimal("0.01")


def _attempt_totals(attempt: QuizAttempt) -> dict[str, Any]:
    return grading.grade_totals(attempt)


def _quiz_attempt_totals(quiz: Quiz, attempts: list[QuizAttempt]) -> dict[int, dict[str, Any]]:
    """Bulk equivalent of ``grading.grade_totals`` for one quiz's attempts.

    Same semantics — excluded rows leave both totals, ungraded rows count
    toward ``possible`` and ``ungraded``, and leaves with no grade row
    count as ungraded — computed in two queries instead of 2N. Used on
    roster-wide paths that run under the quiz row lock or serve the
    staff CSV.
    """
    attempt_ids = [a.id for a in attempts]
    leaf_ids = set(
        QuizQuestion.objects.filter(quiz=quiz, question_type__isnull=False).values_list(
            "id", flat=True
        )
    )
    grades_by_attempt: dict[int, list[QuizAnswerGrade]] = {}
    for g in QuizAnswerGrade.objects.filter(attempt_id__in=attempt_ids):
        grades_by_attempt.setdefault(g.attempt_id, []).append(g)
    # ADR 0117: penalty derives from each attempt's receipt time vs the
    # learner's effective due — resolved in bulk for the whole quiz.
    dues = quiz_extensions.effective_dues_for_enrollments(quiz, [a.enrollment_id for a in attempts])
    out: dict[int, dict[str, Any]] = {}
    for attempt in attempts:
        earned = Decimal("0")
        possible = Decimal("0")
        ungraded = 0
        seen: set[int] = set()
        for g in grades_by_attempt.get(attempt.id, []):
            # ``seen`` tracks every grade row (excluded included) so a
            # leaf whose only row is excluded is not double-counted as
            # missing — matching ``grading.grade_totals``.
            seen.add(g.question_id)
            if g.state == QuizAnswerGrade.State.EXCLUDED:
                continue
            possible += g.max_points
            if g.state == QuizAnswerGrade.State.GRADED and g.points is not None:
                earned += g.points
            else:
                ungraded += 1
        ungraded += len(leaf_ids - seen)
        penalty = penalties_services.compute_penalty(
            policy=quiz.late_penalty if quiz.allow_late_submissions else None,
            submitted_at=attempt.submitted_at,
            due_at=dues.get(attempt.enrollment_id),
            earned=earned,
            possible=possible,
        )
        out[attempt.id] = {
            "earned": str(earned.quantize(_POINTS_QUANTUM, rounding=ROUND_HALF_UP)),
            "possible": str(possible.quantize(_POINTS_QUANTUM, rounding=ROUND_HALF_UP)),
            "ungraded": ungraded,
            "complete": ungraded == 0,
            "late": penalty["late"],
            "late_penalty": penalty["penalty"],
            "adjusted": penalty["adjusted"],
        }
    return out


def _roster_dispositions(quiz: Quiz) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Classify every active enrollment for export.

    Returns ``(targets, snapshot_rows)``: ``targets`` are submitted
    attempts whose grade totals are complete (exportable); every active
    enrollment appears in ``snapshot_rows`` with its disposition so the
    batch audit accounts for the whole roster — exported, no submitted
    attempt, in-progress only, or submitted-but-incomplete (which blocks
    ``start_export`` before this is persisted).
    """
    enrollments = list(
        Enrollment.objects.filter(course=quiz.course, state=Enrollment.State.ACTIVE)
        .select_related("student", "course")
        .order_by("id")
    )
    enrollments.sort(key=lambda e: (e.display_name.casefold(), e.id))
    attempts = {
        a.enrollment_id: a
        for a in QuizAttempt.objects.filter(quiz=quiz, enrollment__in=enrollments)
    }
    totals_by_attempt = _quiz_attempt_totals(quiz, list(attempts.values()))
    targets: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    for enrollment in enrollments:
        attempt = attempts.get(enrollment.id)
        row: dict[str, Any] = {
            "enrollment_id": enrollment.id,
            "student_name": enrollment.student.name,
            "provider_user_id": enrollment.student.provider_user_id,
            "attempt_id": None,
            "disposition": "no_attempt",
            "total": None,
        }
        if attempt is not None:
            row["attempt_id"] = attempt.id
            if attempt.state == QuizAttempt.State.SUBMITTED:
                totals = totals_by_attempt[attempt.id]
                if totals["complete"]:
                    row["disposition"] = "exported"
                    row["total"] = totals["adjusted"]
                    targets.append(
                        {
                            "enrollment": enrollment,
                            "attempt": attempt,
                            "total": Decimal(totals["adjusted"]),
                        }
                    )
                else:
                    row["disposition"] = "incomplete"
            else:
                row["disposition"] = "in_progress"
        rows.append(row)
    return targets, rows


def _enqueue_export(batch: QuizExportBatch, *, actor: User) -> Job:
    """Attach ``batch`` to the course's active export job (or a new one).

    Same dedup/ensure pattern as ``projects.export._enqueue_export``: one
    active ``quizzes.export`` job per course shared by all of the
    course's quizzes; items and the post-commit dispatch publish
    atomically.
    """
    from apps.jobs.services import create_job

    course = batch.quiz.course
    for _attempt in range(2):
        with transaction.atomic():
            job, _created = create_job(kind=KIND_EXPORT, actor=actor, course=course)
            locked = Job.objects.select_for_update().get(pk=job.pk)
            if locked.status in Job.ACTIVE_STATUSES:
                _ensure_export_items(locked, batch)
                QuizExportBatch.objects.filter(pk=batch.pk).update(job=locked)
                batch.job = locked
                return locked
    QuizExportBatch.objects.filter(pk=batch.pk).update(job=job)
    batch.job = job
    return job


def _ensure_export_items(job: Job, batch: QuizExportBatch) -> None:
    """Append JobItems for ``batch``'s pending items missing from ``job``."""
    existing = set(JobItem.objects.filter(job=job).values_list("key", flat=True))
    max_pos = (
        JobItem.objects.filter(job=job)
        .order_by("-position")
        .values_list("position", flat=True)
        .first()
    )
    position = (max_pos or 0) + 1
    added = 0
    for export_item in batch.items.filter(status=QuizExportItem.Status.PENDING).order_by(
        "position", "id"
    ):
        key = str(export_item.pk)
        if key in existing:
            continue
        JobItem.objects.create(job=job, key=key, position=position)
        position += 1
        added += 1
    if added:
        Job.objects.filter(pk=job.pk).update(total_items=F("total_items") + added)


def _quiz_export_item_keys(course: Any, lms_connection: Any) -> list[str]:
    """Resolver: one item per pending export item across the course's quizzes."""
    if course is None:
        return []
    return [
        str(pk)
        for pk in QuizExportItem.objects.filter(
            batch__quiz__course=course, status=QuizExportItem.Status.PENDING
        ).values_list("pk", flat=True)
    ]


def start_export(*, quiz: Quiz, actor: User) -> QuizExportBatch:
    """Create an export batch bound to the current released state.

    Runs under the quiz row lock: release presence, destination, and the
    per-enrollment snapshot are captured atomically. Only submitted
    attempts with complete grade totals become items — learners with no
    attempt or in-progress work produce no item and are never zeroed
    (PLAN.md §3). A submitted attempt with ungraded leaves blocks the
    export until staff finish manual review.
    """
    with transaction.atomic():
        locked = (
            Quiz.objects.select_for_update(of=("self",))
            .select_related("course__lms_connection", "assignment", "release")
            .get(pk=quiz.pk)
        )
        release = grading.release_for(locked)
        if release is None:
            raise ConflictError("Release grades before exporting to the LMS.")
        destination = _export_destination(locked)
        course = locked.course
        if destination is None or not course.external_course_id:
            raise ConflictError("This quiz is not linked to an LMS course.")

        targets, snapshot_rows = _roster_dispositions(locked)
        incomplete = [r for r in snapshot_rows if r["disposition"] == "incomplete"]
        if incomplete:
            raise ConflictError(
                "Export is blocked while "
                f"{len(incomplete)} submitted attempt(s) have ungraded questions; "
                "finish manual grading first."
            )

        batch = QuizExportBatch.objects.create(
            quiz=locked,
            release=release,
            requested_by=actor,
            results_revision=locked.results_revision,
            destination=destination,
            snapshot={"students": snapshot_rows},
        )
        for position, target in enumerate(targets):
            enrollment = target["enrollment"]
            QuizExportItem.objects.create(
                batch=batch,
                attempt=target["attempt"],
                enrollment=enrollment,
                position=position,
                student_name=enrollment.student.name,
                provider_user_id=enrollment.student.provider_user_id,
                intended_total=target["total"],
            )
        _enqueue_export(batch, actor=actor)
        return batch


def _finish_export_item(export_item: QuizExportItem, status: str, *, error: str = "") -> None:
    QuizExportItem.objects.filter(pk=export_item.pk).update(
        status=status,
        error=error[:2000],
        finished_at=timezone.now(),
        updated_at=timezone.now(),
    )
    if status == QuizExportItem.Status.ACCEPTED:
        # ADR 0085: an accepted write supersedes this learner's stale
        # marks — but only proves LMS holds THIS item's
        # intended_total. When grading state moved while the write was
        # in flight (e.g. a regrade resolution landed), re-derive the
        # mark against the now-latest accepted item so a newer
        # divergence is never silently erased.
        QuizExportItem.objects.filter(
            batch__quiz_id=export_item.batch.quiz_id,
            provider_user_id=export_item.provider_user_id,
            needs_reexport=True,
        ).update(needs_reexport=False, updated_at=timezone.now())
        quiz = Quiz.objects.filter(pk=export_item.batch.quiz_id).first()
        attempt = export_item.attempt
        if (
            quiz is not None
            and attempt is not None
            and quiz.results_revision != export_item.batch.results_revision
        ):
            mark_reexport_if_changed(quiz=quiz, attempt=attempt)


def mark_reexport_if_changed(*, quiz: Quiz, attempt: QuizAttempt) -> None:
    """Flag the learner's latest accepted export item when their current
    total differs from what LMS received (ADR 0085).

    "Previously exported" means the learner's latest ``ACCEPTED``
    ``QuizExportItem`` across this quiz's batches — in-flight, failed,
    and unreconciled items are not exported state and resolve through
    the existing reconcile path. The comparison is against the item's
    stored ``intended_total`` snapshot, so a resolution that nets to
    the same total marks nothing — and a later resolution that
    reconverges the total clears the mark. An incomplete grading state
    cannot reproduce an approved total, so it always marks.
    """
    enrollment = attempt.enrollment
    provider_user_id = enrollment.student.provider_user_id if enrollment is not None else ""
    if not provider_user_id:
        return
    item = (
        QuizExportItem.objects.filter(
            batch__quiz=quiz,
            provider_user_id=provider_user_id,
            status=QuizExportItem.Status.ACCEPTED,
        )
        .order_by("-id")
        .first()
    )
    if item is None:
        return
    totals = _attempt_totals(attempt)
    current = Decimal(str(totals["adjusted"])) if totals["complete"] else None
    QuizExportItem.objects.filter(pk=item.pk).update(
        needs_reexport=current != item.intended_total,
        updated_at=timezone.now(),
    )


def _export_item_recheck(export_item: QuizExportItem) -> str | None:
    """Return a reason the item's write must not proceed, else None.

    ADR 0036: before EVERY remote write, re-verify from fresh state —
    release still present, bound ``results_revision``, destination, and
    the learner's roster membership/provider target plus the attempt's
    approved total. ``results_revision`` equality subsumes every grade
    mutation because each bumps it atomically; the totals recheck is
    defense against drift the revision cannot see (e.g. restored rows).
    """
    batch = export_item.batch
    quiz = (
        Quiz.objects.select_related("course__lms_connection", "assignment", "release")
        .filter(pk=batch.quiz_id)
        .first()
    )
    if quiz is None:
        return "quiz_removed"
    course = quiz.course
    connection = course.lms_connection
    if connection is None or not course.external_course_id:
        return "destination_removed"
    if grading.release_for(quiz) is None:
        return "release_missing"
    if _export_destination(quiz) != batch.destination:
        return "destination_changed"
    if quiz.results_revision != batch.results_revision:
        return "revision_changed"
    # The item's stored target must still equal what the bound snapshot
    # approved — a tampered or drifted item can never send an unapproved
    # score.
    approved = None
    for s in (batch.snapshot or {}).get("students", []):
        if s.get("enrollment_id") == export_item.enrollment_id:
            approved = s
            break
    attempt = export_item.attempt
    totals = _attempt_totals(attempt) if attempt is not None else None
    if (
        approved is None
        or approved.get("disposition") != "exported"
        or approved.get("total") is None
        or Decimal(str(approved["total"])) != export_item.intended_total
        or approved.get("attempt_id") != export_item.attempt_id
        or attempt is None
        or attempt.state != QuizAttempt.State.SUBMITTED
        or totals is None
        or not totals["complete"]
        or Decimal(str(totals["adjusted"])) != export_item.intended_total
    ):
        return "snapshot_mismatch"
    # Membership + provider target rechecked per write.
    enrollment = export_item.enrollment
    if enrollment is None or enrollment.state != Enrollment.State.ACTIVE:
        return "membership_changed"
    if enrollment.student.provider_user_id != export_item.provider_user_id:
        return "target_changed"
    if enrollment.student.connection_id is None or enrollment.student.manually_added:
        return "roster_row_not_lms_exportable"
    return None


def export_quiz_item(item: Any, _job: Any) -> None:
    """JobItem handler: one approved learner total → one remote write.

    Same outcome taxonomy as ``projects.export.export_project_item``:
    ``ACCEPTED`` on success, ``UNCERTAIN`` on ambiguous provider failure
    (never auto-retried — ADR 0035), ``FAILED`` on definite rejection,
    ``NOT_SENT`` when invalidated. Unexpected errors are recorded then
    re-raised so the JobItem fails honestly.
    """
    from apps.jobs.services import sanitize_error
    from apps.lms.adapter import LMSAmbiguousError, LMSError
    from apps.lms.registry import adapter_for_connection

    try:
        export_item = (
            QuizExportItem.objects.select_related(
                "batch__quiz__assignment__course__lms_connection",
                "attempt",
                "enrollment__student",
            )
            .filter(pk=int(item.key))
            .first()
        )
    except (TypeError, ValueError):
        export_item = None
    if export_item is None:
        return
    if export_item.status == QuizExportItem.Status.SENT:
        # A previous delivery dispatched the write but never recorded
        # the outcome (worker loss): the remote state is unknowable —
        # mark uncertain for reconciliation, never blindly rewrite.
        _finish_export_item(
            export_item,
            QuizExportItem.Status.UNCERTAIN,
            error="Worker lost after dispatch; remote outcome unknown.",
        )
        return
    if export_item.status != QuizExportItem.Status.PENDING:
        return

    reason = _export_item_recheck(export_item)
    if reason is not None:
        _finish_export_item(
            export_item,
            QuizExportItem.Status.NOT_SENT,
            error=f"Export invalidated: {reason}.",
        )
        return

    batch = export_item.batch
    quiz = batch.quiz
    course = quiz.course
    connection = course.lms_connection
    assert connection is not None  # recheck guarantees it
    assert course.external_course_id  # recheck guarantees it

    QuizExportItem.objects.filter(pk=export_item.pk).update(
        status=QuizExportItem.Status.SENT,
        attempts=F("attempts") + 1,
        sent_at=timezone.now(),
        updated_at=timezone.now(),
    )
    try:
        adapter = adapter_for_connection(connection)
        # Total-only passback: no comment is ever sent (PLAN.md §3).
        adapter.update_grade(
            course.external_course_id,
            quiz.assignment.external_assignment_id,
            export_item.provider_user_id,
            export_item.intended_total,
        )
    except LMSAmbiguousError as exc:
        _finish_export_item(export_item, QuizExportItem.Status.UNCERTAIN, error=sanitize_error(exc))
    except LMSError as exc:
        _finish_export_item(export_item, QuizExportItem.Status.FAILED, error=sanitize_error(exc))
    except Exception as exc:
        _finish_export_item(export_item, QuizExportItem.Status.FAILED, error=sanitize_error(exc))
        raise
    else:
        _finish_export_item(export_item, QuizExportItem.Status.ACCEPTED)


def _batch_outcome_counts(batch: QuizExportBatch) -> dict[str, int]:
    counts = {status: 0 for status, _label in QuizExportItem.Status.choices}
    for row in QuizExportItem.objects.filter(batch=batch).values("status").annotate(n=Count("id")):
        counts[row["status"]] = row["n"]
    return counts


def export_batch_status(batch: QuizExportBatch) -> str:
    """Derived batch status: job state while active, else item outcomes."""
    job = batch.job
    if job is not None and job.status in Job.ACTIVE_STATUSES:
        return job.status
    if job is not None and job.status == Job.Status.CANCELLED:
        return "cancelled"
    counts = _batch_outcome_counts(batch)
    total = sum(counts.values())
    accepted = counts[QuizExportItem.Status.ACCEPTED]
    if total == 0 or accepted == total:
        return "succeeded"
    if accepted == 0:
        return "failed"
    return "partial"


def _export_items_abandoned(job: Any, keys: Any, reason: str) -> None:
    """Mark pending items terminal when their JobItems are skipped.

    Job cancellation or requester revocation abandons items without
    running the handler; without this hook the items would stay
    ``pending`` and a later job's resolver could pick them up — sending
    writes the instructor never re-authorized (ADR 0036).
    """
    pks = [int(k) for k in keys if str(k).isdigit()]
    if not pks:
        return
    QuizExportItem.objects.filter(pk__in=pks, status=QuizExportItem.Status.PENDING).update(
        status=QuizExportItem.Status.NOT_SENT,
        error=f"Export {reason} before this item ran.",
        finished_at=timezone.now(),
        updated_at=timezone.now(),
    )


def _needs_reexport_counts(batch_ids: list[int]) -> dict[int, int]:
    return {
        row["batch_id"]: row["n"]
        for row in QuizExportItem.objects.filter(batch_id__in=batch_ids, needs_reexport=True)
        .values("batch_id")
        .annotate(n=Count("id"))
    }


def export_batches(*, quiz: Quiz) -> list[dict[str, Any]]:
    """Export batch summaries newest-first for the staff UI."""
    batches = list(
        QuizExportBatch.objects.filter(quiz=quiz)
        .select_related("job", "release", "requested_by", "quiz__assignment")
        .order_by("-created_at", "-pk")[:20]
    )
    reexport_counts = _needs_reexport_counts([b.pk for b in batches])
    return [
        {
            "id": b.pk,
            "quiz_id": b.quiz_id,
            "status": export_batch_status(b),
            "results_revision": b.results_revision,
            "destination": {**b.destination, "name": b.quiz.assignment.name},
            "requested_by_email": b.requested_by.email if b.requested_by else None,
            "created_at": b.created_at,
            "outcome_counts": _batch_outcome_counts(b),
            "snapshot_counts": _snapshot_counts(b.snapshot),
            "needs_reexport_count": reexport_counts.get(b.pk, 0),
        }
        for b in batches
    ]


def _snapshot_counts(snapshot: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in (snapshot or {}).get("students", []):
        disposition = row.get("disposition", "unknown")
        counts[disposition] = counts.get(disposition, 0) + 1
    return counts


def _export_item_display_name(item: QuizExportItem) -> str:
    """Staff-facing name for an export item: the enrollment's display
    name (anonymized when the course setting is on). The stored
    ``student_name`` snapshot is the audit record and stays real; it is
    only the fallback when the enrollment link was deleted."""
    if item.enrollment is not None:
        return item.enrollment.display_name
    if item.attempt is not None and item.attempt.enrollment is not None:
        return item.attempt.enrollment.display_name
    return item.student_name


def export_batch_detail(*, quiz: Quiz, batch_id: int) -> dict[str, Any] | None:
    """One batch with its per-learner outcomes, or None when absent."""
    batch = (
        QuizExportBatch.objects.filter(pk=batch_id, quiz=quiz)
        .select_related("job", "release", "requested_by")
        .first()
    )
    if batch is None:
        return None
    export_items = sorted(
        batch.items.select_related(
            "enrollment__student",
            "enrollment__course",
            "attempt__enrollment__student",
            "attempt__enrollment__course",
        ).all(),
        key=lambda i: (_export_item_display_name(i).casefold(), i.pk),
    )
    items = [
        {
            "id": i.pk,
            "attempt_id": i.attempt_id,
            "enrollment_id": i.enrollment_id,
            "student_name": _export_item_display_name(i),
            "provider_user_id": i.provider_user_id,
            "intended_total": str(i.intended_total),
            "status": i.status,
            "attempts": i.attempts,
            "error": i.error or None,
            "needs_reexport": i.needs_reexport,
        }
        for i in export_items
    ]
    return {
        "id": batch.pk,
        "quiz_id": batch.quiz_id,
        "status": export_batch_status(batch),
        "job_status": batch.job.status if batch.job else None,
        "results_revision": batch.results_revision,
        "destination": {**batch.destination, "name": batch.quiz.assignment.name},
        "release_id": batch.release_id,
        "requested_by_email": batch.requested_by.email if batch.requested_by else None,
        "created_at": batch.created_at,
        "outcome_counts": _batch_outcome_counts(batch),
        "snapshot_counts": _snapshot_counts(batch.snapshot),
        "needs_reexport_count": sum(1 for i in items if i["needs_reexport"]),
        "items": items,
    }


def _remote_submissions_by_user(
    adapter: Any, *, course_id: str, assignment_id: str
) -> dict[str, Any]:
    """Provider submissions for the export target, keyed by user id.

    Reuses the grading export's read-back pagination (ADR 0035): the
    highest-attempt record per user wins so read-back resolves the
    current remote state.
    """
    from apps.grading.services import _remote_submissions_by_user as _grading_remote

    return _grading_remote(adapter, course_id=course_id, assignment_id=assignment_id)


def _reconcile_uncertain_items(batch: QuizExportBatch) -> None:
    """Read-back reconcile a batch's UNCERTAIN items (ADR 0035).

    Remote score equal to the approved total → ``ACCEPTED``; definite
    absence or a different remote value → ``FAILED`` (retryable); a
    failed read-back leaves the item ``UNCERTAIN`` — it is never
    blindly rewritten.
    """
    from apps.jobs.services import sanitize_error
    from apps.lms.registry import adapter_for_connection

    uncertain = list(batch.items.filter(status=QuizExportItem.Status.UNCERTAIN))
    if not uncertain:
        return
    quiz = (
        Quiz.objects.select_related("course__lms_connection", "assignment")
        .filter(pk=batch.quiz_id)
        .first()
    )
    course = quiz.course if quiz is not None else None
    connection = course.lms_connection if course is not None else None
    # The read-back must hit the SAME LMS the write went to: if the
    # connection/provider/base URL or assignment target changed since
    # the batch was bound, reconciling against the current destination
    # could misstate the original write's outcome.
    destination = _export_destination(quiz) if quiz is not None else None
    if (
        course is None
        or connection is None
        or not course.external_course_id
        or destination != batch.destination
    ):
        for item in uncertain:
            QuizExportItem.objects.filter(pk=item.pk).update(
                error=(
                    f"{item.error} Reconciliation skipped: the LMS "
                    "destination no longer matches this export's bound "
                    "target; the original write cannot be verified."
                ).strip()[:2000],
                updated_at=timezone.now(),
            )
        return
    try:
        adapter = adapter_for_connection(connection)
        remote = _remote_submissions_by_user(
            adapter,
            course_id=course.external_course_id,
            assignment_id=str(batch.destination.get("external_assignment_id", "")),
        )
    except Exception as exc:
        detail = sanitize_error(exc)
        for item in uncertain:
            QuizExportItem.objects.filter(pk=item.pk).update(
                error=(f"{item.error} Reconciliation failed: {detail}".strip())[:2000],
                updated_at=timezone.now(),
            )
        return
    for item in uncertain:
        submission = remote.get(item.provider_user_id)
        if submission is None:
            _finish_export_item(
                item,
                QuizExportItem.Status.FAILED,
                error="Reconciled: no remote submission found; the write did not land.",
            )
        elif submission.score is not None and submission.score == item.intended_total:
            _finish_export_item(
                item,
                QuizExportItem.Status.ACCEPTED,
                error="Reconciled: remote score matches the approved total.",
            )
        else:
            _finish_export_item(
                item,
                QuizExportItem.Status.FAILED,
                error=(
                    f"Reconciled: remote score {submission.score} differs from "
                    f"approved {item.intended_total}."
                ),
            )


def reconcile_export(*, quiz: Quiz, batch_id: int) -> QuizExportBatch | None:
    """Reconcile a batch's UNCERTAIN items via provider read-back.

    Read-only against the provider — safe to run while other export
    work is in flight, and it never triggers a remote write.
    """
    batch = QuizExportBatch.objects.filter(pk=batch_id, quiz=quiz).first()
    if batch is None:
        return None
    _reconcile_uncertain_items(batch)
    return batch


def retry_export(*, quiz: Quiz, batch_id: int, actor: User) -> QuizExportBatch | None:
    """Re-enqueue a batch's FAILED items for another write attempt.

    Only definite failures retry, and only while the batch's bound
    release, revision, and destination are still current — anything
    else requires a new export (ADR 0035/0036). ``UNCERTAIN`` items are
    never retried directly; they must be reconciled first.
    """
    with transaction.atomic():
        locked = Quiz.objects.select_for_update().get(pk=quiz.pk)
        batch = QuizExportBatch.objects.select_for_update().filter(pk=batch_id, quiz=locked).first()
        if batch is None:
            return None
        job = batch.job
        if job is not None and job.status in Job.ACTIVE_STATUSES:
            raise ConflictError("This export is still running; wait for it to finish.")
        if (
            grading.release_for(locked) is None
            or locked.results_revision != batch.results_revision
            or _export_destination(locked) != batch.destination
        ):
            raise ConflictError(
                "The released state this export was bound to is no longer "
                "current; grades changed since — start a new export."
            )
        failed = batch.items.filter(status=QuizExportItem.Status.FAILED)
        if not failed.exists():
            raise ConflictError("This export has no failed items to retry.")
        QuizExportItem.objects.filter(
            pk__in=failed.values("pk"), status=QuizExportItem.Status.FAILED
        ).update(
            status=QuizExportItem.Status.PENDING,
            error="",
            finished_at=None,
            updated_at=timezone.now(),
        )
        _enqueue_export(batch, actor=actor)
        return batch


# --- Responses/scores CSV (staff) ------------------------------------------


def _response_summary(response: QuizResponse | None, node: dict[str, Any]) -> str:
    """Compact staff-facing answer text for the CSV ``response`` column."""
    if response is None:
        return ""
    if response.file_object_key:
        return response.file_filename or "(file)"
    payload = response.payload or {}
    if not payload:
        return ""
    qtype = node.get("question_type")
    if qtype in {"short_answer", "essay", "numeric"}:
        return str(payload.get("text") or payload.get("value") or "")
    if qtype == "true_false":
        answer = payload.get("answer")
        return {True: "True", False: "False"}.get(answer, "")  # type: ignore[arg-type]
    if qtype in {"multiple_choice", "ordering"}:
        option_ids = payload.get("option_ids") or []
        labels = {str(o["id"]): o["text"] for o in node.get("options") or []}
        return "; ".join(str(labels.get(str(oid), oid)) for oid in option_ids)
    if qtype == "matching":
        matches = payload.get("matches") or {}
        items = {str(m["id"]): m for m in node.get("match_items") or []}
        pairs = []
        for item_id, right in sorted(
            matches.items(),
            key=lambda kv: items.get(kv[0], {}).get("position", 0),
        ):
            item = items.get(item_id, {})
            pairs.append(f"{item.get('left', item_id)}={right}")
        return "; ".join(pairs)
    return json.dumps(payload, sort_keys=True)[:500]


def _write_csv_row(writer: Any, values: list[Any]) -> None:
    """Write one CSV row with spreadsheet-formula escaping on every cell."""
    from apps.grading.services import _formula_escape

    writer.writerow([_formula_escape(str(v)) for v in values])


def attempts_csv(*, quiz: Quiz) -> str:
    """CSV of every attempt's per-leaf responses and grades (staff).

    One row per ``(attempt, leaf question)`` in authored document order,
    plus the attempt's grade totals are repeated per row for pivoting.
    File answers contribute their stored filename, never bytes.
    """
    leaves = [
        node
        for node in quiz_services.questions_document(quiz)
        if node.get("question_type") is not None
    ]
    leaf_ids = [node["id"] for node in leaves]
    leaf_by_id = {node["id"]: node for node in leaves}
    attempts = list(
        QuizAttempt.objects.filter(quiz=quiz).select_related(
            "enrollment__student", "enrollment__course"
        )
    )
    # Sort by display name in Python: ordering by the real name would
    # leak the real-name ordering to staff under anonymous grading
    # (same rule as ``grading.services.review_csv``, ADR 0065).
    attempts.sort(key=lambda a: (a.enrollment.display_name.casefold(), a.id))
    totals_by_attempt = _quiz_attempt_totals(quiz, attempts)
    responses = {
        (r.attempt_id, r.question_id): r
        for r in QuizResponse.objects.filter(
            attempt__in=attempts, question_id__in=leaf_ids
        ).select_related("question")
    }
    grades = {
        (g.attempt_id, g.question_id): g
        for g in QuizAnswerGrade.objects.filter(attempt__in=attempts, question_id__in=leaf_ids)
    }
    buf = io.StringIO()
    writer = csv.writer(buf)
    _write_csv_row(
        writer,
        [
            "student_name",
            "anon_id",
            "attempt_state",
            "submitted_at",
            "earned",
            "possible",
            "ungraded",
            "late_penalty",
            "adjusted",
            "question",
            "question_type",
            "response",
            "points_earned",
            "max_points",
            "grade_state",
            "grade_source",
            "grade_comment",
        ],
    )
    for attempt in attempts:
        totals = totals_by_attempt[attempt.id]
        for qid in leaf_ids:
            node = leaf_by_id[qid]
            grade = grades.get((attempt.id, qid))
            _write_csv_row(
                writer,
                [
                    attempt.enrollment.display_name,
                    attempt.enrollment.anon_id or "",
                    attempt.state,
                    attempt.submitted_at.isoformat() if attempt.submitted_at else "",
                    totals["earned"],
                    totals["possible"],
                    totals["ungraded"],
                    totals.get("late_penalty", "0.00"),
                    totals.get("adjusted", totals["earned"]),
                    node.get("title") or "",
                    node.get("question_type") or "",
                    _response_summary(responses.get((attempt.id, qid)), node),
                    str(grade.points) if grade and grade.points is not None else "",
                    str(grade.max_points) if grade else "",
                    grade.state if grade else "ungraded",
                    grade.source if grade and grade.source else "",
                    (grade.comment or "") if grade else "",
                ],
            )
    return buf.getvalue()


register_job_kind(
    KIND_EXPORT,
    export_quiz_item,
    item_keys=_quiz_export_item_keys,
    on_abandoned=_export_items_abandoned,
    member_roles=(CourseMember.Role.INSTRUCTOR, CourseMember.Role.TA),
)


__all__ = [
    "KIND_EXPORT",
    "attempts_csv",
    "export_batch_detail",
    "export_batch_status",
    "export_batches",
    "export_quiz_item",
    "export_state",
    "mark_reexport_if_changed",
    "reconcile_export",
    "retry_export",
    "start_export",
]
