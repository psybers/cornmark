"""Code-project regrade-request tests (Phase 19, ADR 0071).

Covers learner filing on visible-results attempts (own + group work),
the staff queue/detail/resolve endpoints, the pending →
upheld|adjusted|denied lifecycle with append-only events, one-open-
request enforcement, re-disputes after any resolution, instructor/TA last-grader
authority on criterion disputes, test disputes accepting only
``reexecute``/``denied`` (no manual override of automated scores),
superseded targets resolving against current
state, and anonymous-grading label safety.
"""

import json
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.jobs.models import Job
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.projects import results, services, submissions
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ManualScore,
    ProjectGroup,
    ProjectGroupMember,
    ProjectRegradeRequest,
    ProjectRegradeRequestEvent,
    ProjectTest,
    TestRun,
)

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
def other_ta(db: None) -> User:
    return User.objects.create_user(email="other-ta@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="outsider@example.com", password="pw")


@pytest.fixture
def members(course: Course, instructor: User, ta: User, other_ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    CourseMember.objects.create(course=course, user=other_ta, role=CourseMember.Role.TA)


def _make_enrollment(course: Course, provider_id: str, name: str) -> tuple[User, Enrollment]:
    connection_obj = LmsConnection.objects.create(
        owner=User.objects.create_user(email=f"conn-{provider_id}@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://learner.fake.invalid",
    )
    student = Student.objects.create(
        connection=connection_obj, provider_user_id=provider_id, name=name
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email=f"{provider_id}@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name=name)
    return user, enrollment


@pytest.fixture
def learner(db: None, course: Course) -> tuple[User, Enrollment]:
    return _make_enrollment(course, "s1", "Learner")


@pytest.fixture
def project(course: Course, assignment: Assignment) -> CodeProject:
    """Published project: one visible unit test, one hidden function
    test, one visible function test, one manual criterion."""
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
    for name, status_, score in (
        ("visible unit", TestRun.Status.PASSED, Decimal("5.00")),
        ("hidden func", TestRun.Status.FAILED, Decimal("0.00")),
        ("visible func", TestRun.Status.FAILED, Decimal("0.00")),
    ):
        TestRun.objects.create(
            **common,
            test_ref=str(tests[name].id),
            name=name,
            kind="function" if "func" in name else "unit_test",
            points=Decimal("5.00") if name == "visible unit" else Decimal("4.00"),
            status=status_,
            score=score,
            details={},
        )
    CodeAttempt.objects.filter(pk=attempt.pk).update(
        state=CodeAttempt.State.COMPLETED, finished_at=timezone.now()
    )
    attempt.refresh_from_db()


@pytest.fixture
def attempt(
    private_root: Path, project: CodeProject, learner: tuple[User, Enrollment]
) -> CodeAttempt:
    user, _enrollment = learner
    attempt = _submit(project, user)
    _make_runs(attempt, project)
    return attempt


@pytest.fixture
def released(project: CodeProject, instructor: User) -> None:
    results.release_project(project=project, actor=instructor)


@pytest.fixture
def criterion_key(project: CodeProject) -> uuid.UUID:
    return project.manual_criteria.get().stable_key


def _test_ref(project: CodeProject, name: str = "visible func") -> str:
    return str(project.tests.get(name=name).id)


def _staff_urls(course: Course, project: CodeProject) -> dict[str, str]:
    base = f"{BASE.format(course=course.pk)}/{project.pk}/regrade-requests"
    return {
        "queue": f"{base}/",
        "detail": f"{base}/{{request}}/",
        "resolve": f"{base}/{{request}}/resolve/",
    }


def _learner_url(course: Course, project: CodeProject, attempt_id: int) -> str:
    return (
        f"{LEARNER_BASE.format(course=course.pk)}/{project.pk}"
        f"/submissions/{attempt_id}/regrade-requests/"
    )


def _file(
    client: Client,
    course: Course,
    project: CodeProject,
    attempt_id: int,
    target_kind: str,
    target_ref: Any,
    reason: str = "I think this was marked wrong",
) -> Any:
    return client.post(
        _learner_url(course, project, attempt_id),
        data=json.dumps(
            {"target_kind": target_kind, "target_ref": str(target_ref), "reason": reason}
        ),
        content_type="application/json",
    )


def _resolve(
    client: Client,
    course: Course,
    project: CodeProject,
    request_id: int,
    **payload: Any,
) -> Any:
    return client.post(
        _staff_urls(course, project)["resolve"].format(request=request_id),
        data=json.dumps(payload),
        content_type="application/json",
    )


# --- Learner filing ---


@pytest.mark.django_db
def test_file_requires_release_and_learner_scope(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    members: None,
) -> None:
    user, _ = learner
    client.force_login(user)
    # Pre-release: the results surface 404s, so disputes do too.
    assert _file(client, course, project, attempt.pk, "test", _test_ref(project)).status_code == 404

    results.release_project(project=project, actor=instructor)
    # Outsider learner (no enrollment link) → 404.
    outsider_user = User.objects.create_user(email="noaccess@example.com", password="pw")
    client.force_login(outsider_user)
    assert _file(client, course, project, attempt.pk, "test", _test_ref(project)).status_code == 404

    client.force_login(user)
    resp = _file(client, course, project, attempt.pk, "test", _test_ref(project))
    assert resp.status_code == 201, resp.content
    doc = resp.json()
    assert doc["status"] == "pending"
    assert ProjectRegradeRequest.objects.get(pk=doc["id"]).version_id == attempt.project_version_id


@pytest.mark.django_db
def test_file_enforces_regrade_window(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    released: None,
    members: None,
) -> None:
    release = results.release_for(project)
    assert release is not None
    release.released_at = timezone.now() - timedelta(days=5)
    release.save(update_fields=["released_at"])
    course.regrade_request_window_days = 4
    course.save(update_fields=["regrade_request_window_days"])

    user, _ = learner
    client.force_login(user)
    response = _file(client, course, project, attempt.pk, "test", _test_ref(project))
    assert response.status_code == 400
    assert "window" in response.json()["detail"].lower()


@pytest.mark.django_db
def test_file_rejects_invalid_targets(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    members: None,
) -> None:
    user, enrollment = learner
    client.force_login(user)
    # Unknown kind / missing ref / empty reason.
    assert _file(client, course, project, attempt.pk, "bogus", "1").status_code == 400
    assert _file(client, course, project, attempt.pk, "test", "").status_code == 400
    assert (
        _file(
            client, course, project, attempt.pk, "test", _test_ref(project), reason=" "
        ).status_code
        == 400
    )
    # Test ref not in the graded snapshot.
    assert _file(client, course, project, attempt.pk, "test", "999999").status_code == 400
    # Criterion key not in the snapshot.
    assert (
        _file(
            client, course, project, attempt.pk, "criterion", "00000000-0000-0000-0000-000000000000"
        ).status_code
        == 400
    )
    # A test in the snapshot but with no run on this attempt/version.
    # (All three fixture tests have runs; a bogus-but-valid snapshot id
    # is covered above — here verify a *pending* attempt cannot be disputed.
    # Learner intake is closed post-release, so the pending attempt uses
    # the audited staff-correction path.)
    prepared = submissions.prepare_submission(project=project, filename="pending.py", data=SOURCE)
    pending, created = submissions.submit_attempt(
        user=instructor,
        project=project,
        prepared=prepared,
        enrollment=enrollment,
        staff_override=True,
    )
    assert created
    assert _file(client, course, project, pending.pk, "test", _test_ref(project)).status_code == 400


@pytest.mark.django_db
def test_file_criterion_and_hidden_test_targets(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    released: None,
    criterion_key: uuid.UUID,
    members: None,
) -> None:
    """Hidden tests are disputable by their opaque ref; the learner doc
    exposes only the positional label, never the real name."""
    user, _ = learner
    client.force_login(user)
    hidden_ref = _test_ref(project, "hidden func")
    resp = _file(client, course, project, attempt.pk, "test", hidden_ref)
    assert resp.status_code == 201, resp.content
    resp = _file(client, course, project, attempt.pk, "criterion", criterion_key)
    assert resp.status_code == 201, resp.content

    doc = client.get(
        f"{LEARNER_BASE.format(course=course.pk)}/{project.pk}/submissions/{attempt.pk}/results/"
    ).json()
    hidden_entry = next(t for t in doc["tests"] if t["id"] == hidden_ref)
    assert hidden_entry["name"] == "Hidden 1"
    assert hidden_entry["regrade_requests"][0]["status"] == "pending"
    assert hidden_entry["regrade_requests"][0]["reason"] == "I think this was marked wrong"
    criterion_entry = next(m for m in doc["manual"] if m["stable_key"] == str(criterion_key))
    assert criterion_entry["regrade_requests"][0]["status"] == "pending"
    # Undisputed items carry an empty history.
    other = next(t for t in doc["tests"] if t["id"] != hidden_ref)
    assert other["regrade_requests"] == []


@pytest.mark.django_db
def test_one_open_request_and_redispute_chain(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    members: None,
) -> None:
    user, _ = learner
    client.force_login(user)
    first = _file(client, course, project, attempt.pk, "test", _test_ref(project)).json()["id"]
    # Second open request on the same item → 409.
    assert _file(client, course, project, attempt.pk, "test", _test_ref(project)).status_code == 409

    client.force_login(instructor)
    # Test disputes accept only ``reexecute``/``denied`` — automated
    # outcomes have no manual override.
    assert _resolve(client, course, project, first, outcome="upheld", note="x").status_code == 400
    assert _resolve(client, course, project, first, outcome="adjusted", note="x").status_code == 400
    assert (
        _resolve(
            client, course, project, first, outcome="denied", note="Not a grading error."
        ).status_code
        == 200
    )

    # Denied → re-dispute allowed, linked to the prior request.
    client.force_login(user)
    second = _file(
        client, course, project, attempt.pk, "test", _test_ref(project), reason="Reconsider"
    ).json()["id"]
    row = ProjectRegradeRequest.objects.get(pk=second)
    assert row.previous_id == first
    assert row.status == "pending"

    client.force_login(instructor)
    assert (
        _resolve(client, course, project, second, outcome="denied", note="Still no.").status_code
        == 200
    )
    # A third dispute links to the newest denied request.
    client.force_login(user)
    third = _file(client, course, project, attempt.pk, "test", _test_ref(project)).json()["id"]
    assert ProjectRegradeRequest.objects.get(pk=third).previous_id == second


@pytest.mark.django_db
def test_criterion_ref_is_canonicalized(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    released: None,
    criterion_key: uuid.UUID,
    members: None,
) -> None:
    """Non-canonical UUID spellings must hit the same one-open-request
    invariant — the stored ref is always the canonical lowercase form."""
    user, _ = learner
    client.force_login(user)
    resp = _file(client, course, project, attempt.pk, "criterion", str(criterion_key).upper())
    assert resp.status_code == 201, resp.content
    row = ProjectRegradeRequest.objects.get(pk=resp.json()["id"])
    assert row.target_ref == str(criterion_key)
    # A differently-spelled spelling of the same key → 409, not a second
    # pending request on a parallel chain.
    braced = "{" + str(criterion_key) + "}"
    assert _file(client, course, project, attempt.pk, "criterion", braced).status_code == 409
    assert (
        ProjectRegradeRequest.objects.filter(
            attempt=attempt, target_kind="criterion", status="pending"
        ).count()
        == 1
    )
    # The learner doc shows the summary via the canonical key.
    doc = client.get(
        f"{LEARNER_BASE.format(course=course.pk)}/{project.pk}/submissions/{attempt.pk}/results/"
    ).json()
    entry = next(m for m in doc["manual"] if m["stable_key"] == str(criterion_key))
    assert entry["regrade_requests"][0]["status"] == "pending"


@pytest.mark.django_db
def test_upheld_item_can_be_redisputed(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    criterion_key: uuid.UUID,
    members: None,
) -> None:
    user, _ = learner
    client.force_login(user)
    request_id = _file(client, course, project, attempt.pk, "criterion", criterion_key).json()["id"]

    client.force_login(instructor)
    # Grade the criterion first so ``upheld`` has a score to stand behind.
    score = results.upsert_manual_score(
        attempt=attempt,
        actor=instructor,
        criterion_key=criterion_key,
        score=Decimal("4.00"),
        comment="",
        expected_revision=0,
    )
    assert (
        _resolve(
            client,
            course,
            project,
            request_id,
            outcome="upheld",
            note="The score stands.",
        ).status_code
        == 200
    )
    client.force_login(user)
    # UX-13: an upheld resolution carries no score delta in the learner summary.
    results_doc = client.get(
        f"{LEARNER_BASE.format(course=course.pk)}/{project.pk}/submissions/{attempt.pk}/results/"
    ).json()
    entry = next(m for m in results_doc["manual"] if m["stable_key"] == str(criterion_key))
    upheld = entry["regrade_requests"][-1]
    assert upheld["status"] == "upheld"
    assert upheld["score_before"] is None
    assert upheld["score_after"] is None

    second = _file(client, course, project, attempt.pk, "criterion", criterion_key)
    assert second.status_code == 201
    assert ProjectRegradeRequest.objects.get(pk=second.json()["id"]).previous_id == request_id
    assert score.revision == 1


# --- Staff queue / documents ---


@pytest.mark.django_db
def test_queue_requires_membership_and_lists_requests(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    outsider: User,
    released: None,
    members: None,
) -> None:
    user, _ = learner
    client.force_login(user)
    # File on the *hidden* test: staff documents show the real name —
    # staff surfaces are not visibility-filtered (ADR 0046/0071).
    request_id = _file(
        client, course, project, attempt.pk, "test", _test_ref(project, "hidden func")
    ).json()["id"]

    client.force_login(outsider)
    urls = _staff_urls(course, project)
    assert client.get(urls["queue"]).status_code == 404
    assert client.get(urls["detail"].format(request=request_id)).status_code == 404

    client.force_login(instructor)
    rows = client.get(urls["queue"]).json()
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == request_id
    assert row["status"] == "pending"
    assert row["target_kind"] == "test"
    assert row["student_label"] == "Learner"
    assert row["attempt"]["id"] == attempt.pk
    # Staff see the real (hidden) test name — staff documents are not
    # visibility-filtered.
    assert row["target_label"] == "hidden func"

    detail = client.get(urls["detail"].format(request=request_id)).json()
    assert detail["target"]["run"]["id"] is not None
    assert detail["target"]["superseded"] is False
    assert [e["kind"] for e in detail["events"]] == ["filed"]

    # Status filter.
    assert client.get(urls["queue"] + "?status=adjusted").json() == []
    assert len(client.get(urls["queue"] + "?status=pending").json()) == 1
    assert client.get(urls["queue"] + "?status=bogus").status_code == 400


@pytest.mark.django_db
def test_staff_labels_use_display_name_under_anonymous_grading(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    members: None,
) -> None:
    """Anonymous grading (ADR 0065/0066): staff docs show the anon id,
    never the learner's login email."""
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])
    _user, enrollment = learner
    client.force_login(_user)
    _file(client, course, project, attempt.pk, "test", _test_ref(project))

    client.force_login(instructor)
    rows = client.get(_staff_urls(course, project)["queue"]).json()
    assert rows[0]["student_label"] == enrollment.display_name
    assert "@example.com" not in rows[0]["student_label"]


# --- Criterion resolution ---


@pytest.mark.django_db
def test_instructor_adjusted_criterion_resolution_flows_through_upsert(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    criterion_key: uuid.UUID,
    members: None,
) -> None:
    user, _ = learner
    # Pre-grade the criterion so adjusted has a before/after.
    results.upsert_manual_score(
        attempt=attempt,
        actor=instructor,
        criterion_key=criterion_key,
        score=Decimal("2.00"),
        comment="ok",
        expected_revision=0,
    )
    score = ManualScore.objects.get(attempt=attempt, criterion_key=criterion_key)
    project.refresh_from_db()
    revision_before = project.results_revision

    client.force_login(user)
    request_id = _file(client, course, project, attempt.pk, "criterion", criterion_key).json()["id"]

    client.force_login(instructor)
    response = _resolve(
        client,
        course,
        project,
        request_id,
        outcome="adjusted",
        note="Fair point — revised.",
        expected_revision=score.revision,
        score="6.00",
    )
    assert response.status_code == 200, response.content
    doc = response.json()
    assert doc["status"] == "adjusted"

    score.refresh_from_db()
    assert score.score == Decimal("6.00")
    assert score.comment == "ok"  # omitted comment preserves the stored one
    assert score.last_grader_id == instructor.pk
    # The audited upsert path bumped results_revision exactly once.
    project.refresh_from_db()
    assert project.results_revision == revision_before + 1
    resolved = ProjectRegradeRequestEvent.objects.get(request_id=request_id, kind="resolved")
    assert resolved.payload["score_before"] == "2.00"
    assert resolved.payload["score_after"] == "6.00"

    # The learner sees the new score and the resolution note.
    client.force_login(user)
    results_doc = client.get(
        f"{LEARNER_BASE.format(course=course.pk)}/{project.pk}/submissions/{attempt.pk}/results/"
    ).json()
    entry = next(m for m in results_doc["manual"] if m["stable_key"] == str(criterion_key))
    assert entry["score"] == "6.00"
    assert entry["regrade_requests"][-1]["status"] == "adjusted"
    assert entry["regrade_requests"][-1]["resolution_note"] == "Fair point — revised."
    # UX-13: the learner summary exposes the before/after delta recorded
    # on the resolving event.
    assert entry["regrade_requests"][-1]["score_before"] == "2.00"
    assert entry["regrade_requests"][-1]["score_after"] == "6.00"


@pytest.mark.django_db
def test_adjusted_resolution_clearing_score_exposes_null_after(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    criterion_key: uuid.UUID,
    members: None,
) -> None:
    """UX-13: an adjusted resolution that clears the score back to
    ungraded records ``score_after`` null; the learner summary exposes
    exactly that (before set, after null)."""
    user, _ = learner
    results.upsert_manual_score(
        attempt=attempt,
        actor=instructor,
        criterion_key=criterion_key,
        score=Decimal("2.00"),
        comment="",
        expected_revision=0,
    )
    score = ManualScore.objects.get(attempt=attempt, criterion_key=criterion_key)

    client.force_login(user)
    request_id = _file(client, course, project, attempt.pk, "criterion", criterion_key).json()["id"]

    client.force_login(instructor)
    response = _resolve(
        client,
        course,
        project,
        request_id,
        outcome="adjusted",
        note="Should not have been graded.",
        expected_revision=score.revision,
        score=None,
    )
    assert response.status_code == 200, response.content
    resolved = ProjectRegradeRequestEvent.objects.get(request_id=request_id, kind="resolved")
    assert resolved.payload["score_before"] == "2.00"
    assert resolved.payload["score_after"] is None

    client.force_login(user)
    results_doc = client.get(
        f"{LEARNER_BASE.format(course=course.pk)}/{project.pk}/submissions/{attempt.pk}/results/"
    ).json()
    entry = next(m for m in results_doc["manual"] if m["stable_key"] == str(criterion_key))
    summary = entry["regrade_requests"][-1]
    assert summary["status"] == "adjusted"
    assert summary["score_before"] == "2.00"
    assert summary["score_after"] is None


@pytest.mark.django_db
def test_adjusted_requires_cas_and_rejects_stale(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    criterion_key: uuid.UUID,
    members: None,
) -> None:
    user, _ = learner
    client.force_login(user)
    request_id = _file(client, course, project, attempt.pk, "criterion", criterion_key).json()["id"]

    client.force_login(instructor)
    # Missing CAS token / missing score.
    assert (
        _resolve(client, course, project, request_id, outcome="adjusted", note="x").status_code
        == 400
    )
    assert (
        _resolve(
            client, course, project, request_id, outcome="adjusted", note="x", expected_revision=0
        ).status_code
        == 400
    )
    # Stale revision → 409, request stays pending.
    results.upsert_manual_score(
        attempt=attempt,
        actor=instructor,
        criterion_key=criterion_key,
        score=Decimal("3.00"),
        comment="",
        expected_revision=0,
    )
    score = ManualScore.objects.get(attempt=attempt, criterion_key=criterion_key)
    stale = _resolve(
        client,
        course,
        project,
        request_id,
        outcome="adjusted",
        note="x",
        expected_revision=score.revision + 5,
        score="5.00",
    )
    assert stale.status_code == 409
    assert ProjectRegradeRequest.objects.get(pk=request_id).status == "pending"


@pytest.mark.django_db
def test_resolve_requires_note_and_rejects_double_resolution(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    members: None,
) -> None:
    user, _ = learner
    client.force_login(user)
    request_id = _file(client, course, project, attempt.pk, "test", _test_ref(project)).json()["id"]

    client.force_login(instructor)
    assert (
        _resolve(client, course, project, request_id, outcome="denied", note=" ").status_code == 400
    )
    assert (
        _resolve(client, course, project, request_id, outcome="denied", note="ok").status_code
        == 200
    )
    # Retried resolve with a malformed payload still reports 409.
    assert (
        _resolve(client, course, project, request_id, outcome="adjusted", note="x").status_code
        == 409
    )


# --- TA authority ---


@pytest.mark.django_db
def test_ta_criterion_resolution_requires_last_grader(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    ta: User,
    other_ta: User,
    released: None,
    criterion_key: uuid.UUID,
    members: None,
) -> None:
    user, _ = learner
    # The TA last-graded the criterion.
    results.upsert_manual_score(
        attempt=attempt,
        actor=ta,
        criterion_key=criterion_key,
        score=Decimal("5.00"),
        comment="",
        expected_revision=0,
    )
    score = ManualScore.objects.get(attempt=attempt, criterion_key=criterion_key)

    client.force_login(user)
    request_id = _file(client, course, project, attempt.pk, "criterion", criterion_key).json()["id"]

    # The other TA did not last-grade it → 403.
    client.force_login(other_ta)
    assert (
        _resolve(
            client,
            course,
            project,
            request_id,
            outcome="adjusted",
            note="x",
            expected_revision=score.revision,
            score="6.00",
        ).status_code
        == 403
    )
    # The last grader may adjust it.
    client.force_login(ta)
    assert (
        _resolve(
            client,
            course,
            project,
            request_id,
            outcome="adjusted",
            note="Adjusted.",
            expected_revision=score.revision,
            score="7.00",
        ).status_code
        == 200
    )


@pytest.mark.django_db
def test_ta_denied_criterion_resolution_without_last_grader(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    ta: User,
    released: None,
    criterion_key: uuid.UUID,
    members: None,
) -> None:
    """No ManualScore row (or a null last_grader) → instructor-only."""
    user, _ = learner
    client.force_login(user)
    request_id = _file(client, course, project, attempt.pk, "criterion", criterion_key).json()["id"]

    client.force_login(ta)
    assert (
        _resolve(client, course, project, request_id, outcome="denied", note="no").status_code
        == 403
    )
    # A score written outside the audited path has no last_grader.
    ManualScore.objects.create(
        attempt=attempt,
        criterion_key=criterion_key,
        criterion_name="style",
        max_points=Decimal("8.00"),
        score=Decimal("4.00"),
    )
    assert (
        _resolve(client, course, project, request_id, outcome="denied", note="no").status_code
        == 403
    )
    client.force_login(instructor)
    assert (
        _resolve(client, course, project, request_id, outcome="upheld", note="ok").status_code
        == 200
    )


@pytest.mark.django_db
def test_ta_may_deny_test_dispute(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    ta: User,
    released: None,
    members: None,
) -> None:
    """Test outcomes have no human grader — any course staff may deny."""
    user, _ = learner
    client.force_login(user)
    request_id = _file(client, course, project, attempt.pk, "test", _test_ref(project)).json()["id"]
    client.force_login(ta)
    assert (
        _resolve(
            client, course, project, request_id, outcome="denied", note="Not a bug."
        ).status_code
        == 200
    )


# --- Superseded targets / groups / misc ---


@pytest.mark.django_db
def test_superseded_target_resolves_against_current_version(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    criterion_key: uuid.UUID,
    members: None,
) -> None:
    """Republish moves the results version; the request stays open and
    an ``adjusted`` resolution applies to the criterion under the new
    version's snapshot (stable_key carries across versions)."""
    user, _ = learner
    client.force_login(user)
    request_id = _file(client, course, project, attempt.pk, "criterion", criterion_key).json()["id"]

    # Republish (same config → new version row) — the attempt's results
    # version becomes the new active version.
    services.publish_project(project=project, actor=instructor)
    project.refresh_from_db()

    client.force_login(instructor)
    detail = client.get(_staff_urls(course, project)["detail"].format(request=request_id)).json()
    assert detail["target"]["superseded"] is True

    response = _resolve(
        client,
        course,
        project,
        request_id,
        outcome="adjusted",
        note="Applied.",
        expected_revision=0,
        score="8.00",
    )
    assert response.status_code == 200, response.content
    score = ManualScore.objects.get(attempt=attempt, criterion_key=criterion_key)
    assert score.score == Decimal("8.00")


@pytest.mark.django_db
def test_group_member_can_file_on_shared_attempt(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    released: None,
    members: None,
) -> None:
    """ADR 0064/0066: any current group member may dispute the shared
    attempt; the queue shows group context."""
    project.group_submissions = True
    project.group_max_size = 3
    project.save(update_fields=["group_submissions", "group_max_size"])

    owner_user, owner_enrollment = learner
    mate_user, mate_enrollment = _make_enrollment(course, "s2", "Mate")
    group = ProjectGroup.objects.create(project=project, created_by=owner_user)
    ProjectGroupMember.objects.create(group=group, project=project, enrollment=owner_enrollment)
    ProjectGroupMember.objects.create(group=group, project=project, enrollment=mate_enrollment)
    attempt.group = group
    attempt.save(update_fields=["group"])

    # A non-member learner still cannot see the attempt.
    stranger_user, _ = _make_enrollment(course, "s3", "Stranger")
    client.force_login(stranger_user)
    assert _file(client, course, project, attempt.pk, "test", _test_ref(project)).status_code == 404

    # A current member files on the shared attempt.
    client.force_login(mate_user)
    resp = _file(client, course, project, attempt.pk, "test", _test_ref(project))
    assert resp.status_code == 201, resp.content
    request_id = resp.json()["id"]
    row = ProjectRegradeRequest.objects.get(pk=request_id)
    assert row.enrollment_id == mate_enrollment.pk
    assert row.attempt_id == attempt.pk

    # Staff queue shows the group roster.
    instructor = User.objects.get(email="instructor@example.com")
    client.force_login(instructor)
    detail = client.get(_staff_urls(course, project)["detail"].format(request=request_id)).json()
    member_names = {m["name"] for m in detail["group"]["members"]}
    assert {"Learner", "Mate"} <= member_names


@pytest.mark.django_db
def test_filing_does_not_mutate_results_state(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    released: None,
    members: None,
) -> None:
    """Filing never bumps ``results_revision`` — review approval and
    export eligibility are untouched (ADR 0071)."""
    user, _ = learner
    project.refresh_from_db()
    before = project.results_revision
    client.force_login(user)
    assert _file(client, course, project, attempt.pk, "test", _test_ref(project)).status_code == 201
    project.refresh_from_db()
    assert project.results_revision == before


# --- P19-03: forced re-execution for test disputes ---


def _rerun_response(version: Any, outcomes: dict[str, str] | None = None) -> dict[str, Any]:
    """Runner response keyed on the version snapshot's test ids.

    ``outcomes`` maps test_ref → runner status (default ``passed``).
    """
    outcomes = outcomes or {}
    tests = []
    for spec in version.snapshot.get("tests") or []:
        ref = str(spec["id"])
        status_ = outcomes.get(ref, "passed")
        tests.append(
            {
                "id": ref,
                "kind": spec.get("kind"),
                "status": status_,
                "exit_code": 0 if status_ == "passed" else 1,
                "stdout": "ok" if status_ == "passed" else "boom",
                "stderr": "",
            }
        )
    return {
        "request_id": "x",
        "status": "ok",
        "resolved_requirements": "",
        "tests": tests,
        "timing": {},
    }


def _reexecute(
    client: Client,
    course: Course,
    project: CodeProject,
    request_id: int,
    note: str = "Re-run please",
) -> Any:
    return _resolve(client, course, project, request_id, outcome="reexecute", note=note)


def _run_rerun_job() -> None:
    from apps.jobs.tasks import _run_job_body

    job = Job.objects.filter(kind="projects.test_rerun").order_by("-id").first()
    assert job is not None
    assert _run_job_body(job.pk) is True


@pytest.mark.django_db
def test_reexecute_enqueues_forced_rerun_and_stays_pending(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    members: None,
) -> None:
    user, _ = learner
    client.force_login(user)
    request_id = _file(client, course, project, attempt.pk, "test", _test_ref(project)).json()["id"]

    client.force_login(instructor)
    resp = _reexecute(client, course, project, request_id)
    assert resp.status_code == 200, resp.content
    doc = resp.json()
    assert doc["status"] == "pending"
    assert doc["rerun_item_status"] == "pending"

    row = ProjectRegradeRequest.objects.get(pk=request_id)
    assert row.status == "pending"
    assert row.rerun_item_id is not None
    rerun_event = row.events.get(kind="rerun")
    payload = rerun_event.payload
    assert payload["note"] == "Re-run please"
    assert payload["actor_id"] == instructor.pk
    assert payload["target_ref"] == _test_ref(project)
    # Prior outcomes for every test under the version are preserved.
    prior = {r["test_ref"]: r for r in payload["prior_runs"]}
    assert set(prior) == {
        _test_ref(project, "visible unit"),
        _test_ref(project, "hidden func"),
        _test_ref(project),
    }
    assert prior[_test_ref(project)]["score"] == "0.00"
    assert prior[_test_ref(project, "visible unit")]["score"] == "5.00"

    job = Job.objects.get(course=course, kind="projects.test_rerun")
    item = job.items.get()
    assert item.key == f"testrerun:{request_id}:{rerun_event.pk}"
    assert job.requested_by_id == instructor.pk

    # A second trigger while the item is live → 409.
    assert _reexecute(client, course, project, request_id).status_code == 409


@pytest.mark.django_db
def test_reexecute_rejects_criterion_target(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    criterion_key: uuid.UUID,
    members: None,
) -> None:
    user, _ = learner
    client.force_login(user)
    request_id = _file(client, course, project, attempt.pk, "criterion", criterion_key).json()["id"]
    client.force_login(instructor)
    assert _reexecute(client, course, project, request_id).status_code == 400
    assert not Job.objects.filter(kind="projects.test_rerun").exists()


@pytest.mark.django_db
def test_rerun_item_adjusts_disputed_score_and_audits_incidental_changes(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    members: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _ = learner
    client.force_login(user)
    disputed_ref = _test_ref(project)  # "visible func" — failed, score 0
    request_id = _file(client, course, project, attempt.pk, "test", disputed_ref).json()["id"]
    client.force_login(instructor)
    assert (
        _reexecute(client, course, project, request_id, note="Please re-check.").status_code == 200
    )

    project.refresh_from_db()
    version = project.active_version
    revision_before = project.results_revision
    # Everything passes now — the disputed test AND the previously
    # failed hidden func (incidental nondeterministic change).
    monkeypatch.setattr(
        "apps.projects.test_rerun.RunnerClient.run",
        lambda self, payload: _rerun_response(version),
    )
    _run_rerun_job()

    row = ProjectRegradeRequest.objects.get(pk=request_id)
    assert row.status == "adjusted"
    assert row.resolution_note == "Please re-check."
    assert row.resolved_by_id == instructor.pk
    assert row.resolved_at is not None
    resolved = row.events.get(kind="resolved")
    assert resolved.payload["outcome"] == "adjusted"
    assert resolved.payload["source"] == "rerun"
    assert resolved.payload["prior_score"] == "0.00"
    assert resolved.payload["new_score"] == "3.00"

    # Same-version rows updated in place (no new TestRun rows), the
    # incidental hidden-func change persisted too, attempt untouched.
    version_runs = TestRun.objects.filter(attempt=attempt, project_version=version)
    assert version_runs.count() == 3
    assert version_runs.get(test_ref=disputed_ref).score == Decimal("3.00")
    assert version_runs.get(test_ref=_test_ref(project, "hidden func")).score == Decimal("4.00")
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.COMPLETED
    project.refresh_from_db()
    assert project.results_revision > revision_before

    # UX-13: rerun-settled events record ``prior_score``/``new_score``
    # rather than the staff-resolution keys; the learner summary still
    # exposes the delta through the canonical score_before/score_after.
    client.force_login(user)
    results_doc = client.get(
        f"{LEARNER_BASE.format(course=course.pk)}/{project.pk}/submissions/{attempt.pk}/results/"
    ).json()
    test_entry = next(t for t in results_doc["tests"] if t["id"] == disputed_ref)
    summary = test_entry["regrade_requests"][-1]
    assert summary["status"] == "adjusted"
    assert summary["score_before"] == "0.00"
    assert summary["score_after"] == "3.00"


@pytest.mark.django_db
def test_rerun_item_upheld_when_score_identical(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    members: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _ = learner
    client.force_login(user)
    disputed_ref = _test_ref(project)
    request_id = _file(client, course, project, attempt.pk, "test", disputed_ref).json()["id"]
    client.force_login(instructor)
    assert _reexecute(client, course, project, request_id, note="Runner check.").status_code == 200

    project.refresh_from_db()
    version = project.active_version
    # Re-run reproduces the same failures → identical disputed score.
    outcomes = {disputed_ref: "failed", _test_ref(project, "hidden func"): "failed"}
    monkeypatch.setattr(
        "apps.projects.test_rerun.RunnerClient.run",
        lambda self, payload: _rerun_response(version, outcomes),
    )
    _run_rerun_job()

    row = ProjectRegradeRequest.objects.get(pk=request_id)
    assert row.status == "upheld"
    assert row.resolution_note == "Runner check."
    resolved = row.events.get(kind="resolved")
    assert resolved.payload["outcome"] == "upheld"
    assert resolved.payload["prior_score"] == resolved.payload["new_score"] == "0.00"


@pytest.mark.django_db
def test_rerun_item_redelivery_is_idempotent(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    members: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _ = learner
    client.force_login(user)
    request_id = _file(client, course, project, attempt.pk, "test", _test_ref(project)).json()["id"]
    client.force_login(instructor)
    assert _reexecute(client, course, project, request_id).status_code == 200

    project.refresh_from_db()
    version = project.active_version
    calls = {"n": 0}

    def fake_run(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        calls["n"] += 1
        return _rerun_response(version)

    monkeypatch.setattr("apps.projects.test_rerun.RunnerClient.run", fake_run)
    _run_rerun_job()
    assert calls["n"] == 1
    # Redeliver the same item: the request is resolved → no runner call.
    from apps.projects import test_rerun

    job = Job.objects.get(kind="projects.test_rerun")
    item = job.items.get()
    test_rerun.run_test_rerun_item(item, job)
    assert calls["n"] == 1
    assert ProjectRegradeRequest.objects.get(pk=request_id).status == "adjusted"


@pytest.mark.django_db
def test_rerun_item_failure_keeps_pending_and_allows_retrigger(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    members: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _ = learner
    client.force_login(user)
    request_id = _file(client, course, project, attempt.pk, "test", _test_ref(project)).json()["id"]
    client.force_login(instructor)
    assert _reexecute(client, course, project, request_id).status_code == 200

    def boom(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "request_id": "x",
            "status": "error",
            "error": {"message": "runner exploded"},
            "tests": [],
        }

    monkeypatch.setattr("apps.projects.test_rerun.RunnerClient.run", boom)
    _run_rerun_job()

    row = ProjectRegradeRequest.objects.get(pk=request_id)
    assert row.status == "pending"
    assert row.rerun_item is not None and row.rerun_item.status == "failed"
    # Prior TestRuns untouched by the failed run.
    assert TestRun.objects.get(attempt=attempt, test_ref=_test_ref(project)).score == Decimal(
        "0.00"
    )

    # Re-trigger after the terminal failure → new event + new item.
    project.refresh_from_db()
    version = project.active_version
    old_item_id = row.rerun_item_id
    monkeypatch.setattr(
        "apps.projects.test_rerun.RunnerClient.run",
        lambda self, payload: _rerun_response(version),
    )
    assert _reexecute(client, course, project, request_id, note="Retry it.").status_code == 200
    row.refresh_from_db()
    assert row.events.filter(kind="rerun").count() == 2
    assert row.rerun_item is not None and row.rerun_item.status == "pending"
    assert row.rerun_item_id != old_item_id
    _run_rerun_job()
    row.refresh_from_db()
    assert row.status == "adjusted"
    assert row.resolution_note == "Retry it."


@pytest.mark.django_db
def test_reexecute_rejects_superseded_target(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    members: None,
) -> None:
    """A republish that drops the disputed test leaves the request open;
    re-execution is rejected so staff deny it as moot."""
    user, _ = learner
    client.force_login(user)
    disputed = project.tests.get(name="visible func")
    request_id = _file(client, course, project, attempt.pk, "test", str(disputed.id)).json()["id"]

    services.delete_test(test=disputed)
    # Keep the published total at the Canvas maximum (20) after the
    # 3-point test is removed.
    services.update_criterion(
        criterion=project.manual_criteria.get(name="style"),
        max_points=Decimal("11.00"),
        max_points_set=True,
    )
    publisher = User.objects.create_user(email="pub2@example.com", password="pw")
    services.publish_project(project=project, actor=publisher)
    project.refresh_from_db()

    client.force_login(instructor)
    assert _reexecute(client, course, project, request_id).status_code == 409
    row = ProjectRegradeRequest.objects.get(pk=request_id)
    assert row.status == "pending"
    assert not Job.objects.filter(kind="projects.test_rerun").exists()
    # Deny-as-moot still works.
    assert (
        _resolve(
            client, course, project, request_id, outcome="denied", note="Test removed."
        ).status_code
        == 200
    )


@pytest.mark.django_db
def test_reexecute_defers_item_until_env_image_ready(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    members: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR 0044: a trigger while the env image is unbuilt records the
    event but creates no item; the env-build funnel attaches it later."""
    from apps.projects import envbuild, test_rerun

    user, _ = learner
    client.force_login(user)
    request_id = _file(client, course, project, attempt.pk, "test", _test_ref(project)).json()["id"]
    client.force_login(instructor)

    monkeypatch.setattr(envbuild, "environment_image", lambda version: None)
    assert _reexecute(client, course, project, request_id).status_code == 200
    row = ProjectRegradeRequest.objects.get(pk=request_id)
    assert row.status == "pending"
    assert row.rerun_item_id is None
    assert row.events.filter(kind="rerun").count() == 1
    # In-progress guard still applies while awaiting the build.
    assert _reexecute(client, course, project, request_id).status_code == 409

    # Image lands → funnel creates the item.
    monkeypatch.setattr(
        envbuild, "environment_image", lambda version: "cornmark-runner-env:py3.13-test"
    )
    version = project.active_version
    assert version is not None
    assert test_rerun.enqueue_pending_for_version(version) == 1
    row.refresh_from_db()
    assert row.rerun_item_id is not None
    assert row.rerun_item.status == "pending"


@pytest.mark.django_db
def test_ta_may_reexecute_test_dispute(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    ta: User,
    released: None,
    members: None,
) -> None:
    """Any course staff may trigger a test-dispute re-run (ADR 0071)."""
    user, _ = learner
    client.force_login(user)
    request_id = _file(client, course, project, attempt.pk, "test", _test_ref(project)).json()["id"]
    client.force_login(ta)
    resp = _reexecute(client, course, project, request_id)
    assert resp.status_code == 200, resp.content
    row = ProjectRegradeRequest.objects.get(pk=request_id)
    assert row.events.get(kind="rerun").payload["actor_id"] == ta.pk


@pytest.mark.django_db
def test_deferred_retrigger_after_terminal_item_is_funneled(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    members: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review regression: a re-trigger deferred on an unbuilt image must
    clear the stale ``rerun_item`` pointer or the env-build funnel (and
    the periodic sweep) never attaches its item."""
    from apps.projects import envbuild, test_rerun

    user, _ = learner
    client.force_login(user)
    request_id = _file(client, course, project, attempt.pk, "test", _test_ref(project)).json()["id"]
    client.force_login(instructor)
    assert _reexecute(client, course, project, request_id).status_code == 200

    # First item fails terminally.
    def boom(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        return {"request_id": "x", "status": "error", "error": {"message": "boom"}, "tests": []}

    monkeypatch.setattr("apps.projects.test_rerun.RunnerClient.run", boom)
    _run_rerun_job()
    row = ProjectRegradeRequest.objects.get(pk=request_id)
    assert row.rerun_item is not None and row.rerun_item.status == "failed"

    # Re-trigger while the image is unbuilt → deferred, pointer cleared.
    monkeypatch.setattr(envbuild, "environment_image", lambda version: None)
    assert _reexecute(client, course, project, request_id, note="Again.").status_code == 200
    row.refresh_from_db()
    assert row.status == "pending"
    assert row.rerun_item_id is None
    assert row.events.filter(kind="rerun").count() == 2

    # Image lands → the periodic sweep attaches the deferred item.
    monkeypatch.setattr(
        envbuild, "environment_image", lambda version: "cornmark-runner-env:py3.13-test"
    )
    assert test_rerun.sweep_pending() == 1
    row.refresh_from_db()
    assert row.rerun_item is not None and row.rerun_item.status == "pending"
    latest_event = row.events.filter(kind="rerun").order_by("-id").first()
    assert latest_event is not None
    assert row.rerun_item.key == f"testrerun:{request_id}:{latest_event.pk}"


@pytest.mark.django_db
def test_publish_between_trigger_and_run_leaves_request_pending(
    client: Client,
    private_root: Path,
    course: Course,
    project: CodeProject,
    attempt: CodeAttempt,
    learner: tuple[User, Enrollment],
    instructor: User,
    released: None,
    members: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review regression: when a publish lands between trigger and
    execution, the run still persists under the new version but the
    request must NOT auto-resolve — the prior_runs baseline was
    snapshotted under the old version (cross-version comparison)."""
    user, _ = learner
    client.force_login(user)
    request_id = _file(client, course, project, attempt.pk, "test", _test_ref(project)).json()["id"]
    client.force_login(instructor)
    assert _reexecute(client, course, project, request_id).status_code == 200

    # Publish v2 (timeout-only change keeps totals) before the worker runs.
    unit = project.tests.get(name="visible unit")
    services.update_test(test=unit, timeout_seconds=30)
    publisher = User.objects.create_user(email="pub3@example.com", password="pw")
    services.publish_project(project=project, actor=publisher)
    project.refresh_from_db()
    version2 = project.active_version
    assert version2 is not None and version2.version == 2

    monkeypatch.setattr(
        "apps.projects.test_rerun.RunnerClient.run",
        lambda self, payload: _rerun_response(version2),
    )
    _run_rerun_job()

    # Runs persisted under v2 (valid regrade data) but no verdict.
    assert TestRun.objects.filter(attempt=attempt, project_version=version2).count() == 3
    row = ProjectRegradeRequest.objects.get(pk=request_id)
    assert row.status == "pending"
    assert not row.events.filter(kind="resolved").exists()
    # Staff can re-trigger under the current version for a real verdict.
    assert _reexecute(client, course, project, request_id, note="Re-check v2.").status_code == 200
    row.refresh_from_db()
    assert row.events.filter(kind="rerun").count() == 2
    _run_rerun_job()
    row.refresh_from_db()
    # The second trigger's baseline already includes the first run's
    # outcomes, so an identical re-run resolves upheld — the verdict is
    # honest under the current version.
    assert row.status == "upheld"
    assert row.resolution_note == "Re-check v2."
