"""P17-02 publish-triggered regrades, best-attempt selection, review
approval, and Canvas export tests.

Covers: durable regrade jobs on the runner queue (idempotent
redelivery, attempt state untouched, partial-failure tracking),
unchanged-criterion manual-score carry-forward vs changed-criterion
regrade requirements, deterministic best-attempt selection with
regrade-pending/incomplete blocking, instructor-only approval bound to
``results_revision``, and the export batch/item lifecycle mirroring
the Phase 9 grading export (per-write rechecks, SENT-before-dispatch,
UNCERTAIN reconciliation, definite-failure retry).
"""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.jobs.models import Job, JobItem
from apps.jobs.tasks import _run_job_body
from apps.lms.adapter import (
    LMSAmbiguousError,
    ProviderPage,
    ProviderSubmission,
)
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.projects import regrade, results, selection, services, submissions
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ManualScore,
    ProjectExportBatch,
    ProjectExportItem,
    ProjectReviewApproval,
    ProjectTest,
    TestRun,
)
from apps.runner.client import RunnerUnavailable
from config.exceptions import ConflictError

BASE = "/api/v1/courses/{course}/code-projects"
SOURCE = b"def main():\n    return 42\n"


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def lms_connection(db: None, course: Course) -> LmsConnection:
    conn = LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn-owner@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://course.fake.invalid",
    )
    course.lms_connection = conn
    course.external_course_id = "course-1"
    course.save()
    return conn


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-p1",
        name="Project 1",
        points_possible=Decimal("20"),
    )


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="ta@example.com", password="pw")


@pytest.fixture
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


@pytest.fixture
def learner(db: None, course: Course) -> tuple[User, Enrollment]:
    connection_obj = LmsConnection.objects.create(
        owner=User.objects.create_user(email="learner-conn@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://learner.fake.invalid",
    )
    student = Student.objects.create(
        connection=connection_obj, provider_user_id="s1", name="Learner"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email="learner@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name="Learner")
    return user, enrollment


@pytest.fixture
def learner2(db: None, course: Course) -> tuple[User, Enrollment]:
    connection_obj = LmsConnection.objects.create(
        owner=User.objects.create_user(email="learner2-conn@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://learner2.fake.invalid",
    )
    student = Student.objects.create(
        connection=connection_obj, provider_user_id="s2", name="Learner Two"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email="learner2@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name="Learner Two")
    return user, enrollment


@pytest.fixture
def project(course: Course, assignment: Assignment, instructor: User) -> CodeProject:
    """Published v1: unit 5 + func 4 + func 3 = 12 automated, criteria
    style 5 + docs 3 = 8 manual; combined = points_possible 20."""
    project = services.create_project(course=course, assignment=assignment)
    services.create_test(
        project=project,
        name="unit",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("5.00"),
        source="def test_x(): pass",
    )
    services.create_test(
        project=project,
        name="hidden func",
        kind=ProjectTest.Kind.FUNCTION,
        points=Decimal("4.00"),
        target_function="main",
        cases=[{"arguments": ["1"], "expected": {"literal": "2"}}],
    )
    services.create_test(
        project=project,
        name="visible func",
        kind=ProjectTest.Kind.FUNCTION,
        points=Decimal("3.00"),
        visibility=ProjectTest.Visibility.VISIBLE,
        target_function="main",
        cases=[{"arguments": ["1"], "expected": {"literal": "2"}}],
    )
    services.create_criterion(project=project, name="style", max_points=Decimal("5.00"))
    services.create_criterion(project=project, name="docs", max_points=Decimal("3.00"))
    services.publish_project(project=project, actor=instructor)
    project.refresh_from_db()
    return project


def _prepare(project: CodeProject) -> submissions.PreparedSubmission:
    return submissions.prepare_submission(project=project, filename="solution.py", data=SOURCE)


def _submit(project: CodeProject, user: User) -> CodeAttempt:
    attempt, _ = submissions.submit_attempt(user=user, project=project, prepared=_prepare(project))
    return attempt


def _complete_with_runs(
    attempt: CodeAttempt,
    *,
    passed: set[str] | None = None,
    scores: dict[str, Decimal] | None = None,
) -> None:
    """Fabricate current-version TestRuns and mark the attempt completed.

    ``passed``/``scores`` key on test *name*; default every test passes
    for its full points.
    """
    project = attempt.project
    passed = passed if passed is not None else {t.name for t in project.tests.all()}
    version = attempt.project_version
    snapshot_tests = {
        str(t["id"]): t for t in (version.snapshot.get("tests") or []) if isinstance(t, dict)
    }
    for test in project.tests.all():
        spec = snapshot_tests.get(str(test.id))
        assert spec is not None
        ok = test.name in passed
        points = Decimal(str(spec["points"]))
        TestRun.objects.create(
            attempt=attempt,
            project_version=version,
            test_ref=str(test.id),
            name=test.name,
            kind=test.kind,
            points=points,
            status=TestRun.Status.PASSED if ok else TestRun.Status.FAILED,
            score=points if ok else Decimal("0"),
            details={"exit_code": 0 if ok else 1},
        )
    CodeAttempt.objects.filter(pk=attempt.pk).update(
        state=CodeAttempt.State.COMPLETED, finished_at=timezone.now()
    )
    attempt.refresh_from_db()


def _manual_score(
    attempt: CodeAttempt, project: CodeProject, name: str, score: str, actor: User
) -> ManualScore:
    criterion = next(c for c in project.manual_criteria.all() if c.name == name)
    return results.upsert_manual_score(
        attempt=attempt,
        actor=actor,
        criterion_key=criterion.stable_key,
        score=Decimal(score),
        comment="",
        expected_revision=0,
    )


def _publish_v2(project: CodeProject, actor: User) -> None:
    """v2: unit 5→4, hidden func 4→5 (automated still 12), style renamed
    (same stable_key/max → stale carry), docs unchanged."""
    unit = project.tests.get(name="unit")
    services.update_test(test=unit, points=Decimal("4.00"), points_set=True)
    hidden = project.tests.get(name="hidden func")
    services.update_test(test=hidden, points=Decimal("5.00"), points_set=True)
    style = project.manual_criteria.get(name="style")
    services.update_criterion(criterion=style, name="style v2")
    services.publish_project(project=project, actor=actor)
    project.refresh_from_db()


class _Recorder:
    """Recording LMS adapter stub (same shape as grading tests)."""

    provider = "fake"

    def __init__(
        self,
        behavior: Any = None,
        remote: dict[str, Decimal | None] | None = None,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self.reads: list[tuple[str, str]] = []
        self.behavior = behavior
        self.remote = remote or {}

    def update_grade(
        self,
        course_id: str,
        assignment_id: str,
        user_id: str,
        grade: Decimal,
        comment: str | None = None,
    ) -> None:
        self.calls.append(
            {
                "course_id": course_id,
                "assignment_id": assignment_id,
                "user_id": user_id,
                "grade": grade,
                "comment": comment,
            }
        )
        if self.behavior is not None:
            self.behavior(user_id)

    def list_submissions(
        self,
        course_id: str,
        assignment_id: str,
        page: int = 1,
        per_page: int = 50,
    ) -> ProviderPage[ProviderSubmission]:
        self.reads.append((course_id, assignment_id))
        items = [
            ProviderSubmission(
                provider_submission_id=f"remote-{user_id}",
                course_id=course_id,
                assignment_id=assignment_id,
                user_id=user_id,
                attempt=1,
                workflow_state="graded",
                submitted_at=None,
                score=score,
            )
            for user_id, score in self.remote.items()
        ]
        return ProviderPage(items=items, next_page=None)


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    rec = _Recorder()
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)
    return rec


def _ok_response(tests: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "request_id": "x",
        "status": "ok",
        "resolved_requirements": "",
        "tests": tests or [],
        "timing": {},
    }


def _runner_response_for(version: Any) -> dict[str, Any]:
    """All-pass response keyed on the version snapshot's test ids."""
    tests = []
    for spec in version.snapshot.get("tests") or []:
        tests.append(
            {
                "id": str(spec["id"]),
                "kind": spec.get("kind"),
                "status": "passed",
                "exit_code": 0,
                "stdout": "ok",
                "stderr": "",
            }
        )
    return _ok_response(tests)


# --- Regrade enqueue + execution ---


def test_publish_enqueues_regrade_job_for_eligible_attempts(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
) -> None:
    user, _e = learner
    attempt = _submit(project, user)
    _complete_with_runs(attempt)
    assert not regrade.needs_regrade(attempt, project.active_version)  # type: ignore[arg-type]

    _publish_v2(project, instructor)
    project.refresh_from_db()
    version = project.active_version
    assert version is not None and version.version == 2

    assert regrade.needs_regrade(attempt, version)
    job = Job.objects.get(course=project.course, kind=regrade.KIND_REGRADE)
    assert job.status == Job.Status.PENDING
    keys = list(job.items.values_list("key", flat=True))
    assert keys == [f"regrade:{attempt.pk}:v2"]
    # The attempt itself is untouched — regrades never consume retries.
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.COMPLETED
    assert attempt.project_version_id != version.id


def test_regrade_item_persists_version_runs_without_touching_attempt(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
    monkeypatch: pytest.MonkeyPatch,
    members: None,
) -> None:
    user, _e = learner
    attempt = _submit(project, user)
    _complete_with_runs(attempt, passed={"unit", "hidden func"})  # visible func fails → 9/12
    _manual_score(attempt, project, "style", "5.00", instructor)
    _manual_score(attempt, project, "docs", "3.00", instructor)
    revision_before = project.results_revision

    _publish_v2(project, instructor)
    project.refresh_from_db()
    version = project.active_version
    assert version is not None

    seen: dict[str, Any] = {}

    def fake_run(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        seen.update(payload)
        return _runner_response_for(version)

    monkeypatch.setattr("apps.projects.regrade.RunnerClient.run", fake_run)
    job = Job.objects.get(course=project.course, kind=regrade.KIND_REGRADE)
    assert _run_job_body(job.pk) is True

    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.COMPLETED
    assert attempt.finished_at is not None
    # Pinned version unchanged; new-version runs appended.
    assert attempt.project_version_id != version.id
    v2_runs = TestRun.objects.filter(attempt=attempt, project_version=version)
    assert v2_runs.count() == 3
    assert all(r.status == TestRun.Status.PASSED for r in v2_runs)
    assert sum(r.score for r in v2_runs) == Decimal("12.00")
    # v1 runs retained for audit.
    assert TestRun.objects.filter(attempt=attempt).count() == 6
    # results_revision bumped by the regrade persist.
    project.refresh_from_db()
    assert project.results_revision > revision_before
    assert not regrade.needs_regrade(attempt, version)
    # Payload was built against the *active* version snapshot.
    assert seen["tests"]


def test_regrade_item_is_idempotent_on_redelivery(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
    monkeypatch: pytest.MonkeyPatch,
    members: None,
) -> None:
    user, _e = learner
    attempt = _submit(project, user)
    _complete_with_runs(attempt)
    _publish_v2(project, instructor)
    project.refresh_from_db()
    version = project.active_version
    assert version is not None
    monkeypatch.setattr(
        "apps.projects.regrade.RunnerClient.run",
        lambda self, payload: _runner_response_for(version),
    )
    job = Job.objects.get(course=project.course, kind=regrade.KIND_REGRADE)
    assert _run_job_body(job.pk) is True
    first = sorted(
        TestRun.objects.filter(attempt=attempt, project_version=version).values_list(
            "test_ref", "score"
        )
    )
    # Redeliver the same item: coverage check short-circuits, no dup rows.
    item = job.items.get()
    regrade.run_regrade_item(item, job)
    second = sorted(
        TestRun.objects.filter(attempt=attempt, project_version=version).values_list(
            "test_ref", "score"
        )
    )
    assert first == second
    assert TestRun.objects.filter(attempt=attempt, project_version=version).count() == 3


def test_regrade_runner_failure_tracks_item_and_keeps_attempt(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _e = learner
    attempt = _submit(project, user)
    _complete_with_runs(attempt)
    _publish_v2(project, instructor)
    project.refresh_from_db()

    def boom(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        raise RunnerUnavailable("unreachable", "runner down")

    monkeypatch.setattr("apps.projects.regrade.RunnerClient.run", boom)
    job = Job.objects.get(course=project.course, kind=regrade.KIND_REGRADE)
    item = job.items.get()
    with pytest.raises(submissions.AttemptRunFailed):
        regrade.run_regrade_item(item, job)
    # Partial failure is tracked on the JobItem; the attempt keeps its
    # last good (v1) results visible to staff.
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.COMPLETED
    assert regrade.needs_regrade(attempt, project.active_version)  # type: ignore[arg-type]
    project.refresh_from_db()
    assert project.active_version is not None


def test_completed_attempt_under_superseded_version_enqueues_on_finish(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An attempt that finishes *after* a newer publish regrades via the
    completion hook — only current-version scores count."""
    user, _e = learner
    attempt = _submit(project, user)
    # Publish v2 while the attempt is still pending (v1-pinned).
    _publish_v2(project, instructor)
    project.refresh_from_db()
    version = project.active_version
    assert version is not None

    v1 = attempt.project_version
    monkeypatch.setattr(
        "apps.projects.submissions.RunnerClient.run",
        lambda self, payload: _ok_response(
            [
                {
                    "id": str(t["id"]),
                    "kind": t.get("kind"),
                    "status": "passed",
                    "exit_code": 0,
                }
                for t in v1.snapshot["tests"]
            ]
        ),
    )
    assert attempt.job is not None
    item = JobItem.objects.get(job=attempt.job, key=f"attempt:{attempt.pk}")
    submissions.run_attempt_item(item, attempt.job)
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.COMPLETED
    # The completion hook enqueued a regrade for the now-superseded pin.
    assert regrade.needs_regrade(attempt, version)
    job = Job.objects.filter(course=project.course, kind=regrade.KIND_REGRADE).first()
    assert job is not None
    assert f"regrade:{attempt.pk}:v{version.version}" in set(
        job.items.values_list("key", flat=True)
    )


# --- Manual-score carry-forward ---


def test_manual_scores_carry_only_for_unchanged_criteria(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
) -> None:
    user, _e = learner
    attempt = _submit(project, user)
    _complete_with_runs(attempt)
    _manual_score(attempt, project, "style", "5.00", instructor)
    _manual_score(attempt, project, "docs", "3.00", instructor)

    _publish_v2(project, instructor)  # style renamed → stale; docs unchanged
    project.refresh_from_db()
    version = project.active_version
    assert version is not None
    # Refetch so the attempt's project relation sees the new active version.
    attempt = CodeAttempt.objects.get(pk=attempt.pk)

    # Fabricate v2 runs directly (avoid the runner): every v2 test passes.
    for spec in version.snapshot["tests"]:
        TestRun.objects.create(
            attempt=attempt,
            project_version=version,
            test_ref=str(spec["id"]),
            name=spec["name"],
            kind=spec["kind"],
            points=Decimal(str(spec["points"])),
            status=TestRun.Status.PASSED,
            score=Decimal(str(spec["points"])),
            details={},
        )

    doc = results.attempt_results_document(attempt, version)
    entries = {e["name"]: e for e in doc["manual_criteria"]}
    # Renamed criterion: stored score is stale → needs_regrade, not counted.
    assert entries["style v2"]["needs_regrade"] is True
    assert entries["style v2"]["score"] == "5.00"  # staff still see stored value
    # Unchanged criterion: score carries forward and counts.
    assert entries["docs"]["needs_regrade"] is False
    totals = doc["totals"]
    assert totals["manual_total"] == "3.00"  # only docs counts
    assert totals["complete"] is False  # style v2 ungraded

    # Student view hides the stale score entirely.
    student_doc = results.student_results_document(attempt, released=True)
    manual = {m["name"]: m for m in student_doc["manual"]}
    assert manual["style v2"]["score"] is None
    assert manual["style v2"]["comment"] == ""
    assert manual["docs"]["score"] == "3.00"


# --- Best-attempt selection ---


def _graded_attempt(project: CodeProject, user: User, actor: User, automated: str) -> CodeAttempt:
    """Completed attempt + full manual grading; ``automated`` = which
    tests pass (names subset of all three)."""
    attempt = _submit(project, user)
    all_names = {t.name for t in project.tests.all()}
    passed = (
        set(all_names) if automated == "all" else set(automated.split(",")) if automated else set()
    )
    _complete_with_runs(attempt, passed=passed)
    for criterion in project.manual_criteria.all():
        results.upsert_manual_score(
            attempt=attempt,
            actor=actor,
            criterion_key=criterion.stable_key,
            score=criterion.max_points,
            comment="",
            expected_revision=0,
        )
    return attempt


def test_selection_picks_highest_automated_with_deterministic_tiebreak(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
) -> None:
    user, _e = learner
    # Attempt 1: only unit passes → automated 5. Attempt 2: all pass → 12.
    low = _graded_attempt(project, user, instructor, "unit")
    high = _graded_attempt(project, user, instructor, "all")
    # Attempt 3 ties with attempt 2's automated total → earliest wins.
    _tie = _graded_attempt(project, user, instructor, "all")

    students = selection.selection_students(project, project.active_version)  # type: ignore[arg-type]
    assert len(students) == 1
    row = students[0]
    assert row["state"] == "complete"
    # Highest automated total; tie between high (attempt 2) and tie
    # (attempt 3) resolves to the earlier attempt_number.
    assert row["selected_attempt_id"] == high.pk
    assert row["attempt_number"] == high.attempt_number
    assert row["automated_total"] == "12.00"
    assert row["combined_total"] == "20.00"
    assert low.pk != row["selected_attempt_id"]


def test_selection_regrade_pending_blocks_until_coverage(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
) -> None:
    user, _e = learner
    attempt = _submit(project, user)
    _complete_with_runs(attempt)
    _publish_v2(project, instructor)
    project.refresh_from_db()
    version = project.active_version
    assert version is not None
    attempt = CodeAttempt.objects.get(pk=attempt.pk)  # fresh project relation

    students = selection.selection_students(project, version)
    assert students[0]["state"] == "regrade_pending"
    assert students[0]["selected_attempt_id"] is None
    assert selection.selected_attempt_id_for(attempt) is None

    # After coverage lands, selection resolves.
    for spec in version.snapshot["tests"]:
        TestRun.objects.create(
            attempt=attempt,
            project_version=version,
            test_ref=str(spec["id"]),
            name=spec["name"],
            kind=spec["kind"],
            points=Decimal(str(spec["points"])),
            status=TestRun.Status.PASSED,
            score=Decimal(str(spec["points"])),
            details={},
        )
    students = selection.selection_students(project, version)
    assert students[0]["state"] == "incomplete"  # criteria ungraded
    assert students[0]["selected_attempt_id"] == attempt.pk


def test_incomplete_selected_attempt_blocks_approval(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
) -> None:
    user, _e = learner
    attempt = _submit(project, user)
    _complete_with_runs(attempt)  # no manual scores → incomplete
    from apps.projects import export as export_mod

    with pytest.raises(ConflictError):
        export_mod.approve_review(project=project, actor=instructor)
    assert not ProjectReviewApproval.objects.filter(project=project).exists()


# --- Review approval + export ---


def _approved_complete_project(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
) -> tuple[CodeAttempt, dict[str, Any]]:
    """One fully graded learner; returns (attempt, review doc)."""
    user, _e = learner
    attempt = _graded_attempt(project, user, instructor, "all")
    from apps.projects import export as export_mod
    from apps.projects import review_api

    project.refresh_from_db()
    approval = export_mod.approve_review(project=project, actor=instructor)
    assert approval.results_revision == project.results_revision
    return attempt, review_api.review_document(project)


def test_review_approval_binds_revision_and_detects_staleness(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
    lms_connection: LmsConnection,
) -> None:
    attempt, doc = _approved_complete_project(private_root, project, learner, instructor)
    assert doc["approval_current"] is True
    assert doc["counts"] == {
        "complete": 1,
        "incomplete": 0,
        "regrade_pending": 0,
        "total": 1,
        "processing": 0,
        "regrade_requests": 0,
    }
    student = doc["students"][0]
    assert student["selected_attempt_id"] == attempt.pk
    assert student["combined_total"] == "20.00"
    assert doc["destination"]["external_assignment_id"] == "ext-p1"

    # A manual-score edit bumps results_revision → approval goes stale.
    criterion = project.manual_criteria.get(name="docs")
    score = ManualScore.objects.get(attempt=attempt, criterion_key=criterion.stable_key)
    results.upsert_manual_score(
        attempt=attempt,
        actor=instructor,
        criterion_key=criterion.stable_key,
        score=Decimal("2.00"),
        comment="",
        expected_revision=score.revision,
    )
    project.refresh_from_db()
    from apps.projects import export as export_mod

    state = export_mod.review_approval_state(project=project)
    assert state["approval_current"] is False


def test_anonymous_grading_keeps_real_name_in_export_snapshot(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
) -> None:
    """ADR 0065: the approval snapshot and export items are the audit
    record — they keep the real name even while staff views show the
    enrollment's anon id."""
    user, enrollment = learner
    _graded_attempt(project, user, instructor, "all")
    project.course.anonymous_grading = True
    project.course.save(update_fields=["anonymous_grading"])
    project.refresh_from_db()

    from apps.projects import export as export_mod
    from apps.projects import review_api

    approval = export_mod.approve_review(project=project, actor=instructor)
    snapshot_name = approval.snapshot["students"][0]["student_name"]
    assert snapshot_name == "Learner"

    doc = review_api.review_document(project)
    enrollment.refresh_from_db()
    assert doc["students"][0]["student_name"] == enrollment.anon_id
    assert "Learner" not in json.dumps(doc["students"])


def test_restricted_export_denies_ta_and_requires_current_approval(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    ta: User,
    members: None,
    lms_connection: LmsConnection,
) -> None:
    user, _e = learner
    _graded_attempt(project, user, instructor, "all")
    base = f"{BASE.format(course=course.pk)}/{project.pk}"

    # Under the restrictive export policy a TA may read review state but
    # cannot approve or export.
    course.grade_export_policy = Course.StaffActionPolicy.INSTRUCTORS_ONLY
    course.save(update_fields=["grade_export_policy"])
    client.force_login(ta)
    review_resp = client.get(f"{base}/review/")
    assert review_resp.status_code == 200
    test_stat = review_resp.json()["statistics"]["per_test"][0]
    assert test_stat["graded"] == 1
    assert test_stat["applicable"] == 1
    assert test_stat["complete"] is True
    assert client.post(f"{base}/review/approve/").status_code == 403
    assert client.post(f"{base}/exports/").status_code == 403
    # Export without approval → 409 for the instructor.
    client.force_login(instructor)
    resp = client.post(f"{base}/exports/", data="{}", content_type="application/json")
    assert resp.status_code == 409

    resp = client.post(f"{base}/review/approve/", data="{}", content_type="application/json")
    assert resp.status_code == 201
    resp = client.post(f"{base}/exports/", data="{}", content_type="application/json")
    assert resp.status_code == 202
    batch = ProjectExportBatch.objects.get(project=project)
    project.refresh_from_db()
    assert batch.results_revision == project.results_revision
    assert batch.version == project.active_version.version  # type: ignore[union-attr]
    item = batch.items.get()
    assert item.intended_total == Decimal("20.00")
    assert item.provider_user_id == "s1"
    assert item.attempt_id is not None


def test_manual_roster_export_item_is_not_sent_to_lms(
    private_root: Path,
    course: Course,
    project: CodeProject,
    instructor: User,
    lms_connection: LmsConnection,
    recorder: _Recorder,
    members: None,
) -> None:
    """A complete manual learner is audited as an export item, but the
    per-write recheck terminates it before any provider write."""
    student = Student.objects.create(
        connection=None,
        provider_user_id="manual-project-learner",
        name="Manual Learner",
        login_id="manual-project@example.com",
        manually_added=True,
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email="manual-project@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name="Manual Learner")
    _approved_complete_project(private_root, project, (user, enrollment), instructor)
    from apps.projects import export as export_mod

    batch = export_mod.start_export(project=project, actor=instructor)
    assert batch.items.count() == 1
    assert batch.job is not None
    assert _run_job_body(batch.job.pk) is True

    item = batch.items.get()
    item.refresh_from_db()
    assert item.status == ProjectExportItem.Status.NOT_SENT
    assert "roster_row_not_lms_exportable" in item.error
    assert recorder.calls == []


def test_export_item_writes_approved_total_once(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
    lms_connection: LmsConnection,
    recorder: _Recorder,
    members: None,
) -> None:
    _approved_complete_project(private_root, project, learner, instructor)
    from apps.projects import export as export_mod

    batch = export_mod.start_export(project=project, actor=instructor)
    assert batch.items.count() == 1
    job = batch.job
    assert job is not None
    assert _run_job_body(job.pk) is True

    item = batch.items.get()
    item.refresh_from_db()
    assert item.status == ProjectExportItem.Status.ACCEPTED
    assert len(recorder.calls) == 1
    call = recorder.calls[0]
    assert call["course_id"] == "course-1"
    assert call["assignment_id"] == "ext-p1"
    assert call["user_id"] == "s1"
    assert call["grade"] == Decimal("20.00")
    assert call["comment"] is None  # total-only passback


def test_ta_delegated_export_job_is_processed_by_worker(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
    ta: User,
    lms_connection: LmsConnection,
    recorder: _Recorder,
    members: None,
) -> None:
    """ADR 0136: under the default all-staff grade-export policy a fresh
    TA-requested export job must be processed by the worker, not revoked
    by the requester-authorization check (no instructor-owned job is
    involved)."""
    _approved_complete_project(private_root, project, learner, instructor)
    from apps.projects import export as export_mod

    batch = export_mod.start_export(project=project, actor=ta)
    assert batch.items.count() == 1
    job = batch.job
    assert job is not None
    assert _run_job_body(job.pk) is True

    job.refresh_from_db()
    assert job.status == Job.Status.SUCCEEDED
    item = batch.items.get()
    item.refresh_from_db()
    assert item.status == ProjectExportItem.Status.ACCEPTED
    assert len(recorder.calls) == 1


def test_export_item_recheck_blocks_write_after_revision_change(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
    lms_connection: LmsConnection,
    recorder: _Recorder,
    members: None,
) -> None:
    attempt, _doc = _approved_complete_project(private_root, project, learner, instructor)
    from apps.projects import export as export_mod

    batch = export_mod.start_export(project=project, actor=instructor)
    item = batch.items.get()
    # A results mutation lands between batch creation and the write.
    criterion = project.manual_criteria.get(name="docs")
    score = ManualScore.objects.get(attempt=attempt, criterion_key=criterion.stable_key)
    results.upsert_manual_score(
        attempt=attempt,
        actor=instructor,
        criterion_key=criterion.stable_key,
        score=Decimal("1.00"),
        comment="",
        expected_revision=score.revision,
    )
    export_mod.export_project_item(JobItem.objects.get(job=batch.job, key=str(item.pk)), batch.job)
    item.refresh_from_db()
    assert item.status == ProjectExportItem.Status.NOT_SENT
    assert "revision_changed" in item.error
    assert recorder.calls == []


def test_export_uncertain_item_reconciles_via_readback(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
    lms_connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
    members: None,
) -> None:
    _approved_complete_project(private_root, project, learner, instructor)
    from apps.projects import export as export_mod

    rec = _Recorder(
        behavior=lambda uid: (_ for _ in ()).throw(LMSAmbiguousError("timeout after send")),
        remote={"s1": Decimal("20.00")},
    )
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)

    batch = export_mod.start_export(project=project, actor=instructor)
    job = batch.job
    assert job is not None
    assert _run_job_body(job.pk) is True
    item = batch.items.get()
    item.refresh_from_db()
    assert item.status == ProjectExportItem.Status.UNCERTAIN
    assert len(rec.calls) == 1  # write attempted exactly once, never retried

    export_mod.reconcile_export(project=project, batch_id=batch.pk)
    item.refresh_from_db()
    assert item.status == ProjectExportItem.Status.ACCEPTED
    assert "Reconciled" in (item.error or "")
    # Reconciliation is read-only: still exactly one write call.
    assert len(rec.calls) == 1
    assert rec.reads


def test_export_failed_item_retries_only_failed(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
    lms_connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
    members: None,
) -> None:
    _approved_complete_project(private_root, project, learner, instructor)
    from apps.projects import export as export_mod

    rec = _Recorder(behavior=lambda uid: (_ for _ in ()).throw(ValueError("definite reject")))
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)

    batch = export_mod.start_export(project=project, actor=instructor)
    job = batch.job
    assert job is not None
    _run_job_body(job.pk)
    item = batch.items.get()
    item.refresh_from_db()
    # A generic (non-LMS) exception is a definite failure recorded then
    # re-raised → JobItem failed.
    assert item.status == ProjectExportItem.Status.FAILED

    # Retry resets failed → pending and re-enqueues on a fresh job.
    rec.behavior = None
    retried = export_mod.retry_export(project=project, batch_id=batch.pk, actor=instructor)
    assert retried is not None
    batch = retried
    item.refresh_from_db()
    assert item.status == ProjectExportItem.Status.PENDING
    job2 = batch.job
    assert job2 is not None
    assert job2.pk != job.pk
    assert _run_job_body(job2.pk) is True
    item.refresh_from_db()
    assert item.status == ProjectExportItem.Status.ACCEPTED
    assert len(rec.calls) == 2


def test_export_blocked_while_regrade_pending(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
    lms_connection: LmsConnection,
) -> None:
    user, _e = learner
    _graded_attempt(project, user, instructor, "all")
    # Publish v2: the attempt's v1 runs no longer cover the active
    # version → selection is regrade_pending and approval is blocked.
    _publish_v2(project, instructor)
    project.refresh_from_db()
    from apps.projects import export as export_mod

    with pytest.raises(ConflictError):
        export_mod.approve_review(project=project, actor=instructor)
    with pytest.raises(ConflictError):
        export_mod.start_export(project=project, actor=instructor)


def test_review_api_404_for_outsider(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    instructor: User,
    members: None,
) -> None:
    outsider = User.objects.create_user(email="outsider@example.com", password="pw")
    client.force_login(outsider)
    base = f"{BASE.format(course=course.pk)}/{project.pk}"
    assert client.get(f"{base}/review/").status_code == 404
    assert client.post(f"{base}/review/approve/").status_code == 404
    assert client.post(f"{base}/exports/").status_code == 404
    assert client.get(f"{base}/exports/").status_code == 404


# --- Source files document ---


def test_archive_files_document_lists_text_members(
    private_root: Path,
    project: CodeProject,
    learner: Any,
) -> None:
    user, _e = learner
    attempt = _submit(project, user)
    _complete_with_runs(attempt)
    doc = results.archive_files_document(attempt)
    assert len(doc["files"]) == 1
    entry = doc["files"][0]
    assert entry["path"].endswith(".py")
    assert entry["text"] is not None
    assert "def main" in entry["text"]


def test_staff_and_learner_files_endpoints(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    user, _e = learner
    attempt = _submit(project, user)
    _complete_with_runs(attempt)
    base = f"{BASE.format(course=course.pk)}/{project.pk}"
    client.force_login(instructor)
    resp = client.get(f"{base}/attempts/{attempt.pk}/files/")
    assert resp.status_code == 200
    assert resp.json()["files"][0]["text"] is not None

    # Learner files are release-gated like results.
    learner_base = (
        f"/api/v1/learner/courses/{course.pk}/code-projects/{project.pk}"
        f"/submissions/{attempt.pk}/files/"
    )
    client.force_login(user)
    assert client.get(learner_base).status_code == 404
    results.release_project(project=project, actor=instructor)
    resp = client.get(learner_base)
    assert resp.status_code == 200
    assert resp.json()["files"]


# --- P19-04: targeted Canvas re-export after post-export resolutions (ADR 0072) ---


def _export_accepted(project: CodeProject, instructor: User) -> Any:
    """Approve is assumed current; run a full export to ACCEPTED."""
    from apps.projects import export as export_mod

    batch = export_mod.start_export(project=project, actor=instructor)
    assert batch.job is not None
    assert _run_job_body(batch.job.pk) is True
    return batch


def _criterion_request(project: CodeProject, attempt: CodeAttempt, enrollment: Enrollment) -> Any:
    from apps.projects.models import ProjectRegradeRequest

    criterion = project.manual_criteria.get(name="docs")
    return ProjectRegradeRequest.objects.create(
        project=project,
        attempt=attempt,
        enrollment=enrollment,
        version=attempt.project_version,
        target_kind=ProjectRegradeRequest.TargetKind.CRITERION,
        target_ref=str(criterion.stable_key),
        reason="I think this was marked wrong",
    )


def _resolve_adjusted(
    project: CodeProject,
    request: Any,
    instructor: User,
    *,
    score: Decimal,
) -> None:
    from apps.projects import regrade_requests as rr

    criterion_key = request.target_ref
    score_row = ManualScore.objects.get(attempt=request.attempt, criterion_key=criterion_key)
    membership = CourseMember.objects.get(course=project.course, user=instructor)
    rr.resolve_project_regrade_request(
        request=request,
        actor=instructor,
        membership=membership,
        outcome="adjusted",
        note="Adjusted after review.",
        expected_revision=score_row.revision,
        score=score,
    )


def test_post_export_adjusted_resolution_marks_and_scoped_reexport(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    learner2: Any,
    instructor: User,
    lms_connection: LmsConnection,
    recorder: _Recorder,
    members: None,
) -> None:
    """Full ADR 0072 flow: accepted export → criterion resolution lowers
    the total → item flagged → stale approval blocks → re-approve →
    instructor-only scoped re-export writes only the marked learner."""
    from apps.projects import export as export_mod

    attempt, _doc = _approved_complete_project(private_root, project, learner, instructor)
    # A second fully graded learner stays unmarked — the scoped export
    # must not touch them.
    user2, _e2 = learner2
    _graded_attempt(project, user2, instructor, "all")
    export_mod.approve_review(project=project, actor=instructor)

    batch = _export_accepted(project, instructor)
    assert batch.items.count() == 2
    assert len(recorder.calls) == 2
    item = batch.items.get(enrollment__student__provider_user_id="s1")
    assert item.status == ProjectExportItem.Status.ACCEPTED
    assert item.needs_reexport is False

    _u, enrollment = learner
    request = _criterion_request(project, attempt, enrollment)
    _resolve_adjusted(project, request, instructor, score=Decimal("1.00"))  # docs 3→1: 20→18

    item.refresh_from_db()
    assert item.needs_reexport is True
    doc = export_mod.review_approval_state(project=project)
    assert doc["approval_current"] is False

    # Scoped re-export refuses while approval is stale.
    with pytest.raises(ConflictError):
        export_mod.start_reexport(project=project, actor=instructor)

    export_mod.approve_review(project=project, actor=instructor)
    reexport = export_mod.start_reexport(project=project, actor=instructor)
    assert reexport.reexport is True
    assert reexport.items.count() == 1
    new_item = reexport.items.get()
    assert new_item.provider_user_id == "s1"
    assert new_item.intended_total == Decimal("18.00")

    assert _run_job_body(reexport.job_id) is True
    new_item.refresh_from_db()
    assert new_item.status == ProjectExportItem.Status.ACCEPTED
    # Exactly one new write, and it overwrote with the new total.
    assert len(recorder.calls) == 3
    assert recorder.calls[-1]["user_id"] == "s1"
    assert recorder.calls[-1]["grade"] == Decimal("18.00")
    # The accepted re-export cleared the stale mark.
    item.refresh_from_db()
    assert item.needs_reexport is False


def test_net_same_and_reconverged_resolutions_leave_no_mark(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
    lms_connection: LmsConnection,
    recorder: _Recorder,
    members: None,
) -> None:
    """Net-same resolutions mark nothing; a reconverged total clears
    the mark (ADR 0072)."""
    from apps.projects.models import ProjectRegradeRequest

    attempt, _doc = _approved_complete_project(private_root, project, learner, instructor)
    batch = _export_accepted(project, instructor)
    item = batch.items.get()
    _u, enrollment = learner
    criterion = project.manual_criteria.get(name="docs")

    # Adjusted to the same score: no mark.
    same = ProjectRegradeRequest.objects.create(
        project=project,
        attempt=attempt,
        enrollment=enrollment,
        version=attempt.project_version,
        target_kind=ProjectRegradeRequest.TargetKind.CRITERION,
        target_ref=str(criterion.stable_key),
        reason="same",
    )
    _resolve_adjusted(project, same, instructor, score=Decimal("3.00"))
    item.refresh_from_db()
    assert item.needs_reexport is False

    # Diverge (docs 3→1) then reconverge (1→3): mark set then cleared.
    first = ProjectRegradeRequest.objects.create(
        project=project,
        attempt=attempt,
        enrollment=enrollment,
        version=attempt.project_version,
        target_kind=ProjectRegradeRequest.TargetKind.CRITERION,
        target_ref=str(criterion.stable_key),
        reason="lower",
    )
    _resolve_adjusted(project, first, instructor, score=Decimal("1.00"))
    item.refresh_from_db()
    assert item.needs_reexport is True

    second = ProjectRegradeRequest.objects.create(
        project=project,
        attempt=attempt,
        enrollment=enrollment,
        version=attempt.project_version,
        target_kind=ProjectRegradeRequest.TargetKind.CRITERION,
        target_ref=str(criterion.stable_key),
        reason="restore",
        previous=first,
    )
    _resolve_adjusted(project, second, instructor, score=Decimal("3.00"))
    item.refresh_from_db()
    assert item.needs_reexport is False


def test_restricted_reexport_endpoint_denies_ta(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    ta: User,
    lms_connection: LmsConnection,
    recorder: _Recorder,
    members: None,
) -> None:
    """The restrictive export policy denies TA reexport before review validation."""
    course.grade_export_policy = Course.StaffActionPolicy.INSTRUCTORS_ONLY
    course.save(update_fields=["grade_export_policy"])
    attempt, _doc = _approved_complete_project(private_root, project, learner, instructor)
    _export_accepted(project, instructor)
    _u, enrollment = learner
    request = _criterion_request(project, attempt, enrollment)
    _resolve_adjusted(project, request, instructor, score=Decimal("1.00"))
    from apps.projects import export as export_mod

    export_mod.approve_review(project=project, actor=instructor)
    base = f"{BASE.format(course=course.pk)}/{project.pk}/exports/reexport/"
    client.force_login(ta)
    assert client.post(base, data="{}", content_type="application/json").status_code == 403
    client.force_login(instructor)
    resp = client.post(base, data="{}", content_type="application/json")
    assert resp.status_code == 202, resp.content
    assert resp.json()["reexport"] is True


def test_group_attempt_resolution_marks_every_member_export(
    private_root: Path,
    course: Course,
    lms_connection: LmsConnection,
    assignment: Assignment,
    instructor: User,
    learner: Any,
    learner2: Any,
    recorder: _Recorder,
    members: None,
) -> None:
    """ADR 0072/0064: one resolution on a shared group attempt flags the
    accepted export item of EVERY member whose exported row changed."""
    from apps.projects import export as export_mod
    from apps.projects import groups
    from apps.projects.models import ProjectRegradeRequest

    # Group-enabled project on its own assignment (combined 7+3=10).
    assignment2 = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-p2",
        name="Group Project",
        points_possible=Decimal("10"),
    )
    project2 = services.create_project(
        course=course, assignment=assignment2, group_submissions=True, group_max_size=3
    )
    services.create_test(
        project=project2,
        name="unit",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("7.00"),
        source="def test_x(): pass",
    )
    services.create_criterion(project=project2, name="style", max_points=Decimal("3.00"))
    services.publish_project(project=project2, actor=instructor)
    project2.refresh_from_db()

    user_a, enroll_a = learner
    user_b, enroll_b = learner2
    groups.learner_add_member(
        project=project2,
        enrollment=enroll_a,
        actor=user_a,
        target_enrollment_id=enroll_b.pk,
    )
    attempt, _ = submissions.submit_attempt(
        user=user_b, project=project2, prepared=_prepare(project2)
    )
    _complete_with_runs(attempt)
    criterion = project2.manual_criteria.get(name="style")
    results.upsert_manual_score(
        attempt=attempt,
        actor=instructor,
        criterion_key=criterion.stable_key,
        score=Decimal("3.00"),
        comment="",
        expected_revision=0,
    )

    export_mod.approve_review(project=project2, actor=instructor)
    batch = _export_accepted(project2, instructor)
    assert batch.items.count() == 2  # one row per member enrollment
    assert all(i.status == ProjectExportItem.Status.ACCEPTED for i in batch.items.all())

    request = ProjectRegradeRequest.objects.create(
        project=project2,
        attempt=attempt,
        enrollment=enroll_a,
        version=attempt.project_version,
        target_kind=ProjectRegradeRequest.TargetKind.CRITERION,
        target_ref=str(criterion.stable_key),
        reason="Group score looks wrong",
    )
    _resolve_adjusted(project2, request, instructor, score=Decimal("1.00"))

    # Both members' accepted items are flagged — the shared score feeds
    # both exported rows.
    assert batch.items.filter(needs_reexport=True).count() == 2

    export_mod.approve_review(project=project2, actor=instructor)
    reexport = export_mod.start_reexport(project=project2, actor=instructor)
    # Dedupe by student: two provider ids → two items, one per member.
    assert reexport.items.count() == 2
    assert {i.provider_user_id for i in reexport.items.all()} == {"s1", "s2"}


def test_reexport_catches_divergence_without_regrade_mark(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
    lms_connection: LmsConnection,
    recorder: _Recorder,
    members: None,
) -> None:
    """Scoped re-export compares the approved snapshot to the latest
    accepted item — divergence from ANY post-export mutation (here a
    direct manual-score edit, no regrade request/flag) is still written."""
    from apps.projects import export as export_mod

    attempt, _doc = _approved_complete_project(private_root, project, learner, instructor)
    batch = _export_accepted(project, instructor)
    item = batch.items.get()
    assert item.status == ProjectExportItem.Status.ACCEPTED

    # Direct manual-score edit — no regrade resolution, so no flag.
    criterion = project.manual_criteria.get(name="docs")
    score = ManualScore.objects.get(attempt=attempt, criterion_key=criterion.stable_key)
    results.upsert_manual_score(
        attempt=attempt,
        actor=instructor,
        criterion_key=criterion.stable_key,
        score=Decimal("1.00"),
        comment="",
        expected_revision=score.revision,
    )
    item.refresh_from_db()
    assert item.needs_reexport is False

    export_mod.approve_review(project=project, actor=instructor)
    reexport = export_mod.start_reexport(project=project, actor=instructor)
    assert reexport.items.count() == 1
    assert reexport.items.get().intended_total == Decimal("18.00")


def test_reconciled_reexport_preserves_newer_divergence_mark(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
    lms_connection: LmsConnection,
    recorder: _Recorder,
    monkeypatch: pytest.MonkeyPatch,
    members: None,
) -> None:
    """An accepted re-export write only proves Canvas holds ITS total.
    When a newer resolution lands while the write was uncertain, the
    reconcile→ACCEPTED transition must re-derive the mark — the newer
    divergence stays explicit (ADR 0072)."""
    from apps.projects import export as export_mod
    from apps.projects import review_api
    from apps.projects.models import ProjectRegradeRequest

    attempt, _doc = _approved_complete_project(private_root, project, learner, instructor)
    _u, enrollment = learner
    batch = _export_accepted(project, instructor)
    assert batch.items.get().status == ProjectExportItem.Status.ACCEPTED

    # docs 3→1: total 20→18, item marked.
    request = _criterion_request(project, attempt, enrollment)
    _resolve_adjusted(project, request, instructor, score=Decimal("1.00"))
    export_mod.approve_review(project=project, actor=instructor)
    reexport = export_mod.start_reexport(project=project, actor=instructor)
    new_item = reexport.items.get()
    assert new_item.intended_total == Decimal("18.00")

    # The write goes ambiguous; remote holds the intended 18.
    rec = _Recorder(
        behavior=lambda uid: (_ for _ in ()).throw(LMSAmbiguousError("timeout after send")),
        remote={"s1": Decimal("18.00")},
    )
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)
    assert reexport.job_id is not None
    assert _run_job_body(reexport.job_id) is True
    new_item.refresh_from_db()
    assert new_item.status == ProjectExportItem.Status.UNCERTAIN

    # A newer resolution lands before reconcile: style 5→4, total 18→17.
    style = project.manual_criteria.get(name="style")
    style_request = ProjectRegradeRequest.objects.create(
        project=project,
        attempt=attempt,
        enrollment=enrollment,
        version=attempt.project_version,
        target_kind=ProjectRegradeRequest.TargetKind.CRITERION,
        target_ref=str(style.stable_key),
        reason="style looks wrong",
    )
    _resolve_adjusted(project, style_request, instructor, score=Decimal("4.00"))

    # Reconcile accepts the 18-write; the mark must move to the NEW
    # latest accepted item because current total (17) != 18.
    export_mod.reconcile_export(project=project, batch_id=reexport.pk)
    new_item.refresh_from_db()
    assert new_item.status == ProjectExportItem.Status.ACCEPTED
    assert new_item.needs_reexport is True
    assert review_api.review_document(project)["needs_reexport"] == 1


def test_grading_matrix_includes_roster_cells_and_missing_rows(
    private_root: Path,
    client: Client,
    project: CodeProject,
    learner: Any,
    learner2: Any,
    instructor: User,
    ta: User,
    members: None,
) -> None:
    """Matrix rows cover the active roster; missing work is explicit and
    selected-attempt cells expose automated outcomes plus manual-entry state."""
    user, _enrollment = learner
    attempt = _graded_attempt(project, user, instructor, "all")

    url = f"{BASE.format(course=project.course_id)}/{project.pk}/grading-matrix/"
    client.force_login(user)
    assert client.get(url).status_code == 404
    client.force_login(ta)
    assert client.get(url).status_code == 200

    client.force_login(instructor)
    resp = client.get(url)
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert len(body["tests"]) == 3
    assert len(body["criteria"]) == 2
    rows = {r["student_name"]: r for r in body["rows"]}
    assert set(rows) == {"Learner", "Learner Two"}

    graded = rows["Learner"]
    assert graded["state"] == "complete"
    assert graded["selected_attempt_id"] == attempt.pk
    assert all(c["state"] == "graded" for c in graded["test_cells"])
    assert all(c["state"] == "graded" for c in graded["manual_cells"])
    assert all(c["revision"] == 1 for c in graded["manual_cells"])
    assert {c["score"] for c in graded["manual_cells"]} == {"5.00", "3.00"}

    missing = rows["Learner Two"]
    assert missing["state"] == "missing"
    assert missing["selected_attempt_id"] is None
    assert all(c["state"] == "missing" for c in missing["manual_cells"])
    assert body["summary"]["missing"] == 1
    assert body["summary"]["complete"] == 1


def test_review_statistics_zero_adjusted_total_is_not_replaced_by_earned_total() -> None:
    """A zero penalty-adjusted export total is a real score, never missing
    or silently replaced by the pre-penalty combined total."""
    from apps.projects import statistics

    stats = statistics.review_statistics(
        project=CodeProject(),
        version=None,
        students=[
            {
                "state": "complete",
                "adjusted_total": Decimal("0.00"),
                "combined_total": Decimal("10.00"),
                "automated_total": Decimal("6.00"),
                "manual_total": Decimal("4.00"),
            }
        ],
    )
    assert stats["totals"]["mean"] == "0.00"
    assert stats["totals"]["min"] == "0.00"
    assert stats["histogram"] == [{"lower": "0.00", "upper": "0.00", "count": 1}]


def test_review_statistics_and_roster_counts_use_complete_rows_only(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    learner2: Any,
    instructor: User,
) -> None:
    """Project review statistics mirror the exam/PDF review contract:
    only fully graded selected rows contribute; missing roster work is a
    labeled denominator, never a zero."""
    user, _enrollment = learner
    _graded_attempt(project, user, instructor, "all")
    # A second learner with no completed attempt is the missing row.
    assert learner2 is not None
    project.refresh_from_db()

    from apps.projects import review_api

    doc = review_api.review_document(project)
    assert doc["roster"] == {"active": 2, "missing": 1, "inactive_submitted": 0}
    assert doc["counts"]["processing"] == 0
    assert doc["counts"]["regrade_requests"] == 0
    stats = doc["statistics"]
    assert stats["complete_count"] == 1
    assert stats["totals"] == {
        "count": 1,
        "mean": "20.00",
        "median": "20.00",
        "stddev": "0.00",
        "min": "20.00",
        "max": "20.00",
    }
    assert stats["automated_totals"]["mean"] == "12.00"
    assert stats["manual_totals"]["mean"] == "8.00"
    criteria = {c["name"]: c for c in stats["per_criterion"]}
    assert criteria["style"]["mean"] == "5.00"
    assert criteria["style"]["graded"] == 1
    assert criteria["style"]["applicable"] == 1
    assert criteria["style"]["complete"] is True
    assert criteria["docs"]["mean"] == "3.00"
    tests = {t["name"]: t for t in stats["per_test"]}
    assert tests["unit"]["mean"] == "5.00"
    assert tests["unit"]["graded"] == 1
    assert tests["unit"]["applicable"] == 1
    assert tests["unit"]["complete"] is True
    assert stats["histogram"] == [{"lower": "20.00", "upper": "20.00", "count": 1}]


def test_review_item_statistics_are_independent_of_overall_completion(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    learner2: Any,
    instructor: User,
) -> None:
    """A complete automated-test or manual-criterion population contributes
    statistics even while another item keeps the learner's total incomplete;
    partial item populations expose denominators but withhold distributions."""
    user, _enrollment = learner
    user2, _enrollment2 = learner2
    _graded_attempt(project, user, instructor, "all")
    partial_attempt = _submit(project, user2)
    _complete_with_runs(partial_attempt, passed={"unit"})
    project.refresh_from_db()

    from apps.projects import review_api

    stats = review_api.review_document(project)["statistics"]
    assert stats["totals"]["count"] == 1
    assert stats["totals"]["mean"] == "20.00"

    tests = {t["name"]: t for t in stats["per_test"]}
    assert tests["unit"]["key"]
    assert tests["unit"]["max_points"] == "5.00"
    assert tests["unit"]["graded"] == 2
    assert tests["unit"]["applicable"] == 2
    assert tests["unit"]["complete"] is True
    assert tests["unit"]["count"] == 2
    assert tests["unit"]["mean"] == "5.00"
    assert tests["unit"]["median"] == "5.00"
    assert tests["unit"]["stddev"] == "0.00"
    assert tests["unit"]["min"] == "5.00"
    assert tests["unit"]["max"] == "5.00"
    assert tests["hidden func"]["mean"] == "2.00"
    assert tests["hidden func"]["median"] == "2.00"
    assert tests["hidden func"]["stddev"] == "2.00"
    assert tests["visible func"]["mean"] == "1.50"
    assert tests["visible func"]["stddev"] == "1.50"

    criteria = {c["name"]: c for c in stats["per_criterion"]}
    for name in ("style", "docs"):
        assert criteria[name]["graded"] == 1
        assert criteria[name]["applicable"] == 2
        assert criteria[name]["complete"] is False
        assert criteria[name]["count"] == 0
        assert criteria[name]["mean"] is None

    _manual_score(partial_attempt, project, "style", "2.50", instructor)
    stats = review_api.review_document(project)["statistics"]
    criteria = {c["name"]: c for c in stats["per_criterion"]}
    assert criteria["style"]["graded"] == 2
    assert criteria["style"]["applicable"] == 2
    assert criteria["style"]["complete"] is True
    assert criteria["style"]["count"] == 2
    assert criteria["style"]["mean"] == "3.75"
    assert criteria["style"]["median"] == "3.75"
    assert criteria["style"]["stddev"] == "1.25"
    assert criteria["style"]["min"] == "2.50"
    assert criteria["style"]["max"] == "5.00"
    assert criteria["docs"]["complete"] is False
    assert criteria["docs"]["mean"] is None


def test_review_item_statistics_expose_empty_selected_population(
    private_root: Path,
    project: CodeProject,
) -> None:
    from apps.projects import review_api

    stats = review_api.review_document(project)["statistics"]
    assert len(stats["per_test"]) == 3
    assert len(stats["per_criterion"]) == 2
    for item in [*stats["per_test"], *stats["per_criterion"]]:
        assert item["graded"] == 0
        assert item["applicable"] == 0
        assert item["complete"] is False
        assert item["count"] == 0
        assert item["mean"] is None
