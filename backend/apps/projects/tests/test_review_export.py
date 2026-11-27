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
    assert doc["counts"] == {"complete": 1, "incomplete": 0, "regrade_pending": 0, "total": 1}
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


def test_export_requires_instructor_and_current_approval(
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

    # TA may read review state but cannot approve or export.
    client.force_login(ta)
    assert client.get(f"{base}/review/").status_code == 200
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
