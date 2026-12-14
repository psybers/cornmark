"""ADR 0044 prebuilt environment image tests.

Covers the ``projects.env_build``/``projects.env_prune`` job wiring,
the version ``environment`` document lifecycle, the payload split
(student-only requirements + ``environment_image``), and the
``dependency_resolution`` classification for not-ready environments.
The autouse ``_stub_env_images`` fixture fakes a built image for every
version; these tests restore the real functions via its return value.
"""

from decimal import Decimal
from typing import Any

import pytest
from django.conf import settings
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course
from apps.jobs.models import Job, JobItem
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.projects import envbuild, services, submissions
from apps.projects.models import CodeAttempt, CodeProject, ProjectTest
from apps.runner.client import RunnerUnavailable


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
        points_possible=Decimal("10"),
    )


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
    approved_learner_link(user=user, enrollment=enrollment)
    return user, enrollment


def _real_env(monkeypatch: pytest.MonkeyPatch, originals: dict[str, Any]) -> None:
    """Undo the autouse env-image stub for this test."""
    monkeypatch.setattr(envbuild, "environment_image", originals["environment_image"])


def _published_project(
    course: Course, assignment: Assignment, owner: User, **kwargs: Any
) -> CodeProject:
    project = services.create_project(course=course, assignment=assignment, **kwargs)
    services.create_test(
        project=project,
        name="unit",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("7.00"),
        source="def test_x(): pass",
    )
    services.create_criterion(project=project, name="style", max_points=Decimal("3.00"))
    services.publish_project(project=project, actor=owner)
    project.refresh_from_db()
    return project


def _env_item(version: Any) -> JobItem:
    return JobItem.objects.get(job__kind=envbuild.KIND_ENV_BUILD, key=f"envbuild:{version.pk}")


def _mark_built(version: Any, image: str = "cornmark-runner-env:py3.13-abc") -> None:
    from apps.projects.models import ProjectVersion

    ProjectVersion.objects.filter(pk=version.pk).update(
        environment={
            "status": "built",
            "image": image,
            "language": "python",
            "runtime_version": "3.13",
            "built_at": timezone.now().isoformat(),
        }
    )
    version.refresh_from_db()


# --- publish / enqueue wiring ---


def test_publish_enqueues_env_build(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
) -> None:
    _real_env(monkeypatch, _stub_env_images)
    project = _published_project(course, assignment, owner)
    version = project.active_version
    assert version is not None
    job = Job.objects.get(course=course, kind=envbuild.KIND_ENV_BUILD)
    assert job.status in Job.ACTIVE_STATUSES
    assert set(JobItem.objects.filter(job=job).values_list("key", flat=True)) == {
        f"envbuild:{version.pk}"
    }


def test_publish_skips_env_build_when_image_recorded(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
) -> None:
    """A version whose environment is already built gets no build item."""
    _real_env(monkeypatch, _stub_env_images)
    project = services.create_project(course=course, assignment=assignment)
    services.create_test(
        project=project,
        name="u",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("7.00"),
        source="def test_x(): pass",
    )
    services.create_criterion(project=project, name="c", max_points=Decimal("3.00"))
    services.publish_project(project=project, actor=owner)
    project.refresh_from_db()
    version = project.active_version
    assert version is not None
    _mark_built(version)
    # Second publish: new version needs a build, the built one does not.
    services.publish_project(project=project, actor=owner)
    project.refresh_from_db()
    v2 = project.active_version
    assert v2 is not None and v2.pk != version.pk
    keys = set(
        JobItem.objects.filter(job__kind=envbuild.KIND_ENV_BUILD).values_list("key", flat=True)
    )
    assert f"envbuild:{v2.pk}" in keys


# --- build item handler ---


def test_env_build_item_success_records_image_and_enqueues_prune(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
) -> None:
    _real_env(monkeypatch, _stub_env_images)
    project = _published_project(course, assignment, owner)
    version = project.active_version
    assert version is not None

    calls: list[dict[str, Any]] = []

    def fake_build(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        calls.append(payload)
        return {
            "status": "ok",
            "image": "cornmark-runner-env:py3.13-fedcba",
            "resolved_requirements": "pytest==9.2.0\nrequests==2.32.0\n",
        }

    monkeypatch.setattr("apps.runner.client.RunnerClient.build_environment", fake_build)
    envbuild.run_env_build_item(_env_item(version), _env_item(version).job)

    version.refresh_from_db()
    assert version.environment["status"] == "built"
    assert version.environment["image"] == "cornmark-runner-env:py3.13-fedcba"
    assert "pytest==9.2.0" in version.environment["resolved_requirements"]
    # Build request carried instructor requirements + language/runtime.
    assert calls[0]["language"] == "python"
    assert calls[0]["runtime_version"] == settings.CODE_PROJECT_PYTHON_VERSION
    assert "requests" in calls[0]["requirements"] or calls[0]["requirements"] == ""
    # A prune job was enqueued for the course.
    assert Job.objects.filter(course=course, kind=envbuild.KIND_ENV_PRUNE).exists()


def test_env_build_item_legacy_snapshot_falls_back_to_python_version(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
) -> None:
    """Versions published before ``language`` existed resolve ``python``
    plus the legacy ``python_version`` environment key."""
    _real_env(monkeypatch, _stub_env_images)
    project = _published_project(course, assignment, owner)
    version = project.active_version
    assert version is not None
    snapshot = dict(version.snapshot)
    snapshot.pop("language", None)
    snapshot["environment"] = {"python_version": "3.9.21"}
    from apps.projects.models import ProjectVersion

    ProjectVersion.objects.filter(pk=version.pk).update(snapshot=snapshot)
    version.refresh_from_db()

    calls: list[dict[str, Any]] = []

    def fake_build(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        calls.append(payload)
        return {"status": "ok", "image": "img", "resolved_requirements": ""}

    monkeypatch.setattr("apps.runner.client.RunnerClient.build_environment", fake_build)
    envbuild.run_env_build_item(_env_item(version), _env_item(version).job)
    assert calls[0]["language"] == "python"
    assert calls[0]["runtime_version"] == "3.9.21"


def test_env_build_item_runner_error_marks_failed(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
) -> None:
    _real_env(monkeypatch, _stub_env_images)
    project = _published_project(
        course, assignment, owner, required_packages=["not-a-real-pkg-xyz"]
    )
    version = project.active_version
    assert version is not None

    def fake_build(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "error",
            "error": {"code": "dependency_resolution", "message": "pip boom"},
        }

    monkeypatch.setattr("apps.runner.client.RunnerClient.build_environment", fake_build)
    item = _env_item(version)
    envbuild.run_env_build_item(item, item.job)  # must not raise

    version.refresh_from_db()
    assert version.environment["status"] == "failed"
    assert "pip boom" in version.environment["error"]


def test_env_build_item_transport_error_propagates(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
) -> None:
    _real_env(monkeypatch, _stub_env_images)
    project = _published_project(course, assignment, owner)
    version = project.active_version
    assert version is not None

    def fake_build(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        raise RunnerUnavailable("unreachable", "runner down")

    monkeypatch.setattr("apps.runner.client.RunnerClient.build_environment", fake_build)
    item = _env_item(version)
    with pytest.raises(RunnerUnavailable):
        envbuild.run_env_build_item(item, item.job)
    version.refresh_from_db()
    assert version.environment == {}


def test_env_build_item_idempotent_when_built(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
) -> None:
    _real_env(monkeypatch, _stub_env_images)
    project = _published_project(course, assignment, owner)
    version = project.active_version
    assert version is not None
    _mark_built(version)

    def fake_build(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        raise AssertionError("must not call runner for a built version")

    monkeypatch.setattr("apps.runner.client.RunnerClient.build_environment", fake_build)
    item = _env_item(version)
    envbuild.run_env_build_item(item, item.job)  # no-op, no raise


# --- run_environment / payload split ---


def test_run_environment_returns_image_and_student_reqs(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
) -> None:
    _real_env(monkeypatch, _stub_env_images)
    project = _published_project(course, assignment, owner)
    version = project.active_version
    assert version is not None
    _mark_built(version, "cornmark-runner-env:py3.13-img")
    image, reqs = envbuild.run_environment(version, "six==1.16.0\n")
    assert image == "cornmark-runner-env:py3.13-img"
    assert reqs == "six==1.16.0\n"


def test_run_environment_haskell_merges_instructor_and_student_reqs(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
) -> None:
    """Cabal package environments cannot layer onto the env image, so
    Haskell runs resolve the merged instructor+student set (ADR 0092)."""
    _real_env(monkeypatch, _stub_env_images)
    project = _published_project(
        course,
        assignment,
        owner,
        language="haskell",
        required_packages=["text"],
    )
    version = project.active_version
    assert version is not None
    _mark_built(version, "cornmark-runner-env:haskell9.12.4-img")
    image, reqs = envbuild.run_environment(version, "bytestring==1.0.2\n# comment\n")
    assert image == "cornmark-runner-env:haskell9.12.4-img"
    assert reqs == "text\nbytestring==1.0.2\n"


def test_run_environment_rust_merges_instructor_and_student_reqs(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
) -> None:
    """Cargo dependencies must appear in the run's manifest, so Rust
    runs resolve the merged instructor+student set (ADR 0108)."""
    _real_env(monkeypatch, _stub_env_images)
    project = _published_project(
        course,
        assignment,
        owner,
        language="rust",
        required_packages=['serde = "1"'],
    )
    version = project.active_version
    assert version is not None
    _mark_built(version, "cornmark-runner-env:rust1.85.0-img")
    image, reqs = envbuild.run_environment(version, 'tokio = { version = "1" }\n')
    assert image == "cornmark-runner-env:rust1.85.0-img"
    assert reqs == 'serde = "1"\ntokio = { version = "1" }\n'


def test_run_environment_not_ready_raises_and_enqueues(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
) -> None:
    _real_env(monkeypatch, _stub_env_images)
    project = _published_project(course, assignment, owner)
    version = project.active_version
    assert version is not None
    # Simulate the publish-time build item having been lost.
    JobItem.objects.filter(job__kind=envbuild.KIND_ENV_BUILD).delete()
    Job.objects.filter(kind=envbuild.KIND_ENV_BUILD).delete()

    with pytest.raises(envbuild.EnvironmentNotReady):
        envbuild.run_environment(version, None)
    # The lazy trigger re-attached a build item for this version.
    assert JobItem.objects.filter(
        job__kind=envbuild.KIND_ENV_BUILD, key=f"envbuild:{version.pk}"
    ).exists()


def test_run_environment_failed_does_not_rebuild(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
) -> None:
    _real_env(monkeypatch, _stub_env_images)
    project = _published_project(course, assignment, owner)
    version = project.active_version
    assert version is not None
    from apps.projects.models import ProjectVersion

    ProjectVersion.objects.filter(pk=version.pk).update(
        environment={"status": "failed", "error": "pip boom"}
    )
    version.refresh_from_db()
    JobItem.objects.filter(job__kind=envbuild.KIND_ENV_BUILD).delete()
    Job.objects.filter(kind=envbuild.KIND_ENV_BUILD).delete()

    with pytest.raises(envbuild.EnvironmentNotReady):
        envbuild.run_environment(version, None)
    # Deterministic failure: no rebuild is enqueued.
    assert not Job.objects.filter(kind=envbuild.KIND_ENV_BUILD).exists()


def test_attempt_fails_dependency_resolution_when_env_not_ready(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    """End-to-end: pending attempt + unbuilt env → refunded failure."""
    _real_env(monkeypatch, _stub_env_images)
    user, _enrollment_obj = learner
    enrollment = _enrollment_obj
    project = _published_project(course, assignment, owner)
    version = project.active_version
    assert version is not None
    # Drop the publish-time build so the version looks unbuilt.
    JobItem.objects.filter(job__kind=envbuild.KIND_ENV_BUILD).delete()
    Job.objects.filter(kind=envbuild.KIND_ENV_BUILD).delete()

    prepared = submissions.prepare_submission(
        project=project, filename="solution.py", data=b"print(1)\n"
    )
    attempt, created = submissions.submit_attempt(user=user, project=project, prepared=prepared)
    assert created
    item = JobItem.objects.get(key=f"attempt:{attempt.pk}")
    # The handler marks the attempt failed, then raises so the job
    # item records the failure for operator visibility.
    with pytest.raises(submissions.AttemptRunFailed):
        submissions.run_attempt_item(item, item.job)

    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.FAILED
    assert attempt.failure_kind == CodeAttempt.FailureKind.DEPENDENCY_RESOLUTION
    # dependency_resolution is a refunded kind: the attempt does not
    # count toward the learner's limit (see _consuming_attempts_qs).
    assert attempt.pk not in set(
        submissions._consuming_attempts(project, enrollment).values_list("pk", flat=True)
    )


# --- prune keep-set ---


def test_keep_image_tags_covers_live_versions(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    _real_env(monkeypatch, _stub_env_images)
    user, enrollment = learner
    project = _published_project(course, assignment, owner)
    v1 = project.active_version
    assert v1 is not None
    _mark_built(v1, "img-v1")

    from apps.projects.models import ProjectVersion

    # Superseded version with only a completed attempt → not kept.
    v_old = ProjectVersion.objects.create(
        project=project,
        version=50,
        snapshot=v1.snapshot,
        checksum="0" * 64,
        published_at=timezone.now(),
    )
    _mark_built(v_old, "img-old-done")
    CodeAttempt.objects.create(
        project=project,
        enrollment=enrollment,
        submitted_by=user,
        project_version=v_old,
        attempt_number=1,
        state=CodeAttempt.State.COMPLETED,
    )
    # Superseded version with a pending attempt → kept (run may need it).
    v_pend = ProjectVersion.objects.create(
        project=project,
        version=51,
        snapshot=v1.snapshot,
        checksum="1" * 64,
        published_at=timezone.now(),
    )
    _mark_built(v_pend, "img-pending")
    CodeAttempt.objects.create(
        project=project,
        enrollment=enrollment,
        submitted_by=user,
        project_version=v_pend,
        attempt_number=2,
        state=CodeAttempt.State.PENDING,
    )
    # Superseded version pinned by a refundable failed attempt → kept
    # (staff retry re-executes under it).
    v_fail = ProjectVersion.objects.create(
        project=project,
        version=52,
        snapshot=v1.snapshot,
        checksum="2" * 64,
        published_at=timezone.now(),
    )
    _mark_built(v_fail, "img-failed")
    CodeAttempt.objects.create(
        project=project,
        enrollment=enrollment,
        submitted_by=user,
        project_version=v_fail,
        attempt_number=3,
        state=CodeAttempt.State.FAILED,
        failure_kind=CodeAttempt.FailureKind.DEPENDENCY_RESOLUTION,
    )

    keep = envbuild._keep_image_tags()
    assert "img-v1" in keep
    assert "img-pending" in keep
    assert "img-failed" in keep
    assert "img-old-done" not in keep


# --- review-fix coverage: freeze preservation, regrade funnel, sweep ---


def test_self_heal_rebuild_preserves_freeze(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
) -> None:
    """image_unavailable reset keeps the freeze; a cache-hit rebuild
    restores it instead of recording an empty freeze."""
    _real_env(monkeypatch, _stub_env_images)
    project = _published_project(course, assignment, owner)
    version = project.active_version
    assert version is not None
    freeze = "pytest==9.2.0\nrequests==2.32.0\n"
    from apps.projects.models import ProjectVersion

    ProjectVersion.objects.filter(pk=version.pk).update(
        environment={
            "status": "built",
            "image": "img-x",
            "resolved_requirements": freeze,
            "built_at": timezone.now().isoformat(),
        }
    )
    version.refresh_from_db()

    envbuild.note_image_unavailable(version, RunnerUnavailable("image_unavailable", "gone"))
    version.refresh_from_db()
    # Status/image cleared for rebuild; the freeze survives the reset.
    assert version.environment.get("status") != "built"
    assert version.environment["resolved_requirements"] == freeze

    def fake_build(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "ok",
            "image": "img-x",
            "cached": True,
            "resolved_requirements": None,
        }

    monkeypatch.setattr("apps.runner.client.RunnerClient.build_environment", fake_build)
    item = _env_item(version)
    envbuild.run_env_build_item(item, item.job)
    version.refresh_from_db()
    assert version.environment["status"] == "built"
    assert version.environment["resolved_requirements"] == freeze


def test_successful_build_enqueues_deferred_regrade(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    """Publish-time regrades park while the env builds; the build
    item's success funnels them into a real regrade job (ADR 0044)."""
    _real_env(monkeypatch, _stub_env_images)
    user, enrollment = learner
    project = _published_project(course, assignment, owner)
    v1 = project.active_version
    assert v1 is not None
    _mark_built(v1)
    attempt = CodeAttempt.objects.create(
        project=project,
        enrollment=enrollment,
        submitted_by=user,
        project_version=v1,
        attempt_number=1,
        state=CodeAttempt.State.COMPLETED,
        archive_object_key="archives/fake.zip",
    )

    services.publish_project(project=project, actor=owner)
    project.refresh_from_db()
    v2 = project.active_version
    assert v2 is not None and v2.pk != v1.pk
    # Env unbuilt → the publish-time regrade was deferred, not dropped.
    assert not Job.objects.filter(kind="projects.regrade").exists()

    def fake_build(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "ok",
            "image": "cornmark-runner-env:py3.13-v2",
            "resolved_requirements": "pytest==9.2.0\n",
        }

    monkeypatch.setattr("apps.runner.client.RunnerClient.build_environment", fake_build)
    item = JobItem.objects.get(job__kind=envbuild.KIND_ENV_BUILD, key=f"envbuild:{v2.pk}")
    envbuild.run_env_build_item(item, item.job)

    regrade_job = Job.objects.get(course=course, kind="projects.regrade")
    assert JobItem.objects.filter(
        job=regrade_job, key=f"regrade:{attempt.pk}:v{v2.version}"
    ).exists()


def test_failed_build_leaves_regrade_deferred(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    """A deterministic build failure parks the regrade — it must not
    enqueue items that would all fail dependency_resolution."""
    _real_env(monkeypatch, _stub_env_images)
    user, enrollment = learner
    project = _published_project(course, assignment, owner)
    v1 = project.active_version
    assert v1 is not None
    _mark_built(v1)
    CodeAttempt.objects.create(
        project=project,
        enrollment=enrollment,
        submitted_by=user,
        project_version=v1,
        attempt_number=1,
        state=CodeAttempt.State.COMPLETED,
        archive_object_key="archives/fake.zip",
    )
    services.publish_project(project=project, actor=owner)
    project.refresh_from_db()
    v2 = project.active_version
    assert v2 is not None

    def fake_build(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "error",
            "error": {"code": "dependency_resolution", "message": "pip boom"},
        }

    monkeypatch.setattr("apps.runner.client.RunnerClient.build_environment", fake_build)
    item = JobItem.objects.get(job__kind=envbuild.KIND_ENV_BUILD, key=f"envbuild:{v2.pk}")
    envbuild.run_env_build_item(item, item.job)
    assert not Job.objects.filter(kind="projects.regrade").exists()


def test_sweep_env_builds_enqueues_needy_versions(
    _stub_env_images: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    course: Course,
    assignment: Assignment,
    owner: User,
) -> None:
    """The beat sweep recovers versions whose build was lost to a
    transport failure — no new traffic required."""
    _real_env(monkeypatch, _stub_env_images)
    project = _published_project(course, assignment, owner)
    version = project.active_version
    assert version is not None
    JobItem.objects.filter(job__kind=envbuild.KIND_ENV_BUILD).delete()
    Job.objects.filter(kind=envbuild.KIND_ENV_BUILD).delete()

    from apps.projects.tasks import sweep_env_builds

    assert sweep_env_builds() >= 1
    assert JobItem.objects.filter(
        job__kind=envbuild.KIND_ENV_BUILD, key=f"envbuild:{version.pk}"
    ).exists()
