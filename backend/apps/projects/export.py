"""Review approval and controlled LMS export for code projects (P17-02).

Mirrors the Phase 9 grading export policies (ADR 0035/0036) adapted to
the code-project domain: an instructor approves the exact current
best-attempt selection (``ProjectReviewApproval`` bound to
``results_revision`` + LMS destination), then an explicit export action
creates a ``ProjectExportBatch`` whose per-learner ``ProjectExportItem``
rows carry immutable approved targets. The ``projects.export`` job kind
re-verifies revision/approval/destination/membership/snapshot before
EVERY remote write, records ``SENT`` before dispatch so worker loss
leaves an auditable ambiguous state, and reconciles ``UNCERTAIN`` items
by provider read-back — never blindly rewriting.

Code totals are already on the linked assignment's score scale: publish
validation requires combined test+criterion points to equal the LMS
assignment's ``points_possible``, so ``combined_total`` maps directly.
Code submissions are never treated as PDF exam results — this module
touches only ``projects.*`` models and the shared LMS adapter.
"""

from decimal import Decimal
from typing import Any

from django.db import transaction
from django.db.models import Count, F
from django.utils import timezone

from apps.accounts.models import User
from apps.courses.models import CourseMember
from apps.jobs.models import Job, JobItem
from apps.jobs.registry import register_job_kind
from apps.lms.models import Enrollment
from apps.projects import selection
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ProjectExportBatch,
    ProjectExportItem,
    ProjectReviewApproval,
)
from config.exceptions import ConflictError

KIND_EXPORT = "projects.export"


def _export_destination(project: CodeProject) -> dict[str, Any] | None:
    """The LMS write target an approval/batch binds to.

    Identity is provider + connection base URL + the linked assignment's
    external id — the fields that determine where totals would be
    written (same rule as ``grading.services._export_destination``).
    """
    connection = project.course.lms_connection
    if connection is None or not project.assignment.lms_linked:
        return None
    return {
        "provider": connection.provider,
        "base_url": connection.base_url,
        "external_assignment_id": project.assignment.external_assignment_id,
    }


def review_approval_state(*, project: CodeProject) -> dict[str, Any]:
    """Latest review approval plus its currency against live state.

    An approval is current only while its bound ``results_revision``
    equals the project's current one, its bound destination matches the
    course's current LMS connection/target, and the published version
    it snapshotted is still active — any score, selection, membership,
    or configuration change invalidates it without deleting the audit
    record.
    """
    approval = project.review_approvals.first()
    approval_current = False
    if approval is not None:
        approval_current = (
            approval.results_revision == project.results_revision
            and approval.version
            == (project.active_version.version if project.active_version else -1)
            and (approval.snapshot or {}).get("destination") == _export_destination(project)
        )
    return {
        "results_revision": project.results_revision,
        "approval": approval,
        "approval_current": approval_current,
        "destination": _export_destination(project),
    }


def approve_review(*, project: CodeProject, actor: User) -> ProjectReviewApproval:
    """Record instructor acknowledgment of the exact current selection.

    Runs under the project row lock shared with every results-relevant
    mutation (run persistence, regrade writes, manual-score saves,
    publish/unpublish all bump ``results_revision`` inside it), so the
    bound revision can never describe a state the instructor did not
    see. Blocked while the project is unpublished or any learner's
    selection still waits on regrades.
    """
    with transaction.atomic():
        locked = (
            CodeProject.objects.select_for_update(of=("self",))
            .select_related("active_version", "course__lms_connection", "assignment")
            .get(pk=project.pk)
        )
        version = locked.active_version
        if version is None:
            raise ConflictError("Publish a project version before approving results.")
        students = selection.selection_students(locked, version)
        pending = [s for s in students if s["state"] == "regrade_pending"]
        if pending:
            raise ConflictError(
                "Review approval is blocked while regrades are still pending "
                f"for {len(pending)} learner(s)."
            )
        incomplete = [s for s in students if s["state"] == "incomplete"]
        if incomplete:
            # An incomplete selected attempt (ungraded or stale-carried
            # criteria) blocks approval — the approved state must be
            # fully gradable, and missing work is never silently zeroed
            # (PLAN.md §3, issue #147).
            raise ConflictError(
                "Review approval is blocked while "
                f"{len(incomplete)} learner(s) have incomplete results; "
                "finish manual grading first."
            )
        destination = _export_destination(locked)
        # Audit snapshots keep the learner's real name even when the
        # course anonymizes staff views (ADR 0065); ``student_name`` on
        # the selection dicts is the display name.
        real_names = {
            e.pk: e.student.name
            for e in Enrollment.objects.filter(
                pk__in=[s["enrollment_id"] for s in students]
            ).select_related("student")
        }
        snapshot_students = [
            {
                "enrollment_id": s["enrollment_id"],
                "attempt_id": s["selected_attempt_id"],
                "student_name": real_names.get(s["enrollment_id"], s["student_name"]),
                "provider_user_id": s["provider_user_id"],
                "group_id": s.get("group_id"),
                "state": s["state"],
                "total": (
                    s.get("adjusted_total") or s["combined_total"]
                    if s["state"] == "complete"
                    else None
                ),
            }
            for s in students
        ]
        return ProjectReviewApproval.objects.create(
            project=locked,
            approved_by=actor,
            results_revision=locked.results_revision,
            version=version.version,
            snapshot={
                "counts": selection.selection_counts(students),
                "students": snapshot_students,
                "destination": destination,
            },
        )


def _enqueue_export(batch: ProjectExportBatch, *, actor: User) -> Job:
    """Attach ``batch`` to the course's active export job (or a new one).

    Same dedup/ensure pattern as ``grading.services._enqueue_export``:
    one active ``projects.export`` job per course shared by all of the
    course's code projects; items and the post-commit dispatch publish
    atomically.
    """
    from apps.jobs.services import create_job

    course = batch.project.course
    for _attempt in range(2):
        with transaction.atomic():
            job, _created = create_job(kind=KIND_EXPORT, actor=actor, course=course)
            locked = Job.objects.select_for_update().get(pk=job.pk)
            if locked.status in Job.ACTIVE_STATUSES:
                _ensure_export_items(locked, batch)
                ProjectExportBatch.objects.filter(pk=batch.pk).update(job=locked)
                batch.job = locked
                return locked
    ProjectExportBatch.objects.filter(pk=batch.pk).update(job=job)
    batch.job = job
    return job


def _ensure_export_items(job: Job, batch: ProjectExportBatch) -> None:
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
    for export_item in batch.items.filter(status=ProjectExportItem.Status.PENDING).order_by(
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


def _project_export_item_keys(course: Any, lms_connection: Any) -> list[str]:
    """Resolver: one item per pending export item across the course's projects."""
    if course is None:
        return []
    return [
        str(pk)
        for pk in ProjectExportItem.objects.filter(
            batch__project__course=course, status=ProjectExportItem.Status.PENDING
        ).values_list("pk", flat=True)
    ]


def start_export(*, project: CodeProject, actor: User) -> ProjectExportBatch:
    """Create an export batch bound to the current approval.

    Runs under the project row lock: the approval currency check,
    destination binding, and immutable per-learner targets are captured
    atomically. Only fully graded selected attempts from the approval
    snapshot become items — incomplete and missing work produces no item
    and is never zeroed (PLAN.md §3).
    """
    with transaction.atomic():
        locked = (
            CodeProject.objects.select_for_update(of=("self",))
            .select_related("active_version", "course__lms_connection", "assignment")
            .get(pk=project.pk)
        )
        state = review_approval_state(project=locked)
        approval = state["approval"]
        if approval is None or not state["approval_current"]:
            raise ConflictError(
                "Review approval is missing or stale; "
                "approve the current results state before exporting."
            )
        version = locked.active_version
        if version is None:
            raise ConflictError("This project has no published version to export.")
        destination = state["destination"]
        course = locked.course
        if destination is None or not course.external_course_id:
            raise ConflictError("This project is not linked to an LMS course.")

        # Defensive recheck under the lock: selection must still be final
        # (approval currency already implies the revision is unchanged,
        # but a concurrent regrade completion could have landed between
        # the approval read and this lock — revision equality rules that
        # out, this guards future drift).
        students = selection.selection_students(locked, version)
        if any(s["state"] == "regrade_pending" for s in students):
            raise ConflictError("Export is blocked while regrades are still pending.")

        targets = [
            s
            for s in (approval.snapshot or {}).get("students", [])
            if s.get("state") == "complete" and s.get("total") is not None
        ]
        enrollments = {
            e.pk: e
            for e in Enrollment.objects.filter(
                pk__in=[t["enrollment_id"] for t in targets]
            ).select_related("student")
        }
        batch = ProjectExportBatch.objects.create(
            project=locked,
            approval=approval,
            requested_by=actor,
            results_revision=locked.results_revision,
            version=version.version,
            destination=destination,
        )
        for position, target in enumerate(targets):
            enrollment = enrollments.get(target["enrollment_id"])
            if enrollment is None:
                continue
            ProjectExportItem.objects.create(
                batch=batch,
                attempt_id=target.get("attempt_id"),
                enrollment=enrollment,
                position=position,
                student_name=enrollment.student.name,
                provider_user_id=target["provider_user_id"],
                intended_total=Decimal(str(target["total"])),
            )
        _enqueue_export(batch, actor=actor)
        return batch


def _finish_export_item(export_item: ProjectExportItem, status: str, *, error: str = "") -> None:
    ProjectExportItem.objects.filter(pk=export_item.pk).update(
        status=status,
        error=error[:2000],
        finished_at=timezone.now(),
        updated_at=timezone.now(),
    )
    if status == ProjectExportItem.Status.ACCEPTED:
        # ADR 0072: an accepted write supersedes this learner's stale
        # marks — but only proves LMS holds THIS item's intended_total.
        # When results state moved while the write was in flight (a newer
        # resolution landed), re-derive the mark so a newer divergence is
        # never silently erased.
        ProjectExportItem.objects.filter(
            batch__project_id=export_item.batch.project_id,
            provider_user_id=export_item.provider_user_id,
            needs_reexport=True,
        ).update(needs_reexport=False)
        project = (
            CodeProject.objects.select_related("active_version")
            .filter(pk=export_item.batch.project_id)
            .first()
        )
        if project is not None and project.results_revision != export_item.batch.results_revision:
            enrollment = export_item.enrollment
            if enrollment is None:
                enrollment = Enrollment.objects.filter(
                    course=project.course,
                    student__provider_user_id=export_item.provider_user_id,
                ).first()
            if enrollment is not None and project.active_version is not None:
                rows = {
                    s["enrollment_id"]: s
                    for s in selection.selection_students(project, project.active_version)
                }
                _refresh_learner_reexport_mark(project, enrollment, rows)


def _refresh_learner_reexport_mark(
    project: CodeProject, enrollment: Enrollment, rows: dict[int, dict[str, Any]]
) -> None:
    """Set/clear ``needs_reexport`` on the learner's latest ACCEPTED item.

    ``rows`` maps ``enrollment_id`` → ``selection_students`` row for the
    active version (``adjusted_total`` is the current approved-able
    total — the earned ``combined_total`` minus any late penalty,
    ADR 0117). The flag tracks the stored ``intended_total`` snapshot,
    so net-same totals mark nothing and reconverged totals clear.
    """
    item = (
        ProjectExportItem.objects.filter(
            batch__project=project,
            enrollment=enrollment,
            status=ProjectExportItem.Status.ACCEPTED,
        )
        .order_by("-id")
        .first()
    )
    if item is None:
        return
    row = rows.get(enrollment.pk)
    current = (row.get("adjusted_total") or row.get("combined_total")) if row is not None else None
    current_total = Decimal(str(current)) if current is not None else None
    ProjectExportItem.objects.filter(pk=item.pk).update(
        needs_reexport=current_total != item.intended_total,
        updated_at=timezone.now(),
    )


def mark_reexport_if_changed(*, project: CodeProject, attempt: CodeAttempt) -> None:
    """Flag stale accepted export items after a post-export resolution
    changed a learner's total (ADR 0072).

    Every enrollment in the attempt's submission scope is checked —
    group attempts fan out to all members (ADR 0064). "Previously
    exported" means the learner's latest ``ProjectExportItem`` reached
    ``ACCEPTED``; the comparison is against its stored ``intended_total``
    snapshot, so net-same totals mark nothing — and a later resolution
    that reconverges the total clears the mark. In-flight or
    unreconciled items are not exported state and resolve through the
    existing reconcile path first.
    """
    version = project.active_version
    if version is None:
        return
    scope_attempts = list(selection._scope_attempts_qs(project, attempt))
    submitter_ids = {a.enrollment_id for a in scope_attempts}
    group = attempt.group if attempt.group_id is not None else None
    enrollments = selection._scope_members(project, group, submitter_ids)
    if not enrollments:
        return
    # Cheap gate: skip the full selection computation when no learner in
    # scope was ever exported — the common pre-export case.
    exported = set(
        ProjectExportItem.objects.filter(
            batch__project=project,
            enrollment__in=enrollments,
            status=ProjectExportItem.Status.ACCEPTED,
        ).values_list("enrollment_id", flat=True)
    )
    if not exported:
        return
    rows = {s["enrollment_id"]: s for s in selection.selection_students(project, version)}
    with transaction.atomic():
        for enrollment in enrollments:
            if enrollment.pk in exported:
                _refresh_learner_reexport_mark(project, enrollment, rows)


def start_reexport(*, project: CodeProject, actor: User) -> ProjectExportBatch:
    """Create a targeted re-export batch for diverged learners (ADR 0072).

    Same approval/destination/regrade-pending binding as ``start_export``
    — the instructor must re-approve after results settle, then this
    writes ONLY the learners whose latest accepted export total differs
    from the approved snapshot total. Learners absent from the approved
    complete set are skipped: their divergence stays visible via
    ``needs_reexport`` marks rather than being silently zeroed.
    """
    with transaction.atomic():
        locked = (
            CodeProject.objects.select_for_update(of=("self",))
            .select_related("active_version", "course__lms_connection", "assignment")
            .get(pk=project.pk)
        )
        state = review_approval_state(project=locked)
        approval = state["approval"]
        if approval is None or not state["approval_current"]:
            raise ConflictError(
                "Review approval is missing or stale; "
                "approve the current results state before re-exporting."
            )
        version = locked.active_version
        if version is None:
            raise ConflictError("This project has no published version to export.")
        destination = state["destination"]
        course = locked.course
        if destination is None or not course.external_course_id:
            raise ConflictError("This project is not linked to an LMS course.")

        students = selection.selection_students(locked, version)
        if any(s["state"] == "regrade_pending" for s in students):
            raise ConflictError("Export is blocked while regrades are still pending.")

        # "Previously exported" = the learner's latest item reached
        # ACCEPTED. Divergence is computed against the approved snapshot
        # totals — not just the needs_reexport flag — so totals changed
        # by ANY post-export mutation (resolutions, publish regrades,
        # manual edits, membership changes) are caught, and net-same
        # totals write nothing.
        latest_accepted: dict[str, ProjectExportItem] = {}
        for item in (
            ProjectExportItem.objects.filter(
                batch__project=locked, status=ProjectExportItem.Status.ACCEPTED
            )
            .order_by("provider_user_id", "-id")
            .only("provider_user_id", "intended_total")
        ):
            latest_accepted.setdefault(item.provider_user_id, item)

        targets = [
            s
            for s in (approval.snapshot or {}).get("students", [])
            if s.get("state") == "complete"
            and s.get("total") is not None
            and (accepted := latest_accepted.get(s.get("provider_user_id") or "")) is not None
            and Decimal(str(s["total"])) != accepted.intended_total
        ]
        if not targets:
            raise ConflictError("No previously exported totals differ from the approved state.")
        enrollments = {
            e.pk: e
            for e in Enrollment.objects.filter(
                pk__in=[t["enrollment_id"] for t in targets]
            ).select_related("student")
        }
        batch = ProjectExportBatch.objects.create(
            project=locked,
            approval=approval,
            requested_by=actor,
            results_revision=locked.results_revision,
            version=version.version,
            destination=destination,
            reexport=True,
        )
        for position, target in enumerate(targets):
            enrollment = enrollments.get(target["enrollment_id"])
            if enrollment is None:
                continue
            ProjectExportItem.objects.create(
                batch=batch,
                attempt_id=target.get("attempt_id"),
                enrollment=enrollment,
                position=position,
                student_name=enrollment.student.name,
                provider_user_id=target["provider_user_id"],
                intended_total=Decimal(str(target["total"])),
            )
        _enqueue_export(batch, actor=actor)
        return batch


def _export_item_recheck(export_item: ProjectExportItem) -> str | None:
    """Return a reason the item's write must not proceed, else None.

    ADR 0036: before EVERY remote write, re-verify from fresh state —
    bound ``results_revision``, approval currency, destination, and the
    learner's roster membership/provider target. ``results_revision``
    equality subsumes every score/selection/version mutation because
    each bumps it atomically.
    """
    batch = export_item.batch
    project = (
        CodeProject.objects.select_related("course__lms_connection", "assignment", "active_version")
        .filter(pk=batch.project_id)
        .first()
    )
    if project is None:
        return "project_removed"
    course = project.course
    connection = course.lms_connection
    if connection is None or not course.external_course_id:
        return "destination_removed"
    if _export_destination(project) != batch.destination:
        return "destination_changed"
    if project.results_revision != batch.results_revision:
        return "revision_changed"
    state = review_approval_state(project=project)
    if state["approval"] is None or not state["approval_current"]:
        return "approval_stale"
    # The item's stored target must still equal what the bound approval
    # approved — a tampered or drifted item can never send an unapproved
    # score.
    approval = batch.approval
    if approval is None:
        return "approval_missing"
    approved = None
    for s in (approval.snapshot or {}).get("students", []):
        if s.get("enrollment_id") == export_item.enrollment_id:
            approved = s
            break
    if (
        approved is None
        or approved.get("state") != "complete"
        or approved.get("total") is None
        or Decimal(str(approved["total"])) != export_item.intended_total
        or approved.get("attempt_id") != export_item.attempt_id
    ):
        return "snapshot_mismatch"
    # Membership + provider target rechecked per write: the learner's
    # enrollment must still be active and resolve to the same provider
    # user the approval snapshotted.
    enrollment = export_item.enrollment
    if enrollment is None or enrollment.state != Enrollment.State.ACTIVE:
        return "membership_changed"
    if enrollment.student.provider_user_id != export_item.provider_user_id:
        return "target_changed"
    if enrollment.student.connection_id is None or enrollment.student.manually_added:
        return "roster_row_not_lms_exportable"
    return None


def export_project_item(item: Any, _job: Any) -> None:
    """JobItem handler: one approved learner total → one remote write.

    Same outcome taxonomy as ``grading.services.export_grade_item``:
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
            ProjectExportItem.objects.select_related(
                "batch__project__assignment__course__lms_connection",
                "enrollment__student",
            )
            .filter(pk=int(item.key))
            .first()
        )
    except (TypeError, ValueError):
        export_item = None
    if export_item is None:
        return
    if export_item.status == ProjectExportItem.Status.SENT:
        # A previous delivery dispatched the write but never recorded
        # the outcome (worker loss): the remote state is unknowable —
        # mark uncertain for reconciliation, never blindly rewrite.
        _finish_export_item(
            export_item,
            ProjectExportItem.Status.UNCERTAIN,
            error="Worker lost after dispatch; remote outcome unknown.",
        )
        return
    if export_item.status != ProjectExportItem.Status.PENDING:
        return

    reason = _export_item_recheck(export_item)
    if reason is not None:
        _finish_export_item(
            export_item,
            ProjectExportItem.Status.NOT_SENT,
            error=f"Export invalidated: {reason}.",
        )
        return

    batch = export_item.batch
    project = batch.project
    course = project.course
    connection = course.lms_connection
    assert connection is not None  # recheck guarantees it
    assert course.external_course_id  # recheck guarantees it

    ProjectExportItem.objects.filter(pk=export_item.pk).update(
        status=ProjectExportItem.Status.SENT,
        attempts=F("attempts") + 1,
        sent_at=timezone.now(),
        updated_at=timezone.now(),
    )
    try:
        adapter = adapter_for_connection(connection)
        # Total-only passback: no comment is ever sent (PLAN.md §3).
        adapter.update_grade(
            course.external_course_id,
            project.assignment.external_assignment_id,
            export_item.provider_user_id,
            export_item.intended_total,
        )
    except LMSAmbiguousError as exc:
        _finish_export_item(
            export_item, ProjectExportItem.Status.UNCERTAIN, error=sanitize_error(exc)
        )
    except LMSError as exc:
        _finish_export_item(export_item, ProjectExportItem.Status.FAILED, error=sanitize_error(exc))
    except Exception as exc:
        _finish_export_item(export_item, ProjectExportItem.Status.FAILED, error=sanitize_error(exc))
        raise
    else:
        _finish_export_item(export_item, ProjectExportItem.Status.ACCEPTED)


def _batch_outcome_counts(batch: ProjectExportBatch) -> dict[str, int]:
    counts = {status: 0 for status, _label in ProjectExportItem.Status.choices}
    for row in (
        ProjectExportItem.objects.filter(batch=batch).values("status").annotate(n=Count("id"))
    ):
        counts[row["status"]] = row["n"]
    return counts


def export_batch_status(batch: ProjectExportBatch) -> str:
    """Derived batch status: job state while active, else item outcomes."""
    job = batch.job
    if job is not None and job.status in Job.ACTIVE_STATUSES:
        return job.status
    if job is not None and job.status == Job.Status.CANCELLED:
        return "cancelled"
    counts = _batch_outcome_counts(batch)
    total = sum(counts.values())
    accepted = counts[ProjectExportItem.Status.ACCEPTED]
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
    ProjectExportItem.objects.filter(pk__in=pks, status=ProjectExportItem.Status.PENDING).update(
        status=ProjectExportItem.Status.NOT_SENT,
        error=f"Export {reason} before this item ran.",
        finished_at=timezone.now(),
        updated_at=timezone.now(),
    )


def export_batches(*, project: CodeProject) -> list[dict[str, Any]]:
    """Export batch summaries newest-first for the review UI."""
    batches = (
        ProjectExportBatch.objects.filter(project=project)
        .select_related("job", "approval", "requested_by", "project__assignment")
        .order_by("-created_at", "-pk")[:20]
    )
    return [
        {
            "id": b.pk,
            "project_id": b.project_id,
            "status": export_batch_status(b),
            "results_revision": b.results_revision,
            "version": b.version,
            "destination": {**b.destination, "name": b.project.assignment.name},
            "requested_by_email": b.requested_by.email if b.requested_by else None,
            "created_at": b.created_at,
            "outcome_counts": _batch_outcome_counts(b),
            "reexport": b.reexport,
        }
        for b in batches
    ]


def _export_item_display_name(item: ProjectExportItem) -> str:
    """Staff-facing name for an export item: the enrollment's display
    name (anonymized when the course setting is on). The stored
    ``student_name`` snapshot is the audit record and stays real; it is
    only the fallback when the enrollment link was deleted."""
    if item.enrollment is not None:
        return item.enrollment.display_name
    if item.attempt is not None and item.attempt.enrollment is not None:
        return item.attempt.enrollment.display_name
    return item.student_name


def export_batch_detail(*, project: CodeProject, batch_id: int) -> dict[str, Any] | None:
    """One batch with its per-learner outcomes, or None when absent."""
    batch = (
        ProjectExportBatch.objects.filter(pk=batch_id, project=project)
        .select_related("job", "approval", "requested_by")
        .first()
    )
    if batch is None:
        return None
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
        for i in batch.items.select_related(
            "enrollment__student",
            "enrollment__course",
            "attempt__enrollment__student",
            "attempt__enrollment__course",
        ).all()
    ]
    return {
        "id": batch.pk,
        "project_id": batch.project_id,
        "status": export_batch_status(batch),
        "job_status": batch.job.status if batch.job else None,
        "results_revision": batch.results_revision,
        "version": batch.version,
        "destination": {**batch.destination, "name": batch.project.assignment.name},
        "approval_id": batch.approval_id,
        "requested_by_email": batch.requested_by.email if batch.requested_by else None,
        "created_at": batch.created_at,
        "outcome_counts": _batch_outcome_counts(batch),
        "reexport": batch.reexport,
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


def _reconcile_uncertain_items(batch: ProjectExportBatch) -> None:
    """Read-back reconcile a batch's UNCERTAIN items (ADR 0035).

    Remote score equal to the approved total → ``ACCEPTED``; definite
    absence or a different remote value → ``FAILED`` (retryable); a
    failed read-back leaves the item ``UNCERTAIN`` — it is never
    blindly rewritten.
    """
    from apps.jobs.services import sanitize_error
    from apps.lms.registry import adapter_for_connection

    uncertain = list(batch.items.filter(status=ProjectExportItem.Status.UNCERTAIN))
    if not uncertain:
        return
    project = (
        CodeProject.objects.select_related("course__lms_connection", "assignment")
        .filter(pk=batch.project_id)
        .first()
    )
    course = project.course if project is not None else None
    connection = course.lms_connection if course is not None else None
    # The read-back must hit the SAME LMS the write went to: if the
    # connection/provider/base URL or assignment target changed since
    # the batch was bound, reconciling against the current destination
    # could misstate the original write's outcome.
    destination = _export_destination(project) if project is not None else None
    if (
        course is None
        or connection is None
        or not course.external_course_id
        or destination != batch.destination
    ):
        for item in uncertain:
            ProjectExportItem.objects.filter(pk=item.pk).update(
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
            ProjectExportItem.objects.filter(pk=item.pk).update(
                error=(f"{item.error} Reconciliation failed: {detail}".strip())[:2000],
                updated_at=timezone.now(),
            )
        return
    for item in uncertain:
        submission = remote.get(item.provider_user_id)
        if submission is None:
            _finish_export_item(
                item,
                ProjectExportItem.Status.FAILED,
                error="Reconciled: no remote submission found; the write did not land.",
            )
        elif submission.score is not None and submission.score == item.intended_total:
            _finish_export_item(
                item,
                ProjectExportItem.Status.ACCEPTED,
                error="Reconciled: remote score matches the approved total.",
            )
        else:
            _finish_export_item(
                item,
                ProjectExportItem.Status.FAILED,
                error=(
                    f"Reconciled: remote score {submission.score} differs from "
                    f"approved {item.intended_total}."
                ),
            )


def reconcile_export(*, project: CodeProject, batch_id: int) -> ProjectExportBatch | None:
    """Reconcile a batch's UNCERTAIN items via provider read-back.

    Read-only against the provider — safe to run while other export
    work is in flight, and it never triggers a remote write.
    """
    batch = ProjectExportBatch.objects.filter(pk=batch_id, project=project).first()
    if batch is None:
        return None
    _reconcile_uncertain_items(batch)
    return batch


def retry_export(*, project: CodeProject, batch_id: int, actor: User) -> ProjectExportBatch | None:
    """Re-enqueue a batch's FAILED items for another write attempt.

    Only definite failures retry, and only while the batch's bound
    approval, revision, and destination are still current — anything
    else requires a new approved export (ADR 0035/0036). ``UNCERTAIN``
    items are never retried directly; they must be reconciled first.
    """
    with transaction.atomic():
        locked = CodeProject.objects.select_for_update().get(pk=project.pk)
        batch = (
            ProjectExportBatch.objects.select_for_update()
            .filter(pk=batch_id, project=locked)
            .first()
        )
        if batch is None:
            return None
        job = batch.job
        if job is not None and job.status in Job.ACTIVE_STATUSES:
            raise ConflictError("This export is still running; wait for it to finish.")
        state = review_approval_state(project=locked)
        if (
            state["approval"] is None
            or not state["approval_current"]
            or locked.results_revision != batch.results_revision
            or _export_destination(locked) != batch.destination
        ):
            raise ConflictError(
                "The approved state this export was bound to is no longer "
                "current; approve the review again and start a new export."
            )
        failed = batch.items.filter(status=ProjectExportItem.Status.FAILED)
        if not failed.exists():
            raise ConflictError("This export has no failed items to retry.")
        ProjectExportItem.objects.filter(
            pk__in=failed.values("pk"), status=ProjectExportItem.Status.FAILED
        ).update(
            status=ProjectExportItem.Status.PENDING,
            error="",
            finished_at=None,
            updated_at=timezone.now(),
        )
        _enqueue_export(batch, actor=actor)
        return batch


register_job_kind(
    KIND_EXPORT,
    export_project_item,
    item_keys=_project_export_item_keys,
    on_abandoned=_export_items_abandoned,
    member_roles=(CourseMember.Role.INSTRUCTOR, CourseMember.Role.TA),
)


__all__ = [
    "KIND_EXPORT",
    "approve_review",
    "export_batch_detail",
    "export_batch_status",
    "export_batches",
    "export_project_item",
    "reconcile_export",
    "retry_export",
    "review_approval_state",
    "start_export",
]
