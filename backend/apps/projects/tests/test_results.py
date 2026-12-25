"""P17-01 results/manual-score/annotation/release tests.

Covers the course-wide release gate on every learner surface, the
visibility-filtered student results document (hidden tests expose only
name/score/pass-fail; function I/O flags gate arguments/expected/
actual), ManualScore Decimal validation + revision conflicts + atomic
audit, and SourceAnnotation anchoring/ownership/range validation/audit.
"""

import io
import json
import threading
import zipfile
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.projects import results, services, submissions
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ManualScore,
    ProjectRelease,
    ProjectTest,
    SourceAnnotation,
    SourceAnnotationEntry,
    TestRun,
)
from apps.storage import default_store
from config.exceptions import ConflictError

BASE = "/api/v1/courses/{course}/code-projects"
LEARNER_BASE = "/api/v1/learner/courses/{course}/code-projects"

SOURCE = b"def main():\n    return 42\n"


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner@example.com", password="pw")


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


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
def outsider(db: None) -> User:
    return User.objects.create_user(email="outsider@example.com", password="pw")


@pytest.fixture
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


@pytest.fixture
def learner(db: None, course: Course) -> tuple[User, Enrollment]:
    connection_obj = LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn-owner@example.com", password="pw"),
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
def project(course: Course, assignment: Assignment) -> CodeProject:
    """Published project: visible unit test, hidden + visible function
    tests, and one manual criterion (combined total = 20)."""
    project = services.create_project(course=course, assignment=assignment)
    services.create_test(
        project=project,
        name="visible unit",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("5.00"),
        visibility=ProjectTest.Visibility.VISIBLE,
        revealed_fields=["output"],
        source="def test_x(): pass",
    )
    services.create_test(
        project=project,
        name="hidden func",
        kind=ProjectTest.Kind.FUNCTION,
        points=Decimal("4.00"),
        visibility=ProjectTest.Visibility.HIDDEN,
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
        revealed_fields=["arguments", "actual"],
        cases=[{"arguments": ["1"], "expected": {"literal": "2"}}],
    )
    services.create_criterion(project=project, name="style", max_points=Decimal("8.00"))
    publisher = User.objects.create_user(email="pub@example.com", password="pw")
    services.publish_project(project=project, actor=publisher)
    project.refresh_from_db()
    return project


def _submit(project: CodeProject, user: User) -> CodeAttempt:
    prepared = submissions.prepare_submission(project=project, filename="solution.py", data=SOURCE)
    attempt, _created = submissions.submit_attempt(user=user, project=project, prepared=prepared)
    return attempt


def _make_runs(attempt: CodeAttempt, project: CodeProject) -> None:
    tests = {t.name: t for t in project.tests.all()}
    common = {"attempt": attempt, "project_version": attempt.project_version}
    TestRun.objects.create(
        **common,
        test_ref=str(tests["visible unit"].id),
        name="visible unit",
        kind="unit_test",
        points=Decimal("5.00"),
        status=TestRun.Status.PASSED,
        score=Decimal("5.00"),
        details={
            "exit_code": 0,
            "stdout": "visible-out",
            "stderr": "",
            "truncated": False,
            "cases": [
                {"name": "test_ok", "status": "passed"},
                {"name": "test_bad", "status": "failed"},
            ],
        },
    )
    TestRun.objects.create(
        **common,
        test_ref=str(tests["hidden func"].id),
        name="hidden func",
        kind="function",
        points=Decimal("4.00"),
        status=TestRun.Status.FAILED,
        score=Decimal("0.00"),
        details={
            "status": "failed",
            "cases": [{"index": 0, "status": "failed", "secret": "hidden-detail"}],
            "stdout": "hidden-out",
        },
    )
    TestRun.objects.create(
        **common,
        test_ref=str(tests["visible func"].id),
        name="visible func",
        kind="function",
        points=Decimal("3.00"),
        status=TestRun.Status.FAILED,
        score=Decimal("0.00"),
        details={
            "status": "failed",
            "cases": [
                {
                    "index": 0,
                    "status": "failed",
                    "arguments": ["supplied-arg"],
                    "expected": {"literal": "hidden-expected"},
                    "actual": {"literal": "7"},
                }
            ],
        },
    )
    CodeAttempt.objects.filter(pk=attempt.pk).update(
        state=CodeAttempt.State.COMPLETED, finished_at=timezone.now()
    )
    attempt.refresh_from_db()


def _urls(course: Course, project: CodeProject) -> dict[str, str]:
    base = f"{BASE.format(course=course.pk)}/{project.pk}"
    return {
        "release": f"{base}/release/",
        "results": f"{base}/attempts/{{attempt}}/results/",
        "scores": f"{base}/attempts/{{attempt}}/scores/",
        "score": f"{base}/attempts/{{attempt}}/scores/{{key}}/",
        "score_history": f"{base}/attempts/{{attempt}}/scores/{{key}}/history/",
        "annotations": f"{base}/attempts/{{attempt}}/annotations/",
        "annotation": f"{base}/attempts/{{attempt}}/annotations/{{ann}}/",
        "annotation_history": f"{base}/attempts/{{attempt}}/annotations/{{ann}}/history/",
        "run_output": f"{base}/attempts/{{attempt}}/runs/{{run}}/output/",
    }


def _learner_urls(course: Course, project: CodeProject) -> dict[str, str]:
    base = f"{LEARNER_BASE.format(course=course.pk)}/{project.pk}/submissions/{{attempt}}"
    return {"results": f"{base}/results/", "annotations": f"{base}/annotations/"}


def _staff(client: Client, user: User) -> Client:
    client.force_login(user)
    return client


# --- Release ---


def test_release_state_and_permanent_open(
    client: Client, course: Course, project: CodeProject, instructor: User, members: None
) -> None:
    _staff(client, instructor)
    urls = _urls(course, project)
    resp = client.get(urls["release"])
    assert resp.status_code == 200
    assert resp.json()["released"] is False

    resp = client.post(urls["release"], data="{}", content_type="application/json")
    assert resp.status_code == 200
    assert resp.json()["released"] is True
    assert resp.json()["released_by_email"] == "instructor@example.com"
    release = ProjectRelease.objects.get(project=project)
    first_at = release.released_at

    # Idempotent: a second release keeps the original event.
    resp = client.post(urls["release"], data="{}", content_type="application/json")
    assert resp.status_code == 200
    release.refresh_from_db()
    assert release.released_at == first_at
    assert ProjectRelease.objects.filter(project=project).count() == 1


def test_release_requires_membership(
    client: Client, course: Course, project: CodeProject, outsider: User, members: None
) -> None:
    _staff(client, outsider)
    urls = _urls(course, project)
    assert client.get(urls["release"]).status_code == 404
    assert (
        client.post(urls["release"], data="{}", content_type="application/json").status_code == 404
    )


def test_ta_can_release(
    client: Client, course: Course, project: CodeProject, ta: User, members: None
) -> None:
    _staff(client, ta)
    resp = client.post(
        _urls(course, project)["release"], data="{}", content_type="application/json"
    )
    assert resp.status_code == 200
    assert ProjectRelease.objects.filter(project=project).exists()


# --- Learner gating (pre-release: automated outcomes only) ---


def test_learner_results_before_release_show_automated_outcomes_only(
    private_root: Path,
    client: Client,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    """Pre-release students see visibility-filtered per-test results and
    the automated total — never manual scores, combined totals, or
    best-attempt selection (ADR 0046)."""
    user, _e = learner
    attempt = _submit(project, user)
    _make_runs(attempt, project)
    criterion = project.manual_criteria.get()
    results.upsert_manual_score(
        attempt=attempt,
        actor=instructor,
        criterion_key=criterion.stable_key,
        score=Decimal("8.00"),
        comment="pre-release comment",
        expected_revision=0,
    )
    _staff(client, user)
    urls = _learner_urls(course, project)
    resp = client.get(urls["results"].format(attempt=attempt.pk))
    assert resp.status_code == 200
    doc = resp.json()
    assert doc["released"] is False
    assert doc["automated_total"] == "5.00"
    assert doc["manual"] == []
    assert doc["manual_total"] is None
    assert doc["combined_total"] is None
    assert doc["complete"] is None
    assert doc["selected_attempt_id"] is None
    assert "pre-release comment" not in json.dumps(doc)
    # Visibility filtering still applies pre-release.
    names = {t["name"] for t in doc["tests"]}
    assert "Hidden 1" in names
    assert "hidden func" not in names
    # Annotations remain release-gated.
    assert client.get(urls["annotations"].format(attempt=attempt.pk)).status_code == 404
    # UX-13: the contract marks per-item regrade_requests as always
    # present — pre-release entries carry empty placeholders so dispute
    # state never leaks before release (filing is release-gated).
    assert all(t["regrade_requests"] == [] for t in doc["tests"])


def test_learner_cannot_see_other_students_attempt(
    private_root: Path,
    client: Client,
    course: Course,
    project: CodeProject,
    learner: Any,
    members: None,
) -> None:
    user, _e = learner
    other = User.objects.create_user(email="other@example.com", password="pw")
    # Give ``other`` an approved enrollment in the same course.
    student = Student.objects.create(
        connection=LmsConnection.objects.create(
            owner=User.objects.create_user(email="c2@example.com", password="pw"),
            provider=LmsConnection.Provider.FAKE,
            base_url="https://x.fake.invalid",
        ),
        provider_user_id="s2",
        name="Other",
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    approved_learner_link(user=other, enrollment=enrollment, name="Other")
    attempt = _submit(project, other)
    _make_runs(attempt, project)
    releaser = User.objects.create_user(email="r@example.com", password="pw")
    results.release_project(project=project, actor=releaser)
    _staff(client, user)
    urls = _learner_urls(course, project)
    assert client.get(urls["results"].format(attempt=attempt.pk)).status_code == 404
    assert client.get(urls["annotations"].format(attempt=attempt.pk)).status_code == 404


# --- Student results: visibility filtering ---


def _released_attempt(
    private_root: Path, project: CodeProject, learner: Any, instructor: User
) -> CodeAttempt:
    user, _e = learner
    attempt = _submit(project, user)
    _make_runs(attempt, project)
    results.release_project(project=project, actor=instructor)
    return attempt


def test_student_results_visibility_rules(
    private_root: Path,
    client: Client,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    attempt = _released_attempt(private_root, project, learner, instructor)
    _staff(client, learner[0])
    resp = client.get(_learner_urls(course, project)["results"].format(attempt=attempt.pk))
    assert resp.status_code == 200
    doc = resp.json()
    assert doc["released"] is True
    assert doc["automated_total"] == "5.00"
    assert doc["complete"] is False  # criterion ungraded
    tests = {t["name"]: t for t in doc["tests"]}

    # Hidden test: positional "Hidden N" label + points/score/pass-fail;
    # every detail key is present but null/empty — never real data.
    hidden = tests["Hidden 1"]
    assert hidden["points"] == "4.00"
    assert hidden["passed"] is False
    assert hidden["score"] == "0.00"
    assert hidden["kind"] is None
    assert hidden["status"] is None
    assert hidden["cases"] == []
    assert hidden["stdout"] == ""
    assert hidden["target_function"] == ""
    assert "hidden func" not in json.dumps(doc)

    # Visible unit test: "output" reveal exposes bounded stdout, and
    # per-case pytest outcomes are structural — index/status shown
    # without a flag, but case names require the "source" reveal.
    unit = tests["visible unit"]
    assert unit["status"] == "passed"
    assert unit["stdout"] == "visible-out"
    assert unit["score"] == "5.00"
    assert unit["source"] == ""  # "source" not revealed
    assert unit["cases"] == [
        {"index": 0, "status": "passed"},
        {"index": 1, "status": "failed"},
    ]

    # Visible function test: revealed_fields=["arguments","actual"] —
    # expected and everything else suppressed.
    func = tests["visible func"]
    assert func["target_function"] == "main"
    case = func["cases"][0]
    assert case["arguments"] == ["supplied-arg"]
    assert case["actual"] == {"literal": "7"}
    assert "expected" not in case
    assert "secret" not in json.dumps(doc)
    assert "hidden-detail" not in json.dumps(doc)
    assert "hidden-out" not in json.dumps(doc)
    assert "hidden-expected" not in json.dumps(doc)
    # Unit case names derive from instructor test source — hidden here.
    assert "test_ok" not in json.dumps(doc)
    assert "test_bad" not in json.dumps(doc)


def test_unit_case_names_require_source_reveal(
    private_root: Path,
    client: Client,
    course: Course,
    assignment: Assignment,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    """Pytest case names derive from the instructor's test source, so
    they are only emitted to students when ``source`` is revealed;
    otherwise cases carry positional index/status only."""
    project = services.create_project(course=course, assignment=assignment)
    services.create_test(
        project=project,
        name="unit src",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("5.00"),
        visibility=ProjectTest.Visibility.VISIBLE,
        revealed_fields=["output", "source"],
        source="def test_secret_name(): pass",
    )
    services.create_criterion(project=project, name="style", max_points=Decimal("15.00"))
    publisher = User.objects.create_user(email="pub2@example.com", password="pw")
    services.publish_project(project=project, actor=publisher)
    project.refresh_from_db()
    user, _e = learner
    attempt = _submit(project, user)
    test = project.tests.get()
    TestRun.objects.create(
        attempt=attempt,
        project_version=attempt.project_version,
        test_ref=str(test.id),
        name=test.name,
        kind="unit_test",
        points=Decimal("5.00"),
        status=TestRun.Status.PASSED,
        score=Decimal("5.00"),
        details={
            "exit_code": 0,
            "stdout": "",
            "stderr": "",
            "truncated": False,
            "cases": [{"name": "test_secret_name", "status": "passed"}],
        },
    )
    CodeAttempt.objects.filter(pk=attempt.pk).update(
        state=CodeAttempt.State.COMPLETED, finished_at=timezone.now()
    )
    attempt.refresh_from_db()
    results.release_project(project=project, actor=instructor)
    _staff(client, user)
    resp = client.get(_learner_urls(course, project)["results"].format(attempt=attempt.pk))
    assert resp.status_code == 200
    unit = resp.json()["tests"][0]
    assert unit["cases"] == [{"index": 0, "name": "test_secret_name", "status": "passed"}]


def test_student_results_legacy_snapshot_keeps_old_reveal_rules(
    private_root: Path,
    client: Client,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    """Versions published before ADR 0046 have no ``revealed_fields`` in
    their snapshot; the student filter maps the legacy rules (unit
    output always, cli exit code, function show_* flags) until the
    project is republished."""
    attempt = _released_attempt(private_root, project, learner, instructor)
    version = attempt.project_version
    snapshot = dict(version.snapshot)
    specs = []
    for spec in snapshot["tests"]:
        spec = dict(spec)
        spec.pop("revealed_fields", None)
        if spec.get("name") == "visible func":
            spec["show_arguments"] = True
            spec["show_actual"] = True
        specs.append(spec)
    snapshot["tests"] = specs
    version.snapshot = snapshot
    version.save(update_fields=["snapshot"])

    _staff(client, learner[0])
    doc = client.get(_learner_urls(course, project)["results"].format(attempt=attempt.pk)).json()
    tests = {t["name"]: t for t in doc["tests"]}
    # Legacy unit rule: bounded output shown without any flag.
    assert tests["visible unit"]["stdout"] == "visible-out"
    # Legacy function rule: show_arguments/show_actual map through.
    case = tests["visible func"]["cases"][0]
    assert case["arguments"] == ["supplied-arg"]
    assert case["actual"] == {"literal": "7"}
    assert "expected" not in case


def test_student_results_offloaded_details_show_case_outcomes_only(
    private_root: Path,
    client: Client,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    """When ``TestRun.details`` offloaded to private storage, the inline
    summary still yields per-case index/status; revealed detail fields
    are simply absent rather than leaking or crashing."""
    attempt = _released_attempt(private_root, project, learner, instructor)
    run = TestRun.objects.get(attempt=attempt, name="visible func")
    run.details = {
        "truncated": True,
        "bytes": 40000,
        "status": "failed",
        "cases": [{"index": 0, "status": "failed", "error_code": "timeout"}],
    }
    run.save(update_fields=["details"])
    _staff(client, learner[0])
    doc = client.get(_learner_urls(course, project)["results"].format(attempt=attempt.pk)).json()
    func = {t["name"]: t for t in doc["tests"]}["visible func"]
    assert func["cases"] == [{"index": 0, "status": "failed", "error_code": "timeout"}]


def test_student_results_include_manual_scores_after_release(
    private_root: Path,
    client: Client,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    attempt = _released_attempt(private_root, project, learner, instructor)
    criterion = project.manual_criteria.get()
    results.upsert_manual_score(
        attempt=attempt,
        actor=instructor,
        criterion_key=criterion.stable_key,
        score=Decimal("8.00"),
        comment="nice style",
        expected_revision=0,
    )
    _staff(client, learner[0])
    doc = client.get(_learner_urls(course, project)["results"].format(attempt=attempt.pk)).json()
    assert doc["manual_total"] == "8.00"
    assert doc["combined_total"] == "13.00"
    assert doc["complete"] is True
    manual = doc["manual"][0]
    assert manual["name"] == "style"
    assert manual["max_points"] == "8.00"
    assert manual["score"] == "8.00"
    assert manual["comment"] == "nice style"


def test_staff_correction_visible_after_release(
    private_root: Path,
    client: Client,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    """Learner intake closes at release, but an audited staff correction
    submitted afterwards is visible to the learner like any other attempt."""
    user, enrollment = learner
    results.release_project(project=project, actor=instructor)
    prepared = submissions.prepare_submission(project=project, filename="solution.py", data=SOURCE)
    attempt, created = submissions.submit_attempt(
        user=instructor,
        project=project,
        prepared=prepared,
        enrollment=enrollment,
        staff_override=True,
    )
    assert created
    _make_runs(attempt, project)
    _staff(client, user)
    resp = client.get(_learner_urls(course, project)["results"].format(attempt=attempt.pk))
    assert resp.status_code == 200


# --- Staff results document ---


def test_staff_results_document_totals_and_runs(
    private_root: Path,
    client: Client,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    user, _e = learner
    attempt = _submit(project, user)
    _make_runs(attempt, project)
    criterion = project.manual_criteria.get()
    results.upsert_manual_score(
        attempt=attempt,
        actor=instructor,
        criterion_key=criterion.stable_key,
        score=None,
        comment="pending review",
        expected_revision=0,
    )
    _staff(client, instructor)
    urls = _urls(course, project)
    resp = client.get(urls["results"].format(attempt=attempt.pk))
    assert resp.status_code == 200
    doc = resp.json()
    assert project.active_version is not None
    assert doc["version"]["version"] == project.active_version.version
    assert len(doc["tests"]) == 3
    # Staff see full details incl. hidden-test output.
    hidden = next(t for t in doc["tests"] if t["name"] == "hidden func")
    assert hidden["details"]["stdout"] == "hidden-out"
    assert doc["totals"]["automated_total"] == "5.00"
    assert doc["totals"]["manual_complete"] is False  # score=None is ungraded
    assert doc["totals"]["complete"] is False
    entry = doc["manual_criteria"][0]
    assert entry["score"] is None
    assert entry["comment"] == "pending review"
    assert entry["score_revision"] == 1

    # ?version=<n> resolves a specific published version.
    resp = client.get(f"{urls['results'].format(attempt=attempt.pk)}?version=1")
    assert resp.status_code == 200
    assert client.get(f"{urls['results'].format(attempt=attempt.pk)}?version=99").status_code == 404


def test_staff_run_output_offloaded(
    private_root: Path,
    client: Client,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    user, _e = learner
    attempt = _submit(project, user)
    _make_runs(attempt, project)
    run = TestRun.objects.filter(attempt=attempt).first()
    assert run is not None
    payload = {"big": "x" * 100, "nested": {"ok": True}}
    key = f"projects/{project.pk}/attempts/{attempt.pk}/runs/{run.test_ref}.json"
    default_store.put(key, json.dumps(payload).encode())
    run.output_object_key = key
    run.details = {"truncated": True}
    run.save()

    _staff(client, instructor)
    urls = _urls(course, project)
    resp = client.get(urls["run_output"].format(attempt=attempt.pk, run=run.pk))
    assert resp.status_code == 200
    assert resp.json() == payload
    # A run without offloaded output 404s; a foreign run id 404s.
    other = TestRun.objects.filter(attempt=attempt).exclude(pk=run.pk).first()
    assert other is not None
    assert (
        client.get(urls["run_output"].format(attempt=attempt.pk, run=other.pk)).status_code == 404
    )
    assert client.get(urls["run_output"].format(attempt=attempt.pk, run=99999)).status_code == 404


# --- Manual scores ---


def _score_url(urls: dict[str, str], attempt: CodeAttempt, key: Any) -> str:
    return urls["score"].format(attempt=attempt.pk, key=key)


def test_manual_score_upsert_cas_and_audit(
    private_root: Path,
    client: Client,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    user, _e = learner
    attempt = _submit(project, user)
    _make_runs(attempt, project)
    criterion = project.manual_criteria.get()
    _staff(client, instructor)
    urls = _urls(course, project)
    url = _score_url(urls, attempt, criterion.stable_key)

    # Create with expected_revision 0.
    resp = client.put(
        url,
        data=json.dumps({"score": "8.00", "comment": "good", "expected_revision": 0}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    doc = resp.json()
    assert doc["score"] == "8.00"
    assert doc["revision"] == 1
    assert doc["criterion_name"] == "style"

    # Stale revision → 409 carrying the current document.
    resp = client.put(
        url,
        data=json.dumps({"score": "7.00", "comment": "", "expected_revision": 0}),
        content_type="application/json",
    )
    assert resp.status_code == 409
    assert resp.json()["score"]["revision"] == 1

    # Correct CAS update → revision 2, second audit entry.
    resp = client.put(
        url,
        data=json.dumps({"score": "7.50", "comment": "revised", "expected_revision": 1}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["revision"] == 2
    score = ManualScore.objects.get(attempt=attempt, criterion_key=criterion.stable_key)
    assert score.entries.count() == 2
    history = client.get(urls["score_history"].format(attempt=attempt.pk, key=criterion.stable_key))
    assert history.status_code == 200
    entries = history.json()
    assert [e["revision"] for e in entries] == [1, 2]
    assert entries[0]["before"] is None
    assert entries[0]["after"]["score"] == "8.00"
    assert entries[1]["before"]["score"] == "8.00"
    assert entries[1]["after"]["score"] == "7.50"


def test_manual_score_graded_at_tracks_last_save(
    private_root: Path,
    client: Client,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    """``graded_at`` is the most recent grading save, not the first."""
    user, _e = learner
    attempt = _submit(project, user)
    _make_runs(attempt, project)
    criterion = project.manual_criteria.get()
    _staff(client, instructor)
    url = _score_url(_urls(course, project), attempt, criterion.stable_key)

    resp = client.put(
        url,
        data=json.dumps({"score": "8.00", "comment": "", "expected_revision": 0}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    first = ManualScore.objects.get(attempt=attempt, criterion_key=criterion.stable_key)
    assert first.graded_at is not None
    # Backdate the stamp, then regrade: the displayed timestamp must move.
    ManualScore.objects.filter(pk=first.pk).update(graded_at=first.graded_at - timedelta(days=1))
    resp = client.put(
        url,
        data=json.dumps({"score": "7.00", "comment": "", "expected_revision": 1}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    first.refresh_from_db()
    assert first.graded_at is not None
    assert first.graded_at > timezone.now() - timedelta(minutes=5)


def test_manual_score_validation(
    private_root: Path,
    client: Client,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    user, _e = learner
    attempt = _submit(project, user)
    criterion = project.manual_criteria.get()
    _staff(client, instructor)
    url = _score_url(_urls(course, project), attempt, criterion.stable_key)

    def put(payload: dict[str, Any]) -> Any:
        return client.put(url, data=json.dumps(payload), content_type="application/json")

    # Over max, negative, and >2dp are rejected; null score + comment ok.
    assert put({"score": "8.01", "comment": "", "expected_revision": 0}).status_code == 400
    assert put({"score": "-1", "comment": "", "expected_revision": 0}).status_code == 400
    assert put({"score": "1.234", "comment": "", "expected_revision": 0}).status_code == 400
    assert put({"score": "abc", "comment": "", "expected_revision": 0}).status_code == 400
    resp = put({"score": None, "comment": "seen, not scored", "expected_revision": 0})
    assert resp.status_code == 200
    assert resp.json()["score"] is None
    # A second write needs the current revision.
    resp = put({"score": "8.00", "comment": "", "expected_revision": 0})
    assert resp.status_code == 409
    resp = put({"score": "8.00", "comment": "", "expected_revision": 1})
    assert resp.status_code == 200


def test_manual_score_unknown_criterion_and_scope(
    private_root: Path,
    client: Client,
    course: Course,
    project: CodeProject,
    learner: Any,
    outsider: User,
    instructor: User,
    members: None,
) -> None:
    import uuid

    user, _e = learner
    attempt = _submit(project, user)
    _staff(client, instructor)
    urls = _urls(course, project)
    missing = uuid.uuid4()
    resp = client.put(
        _score_url(urls, attempt, missing),
        data=json.dumps({"score": "1.00", "comment": "", "expected_revision": 0}),
        content_type="application/json",
    )
    assert resp.status_code == 404
    # Non-member gets 404 on the whole surface.
    _staff(client, outsider)
    assert client.get(urls["scores"].format(attempt=attempt.pk)).status_code == 404
    # Learner (no CourseMember) also 404s on staff surfaces.
    _staff(client, user)
    assert client.get(urls["scores"].format(attempt=attempt.pk)).status_code == 404


def test_manual_score_scoped_to_published_version(
    private_root: Path,
    client: Client,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    """Scores validate against the graded version snapshot, not the draft.

    Draft edits after publish must not let staff exceed the published
    ``max_points`` or collect scores on criteria the published version
    does not contain (they would be invisible to totals).
    """
    user, _e = learner
    attempt = _submit(project, user)
    criterion = project.manual_criteria.get()
    _staff(client, instructor)
    url = _score_url(_urls(course, project), attempt, criterion.stable_key)

    # Raise the draft max above the published 8.00: the published bound holds.
    services.update_criterion(criterion=criterion, max_points=Decimal("10.00"), max_points_set=True)
    resp = client.put(
        url,
        data=json.dumps({"score": "9.00", "comment": "", "expected_revision": 0}),
        content_type="application/json",
    )
    assert resp.status_code == 400
    resp = client.put(
        url,
        data=json.dumps({"score": "8.00", "comment": "", "expected_revision": 0}),
        content_type="application/json",
    )
    assert resp.status_code == 200

    # A draft-only criterion (not in the published snapshot) cannot be scored.
    draft_only = services.create_criterion(
        project=project, name="draft only", max_points=Decimal("5.00")
    )
    resp = client.put(
        _score_url(_urls(course, project), attempt, draft_only.stable_key),
        data=json.dumps({"score": "5.00", "comment": "", "expected_revision": 0}),
        content_type="application/json",
    )
    assert resp.status_code == 404


@pytest.mark.django_db(transaction=True)
def test_concurrent_manual_score_upserts_one_conflicts(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two same-revision upserts on independent connections: one wins, one 409s."""
    # transaction=True fires on_commit for real; don't hit a broker.
    monkeypatch.setattr("apps.projects.submissions._publish_attempt_job", lambda job_id: None)
    user, _e = learner
    attempt = _submit(project, user)
    criterion = project.manual_criteria.get()
    barrier = threading.Barrier(2)
    outcomes: list[Any] = []
    errors: list[BaseException] = []

    def upsert() -> None:
        try:
            barrier.wait(timeout=10)
            row = results.upsert_manual_score(
                attempt=attempt,
                actor=instructor,
                criterion_key=criterion.stable_key,
                score=Decimal("8.00"),
                comment="",
                expected_revision=0,
            )
            outcomes.append(row.pk)
        except BaseException as exc:
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=upsert) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert len(outcomes) == 1
    assert len(errors) == 1 and isinstance(errors[0], ConflictError)
    assert ManualScore.objects.filter(attempt=attempt).count() == 1


def test_manual_score_missing_is_not_zero(
    private_root: Path,
    project: CodeProject,
    learner: Any,
    instructor: User,
) -> None:
    """Service-level: ungraded criterion keeps totals incomplete."""
    user, _e = learner
    attempt = _submit(project, user)
    _make_runs(attempt, project)
    doc = results.attempt_results_document(attempt)
    assert doc["totals"]["manual_total"] == "0.00"
    assert doc["totals"]["manual_complete"] is False
    assert doc["totals"]["complete"] is False
    # Score only criterion → complete (all tests have runs, all criteria scored).
    criterion = project.manual_criteria.get()
    results.upsert_manual_score(
        attempt=attempt,
        actor=instructor,
        criterion_key=criterion.stable_key,
        score=Decimal("2.00"),
        comment="",
        expected_revision=0,
    )
    doc = results.attempt_results_document(attempt)
    assert doc["totals"]["complete"] is True
    assert doc["totals"]["combined_total"] == "7.00"


# --- Source annotations ---


def _annotation_payload(**overrides: Any) -> dict[str, Any]:
    payload = {
        "file_path": "solution.py",
        "start_offset": 0,
        "end_offset": 3,
        "body": "nice",
    }
    payload.update(overrides)
    return payload


def test_annotation_create_edit_delete_and_audit(
    private_root: Path,
    client: Client,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    ta: User,
    members: None,
) -> None:
    user, _e = learner
    attempt = _submit(project, user)
    instructor.first_name = "Ivy"
    instructor.last_name = "Instructor"
    instructor.save()
    _staff(client, instructor)
    urls = _urls(course, project)
    list_url = urls["annotations"].format(attempt=attempt.pk)

    resp = client.post(
        list_url, data=json.dumps(_annotation_payload()), content_type="application/json"
    )
    assert resp.status_code == 201
    ann = resp.json()
    assert ann["file_path"] == "solution.py"
    assert ann["revision"] == 1
    assert ann["author_name"] == "Ivy Instructor"
    assert ann["author_email"] == instructor.email
    ann_url = urls["annotation"].format(attempt=attempt.pk, ann=ann["id"])
    hist_url = urls["annotation_history"].format(attempt=attempt.pk, ann=ann["id"])

    # Author edits body with CAS.
    resp = client.patch(
        ann_url,
        data=json.dumps({"body": "better", "expected_revision": 1}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["body"] == "better"
    assert resp.json()["revision"] == 2
    # Stale revision conflicts.
    resp = client.patch(
        ann_url,
        data=json.dumps({"body": "x", "expected_revision": 1}),
        content_type="application/json",
    )
    assert resp.status_code == 409

    # Non-author staff cannot edit or delete.
    _staff(client, ta)
    resp = client.patch(
        ann_url,
        data=json.dumps({"body": "hijack", "expected_revision": 2}),
        content_type="application/json",
    )
    assert resp.status_code == 403
    resp = client.delete(
        ann_url, data=json.dumps({"expected_revision": 2}), content_type="application/json"
    )
    assert resp.status_code == 403

    # Author deletes (soft) — row retained, audit records it.
    _staff(client, instructor)
    resp = client.delete(
        ann_url, data=json.dumps({"expected_revision": 2}), content_type="application/json"
    )
    assert resp.status_code == 200
    assert resp.json()["deleted"] is True
    ann_row = SourceAnnotation.objects.get(pk=ann["id"])
    assert ann_row.deleted_at is not None
    assert SourceAnnotationEntry.objects.filter(annotation=ann_row).count() == 3
    actions = [e.action for e in ann_row.entries.order_by("id")]
    assert actions == [
        SourceAnnotation.Action.CREATED,
        SourceAnnotation.Action.UPDATED,
        SourceAnnotation.Action.DELETED,
    ]
    history = client.get(hist_url)
    assert history.status_code == 200
    assert [e["action"] for e in history.json()] == ["created", "updated", "deleted"]
    # Staff list retains the soft-deleted row flagged as deleted.
    rows = client.get(list_url).json()
    assert len(rows) == 1 and rows[0]["deleted"] is True

    # Authors without a name expose a null name; clients fall back to email.
    _staff(client, ta)
    resp = client.post(
        list_url, data=json.dumps(_annotation_payload()), content_type="application/json"
    )
    assert resp.status_code == 201
    assert resp.json()["author_name"] is None
    assert resp.json()["author_email"] == ta.email


def test_annotation_range_and_file_validation(
    private_root: Path,
    client: Client,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    user, _e = learner
    attempt = _submit(project, user)
    text = SOURCE.decode()
    _staff(client, instructor)
    list_url = _urls(course, project)["annotations"].format(attempt=attempt.pk)

    def post(payload: dict[str, Any]) -> Any:
        return client.post(list_url, data=json.dumps(payload), content_type="application/json")

    assert post(_annotation_payload(start_offset=5, end_offset=2)).status_code == 400
    assert post(_annotation_payload(start_offset=0, end_offset=len(text) + 1)).status_code == 400
    assert post(_annotation_payload(file_path="missing.py")).status_code == 400
    assert post(_annotation_payload(file_path="../evil.py")).status_code == 400
    assert post(_annotation_payload(file_path="/abs.py")).status_code == 400
    assert post(_annotation_payload(body="")).status_code == 400
    # Boundary-valid range works.
    resp = post(_annotation_payload(start_offset=0, end_offset=len(text)))
    assert resp.status_code == 201


def test_annotations_zip_member_and_student_visibility(
    private_root: Path,
    client: Client,
    course: Course,
    project: CodeProject,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    user, _e = learner
    # ZIP submission with two files; annotate the second.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("main.py", b"print('hi')\n")
        zf.writestr("helper.py", b"def helper():\n    return 1\n")
    prepared = submissions.prepare_submission(
        project=project, filename="proj.zip", data=buf.getvalue()
    )
    attempt, _ = submissions.submit_attempt(user=user, project=project, prepared=prepared)
    _staff(client, instructor)
    urls = _urls(course, project)
    list_url = urls["annotations"].format(attempt=attempt.pk)
    resp = client.post(
        list_url,
        data=json.dumps(_annotation_payload(file_path="helper.py", start_offset=4, end_offset=10)),
        content_type="application/json",
    )
    assert resp.status_code == 201

    # Pre-release: learner 404. Post-release: sees it on own attempt.
    _staff(client, user)
    learner_urls = _learner_urls(course, project)
    ann_url = learner_urls["annotations"].format(attempt=attempt.pk)
    assert client.get(ann_url).status_code == 404
    results.release_project(project=project, actor=instructor)
    resp = client.get(ann_url)
    assert resp.status_code == 200
    rows = resp.json()
    assert len(rows) == 1
    assert rows[0]["file_path"] == "helper.py"
    assert rows[0]["body"] == "nice"
    assert "author_email" not in rows[0]
