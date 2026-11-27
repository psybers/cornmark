"""Verify Matches services (P03-04).

Owns the instructor verification invariants: a packet is confirmed to a
course enrollment or explicitly excluded with a reason; confirmation
transactionally creates/updates the Submission, a SubmissionVersion
(``source_type=uploaded_exam``, packet provenance), and the imported
SubmissionFile pointing at the packet PDF. Two confirmed packets can
never map to the same enrollment on one assignment — the partial
unique constraint backs the service-level check. Unconfirmed packets
produce no submission work, so they stay ineligible for grading.
"""

import logging
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone
from rest_framework import exceptions

from apps.exams.models import ExamPacket, PacketStatus
from apps.lms.models import (
    Assignment,
    Enrollment,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)
from config.exceptions import ConflictError


class MatchError(exceptions.APIException):
    status_code = 400
    default_detail = "Invalid match request."
    default_code = "match_error"


logger = logging.getLogger(__name__)


def _mark_grouping_stale(assignment: Assignment, reason: str) -> None:
    """Best-effort staleness flag for answer-grouping runs (P12-01).

    Match changes alter the active submission versions grouping runs
    pinned; marking must never fail the match itself.
    """
    try:
        from apps.grouping import services as grouping_services

        grouping_services.mark_stale_for_assignment(assignment, reason=reason)
    except Exception:
        logger.exception("Grouping staleness marking failed for assignment %s", assignment.pk)


def _check_match_version(packet: ExamPacket, expected: int | None) -> None:
    if expected is not None and expected != packet.match_version:
        raise ConflictError("This packet's match state changed; reload and try again.")


def _append_history(packet: ExamPacket, action: str, actor: Any, **extra: Any) -> None:
    history = list(packet.match_history or [])
    history.append(
        {
            "action": action,
            "by": getattr(actor, "pk", None),
            "at": timezone.now().isoformat(),
            **extra,
        }
    )
    packet.match_history = history


def _sync_submission_state(submission: Submission) -> None:
    """Recompute state from non-superseded versions (never touches EXCLUDED)."""
    if submission.state == Submission.State.EXCLUDED:
        return
    active = submission.versions.filter(superseded=False).exists()
    submission.state = Submission.State.SUBMITTED if active else Submission.State.MISSING
    submission.save(update_fields=["state"])


def _supersede_packet_versions(packet: ExamPacket) -> None:
    """Mark any existing versions created from ``packet`` as superseded
    and resync their submissions — used when the packet moves or is
    excluded so old enrollments don't keep phantom active work."""
    for version in (
        SubmissionVersion.objects.select_for_update()
        .filter(exam_packet=packet, superseded=False)
        .select_related("submission")
    ):
        version.superseded = True
        version.save(update_fields=["superseded"])
        _sync_submission_state(version.submission)


def _packet_size_bytes(packet: ExamPacket) -> int:
    if packet.size_bytes:
        return packet.size_bytes
    from apps.storage import default_store

    return len(default_store.open(packet.object_key).read())


def _create_version_and_file(*, packet: ExamPacket, enrollment: Enrollment) -> SubmissionVersion:
    assignment = packet.assignment
    submission, _ = Submission.objects.get_or_create(assignment=assignment, enrollment=enrollment)
    next_attempt = (
        SubmissionVersion.objects.filter(submission=submission).aggregate(m=Max("attempt"))["m"]
        or 0
    ) + 1
    version = SubmissionVersion.objects.create(
        submission=submission,
        attempt=next_attempt,
        source_type=SubmissionVersion.SourceType.UPLOADED_EXAM,
        exam_packet=packet,
        provider_submission_id=f"exam-packet-{packet.pk}-v{next_attempt}",
    )
    SubmissionFile.objects.create(
        version=version,
        position=0,
        provider_file_id=f"exam-packet-{packet.pk}",
        filename=f"packet-{packet.batch_id}-{packet.packet_index}.pdf",
        content_type="application/pdf",
        size_bytes=_packet_size_bytes(packet),
        object_key=packet.object_key,
        sha256=packet.sha256,
        page_count=len(packet.page_map),
        status=SubmissionFile.Status.IMPORTED,
    )
    if submission.state != Submission.State.SUBMITTED:
        submission.state = Submission.State.SUBMITTED
        submission.save(update_fields=["state"])
    return version


def confirm_packet(
    *,
    packet: ExamPacket,
    enrollment: Enrollment,
    actor: Any,
    expected_match_version: int | None = None,
) -> ExamPacket:
    """Confirm ``packet`` to ``enrollment`` (or override an existing match).

    Transactional: supersedes any prior version from this packet,
    updates the packet match fields, and creates the submission version
    + imported file atomically. Raises ConflictError on stale
    ``expected_match_version`` or an enrollment collision.
    """
    assignment = packet.assignment
    course_id = assignment.course_id
    if enrollment.course_id != course_id:
        raise MatchError("Enrollment does not belong to this course.")
    if enrollment.state != Enrollment.State.ACTIVE:
        raise MatchError("Enrollment is not active in this course.")
    try:
        with transaction.atomic():
            # Lock the assignment row before the packet so the
            # grading_started_at check serializes with grading saves
            # (which hold the assignment lock) and lock order stays
            # assignment -> packet, matching the identity-correction
            # flow (P06-04).
            assignment = Assignment.objects.select_for_update().get(pk=assignment.pk)
            locked = ExamPacket.objects.select_for_update().get(pk=packet.pk)
            _check_match_version(locked, expected_match_version)
            if locked.status == PacketStatus.CONFIRMED and locked.enrollment_id == enrollment.pk:
                return locked  # idempotent re-confirm
            # PLAN.md §3: after grading starts, ordinary reassignment is
            # blocked — identity changes require the dedicated audited
            # correction flow with impact preview (P06-04).
            if (
                locked.status == PacketStatus.CONFIRMED
                and locked.enrollment_id != enrollment.pk
                and assignment.grading_started_at is not None
            ):
                raise ConflictError(
                    "Grading has started; use the identity-correction "
                    "flow to move this packet to a different student."
                )
            # Collision: another confirmed packet already owns this student.
            clash = (
                ExamPacket.objects.select_for_update()
                .filter(
                    assignment=assignment,
                    enrollment=enrollment,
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
            previous = {
                "status": locked.status,
                "enrollment_id": locked.enrollment_id,
            }
            _supersede_packet_versions(locked)
            locked.status = PacketStatus.CONFIRMED
            locked.enrollment = enrollment
            locked.confirmed_by = actor
            locked.confirmed_at = timezone.now()
            locked.excluded_reason = ""
            locked.excluded_by = None
            locked.excluded_at = None
            locked.match_version += 1
            _append_history(
                locked,
                "confirm",
                actor,
                enrollment_id=enrollment.pk,
                previous=previous,
            )
            locked.save()
            _create_version_and_file(packet=locked, enrollment=enrollment)
            # Every non-idempotent match change alters the active
            # results set — bump the results revision so Phase 9
            # review/export snapshots invalidate (P06-04).
            assignment.grading_revision += 1
            assignment.save(update_fields=["grading_revision"])
            _mark_grouping_stale(assignment, "packet_membership")
        return locked

    except IntegrityError as exc:
        raise ConflictError(
            "This student already has a confirmed packet for this "
            "assignment; resolve the duplicate first."
        ) from exc


def exclude_packet(
    *,
    packet: ExamPacket,
    actor: Any,
    reason: str,
    expected_match_version: int | None = None,
) -> ExamPacket:
    """Exclude ``packet`` from matching with a recorded reason.

    Excluded packets produce no submission work. A previously confirmed
    packet's versions are superseded and its submission resynced.
    """
    reason = (reason or "").strip()
    if not reason:
        raise MatchError("A reason is required to exclude a packet.")
    if len(reason) > 500:
        raise MatchError("Exclusion reason is too long.")
    with transaction.atomic():
        # Assignment row first — same global lock order as grading
        # saves and identity correction (P06-04), and required for the
        # results-revision bump below.
        assignment = Assignment.objects.select_for_update().get(pk=packet.assignment_id)
        locked = ExamPacket.objects.select_for_update().get(pk=packet.pk)
        _check_match_version(locked, expected_match_version)
        if locked.status == PacketStatus.EXCLUDED and locked.excluded_reason == reason:
            return locked
        _supersede_packet_versions(locked)
        locked.status = PacketStatus.EXCLUDED
        locked.enrollment = None
        locked.excluded_reason = reason
        locked.excluded_by = actor
        locked.excluded_at = timezone.now()
        locked.match_version += 1
        _append_history(locked, "exclude", actor, reason=reason)
        locked.save()
        # Excluding a confirmed packet supersedes its versions and
        # removes their results from the active submission — an attempt
        # change that must invalidate review/export snapshots.
        assignment.grading_revision += 1
        assignment.save(update_fields=["grading_revision"])
        _mark_grouping_stale(assignment, "packet_membership")
    return locked


def unconfirm_packet(
    *,
    packet: ExamPacket,
    actor: Any,
    expected_match_version: int | None = None,
) -> ExamPacket:
    """Return a confirmed packet to candidate status.

    The submission version created at confirmation is superseded (it
    remains as history, exactly as exclude does) and its submission
    resynced; the packet keeps its OCR suggestion so it can be
    re-confirmed or matched manually. Only CONFIRMED packets can be
    unconfirmed — candidates and excluded packets are already
    unresolved.
    """
    with transaction.atomic():
        # Assignment row first — same global lock order as grading
        # saves and identity correction (P06-04), and required for the
        # results-revision bump below.
        assignment = Assignment.objects.select_for_update().get(pk=packet.assignment_id)
        locked = ExamPacket.objects.select_for_update().get(pk=packet.pk)
        _check_match_version(locked, expected_match_version)
        if locked.status != PacketStatus.CONFIRMED:
            raise MatchError("Only a confirmed packet can be unconfirmed.")
        _supersede_packet_versions(locked)
        previous = {
            "status": locked.status,
            "enrollment_id": locked.enrollment_id,
        }
        locked.status = PacketStatus.CANDIDATE
        locked.enrollment = None
        locked.confirmed_by = None
        locked.confirmed_at = None
        locked.match_version += 1
        _append_history(locked, "unconfirm", actor, previous=previous)
        locked.save()
        # Unconfirming supersedes the packet's active version — an
        # attempt change that must invalidate review/export snapshots.
        assignment.grading_revision += 1
        assignment.save(update_fields=["grading_revision"])
        _mark_grouping_stale(assignment, "packet_membership")
    return locked


def bulk_apply_matches(
    *,
    assignment: Assignment,
    items: list[dict[str, Any]],
    actor: Any,
) -> dict[str, Any]:
    """Apply confirm/exclude/unconfirm actions to an exact reviewed set.

    Each item: ``{packet_id, action: "confirm"|"exclude"|"unconfirm",
    enrollment_id?, reason?, expected_match_version?}``. Per-item
    failures (stale revision, collision, invalid enrollment) are
    collected — a bad item never blocks the rest — and reported back
    for the UI.
    """
    results: list[dict[str, Any]] = []
    packet_ids = [int(i["packet_id"]) for i in items if isinstance(i.get("packet_id"), int)]
    packets = {
        p.pk: p
        for p in ExamPacket.objects.filter(assignment=assignment, pk__in=packet_ids).select_related(
            "enrollment__student"
        )
    }
    enrollment_ids = [
        int(i["enrollment_id"]) for i in items if isinstance(i.get("enrollment_id"), int)
    ]
    enrollments = {
        e.pk: e
        for e in Enrollment.objects.filter(
            course=assignment.course, pk__in=enrollment_ids
        ).select_related("student")
    }
    for item in items:
        packet_id = item.get("packet_id")
        action = item.get("action")
        entry: dict[str, Any] = {"packet_id": packet_id, "ok": False}
        packet = packets.get(packet_id) if isinstance(packet_id, int) else None
        if packet is None:
            entry["error"] = "Packet not found."
            results.append(entry)
            continue
        try:
            expected = item.get("expected_match_version")
            if action == "confirm":
                eid = item.get("enrollment_id")
                enrollment = enrollments.get(eid) if isinstance(eid, int) else None
                if enrollment is None:
                    raise MatchError("Enrollment not found in this course.")
                confirm_packet(
                    packet=packet,
                    enrollment=enrollment,
                    actor=actor,
                    expected_match_version=expected,
                )
            elif action == "exclude":
                exclude_packet(
                    packet=packet,
                    actor=actor,
                    reason=item.get("reason") or "",
                    expected_match_version=expected,
                )
            elif action == "unconfirm":
                unconfirm_packet(
                    packet=packet,
                    actor=actor,
                    expected_match_version=expected,
                )
            else:
                raise MatchError("Unknown action.")
            entry["ok"] = True
        except ConflictError as exc:
            entry["error"] = str(exc.detail)
            entry["conflict"] = True
        except MatchError as exc:
            entry["error"] = str(exc.detail)
        except exceptions.APIException as exc:
            entry["error"] = str(exc.detail)
        results.append(entry)
    return {
        "results": results,
        "applied": sum(1 for r in results if r["ok"]),
        "failed": sum(1 for r in results if not r["ok"]),
    }


# --- OCR roster suggestions (P03-05) --------------------------------------


def compute_packet_suggestion(*, packet: ExamPacket) -> dict[str, Any]:
    """Derive an explainable roster suggestion from a packet's reads.

    Rules (PLAN.md §3, ADR 0019): only reads at/above the OCR confidence
    floor count as evidence; a unique exact normalized institutional ID
    (SIS or login ID — leading zeros preserved) is the strongest
    evidence; names are supporting evidence only. Multiple candidates,
    conflicting name/ID evidence, and no evidence all stay unresolved
    or ambiguous — a suggestion never confirms the packet.
    """
    from apps.exams import ocr

    reads = list(packet.identity_reads.all())
    # Resolve through the packet's exam version (ADR 0058); lazy import
    # avoids a circular dependency with apps.exams.services.
    from apps.exams import services as exam_services

    revision = exam_services.packet_current_revision(packet)
    # Only reads produced under the template's current revision are
    # evidence; reads from superseded revisions may still be present
    # (a re-run has not happened yet, or the packet is confirmed and
    # skipped) but must not drive a fresh suggestion (P03-06).
    current_reads = (
        [r for r in reads if r.template_revision_id == revision.pk] if revision is not None else []
    )
    stale_reads = len(reads) - len(current_reads)
    usable = [r for r in current_reads if r.normalized_text and ocr.confidence_usable(r.confidence)]
    low_confidence = sum(
        1 for r in current_reads if r.normalized_text and not ocr.confidence_usable(r.confidence)
    )
    id_texts = [r.normalized_text for r in usable if r.kind == "id"]
    name_texts = [r.normalized_text for r in usable if r.kind == "name"]
    # Approximate ID scoring needs the raw read: normalized_text is
    # already case-folded, which would collapse the case-sensitive
    # confusable map (G→6 vs g→9) before _digits sees it.
    id_raw_texts = [r.raw_text for r in usable if r.kind == "id"]

    enrollments = list(
        Enrollment.objects.filter(
            course=packet.assignment.course, state=Enrollment.State.ACTIVE
        ).select_related("student")
    )

    id_index: dict[str, list[Enrollment]] = {}
    name_index: dict[str, list[Enrollment]] = {}
    for enr in enrollments:
        st = enr.student
        for raw in (st.sis_user_id, st.login_id):
            norm = ocr.normalize_id(raw or "")
            if norm:
                id_index.setdefault(norm, []).append(enr)
        norm_name = ocr.normalize_name(st.name)
        if norm_name:
            name_index.setdefault(norm_name, []).append(enr)

    id_candidates: dict[int, Enrollment] = {}
    for text in id_texts:
        for enr in id_index.get(text, []):
            id_candidates[enr.pk] = enr
    name_candidates: dict[int, Enrollment] = {}
    for text in name_texts:
        for enr in name_index.get(text, []):
            name_candidates[enr.pk] = enr

    reasons: list[str] = []
    status = "unresolved"
    basis: str | None = None
    chosen: Enrollment | None = None

    name_tie = False
    if id_candidates:
        if len(id_candidates) == 1:
            only = next(iter(id_candidates.values()))
            # Name candidates sharing the chosen student's own normalized
            # name are duplicate roster names — consistent but
            # non-discriminating evidence, not a contradiction. Only a
            # differently-named candidate conflicts with the ID match.
            chosen_name = ocr.normalize_name(only.student.name)
            contradicting = {
                pk
                for pk, enr in name_candidates.items()
                if pk != only.pk and ocr.normalize_name(enr.student.name) != chosen_name
            }
            if contradicting:
                status = "ambiguous"
                reasons.append(
                    "Recognized ID points to one student but the name "
                    "evidence points to a different student."
                )
            else:
                status = "suggested"
                basis = "id"
                chosen = only
                reasons.append("Unique exact institutional-ID match.")
                shared = len(name_candidates) - (1 if only.pk in name_candidates else 0)
                if only.pk in name_candidates:
                    reasons.append("Name evidence is consistent.")
                if shared:
                    reasons.append(
                        f"{shared} other roster student(s) share this name; "
                        "the unique ID discriminates."
                    )
        else:
            status = "ambiguous"
            reasons.append(f"Recognized ID matches {len(id_candidates)} students on the roster.")
    elif name_candidates:
        if len(name_candidates) == 1:
            only = next(iter(name_candidates.values()))
            status = "suggested"
            basis = "name"
            chosen = only
            reasons.append("Unique name match; no institutional-ID evidence.")
        else:
            distinct_names = {
                ocr.normalize_name(enr.student.name) for enr in name_candidates.values()
            }
            if len(distinct_names) == 1:
                # Duplicate roster names: consistent but
                # non-discriminating — ID similarity in the
                # approximate pass may still break the tie.
                name_tie = True
            else:
                status = "ambiguous"
                reasons.append(
                    "Recognized name matches students with different names on the roster."
                )
    if status == "unresolved":
        # No decisive exact evidence: rank roster enrollments by
        # combined name+ID similarity and suggest only a clear unique
        # best (ADR 0023). Ambiguous/conflicting exact outcomes above
        # are never fuzzy-resolved; same-name duplicates reach here so
        # a strong ID read can discriminate them.
        scored: list[tuple[float, float, float, Enrollment]] = []
        for enr in enrollments:
            st = enr.student
            score, id_sim, name_sim = ocr.approximate_score(
                id_texts=id_raw_texts,
                name_texts=name_texts,
                roster_ids=[i for i in (st.sis_user_id, st.login_id) if i],
                roster_name=st.name,
            )
            scored.append((score, id_sim, name_sim, enr))
        scored.sort(key=lambda item: item[0], reverse=True)
        best_score = scored[0][0] if scored else 0.0
        margin = best_score - scored[1][0] if len(scored) > 1 else best_score
        if scored and best_score >= ocr.APPROX_SCORE_MIN and margin >= ocr.APPROX_MARGIN_MIN:
            _score, id_sim, name_sim, top = scored[0]
            status = "suggested"
            basis = "approximate"
            chosen = top
            reasons.append(
                "Approximate match: no exact ID/name evidence; "
                f"combined similarity {best_score:.2f} "
                f"(ID {id_sim:.2f}, name {name_sim:.2f}), "
                f"runner-up margin {margin:.2f}."
            )
            if name_tie:
                reasons.append(
                    f"{len(name_candidates)} roster students share this "
                    "name; ID similarity discriminated between them."
                )
        elif name_tie:
            status = "ambiguous"
            reasons.append(
                f"Recognized name matches {len(name_candidates)} students "
                "who share this name; ID evidence could not discriminate "
                "between them."
            )
            if scored and best_score > 0:
                reasons.append(
                    "Best approximate candidate scored "
                    f"{best_score:.2f} (margin {margin:.2f}); below the "
                    "suggestion threshold."
                )
        else:
            reasons.append("No roster student matches the recognized identity text.")
            if scored and best_score > 0:
                reasons.append(
                    "Best approximate candidate scored "
                    f"{best_score:.2f} (margin {margin:.2f}); below the "
                    "suggestion threshold."
                )

    if low_confidence:
        reasons.append(f"{low_confidence} low-confidence read(s) were not used as evidence.")
    if not usable:
        reasons.append("No usable OCR text was recognized on the identity regions.")
    if stale_reads:
        reasons.append(
            f"{stale_reads} read(s) predate the current template revision "
            "and were not used as evidence; re-run OCR to refresh."
        )

    first = next((r for r in current_reads if r.engine), None)
    return {
        "status": status,
        "basis": basis,
        "enrollment_id": chosen.pk if chosen else None,
        "reasons": reasons,
        "template_revision": revision.pk if revision else None,
        "engine": first.engine if first else "",
        "engine_version": first.engine_version if first else "",
        "reads": len(current_reads),
        "low_confidence_reads": low_confidence,
        "stale_reads": stale_reads,
        "computed_at": timezone.now().isoformat(),
    }
