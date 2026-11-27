"""Audited post-verification identity correction (P06-04, PLAN.md §3).

Once grading has started, ordinary match reassignment is blocked
(``confirm_packet`` rejects enrollment changes). This module owns the
dedicated correction flow: an instructor previews the impact — which
scores/history follow the packet and whether the target student has
conflicting work — then explicitly confirms. The correction is atomic:
the packet's versions are superseded on the source submission, a new
version is created on the target submission, grading results are
*copied* onto it (the superseded version keeps its results as frozen
history), and the assignment's ``grading_revision`` bumps so Phase 9
review/export snapshots invalidate in the same transaction.

Lock order is assignment -> packet -> versions/submissions, matching
``_save_result`` (assignment first) so a correction cannot interleave
with a grading save.
"""

from decimal import Decimal
from typing import Any

from django.db import transaction
from django.utils import timezone
from rest_framework import exceptions

from apps.exams.matching import (
    MatchError,
    _append_history,
    _check_match_version,
    _create_version_and_file,
    _mark_grouping_stale,
    _supersede_packet_versions,
)
from apps.exams.models import ExamPacket, PacketStatus
from apps.grading.models import GradingResult, GradingResultEntry, GradingResultItem
from apps.grading.services import _result_snapshot, active_version
from apps.lms.models import (
    Assignment,
    Enrollment,
    Submission,
    SubmissionVersion,
)
from config.exceptions import ConflictError


def _target_enrollment(packet: ExamPacket, enrollment_id: int) -> Enrollment:
    enrollment = (
        Enrollment.objects.select_related("student", "course")
        .filter(pk=enrollment_id, course=packet.assignment.course)
        .first()
    )
    if enrollment is None:
        raise MatchError("Enrollment not found in this course.")
    if enrollment.state != Enrollment.State.ACTIVE:
        raise MatchError("Enrollment is not active in this course.")
    return enrollment


def _packet_results_summary(versions: list[SubmissionVersion]) -> dict[str, Any]:
    """Count/score summary of results that would follow the packet."""
    results = GradingResult.objects.filter(version__in=versions)
    graded = results.filter(status=GradingResult.Status.GRADED)
    return {
        "result_count": results.count(),
        "graded_count": graded.count(),
        "draft_count": results.count() - graded.count(),
        "graded_score_total": str(sum((r.score for r in graded.only("score")), Decimal("0"))),
    }


def _target_conflicts(
    *, assignment: Assignment, enrollment: Enrollment, packet_id: int
) -> dict[str, Any]:
    """Collision state for the correction target (read-only preview)."""
    confirmed_clash = (
        ExamPacket.objects.filter(
            assignment=assignment,
            enrollment=enrollment,
            status=PacketStatus.CONFIRMED,
        )
        .exclude(pk=packet_id)
        .first()
    )
    submission = Submission.objects.filter(assignment=assignment, enrollment=enrollment).first()
    active = active_version(submission) if submission is not None else None
    active_results = (
        GradingResult.objects.filter(version=active).count() if active is not None else 0
    )
    return {
        "confirmed_packet_id": confirmed_clash.pk if confirmed_clash else None,
        "submission_excluded": (
            submission is not None and submission.state == Submission.State.EXCLUDED
        ),
        "active_result_count": active_results,
        "requires_acknowledgement": active_results > 0,
    }


def preview_identity_correction(*, packet: ExamPacket, enrollment_id: int) -> dict[str, Any]:
    """Read-only impact preview for correcting ``packet`` to a student.

    Reports source/target identities, the results that would follow the
    packet, and every blocker the apply path would hit — so the UI can
    show the instructor exactly what the confirmation does.
    """
    enrollment = _target_enrollment(packet, enrollment_id)
    source = packet.enrollment
    versions = list(packet.submission_versions.filter(superseded=False).order_by("attempt", "id"))
    conflicts = _target_conflicts(
        assignment=packet.assignment, enrollment=enrollment, packet_id=packet.pk
    )
    blockers: list[str] = []
    if packet.status != PacketStatus.CONFIRMED:
        blockers.append("Only a confirmed packet can be identity-corrected.")
    if source is not None and source.pk == enrollment.pk:
        blockers.append("The packet is already confirmed to this student.")
    if conflicts["confirmed_packet_id"] is not None:
        blockers.append("The target student already has a confirmed packet.")
    if conflicts["submission_excluded"]:
        blockers.append("The target submission is excluded; reinstate it first.")
    return {
        "packet_id": packet.pk,
        "match_version": packet.match_version,
        "grading_started": packet.assignment.grading_started_at is not None,
        "from_enrollment_id": source.pk if source else None,
        "from_student_name": source.display_name if source else None,
        "to_enrollment_id": enrollment.pk,
        "to_student_name": enrollment.display_name,
        "results": _packet_results_summary(versions),
        "target": conflicts,
        "blockers": blockers,
    }


def correct_packet_identity(
    *,
    packet: ExamPacket,
    enrollment: Enrollment,
    actor: Any,
    expected_match_version: int,
    acknowledge_target_work: bool = False,
) -> tuple[ExamPacket, dict[str, Any]]:
    """Move a confirmed packet to ``enrollment`` with scores following.

    Atomic under the assignment row lock (shared with grading saves):
    supersedes the packet's versions on the source submission, creates
    the new version/file on the target submission, copies every grading
    result (inputs, score, status, items, grader metadata, revision)
    onto it with an audit entry, and bumps ``grading_revision`` — the
    review/export invalidation contract. The superseded version keeps
    its results as frozen history. Raises ConflictError on stale
    ``expected_match_version``, target collisions, or unacknowledged
    target work; MatchError/ValidationError on invalid targets.
    """
    if not isinstance(expected_match_version, int) or isinstance(expected_match_version, bool):
        raise exceptions.ValidationError(
            {"expected_match_version": "An integer revision is required."}
        )
    with transaction.atomic():
        # Assignment lock first — serializes with grading saves and
        # keeps the global order assignment -> packet -> submission.
        assignment = Assignment.objects.select_for_update().get(pk=packet.assignment_id)
        locked = ExamPacket.objects.select_for_update().get(pk=packet.pk)
        _check_match_version(locked, expected_match_version)
        if locked.status != PacketStatus.CONFIRMED:
            raise MatchError("Only a confirmed packet can be identity-corrected.")
        if locked.enrollment_id == enrollment.pk:
            raise MatchError("The packet is already confirmed to this student.")
        target = _target_enrollment(locked, enrollment.pk)
        # Collision: another confirmed packet already owns the student.
        clash = (
            ExamPacket.objects.select_for_update()
            .filter(
                assignment=assignment,
                enrollment=target,
                status=PacketStatus.CONFIRMED,
            )
            .exclude(pk=locked.pk)
            .first()
        )
        if clash is not None:
            raise ConflictError(
                "This student already has a confirmed packet for this "
                "assignment; resolve the duplicate first."
            )
        target_submission = (
            Submission.objects.select_for_update()
            .filter(assignment=assignment, enrollment=target)
            .first()
        )
        if target_submission is not None and target_submission.state == Submission.State.EXCLUDED:
            raise ConflictError(
                "The target submission is excluded; reinstate it before correcting."
            )
        active = active_version(target_submission) if target_submission is not None else None
        target_result_count = (
            GradingResult.objects.filter(version=active).count() if active is not None else 0
        )
        if target_result_count and not acknowledge_target_work:
            raise ConflictError(
                "The target student already has grading results on their "
                "active attempt; acknowledge the overwrite to proceed.",
                payload={
                    "target_active_result_count": target_result_count,
                    "grading_revision": assignment.grading_revision,
                },
            )

        old_versions = list(
            SubmissionVersion.objects.select_for_update()
            .filter(exam_packet=locked, superseded=False)
            .order_by("attempt", "id")
        )
        old_results = list(
            GradingResult.objects.filter(version__in=old_versions).prefetch_related(
                "selected_items"
            )
        )

        previous = {
            "status": locked.status,
            "enrollment_id": locked.enrollment_id,
        }
        _supersede_packet_versions(locked)
        locked.status = PacketStatus.CONFIRMED
        locked.enrollment = target
        locked.confirmed_by = actor
        locked.confirmed_at = timezone.now()
        locked.match_version += 1
        _append_history(
            locked,
            "identity_correction",
            actor,
            enrollment_id=target.pk,
            previous=previous,
            transferred_result_count=len(old_results),
        )
        locked.save()
        new_version = _create_version_and_file(packet=locked, enrollment=target)

        # Scores follow the packet: copy each result onto the new
        # version. The superseded version keeps its rows as history.
        for old in old_results:
            new_result = GradingResult.objects.create(
                version=new_version,
                question=old.question,
                status=old.status,
                manual_score=old.manual_score,
                adjustment=old.adjustment,
                comment=old.comment,
                score=old.score,
                revision=old.revision,
                first_grader=old.first_grader,
                last_grader=old.last_grader,
                graded_at=old.graded_at,
            )
            GradingResultItem.objects.bulk_create(
                [
                    GradingResultItem(result=new_result, entry_id=item.pk)
                    for item in old.selected_items.all()
                ]
            )
            GradingResultEntry.objects.create(
                result=new_result,
                actor=actor,
                revision=new_result.revision,
                before=None,
                after=_result_snapshot(new_result),
            )

        # Review/export invalidation contract (P06-04): the monotonic
        # results revision bumps atomically with the correction.
        assignment.grading_revision += 1
        assignment.save(update_fields=["grading_revision"])
        _mark_grouping_stale(assignment, "submission_version")

        return locked, {
            "transferred_result_count": len(old_results),
            "new_version_id": new_version.pk,
            "grading_revision": assignment.grading_revision,
        }
