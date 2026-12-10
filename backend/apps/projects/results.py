"""Results, manual scores, annotations, and release (P17-01, PLAN.md §3).

Builds on the P16 ``TestRun`` rows: this module owns the read/score
side of the code-project workflow —

- ``ProjectRelease``: the permanent course-wide release flag every
  student surface checks server-side. Pre-release students see
  visibility-filtered per-test outcomes and the automated total, but
  no manual grades, comments, annotations, source files, combined
  totals, or best-attempt selection (ADR 0046).
- ``ManualScore``/``ManualScoreEntry``: staff per-attempt criterion
  scores with Decimal validation, expected-revision conflicts, and
  atomic append-only audit. A missing score is *not* zero — totals stay
  incomplete until every criterion in the graded version is scored.
- ``SourceAnnotation``/``SourceAnnotationEntry``: staff text-range
  annotations anchored to ``file_path`` + char offsets inside the
  immutable attempt archive; authors edit/delete their own; every
  mutation is audited.
- Result documents: per-test status/score plus computed totals for one
  ``ProjectVersion``. Staff see full run details; students get the
  visibility-filtered view (hidden tests expose only a positional
  "Hidden N" label, points, and pass/fail; visible tests expose the
  per-kind fields listed in ``revealed_fields``) with the automated
  total available pre-release and manual feedback added at release
  (ADR 0046).

Best-attempt selection, publish-triggered regrades, and LMS export
are P17-02 scope; the totals computed here are the inputs it consumes.
"""

import io
import uuid
import zipfile
from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import F
from django.http import Http404
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses import regrade_windows
from apps.penalties import services as penalties_services
from apps.projects import extensions, services
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ManualScore,
    ManualScoreEntry,
    ProjectRelease,
    ProjectVersion,
    SourceAnnotation,
    SourceAnnotationEntry,
    TestRun,
)
from apps.storage import UnsafeObjectKeyError, default_store
from config.exceptions import ConflictError

POINT_QUANTUM = Decimal("0.01")
ZERO = Decimal("0")

MAX_COMMENT_CHARS = 4000
MAX_ANNOTATION_BODY_CHARS = 4000
# Only reasonably sized text members are annotatable; larger files are
# rejected rather than decoded into memory unbounded.
MAX_ANNOTATABLE_FILE_BYTES = 1024 * 1024


def _decimal_str(value: Decimal | None) -> str | None:
    return str(value.quantize(POINT_QUANTUM)) if value is not None else None


# --- Release ---


def release_for(project: CodeProject) -> ProjectRelease | None:
    return ProjectRelease.objects.filter(project=project).first()


def is_released(project: CodeProject) -> bool:
    return ProjectRelease.objects.filter(project_id=project.pk).exists()


def release_state_document(project: CodeProject) -> dict[str, Any]:
    release = release_for(project)
    if release is None:
        return {"released": False, "released_at": None, "released_by_email": None}
    return {
        "released": True,
        "released_at": release.released_at,
        "released_by_email": (release.released_by.email if release.released_by else None),
    }


def release_project(*, project: CodeProject, actor: User) -> ProjectRelease:
    """Release all grades/feedback for the project course-wide.

    Idempotent and permanent-open: a second call returns the existing
    release. Serialized on the project row lock so concurrent releases
    cannot double-write.
    """
    with transaction.atomic():
        locked = services._lock_project(project)
        existing = ProjectRelease.objects.filter(project=locked).first()
        if existing is not None:
            return existing
        try:
            with transaction.atomic():
                release = ProjectRelease.objects.create(
                    project=locked, released_at=timezone.now(), released_by=actor
                )
        except IntegrityError:
            # OneToOne race: the other transaction won; return its row.
            existing = ProjectRelease.objects.filter(project=locked).first()
            if existing is not None:
                return existing
            raise
        from apps.notifications import services as notification_services

        notification_services.project_grades_released(project=locked, actor=actor)
        return release


# --- Version/result resolution ---


def results_version(project: CodeProject, attempt: CodeAttempt) -> ProjectVersion:
    """The version whose scores count for ``attempt`` right now.

    The project's active published version wins ("only current-version
    scores count"); an unpublished project falls back to the version the
    attempt was accepted under so staff can still inspect it.
    """
    if project.active_version_id is not None:
        active = project.active_version
        assert active is not None  # active_version_id guarantees the row
        return active
    return attempt.project_version


def _version_tests(version: ProjectVersion) -> dict[str, dict[str, Any]]:
    snapshot = version.snapshot if isinstance(version.snapshot, dict) else {}
    return {
        str(t.get("id")): t
        for t in (snapshot.get("tests") or [])
        if isinstance(t, dict) and t.get("id") is not None
    }


def _version_criteria(version: ProjectVersion) -> list[dict[str, Any]]:
    snapshot = version.snapshot if isinstance(version.snapshot, dict) else {}
    return [
        c
        for c in (snapshot.get("manual_criteria") or [])
        if isinstance(c, dict) and c.get("stable_key")
    ]


def _runs_for_version(attempt: CodeAttempt, version: ProjectVersion) -> list[TestRun]:
    return list(TestRun.objects.filter(attempt=attempt, project_version=version).order_by("id"))


def _manual_scores_for(attempt: CodeAttempt) -> dict[str, ManualScore]:
    return {str(s.criterion_key): s for s in attempt.manual_scores.all()}


def _score_covers_criterion(score: ManualScore, criterion: dict[str, Any]) -> bool:
    """Whether a stored ManualScore still applies to ``criterion`` (P17-02).

    Manual scores carry forward across published versions only for
    *unchanged* criteria (PLAN.md §3): the ``stable_key`` match is
    already enforced by the lookup, so "unchanged" here means the
    write-time ``criterion_name``/``max_points`` snapshots still equal
    the graded version's values. A renamed or re-pointed criterion
    requires regrading — its stale score never counts toward totals.
    """
    try:
        criterion_max = Decimal(str(criterion.get("max_points") or "0"))
    except InvalidOperation:
        return False
    return (
        score.criterion_name == str(criterion.get("name") or "")
        and score.max_points == criterion_max
    )


def _totals(
    version: ProjectVersion,
    runs: list[TestRun],
    scores: dict[str, ManualScore],
) -> dict[str, Any]:
    """Computed totals for one attempt under one version.

    ``complete`` requires every snapshot test to have a run *and* every
    snapshot criterion to carry a current (unchanged-criterion) non-null
    score — a missing manual score is never treated as zero, and a score
    carried onto a changed criterion requires regrading (PLAN.md §3).
    """
    tests = _version_tests(version)
    criteria = _version_criteria(version)
    automated_total = sum((r.score for r in runs), ZERO)
    manual_total = ZERO
    manual_complete = True
    for criterion in criteria:
        score = scores.get(str(criterion["stable_key"]))
        if score is None or score.score is None or not _score_covers_criterion(score, criterion):
            manual_complete = False
        else:
            manual_total += score.score
    automated_complete = all(str(tid) in {r.test_ref for r in runs} for tid in tests)
    complete = manual_complete and automated_complete and bool(tests or criteria)
    return {
        "automated_total": _decimal_str(automated_total) or "0.00",
        "manual_total": _decimal_str(manual_total) or "0.00",
        "combined_total": _decimal_str(automated_total + manual_total) or "0.00",
        "manual_complete": manual_complete,
        "automated_complete": automated_complete,
        "complete": complete,
    }


# --- Staff documents ---


def manual_score_document(score: ManualScore) -> dict[str, Any]:
    return {
        "id": score.id,
        "attempt_id": score.attempt_id,
        "criterion_key": str(score.criterion_key),
        "criterion_name": score.criterion_name,
        "max_points": _decimal_str(score.max_points),
        "score": _decimal_str(score.score),
        "comment": score.comment,
        "revision": score.revision,
        "graded_by_name": (score.graded_by.get_full_name() or None if score.graded_by else None),
        "graded_by_email": (score.graded_by.email if score.graded_by else None),
        "last_grader_email": (score.last_grader.email if score.last_grader else None),
        "graded_at": score.graded_at.isoformat() if score.graded_at else None,
        "created_at": score.created_at.isoformat(),
        "updated_at": score.updated_at.isoformat(),
    }


def _staff_manual_criterion_entry(
    criterion: dict[str, Any], score: ManualScore | None
) -> dict[str, Any]:
    """One graded-version criterion merged with its ManualScore row."""
    entry: dict[str, Any] = {
        "stable_key": str(criterion["stable_key"]),
        "name": str(criterion.get("name") or ""),
        "max_points": _decimal_str(Decimal(str(criterion.get("max_points") or "0"))),
        "position": criterion.get("position"),
        "score": None,
        "comment": "",
        "score_revision": 0,
        "graded_by_name": None,
        "graded_by_email": None,
        "graded_at": None,
    }
    if score is not None:
        entry.update(
            {
                "score": _decimal_str(score.score),
                "comment": score.comment,
                "score_revision": score.revision,
                "graded_by_name": (
                    score.graded_by.get_full_name() or None if score.graded_by else None
                ),
                "graded_by_email": (score.graded_by.email if score.graded_by else None),
                "graded_at": score.graded_at.isoformat() if score.graded_at else None,
                # P17-02: the stored score no longer matches this version's
                # criterion (renamed/re-pointed) — it needs regrading
                # before it counts toward totals again.
                "needs_regrade": not _score_covers_criterion(score, criterion),
            }
        )
    else:
        entry["needs_regrade"] = False
    return entry


def _run_dict(run: TestRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "test_ref": run.test_ref,
        "name": run.name,
        "kind": run.kind,
        "points": _decimal_str(run.points),
        "status": run.status,
        "score": _decimal_str(run.score),
        "details": run.details,
        "output_object_key": run.output_object_key,
        "created_at": run.created_at.isoformat(),
    }


def attempt_results_document(
    attempt: CodeAttempt, version: ProjectVersion | None = None
) -> dict[str, Any]:
    """Staff per-attempt results: full runs + manual criteria + totals."""
    version = version or results_version(attempt.project, attempt)
    runs = _runs_for_version(attempt, version)
    scores = _manual_scores_for(attempt)
    criteria_entries = [
        _staff_manual_criterion_entry(c, scores.get(str(c["stable_key"])))
        for c in _version_criteria(version)
    ]
    return {
        "attempt_id": attempt.id,
        "version": {"id": version.id, "version": version.version},
        "state": attempt.state,
        "tests": [_run_dict(r) for r in runs],
        "manual_criteria": criteria_entries,
        "totals": _totals(version, runs, scores),
    }


# --- Student documents (visibility-filtered, pre- and post-release) ---

# Placeholder detail fields emitted on every student test entry so the
# API contract is stable; reveal flags decide which carry real values.
_STUDENT_DETAIL_DEFAULTS: dict[str, Any] = {
    "kind": None,
    "status": None,
    "exit_code": None,
    "stdout": "",
    "stderr": "",
    "truncated": False,
    "source": "",
    "cases": [],
    "target_function": "",
}


def _hidden_test_labels(version: ProjectVersion) -> dict[str, str]:
    """``test_ref`` → positional "Hidden N" label for non-visible tests.

    Numbered sequentially in published-version (position) order so the
    label is deterministic per version and never derives from the real
    name — hidden test names must not reach students (ADR 0046).
    """
    snapshot = version.snapshot if isinstance(version.snapshot, dict) else {}
    labels: dict[str, str] = {}
    count = 0
    for spec in snapshot.get("tests") or []:
        if not isinstance(spec, dict):
            continue
        if spec.get("visibility") == "visible":
            continue
        count += 1
        labels[str(spec.get("id"))] = f"Hidden {count}"
    return labels


def _student_test_dict(
    run: TestRun, spec: dict[str, Any] | None, *, label: str | None
) -> dict[str, Any] | None:
    """Visibility-filtered per-test result for students.

    Hidden tests (and runs without a visible spec) expose only the
    positional label, points, score, and pass/fail — never the real
    name, kind, status detail, output, or diagnostics. Visible tests
    expose their name plus the flagged detail fields from the spec's
    ``revealed_fields`` (ADR 0046); per-case entries carry index/status
    plus flagged fields only. Visible tests also always carry structural
    metadata (``kind``/``status``; per-case ``error_code``) — these are
    outcome plumbing, not case detail, and are not gated by the flags.
    Visible function tests also carry their target function name because
    that is part of the student-facing exercise interface.
    """
    spec = spec or {}
    base = {
        # ``id`` is the version-snapshot test ref — an opaque handle the
        # learner needs to file a regrade request (P19-02); it reveals
        # nothing about hidden-test content.
        "id": run.test_ref,
        "score": _decimal_str(run.score) or "0.00",
        "passed": run.status == TestRun.Status.PASSED,
    }
    if spec.get("visibility") != "visible":
        # Hidden tests carry the full key set with null/empty details so
        # the response contract is stable; the values themselves are
        # placeholders, never real data.
        return {
            "name": label or "Hidden",
            "points": _decimal_str(run.points),
            **_STUDENT_DETAIL_DEFAULTS,
            **base,
        }

    revealed = spec.get("revealed_fields")
    if revealed is None:
        # Snapshots published before ADR 0046 predate revealed_fields:
        # unit tests always showed bounded output, cli cases always
        # showed the exit code, and function tests used the show_*
        # booleans. Map those rules so already-active versions keep
        # their behavior until republished.
        kind = str(spec.get("kind") or run.kind)
        if kind == "unit_test":
            revealed = ["output"]
        elif kind == "cli":
            revealed = ["exit_code"]
        else:
            revealed = [
                key
                for key, flag in (
                    ("arguments", "show_arguments"),
                    ("expected", "show_expected"),
                    ("actual", "show_actual"),
                )
                if spec.get(flag)
            ]
    revealed = set(revealed or [])
    doc: dict[str, Any] = {
        "name": run.name or str(run.test_ref),
        "points": _decimal_str(run.points),
        **_STUDENT_DETAIL_DEFAULTS,
        "kind": run.kind,
        "status": run.status,
        "target_function": (
            str(spec.get("target_function") or "") if run.kind == "function" else ""
        ),
        **base,
    }
    details = run.details if isinstance(run.details, dict) else {}
    if run.kind == "unit_test":
        if "output" in revealed:
            doc["exit_code"] = details.get("exit_code")
            doc["stdout"] = details.get("stdout", "")
            doc["stderr"] = details.get("stderr", "")
            doc["truncated"] = bool(details.get("truncated"))
        if "source" in revealed:
            doc["source"] = str(spec.get("source") or "")
        # Per-case pytest outcomes are structural metadata like the
        # cli/function case index/status — always shown for visible
        # tests so students see which cases passed/failed. Case names
        # derive from the instructor's test source, so they are only
        # emitted when "source" is revealed (ADR 0046).
        cases = []
        for index, case in enumerate(details.get("cases") or []):
            if not isinstance(case, dict):
                continue
            case_entry: dict[str, Any] = {
                "index": index,
                "status": case.get("status"),
            }
            if "source" in revealed and case.get("name"):
                case_entry["name"] = case["name"]
            if case.get("error_code"):
                case_entry["error_code"] = case["error_code"]
            cases.append(case_entry)
        doc["cases"] = cases
    elif run.kind in ("cli", "function"):
        cases = []
        for case in details.get("cases") or []:
            if not isinstance(case, dict):
                continue
            entry: dict[str, Any] = {
                "index": case.get("index"),
                "status": case.get("status"),
            }
            if case.get("error_code"):
                entry["error_code"] = case["error_code"]
            if run.kind == "cli":
                for field in (
                    "arguments",
                    "stdin",
                    "stdout",
                    "stderr",
                    "exit_code",
                    "expected_stdout",
                    "expected_stderr",
                    "expected_exit_code",
                ):
                    if field in revealed and field in case:
                        entry[field] = case[field]
            else:
                for field in (
                    "arguments",
                    "expected",
                    "actual",
                    "stdout",
                    "stderr",
                    "expected_stdout",
                    "expected_stderr",
                ):
                    if field in revealed and field in case:
                        entry[field] = case[field]
            cases.append(entry)
        doc["cases"] = cases
    return doc


def _student_manual_entry(criterion: dict[str, Any], score: ManualScore | None) -> dict[str, Any]:
    # A score carried onto a changed criterion is stale: students see it
    # as ungraded until staff regrade it (never a silent wrong total).
    current = score is not None and _score_covers_criterion(score, criterion)
    return {
        "stable_key": str(criterion["stable_key"]),
        "name": str(criterion.get("name") or ""),
        "max_points": _decimal_str(Decimal(str(criterion.get("max_points") or "0"))),
        "score": _decimal_str(score.score) if current and score is not None else None,
        "comment": score.comment if current and score is not None else "",
    }


def _version_points_possible(version: ProjectVersion) -> Decimal:
    """Max combined points under the version snapshot (tests + criteria)."""
    snapshot = version.snapshot if isinstance(version.snapshot, dict) else {}
    tests = snapshot.get("tests") or []
    criteria = snapshot.get("manual_criteria") or []
    total = sum(
        (Decimal(str(t.get("points") or "0")) for t in tests if isinstance(t, dict)),
        ZERO,
    )
    total += sum(
        (Decimal(str(c.get("max_points") or "0")) for c in criteria if isinstance(c, dict)),
        ZERO,
    )
    return total


def student_results_document(attempt: CodeAttempt, *, released: bool) -> dict[str, Any]:
    """Per-attempt results for the owning learner, visibility-filtered.

    ``released`` comes from ``is_released(project)`` — callers MUST pass
    it explicitly. Pre-release the document carries only the
    visibility-filtered per-test outcomes and the automated total: no
    manual scores, comments, combined totals, or best-attempt selection
    (ADR 0046). Post-release it adds manual criteria and totals.
    Hidden-test internals never appear on either path.
    """
    project = attempt.project
    version = results_version(project, attempt)
    runs = _runs_for_version(attempt, version)
    specs = _version_tests(version)
    hidden_labels = _hidden_test_labels(version)
    scores = _manual_scores_for(attempt)
    tests = [
        entry
        for run in runs
        if (
            entry := _student_test_dict(
                run, specs.get(run.test_ref), label=hidden_labels.get(run.test_ref)
            )
        )
        is not None
    ]
    totals = _totals(version, runs, scores)
    extension = extensions.extension_for_scope(project, attempt.enrollment, attempt.group)
    scope_due = extensions.effective_due_at(project, extension)
    penalty = penalties_services.compute_penalty(
        policy=project.late_penalty if project.allow_late_submissions else None,
        submitted_at=attempt.submitted_at,
        due_at=scope_due,
        earned=Decimal(str(totals["combined_total"])),
        possible=_version_points_possible(version),
    )
    release = release_for(project) if released else None
    window = regrade_windows.window_document(
        released_at=release.released_at if release is not None else None,
        course=project.course,
        override_unlimited=project.regrade_request_window_unlimited,
        override_days=project.regrade_request_window_days,
    )
    doc: dict[str, Any] = {
        "attempt_id": attempt.id,
        "attempt_number": attempt.attempt_number,
        "state": attempt.state,
        "failure_kind": attempt.failure_kind,
        "version": version.version,
        "released": released,
        "time_zone": project.course.lms_time_zone,
        "regrade_requests_enabled": window["regrade_requests_enabled"],
        "regrade_request_deadline": window["regrade_request_deadline"],
        "tests": tests,
        "manual": [],
        "automated_total": totals["automated_total"],
        "manual_total": None,
        "combined_total": None,
        "complete": None,
        # Penalty fields stay null until release: ``adjusted_total``
        # derives from the combined total, which hides manual scores
        # pre-release (ADR 0046).
        "late": None,
        "late_penalty": None,
        "adjusted_total": None,
        "late_detail": None,
        "selected_attempt_id": None,
        "submitted_at": attempt.submitted_at,
        "finished_at": attempt.finished_at,
    }
    if released:
        doc.update(
            {
                "manual": [
                    _student_manual_entry(c, scores.get(str(c["stable_key"])))
                    for c in _version_criteria(version)
                ],
                "manual_total": totals["manual_total"],
                "combined_total": totals["combined_total"],
                "complete": totals["complete"],
                "late": penalty["late"],
                "late_penalty": penalty["penalty"],
                "adjusted_total": penalty["adjusted"],
                "late_detail": penalty["detail"],
            }
        )
    return doc


# --- Manual scores ---


def _score_snapshot(score: ManualScore) -> dict[str, Any]:
    return {
        "score_id": score.id,
        "criterion_key": str(score.criterion_key),
        "criterion_name": score.criterion_name,
        "max_points": _decimal_str(score.max_points),
        "score": _decimal_str(score.score),
        "comment": score.comment,
        "revision": score.revision,
    }


def _validate_manual_score_input(
    score: Any, max_points: Decimal, comment: Any
) -> tuple[Decimal | None, str]:
    if comment is None:
        comment = ""
    if not isinstance(comment, str):
        raise exceptions.ValidationError({"comment": "Comment must be text."})
    if len(comment) > MAX_COMMENT_CHARS:
        raise exceptions.ValidationError({"comment": "Comment is too long."})
    if score is None:
        return None, comment
    try:
        value = score if isinstance(score, Decimal) else Decimal(str(score))
    except (InvalidOperation, ValueError):
        raise exceptions.ValidationError({"score": "Score must be a decimal number."}) from None
    if not value.is_finite():
        raise exceptions.ValidationError({"score": "Score must be a decimal number."})
    if value != value.quantize(POINT_QUANTUM):
        raise exceptions.ValidationError({"score": "Score allows at most two decimal places."})
    value = value.quantize(POINT_QUANTUM)
    if value < ZERO or value > max_points:
        raise exceptions.ValidationError(
            {"score": f"Score must be between 0.00 and {_decimal_str(max_points)}."}
        )
    return value, comment


def upsert_manual_score(
    *,
    attempt: CodeAttempt,
    actor: User,
    criterion_key: uuid.UUID,
    score: Any,
    comment: Any,
    expected_revision: int,
) -> ManualScore:
    """Create or update the ManualScore for (attempt, criterion).

    The criterion must exist in the *graded version's* snapshot (the
    same version ``_totals`` scores against — active published version,
    or the attempt's pinned version while unpublished), so the awarded
    score can never exceed the published ``max_points`` and draft-only
    criteria cannot collect orphan scores that totals would ignore.
    ``stable_key`` is the cross-version identity. CAS on
    ``expected_revision`` (0 = no row yet) returns 409 with the current
    authorized document on mismatch. Score/comment and the audit entry
    commit atomically.
    """
    version = results_version(attempt.project, attempt)
    criterion = next(
        (c for c in _version_criteria(version) if str(c.get("stable_key")) == str(criterion_key)),
        None,
    )
    if criterion is None:
        raise Http404
    try:
        criterion_max = Decimal(str(criterion.get("max_points") or "0"))
    except InvalidOperation:
        raise Http404 from None
    criterion_name = str(criterion.get("name") or "")
    clean_score, clean_comment = _validate_manual_score_input(score, criterion_max, comment)
    with transaction.atomic():
        # Serialize concurrent upserts on the attempt row.
        CodeAttempt.objects.select_for_update().get(pk=attempt.pk)
        existing = (
            ManualScore.objects.select_for_update()
            .filter(attempt_id=attempt.pk, criterion_key=criterion_key)
            .first()
        )
        if existing is None:
            if expected_revision != 0:
                raise ConflictError(
                    "No manual score exists for this criterion yet; "
                    "reload and retry with expected_revision 0.",
                    payload={"score": None},
                )
            row = ManualScore(
                attempt_id=attempt.pk,
                criterion_key=criterion_key,
                criterion_name=criterion_name,
                max_points=criterion_max,
                revision=0,
            )
            before = None
        else:
            row = existing
            if row.revision != expected_revision:
                raise ConflictError(
                    f"Manual score revision {row.revision} does not match "
                    f"expected_revision {expected_revision}; reload and retry.",
                    payload={"score": manual_score_document(row)},
                )
            before = _score_snapshot(row)

        row.score = clean_score
        row.comment = clean_comment
        row.criterion_name = criterion_name
        row.max_points = criterion_max
        row.revision += 1
        row.graded_by = actor
        row.last_grader = actor
        # graded_at tracks the most recent grading save (like graded_by);
        # the first save's time stays in created_at and the audit entries.
        row.graded_at = timezone.now()
        row.save()
        ManualScoreEntry.objects.create(
            score=row,
            actor=actor,
            revision=row.revision,
            before=before,
            after=_score_snapshot(row),
        )
        # Every results-relevant mutation bumps the project counter so
        # review approvals/export batches bound to it go stale (P17-02).
        CodeProject.objects.filter(pk=attempt.project_id).update(
            results_revision=F("results_revision") + 1
        )
    return row


def manual_score_history(score: ManualScore) -> list[dict[str, Any]]:
    """Append-only audit entries for one manual score, oldest first."""
    return [
        {
            "id": entry.id,
            "revision": entry.revision,
            "actor_email": entry.actor.email if entry.actor else None,
            "created_at": entry.created_at.isoformat(),
            "before": entry.before,
            "after": entry.after,
        }
        for entry in score.entries.select_related("actor").order_by("id")
    ]


# --- Source annotations ---


def _annotation_snapshot(annotation: SourceAnnotation) -> dict[str, Any]:
    return {
        "annotation_id": annotation.id,
        "file_path": annotation.file_path,
        "start_offset": annotation.start_offset,
        "end_offset": annotation.end_offset,
        "body": annotation.body,
        "revision": annotation.revision,
        "deleted": annotation.deleted_at is not None,
    }


# Bounds for the staff/learner source-file document feeding the
# IDE-like viewer: at most this many members, each decoded only up to
# the annotatable size cap.
MAX_SOURCE_FILES = 500


def archive_files_document(attempt: CodeAttempt) -> dict[str, Any]:
    """Bounded text view of the attempt's stored source archive.

    Returns ``{"files": [{"path", "size", "text"}]}`` for the read-only
    source viewer and annotation anchoring: every regular member is
    listed; ``text`` carries the UTF-8 decode only for members within
    ``MAX_ANNOTATABLE_FILE_BYTES`` (binary/oversize members get
    ``text=None``). The stored archive is the exact validated bytes the
    runner executed, so offsets line up with annotation anchors.
    """
    if not attempt.archive_object_key:
        raise Http404
    try:
        archive_bytes = default_store.open(attempt.archive_object_key).read()
    except (OSError, UnsafeObjectKeyError):
        raise Http404 from None
    try:
        archive = zipfile.ZipFile(io.BytesIO(archive_bytes))
    except zipfile.BadZipFile:
        raise Http404 from None
    files: list[dict[str, Any]] = []
    with archive:
        for info in archive.infolist()[:MAX_SOURCE_FILES]:
            if info.is_dir():
                continue
            entry: dict[str, Any] = {"path": info.filename, "size": info.file_size, "text": None}
            if info.file_size <= MAX_ANNOTATABLE_FILE_BYTES:
                try:
                    entry["text"] = archive.read(info).decode("utf-8")
                except (UnicodeDecodeError, RuntimeError, zipfile.BadZipFile):
                    entry["text"] = None
            files.append(entry)
    return {"files": files}


def annotation_document(annotation: SourceAnnotation, *, staff: bool) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "id": annotation.id,
        "attempt_id": annotation.attempt_id,
        "file_path": annotation.file_path,
        "start_offset": annotation.start_offset,
        "end_offset": annotation.end_offset,
        "body": annotation.body,
        "revision": annotation.revision,
        "created_at": annotation.created_at.isoformat(),
        "updated_at": annotation.updated_at.isoformat(),
    }
    if staff:
        if annotation.author:
            doc["author_name"] = annotation.author.get_full_name() or None
            doc["author_email"] = annotation.author.email
        else:
            doc["author_name"] = None
            doc["author_email"] = None
        doc["deleted"] = annotation.deleted_at is not None
    return doc


def _archive_member_text(attempt: CodeAttempt, file_path: str) -> str:
    """Read and decode one archive member for range validation.

    The stored archive is the exact validated bytes the runner executed;
    member lookup is exact-match so only real submission files anchor.
    """
    if not attempt.archive_object_key:
        raise exceptions.ValidationError({"file_path": "Attempt has no stored source."})
    try:
        archive_bytes = default_store.open(attempt.archive_object_key).read()
    except (OSError, UnsafeObjectKeyError) as exc:
        raise exceptions.ValidationError(
            {"file_path": "Stored submission archive is unreadable."}
        ) from exc
    try:
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
            try:
                info = zf.getinfo(file_path)
            except KeyError:
                raise exceptions.ValidationError(
                    {"file_path": "File not found in the submitted archive."}
                ) from None
            if info.is_dir() or info.file_size > MAX_ANNOTATABLE_FILE_BYTES:
                raise exceptions.ValidationError({"file_path": "This file cannot be annotated."})
            raw = zf.read(info)
    except zipfile.BadZipFile as exc:
        raise exceptions.ValidationError(
            {"file_path": "Stored submission archive is unreadable."}
        ) from exc
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise exceptions.ValidationError(
            {"file_path": "Only UTF-8 text files can be annotated."}
        ) from None


def _normalize_file_path(file_path: Any) -> str:
    if not isinstance(file_path, str) or not file_path.strip():
        raise exceptions.ValidationError({"file_path": "File path is required."})
    path = file_path.strip()
    pure = PurePosixPath(path)
    if (
        pure.is_absolute()
        or "\\" in path
        or any(part in ("", ".", "..") for part in pure.parts)
        or len(path) > 500
    ):
        raise exceptions.ValidationError({"file_path": "Invalid file path."})
    return path


def _validate_range(start: Any, end: Any, text_length: int) -> tuple[int, int]:
    try:
        start_i = int(start)
        end_i = int(end)
    except (TypeError, ValueError):
        raise exceptions.ValidationError(
            {"detail": "start_offset and end_offset must be integers."}
        ) from None
    if start_i < 0 or end_i <= start_i or end_i > text_length:
        raise exceptions.ValidationError({"detail": "Annotation range is outside the file."})
    return start_i, end_i


def _validate_body(body: Any) -> str:
    if not isinstance(body, str) or not body.strip():
        raise exceptions.ValidationError({"body": "Annotation text is required."})
    if len(body) > MAX_ANNOTATION_BODY_CHARS:
        raise exceptions.ValidationError({"body": "Annotation text is too long."})
    return body


def create_annotation(
    *,
    attempt: CodeAttempt,
    actor: User,
    file_path: Any,
    start_offset: Any,
    end_offset: Any,
    body: Any,
) -> SourceAnnotation:
    """Anchor a new staff annotation to a range in the attempt's source."""
    path = _normalize_file_path(file_path)
    text = _archive_member_text(attempt, path)
    start, end = _validate_range(start_offset, end_offset, len(text))
    clean_body = _validate_body(body)
    with transaction.atomic():
        annotation = SourceAnnotation.objects.create(
            attempt=attempt,
            file_path=path,
            start_offset=start,
            end_offset=end,
            body=clean_body,
            author=actor,
            revision=1,
        )
        SourceAnnotationEntry.objects.create(
            annotation=annotation,
            actor=actor,
            action=SourceAnnotation.Action.CREATED,
            revision=1,
            before=None,
            after=_annotation_snapshot(annotation),
        )
    return annotation


def _annotation_or_404(attempt: CodeAttempt, annotation_id: int) -> SourceAnnotation:
    return SourceAnnotation.objects.get(pk=annotation_id, attempt=attempt)


def _require_author(annotation: SourceAnnotation, actor: User) -> None:
    if annotation.author_id is None or annotation.author_id != actor.id:
        raise exceptions.PermissionDenied("Only the annotation author may change it.")


def update_annotation(
    *,
    annotation: SourceAnnotation,
    actor: User,
    expected_revision: int,
    body: Any = None,
    start_offset: Any = None,
    end_offset: Any = None,
    body_set: bool = False,
    range_set: bool = False,
) -> SourceAnnotation:
    """Edit an annotation's body and/or range; author-only, CAS-guarded."""
    _require_author(annotation, actor)
    with transaction.atomic():
        locked = SourceAnnotation.objects.select_for_update().get(pk=annotation.pk)
        if locked.deleted_at is not None:
            raise exceptions.ValidationError({"detail": "Annotation was deleted."})
        if locked.revision != expected_revision:
            raise ConflictError(
                f"Annotation revision {locked.revision} does not match "
                f"expected_revision {expected_revision}; reload and retry.",
                payload={"annotation": annotation_document(locked, staff=True)},
            )
        before = _annotation_snapshot(locked)
        if body_set:
            locked.body = _validate_body(body)
        if range_set:
            attempt = CodeAttempt.objects.select_related("project").get(pk=locked.attempt_id)
            text = _archive_member_text(attempt, locked.file_path)
            locked.start_offset, locked.end_offset = _validate_range(
                start_offset, end_offset, len(text)
            )
        locked.revision += 1
        locked.save()
        SourceAnnotationEntry.objects.create(
            annotation=locked,
            actor=actor,
            action=SourceAnnotation.Action.UPDATED,
            revision=locked.revision,
            before=before,
            after=_annotation_snapshot(locked),
        )
    return locked


def delete_annotation(
    *, annotation: SourceAnnotation, actor: User, expected_revision: int
) -> SourceAnnotation:
    """Soft-delete an annotation; author-only, CAS-guarded, audited."""
    _require_author(annotation, actor)
    with transaction.atomic():
        locked = SourceAnnotation.objects.select_for_update().get(pk=annotation.pk)
        if locked.deleted_at is not None:
            raise exceptions.ValidationError({"detail": "Annotation was already deleted."})
        if locked.revision != expected_revision:
            raise ConflictError(
                f"Annotation revision {locked.revision} does not match "
                f"expected_revision {expected_revision}; reload and retry.",
                payload={"annotation": annotation_document(locked, staff=True)},
            )
        before = _annotation_snapshot(locked)
        locked.deleted_at = timezone.now()
        locked.revision += 1
        locked.save(update_fields=["deleted_at", "revision", "updated_at"])
        SourceAnnotationEntry.objects.create(
            annotation=locked,
            actor=actor,
            action=SourceAnnotation.Action.DELETED,
            revision=locked.revision,
            before=before,
            after=None,
        )
    return locked


def annotation_history(annotation: SourceAnnotation) -> list[dict[str, Any]]:
    """Append-only audit entries for one annotation, oldest first."""
    return [
        {
            "id": entry.id,
            "action": entry.action,
            "revision": entry.revision,
            "actor_email": entry.actor.email if entry.actor else None,
            "created_at": entry.created_at.isoformat(),
            "before": entry.before,
            "after": entry.after,
        }
        for entry in annotation.entries.select_related("actor").order_by("id")
    ]


__all__ = [
    "annotation_document",
    "annotation_history",
    "archive_files_document",
    "attempt_results_document",
    "create_annotation",
    "delete_annotation",
    "is_released",
    "manual_score_document",
    "manual_score_history",
    "release_for",
    "release_project",
    "release_state_document",
    "results_version",
    "student_results_document",
    "update_annotation",
    "upsert_manual_score",
]
