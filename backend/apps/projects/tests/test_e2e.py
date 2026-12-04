"""P18-01 end-to-end workflow tests through the real stack (issue #149).

These tests walk the *whole* M5 code-project journey over the real HTTP
API + Django/DRF + PostgreSQL — registration → instructor approval →
linked enrollment → project discovery → upload → durable execution →
release → student feedback — plus the staff path configure → publish →
regrade → review approve → Canvas export, and the Phase-18 adversarial
scenarios the issue calls out (nondeterministic programs, package
reproducibility evidence across regrade, stale in-flight runs, and
partially-completed export).

Only two seams are stubbed, both explicit and shared with the rest of
the suite: ``RunnerClient.run`` (genuine gVisor execution is covered by
``tests/runner/test_live.py`` on the Linux runsc CI host — see
``.github/workflows/runner-live.yml``) and the LMS adapter
(``adapter_for_connection`` → recording stub; live Canvas verification
remains an instructor-gated release blocker per PLAN.md §7).
"""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone

from apps.accounts.models import CourseJoinRequest, StudentRegistration, User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseInvite, CourseMember
from apps.jobs.models import Job, JobItem
from apps.jobs.tasks import _run_job_body
from apps.lms.adapter import ProviderPage, ProviderSubmission
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.projects import regrade, results, services, submissions
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ManualScore,
    ProjectExportBatch,
    ProjectExportItem,
    ProjectTest,
    TestRun,
)

REGISTER_URL = "/api/v1/registrations/"
LOGIN_URL = "/api/v1/auth/login/"
CSRF_URL = "/api/v1/auth/csrf/"
ME_URL = "/api/v1/auth/me/"
PASSWORD = "a-perfectly-good-passphrase"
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
    return User.objects.create_user(email="instructor@example.com", password=PASSWORD)


@pytest.fixture
def members(course: Course, instructor: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)


@pytest.fixture
def roster(db: None, course: Course, lms_connection: LmsConnection) -> Enrollment:
    """Roster learner record *without* a login — approval creates it."""
    student = Student.objects.create(
        connection=lms_connection, provider_user_id="s1", name="Roster Student"
    )
    return Enrollment.objects.create(course=course, student=student)


def _csrf(client: Client) -> str:
    resp = client.get(CSRF_URL)
    assert resp.status_code == 200
    return str(resp.json()["csrf_token"])


def _authed_client(user: User) -> Client:
    """Session-authenticated client with CSRF enforced (real stack)."""
    client = Client(enforce_csrf_checks=True)
    token = _csrf(client)
    resp = client.post(
        LOGIN_URL,
        data=json.dumps({"email": user.email, "password": PASSWORD}),
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
    )
    assert resp.status_code == 200, resp.content
    return client


def _json_call(client: Client, method: str, url: str, payload: dict[str, Any]) -> Any:
    return client.generic(
        method.upper(),
        url,
        data=json.dumps(payload),
        content_type="application/json",
        HTTP_X_CSRFTOKEN=_csrf(client),
    )


def _projects_base(course: Course) -> str:
    return f"/api/v1/courses/{course.pk}/code-projects"


def _learner_base(course: Course) -> str:
    return f"/api/v1/learner/courses/{course.pk}/code-projects"


def _runner_ok(version: Any, *, fail_refs: set[str] | None = None) -> dict[str, Any]:
    """Runner response keyed on a version snapshot's test ids."""
    fail_refs = fail_refs or set()
    tests = []
    for spec in version.snapshot.get("tests") or []:
        ref = str(spec["id"])
        tests.append(
            {
                "id": ref,
                "kind": spec.get("kind"),
                "status": "failed" if ref in fail_refs else "passed",
                "exit_code": 1 if ref in fail_refs else 0,
                "stdout": "ok",
                "stderr": "",
            }
        )
    return {
        "request_id": "e2e",
        "status": "ok",
        "resolved_requirements": "numpy==1.26.4\n",
        "tests": tests,
        "timing": {},
    }


def _execute_attempt(attempt: CodeAttempt) -> None:
    """Run the attempt's durable job item in-process (runner stubbed)."""
    assert attempt.job_id is not None
    job = Job.objects.get(pk=attempt.job_id)
    item = JobItem.objects.get(job=job)
    submissions.run_attempt_item(item, job)


def _approved_learner(
    course: Course, lms_connection: LmsConnection, email: str = "learner@example.com"
) -> tuple[User, Enrollment]:
    """Learner login + approved registration linked to a roster enrollment."""
    student = Student.objects.create(
        connection=lms_connection, provider_user_id="s1", name="Learner"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email=email, password=PASSWORD)
    approved_learner_link(user=user, enrollment=enrollment, name="Learner")
    return user, enrollment


def _service_project(course: Course, assignment: Assignment, actor: User) -> CodeProject:
    """Published v1: unit test 12 + criterion style 8 = 20 = points."""
    project = services.create_project(course=course, assignment=assignment)
    services.create_test(
        project=project,
        name="unit",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("12.00"),
        source="def test_x(): pass",
    )
    services.create_criterion(project=project, name="style", max_points=Decimal("8.00"))
    services.publish_project(project=project, actor=actor)
    project.refresh_from_db()
    return project


def _submit_and_complete(
    project: CodeProject,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
    *,
    fail_refs: set[str] | None = None,
) -> CodeAttempt:
    prepared = submissions.prepare_submission(project=project, filename="solution.py", data=SOURCE)
    attempt, _created = submissions.submit_attempt(user=user, project=project, prepared=prepared)
    version = attempt.project_version

    def fake_run(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        return _runner_ok(version, fail_refs=fail_refs)

    monkeypatch.setattr("apps.projects.submissions.RunnerClient.run", fake_run)
    _execute_attempt(attempt)
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.COMPLETED
    return attempt


def _score_all_criteria(project: CodeProject, attempt: CodeAttempt, actor: User) -> None:
    for criterion in project.manual_criteria.all():
        results.upsert_manual_score(
            attempt=attempt,
            actor=actor,
            criterion_key=criterion.stable_key,
            score=criterion.max_points,
            comment="",
            expected_revision=0,
        )


class _Recorder:
    """Recording LMS adapter stub (mirrors test_review_export._Recorder)."""

    provider = "fake"

    def __init__(self, behavior: Any = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.behavior = behavior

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
        return ProviderPage(items=[], next_page=None)


# --- Student journey: registration → approval → … → feedback -------------


def test_student_journey_registration_to_feedback(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    roster: Enrollment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The full learner path over real HTTP: self-register (no account
    until approval), instructor approves + links the roster enrollment,
    the student discovers the published project, uploads source, the
    durable job executes (runner stubbed — see module docstring), staff
    grade/release, and the student reads post-release feedback — with
    every pre-release surface proven closed."""
    # 1. Join via the course invite: registration + pending join request,
    # no login possible yet.
    _invite, token = CourseInvite.create_for_course(course=course, approval_mode="manual")
    anon = Client(enforce_csrf_checks=True)
    resp = anon.post(
        f"/api/v1/invites/{token}/join/",
        data=json.dumps(
            {
                "email": "new.student@example.com",
                "name": "New Student",
                "password": PASSWORD,
                "student_id": "S001",
            }
        ),
        content_type="application/json",
        HTTP_X_CSRFTOKEN=_csrf(anon),
    )
    assert resp.status_code == 201
    assert resp.json() == {"status": "pending"}
    registration = StudentRegistration.objects.get(email="new.student@example.com")
    join_request = CourseJoinRequest.objects.get(registration=registration, course=course)
    assert registration.user_id is None

    # The pending registrant cannot authenticate.
    bad = anon.post(
        LOGIN_URL,
        data=json.dumps({"email": "new.student@example.com", "password": PASSWORD}),
        content_type="application/json",
        HTTP_X_CSRFTOKEN=_csrf(anon),
    )
    assert bad.status_code in (400, 401)

    # 2. Instructor approves and explicitly links the roster enrollment.
    staff = _authed_client(instructor)
    listing = staff.get(f"/api/v1/courses/{course.pk}/registrations/")
    assert listing.status_code == 200
    row = next(r for r in listing.json()["results"] if r["id"] == str(join_request.pk))
    assert row["status"] == "pending"
    approved = _json_call(
        staff,
        "post",
        f"/api/v1/courses/{course.pk}/registrations/{join_request.pk}/approve/",
        {"enrollment_id": roster.pk},
    )
    assert approved.status_code in (200, 201), approved.content
    join_request.refresh_from_db()
    registration.refresh_from_db()
    assert join_request.status == CourseJoinRequest.Status.APPROVED
    assert join_request.enrollment_id == roster.pk
    assert registration.status == StudentRegistration.Status.APPROVED
    student_user = registration.user
    assert student_user is not None

    # 3. The approved learner signs in and sees only learner scope.
    learner = _authed_client(student_user)
    me = learner.get(ME_URL)
    assert me.status_code == 200
    enrollments = learner.get("/api/v1/learner/enrollments/")
    assert enrollments.status_code == 200
    assert [e["id"] for e in enrollments.json()["results"]] == [str(roster.pk)]

    # 4. Staff configure + publish through the API (instructor session).
    created = _json_call(
        staff, "post", f"{_projects_base(course)}/", {"assignment_id": assignment.pk}
    )
    assert created.status_code == 201, created.content
    project_id = created.json()["id"]
    base = f"{_projects_base(course)}/{project_id}"
    test_resp = _json_call(
        staff,
        "post",
        f"{base}/tests/",
        {
            "name": "unit",
            "kind": "unit_test",
            "points": "12.00",
            "source": "def test_x(): pass",
        },
    )
    assert test_resp.status_code == 201, test_resp.content
    crit_resp = _json_call(
        staff, "post", f"{base}/criteria/", {"name": "style", "max_points": "8.00"}
    )
    assert crit_resp.status_code == 201, crit_resp.content
    published = _json_call(staff, "post", f"{base}/publish/", {})
    assert published.status_code == 200, published.content
    assert published.json()["active_version"]["version"] == 1

    # 5. Discovery: the published project appears in the learner list.
    projects = learner.get(f"{_learner_base(course)}/")
    assert projects.status_code == 200
    assert [p["id"] for p in projects.json()] == [project_id]
    assert CodeProject.objects.filter(pk=project_id).exists()

    # 6. Upload a single-file submission through the multipart API.
    upload = learner.post(
        f"{_learner_base(course)}/{project_id}/submissions/",
        data={"file": SimpleUploadedFile("solution.py", SOURCE, content_type="text/x-python")},
        HTTP_X_CSRFTOKEN=_csrf(learner),
    )
    assert upload.status_code == 201, upload.content
    attempt_id = upload.json()["id"]
    assert upload.json()["state"] == "pending"

    # 7. Durable execution (runner service stubbed — gVisor evidence is
    #    the runner-live CI suite, not this layer).
    attempt = CodeAttempt.objects.get(pk=attempt_id)
    version = attempt.project_version

    def fake_run(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        return _runner_ok(version)

    monkeypatch.setattr("apps.projects.submissions.RunnerClient.run", fake_run)
    _execute_attempt(attempt)
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.COMPLETED

    # 8. Pre-release: per-test automated results are visible (filtered
    #    by test visibility) but manual scores, files, and annotations
    #    stay closed to the student (ADR 0046).
    sub_base = f"{_learner_base(course)}/{project_id}/submissions/{attempt_id}"
    pre_results = learner.get(f"{sub_base}/results/")
    assert pre_results.status_code == 200, pre_results.content
    pre_doc = pre_results.json()
    assert pre_doc["released"] is False
    assert pre_doc["automated_total"] == "12.00"
    assert pre_doc["manual"] == []
    assert pre_doc["manual_total"] is None
    assert pre_doc["combined_total"] is None
    for suffix in ("files/", "annotations/"):
        assert learner.get(f"{sub_base}/{suffix}").status_code == 404, suffix
    # …while staff inspection works.
    staff_base = f"{_projects_base(course)}/{project_id}/attempts/{attempt_id}"
    assert staff.get(f"{staff_base}/").status_code == 200
    assert staff.get(f"{staff_base}/results/").status_code == 200
    assert staff.get(f"{staff_base}/files/").status_code == 200

    # 9. Staff grade: manual score + source annotation via the API.
    results_doc = staff.get(f"{staff_base}/results/").json()
    criterion_key = results_doc["manual_criteria"][0]["stable_key"]
    score = _json_call(
        staff,
        "put",
        f"{staff_base}/scores/{criterion_key}/",
        {"score": "8.00", "comment": "Clean structure.", "expected_revision": 0},
    )
    assert score.status_code == 200, score.content
    files_doc = staff.get(f"{staff_base}/files/").json()
    file_path = files_doc["files"][0]["path"]
    annotation = _json_call(
        staff,
        "post",
        f"{staff_base}/annotations/",
        {"file_path": file_path, "start_offset": 0, "end_offset": 3, "body": "Nice start."},
    )
    assert annotation.status_code in (200, 201), annotation.content

    # 10. Release, then the student reads results/files/annotations.
    released = _json_call(staff, "post", f"{base}/release/", {})
    assert released.status_code in (200, 201), released.content

    student_results = learner.get(f"{sub_base}/results/")
    assert student_results.status_code == 200
    doc = student_results.json()
    assert doc["automated_total"] == "12.00"
    assert doc["manual_total"] == "8.00"
    assert doc["combined_total"] == "20.00"
    assert doc["complete"] is True
    # The project test is hidden: students see the positional label,
    # never the real name (ADR 0046).
    assert doc["tests"][0]["name"] == "Hidden 1"
    assert doc["manual"][0]["score"] == "8.00"
    assert doc["manual"][0]["comment"] == "Clean structure."

    student_files = learner.get(f"{sub_base}/files/")
    assert student_files.status_code == 200
    assert student_files.json()["files"][0]["path"] == file_path

    student_annotations = learner.get(f"{sub_base}/annotations/")
    assert student_annotations.status_code == 200
    rows = student_annotations.json()
    assert [a["body"] for a in rows] == ["Nice start."]
    # Student-facing annotation docs carry no author identity.
    assert all("author" not in a and "graded_by" not in a for a in rows)

    # Learner scope still cannot reach staff surfaces.
    assert learner.get(f"{_projects_base(course)}/{project_id}/attempts/").status_code == 404


# --- Staff path: configure → publish → regrade → approve → export --------


def test_staff_publish_regrade_review_export_end_to_end(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    lms_connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Staff workflow over the real stack: a completed attempt is
    regraded under a newly published version (package-resolution inputs
    and frozen versions proven identical), review approval binds the
    results revision, and explicit export writes the approved total to
    the linked Canvas assignment exactly once via the adapter boundary."""
    user, _enrollment = _approved_learner(course, lms_connection)
    project = _service_project(course, assignment, instructor)
    version1 = project.active_version
    assert version1 is not None

    # Capture the initial run's merged requirements + frozen resolution.
    payloads: list[dict[str, Any]] = []

    prepared = submissions.prepare_submission(project=project, filename="solution.py", data=SOURCE)
    attempt, _created = submissions.submit_attempt(user=user, project=project, prepared=prepared)
    initial_version = attempt.project_version

    def fake_initial(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        payloads.append(payload)
        return _runner_ok(initial_version)

    monkeypatch.setattr("apps.projects.submissions.RunnerClient.run", fake_initial)
    _execute_attempt(attempt)
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.COMPLETED
    assert len(payloads) == 1
    initial_requirements = payloads[0]["requirements"]
    initial_archive = payloads[0]["archive_b64"]
    initial_freeze = attempt.resolved_requirements
    assert initial_freeze == "numpy==1.26.4\n"

    # Grade every manual criterion so the attempt is complete.
    _score_all_criteria(project, attempt, instructor)

    # Publish v2 — only the test timeout changes (criteria untouched, so
    # manual scores must carry forward unchanged).
    unit = project.tests.get(name="unit")
    services.update_test(test=unit, timeout_seconds=30)
    services.publish_project(project=project, actor=instructor)
    project.refresh_from_db()
    version2 = project.active_version
    assert version2 is not None and version2.version == 2

    # The publish enqueued a durable regrade on the runner queue.
    regrade_payloads: list[dict[str, Any]] = []

    def fake_regrade(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        regrade_payloads.append(payload)
        return _runner_ok(version2)

    monkeypatch.setattr("apps.projects.regrade.RunnerClient.run", fake_regrade)
    job = Job.objects.get(course=project.course, kind=regrade.KIND_REGRADE)
    assert _run_job_body(job.pk) is True

    # Package reproducibility evidence: the regrade ran against the same
    # merged requirements text as the initial execution, and the frozen
    # resolution recorded on the attempt is identical — with the pinned
    # package index (RUNNER_PACKAGE_INDEX_URL) identical inputs resolve
    # to identical versions.
    assert len(regrade_payloads) == 1
    assert regrade_payloads[0]["requirements"] == initial_requirements
    # The regrade re-executes the *same* immutable package bytes — the
    # stored canonical archive is the single source for both runs.
    assert regrade_payloads[0]["archive_b64"] == initial_archive
    attempt.refresh_from_db()
    assert attempt.resolved_requirements == initial_freeze

    # v2 TestRuns exist alongside retained v1 runs; attempt untouched.
    assert TestRun.objects.filter(attempt=attempt, project_version=version2).count() == 1
    assert TestRun.objects.filter(attempt=attempt).count() == 2
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.COMPLETED
    assert attempt.project_version_id == version1.id

    # Manual score carried forward for the unchanged criterion.
    criterion = project.manual_criteria.get(name="style")
    carried = ManualScore.objects.get(attempt=attempt, criterion_key=criterion.stable_key)
    assert carried.score == Decimal("8.00")

    # Review approval through the API binds the current revision.
    client = _authed_client(instructor)
    base = f"{_projects_base(course)}/{project.pk}"
    review = client.get(f"{base}/review/")
    assert review.status_code == 200
    doc = review.json()
    assert doc["counts"]["complete"] == 1
    assert doc["approval_current"] is False
    approved = _json_call(client, "post", f"{base}/review/approve/", {})
    assert approved.status_code == 201, approved.content

    # Explicit export → one provider write of the approved total (12
    # automated + 8 manual = 20.00 on the linked assignment).
    rec = _Recorder()
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)
    exported = _json_call(client, "post", f"{base}/exports/", {})
    assert exported.status_code == 202, exported.content
    batch = ProjectExportBatch.objects.get(project=project)
    export_job = batch.job
    assert export_job is not None
    assert _run_job_body(export_job.pk) is True

    item = ProjectExportItem.objects.get(batch=batch)
    item.refresh_from_db()
    assert item.status == ProjectExportItem.Status.ACCEPTED
    assert len(rec.calls) == 1
    assert rec.calls[0]["grade"] == Decimal("20.00")
    assert rec.calls[0]["assignment_id"] == "ext-p1"
    assert rec.calls[0]["user_id"] == "s1"
    # Total-only passback: no comment, no per-test detail.
    assert rec.calls[0]["comment"] is None


# --- Adversarial: nondeterministic program across regrade -----------------


def test_nondeterministic_program_regrade_uses_current_version(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    lms_connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A program whose outcome differs between runs: the initial
    execution passes, the post-publish regrade fails the same test.
    Only current-version scores count — totals and (after release)
    student feedback must reflect the *new* result, while v1 runs stay
    retained for audit."""
    user, _enrollment = _approved_learner(course, lms_connection)
    project = _service_project(course, assignment, instructor)
    version1 = project.active_version
    assert version1 is not None

    attempt = _submit_and_complete(project, user, monkeypatch)
    unit_ref = str(project.tests.get(name="unit").id)

    # Publish v2 (timeout-only change) and regrade — the "nondeterministic"
    # program now fails the unit test inside the sandbox.
    unit = project.tests.get(name="unit")
    services.update_test(test=unit, timeout_seconds=45)
    services.publish_project(project=project, actor=instructor)
    project.refresh_from_db()
    version2 = project.active_version
    assert version2 is not None

    def fake_regrade(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        return _runner_ok(version2, fail_refs={unit_ref})

    monkeypatch.setattr("apps.projects.regrade.RunnerClient.run", fake_regrade)
    job = Job.objects.get(course=project.course, kind=regrade.KIND_REGRADE)
    assert _run_job_body(job.pk) is True

    v2_runs = TestRun.objects.filter(attempt=attempt, project_version=version2)
    assert v2_runs.count() == 1
    assert v2_runs.get().status == TestRun.Status.FAILED
    assert v2_runs.get().score == Decimal("0.00")
    # v1 evidence retained.
    assert TestRun.objects.filter(attempt=attempt, project_version=version1).count() == 1

    # Current-version totals reflect the failure.
    totals = results.attempt_results_document(attempt)["totals"]
    assert totals["automated_total"] == "0.00"

    # Score the criterion, release, and confirm the student sees the
    # *failed* current-version outcome — not the stale v1 pass.
    _score_all_criteria(project, attempt, instructor)
    results.release_project(project=project, actor=instructor)

    client = _authed_client(user)
    doc = client.get(
        f"{_learner_base(course)}/{project.pk}/submissions/{attempt.pk}/results/"
    ).json()
    assert doc["automated_total"] == "0.00"
    assert doc["tests"][0]["passed"] is False
    assert doc["tests"][0]["score"] == "0.00"
    # Manual feedback still applies (unchanged criterion carried/scored).
    assert doc["manual_total"] == "8.00"
    assert doc["combined_total"] == "8.00"


# --- Adversarial: cancelled in-flight run + partial export ---------------


def test_cancelled_attempt_ignores_late_runner_response(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    lms_connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stale in-flight run: the attempt is cancelled after dispatch; when
    the (stubbed) runner response would arrive, the handler's
    pending-state guard means nothing is persisted and the attempt stays
    cancelled — no TestRuns, no state flip, no results_revision bump."""
    user, _enrollment = _approved_learner(course, lms_connection)
    project = _service_project(course, assignment, instructor)
    prepared = submissions.prepare_submission(project=project, filename="solution.py", data=SOURCE)
    attempt, _ = submissions.submit_attempt(user=user, project=project, prepared=prepared)

    # Cancel the attempt the way job cancellation does.
    CodeAttempt.objects.filter(pk=attempt.pk).update(
        state=CodeAttempt.State.CANCELLED, finished_at=timezone.now()
    )
    revision_before = project.results_revision

    def fake_run(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        return _runner_ok(attempt.project_version)

    monkeypatch.setattr("apps.projects.submissions.RunnerClient.run", fake_run)
    _execute_attempt(attempt)

    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.CANCELLED
    assert not TestRun.objects.filter(attempt=attempt).exists()
    project.refresh_from_db()
    assert project.results_revision == revision_before


def test_partial_export_failure_then_retry_completes(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    lms_connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Partially-completed export: two learners, the first provider
    write is accepted and the second fails definitively. The batch
    records per-item outcomes; retry re-sends *only* the failed item —
    the accepted write is never duplicated (no silent retry of a
    potentially accepted write)."""
    user1, _ = _approved_learner(course, lms_connection, email="learner1@example.com")
    # Second learner needs a distinct roster student/provider id.
    student2 = Student.objects.create(
        connection=lms_connection, provider_user_id="s2", name="Learner Two"
    )
    enrollment2 = Enrollment.objects.create(course=course, student=student2)
    user2 = User.objects.create_user(email="learner2@example.com", password=PASSWORD)
    approved_learner_link(user=user2, enrollment=enrollment2, name="Learner Two")

    project = _service_project(course, assignment, instructor)
    attempt1 = _submit_and_complete(project, user1, monkeypatch)
    attempt2 = _submit_and_complete(project, user2, monkeypatch)
    for attempt in (attempt1, attempt2):
        _score_all_criteria(project, attempt, instructor)

    client = _authed_client(instructor)
    base = f"{_projects_base(course)}/{project.pk}"
    assert _json_call(client, "post", f"{base}/review/approve/", {}).status_code == 201

    # Fail only learner2's write.
    def reject_second(user_id: str) -> None:
        if user_id == "s2":
            raise ValueError("definite provider rejection")

    rec = _Recorder(behavior=reject_second)
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)

    exported = _json_call(client, "post", f"{base}/exports/", {})
    assert exported.status_code == 202, exported.content
    batch = ProjectExportBatch.objects.get(project=project)
    job = batch.job
    assert job is not None
    _run_job_body(job.pk)

    items = {i.provider_user_id: i for i in batch.items.all()}
    assert items["s1"].status == ProjectExportItem.Status.ACCEPTED
    assert items["s2"].status == ProjectExportItem.Status.FAILED
    assert len(rec.calls) == 2  # one accepted + one definite failure

    # Retry: only the failed item is re-enqueued; s1 is not rewritten.
    rec.behavior = None
    retried = _json_call(client, "post", f"{base}/exports/{batch.pk}/retry/", {})
    assert retried.status_code == 202, retried.content
    batch.refresh_from_db()
    job2 = batch.job
    assert job2 is not None and job2.pk != job.pk
    _run_job_body(job2.pk)

    items = {i.provider_user_id: i for i in batch.items.all()}
    assert items["s1"].status == ProjectExportItem.Status.ACCEPTED
    assert items["s2"].status == ProjectExportItem.Status.ACCEPTED
    # Exactly one write per student across both runs — no duplicate
    # passback for the already-accepted item.
    assert len([c for c in rec.calls if c["user_id"] == "s1"]) == 1
    assert len([c for c in rec.calls if c["user_id"] == "s2"]) == 2
