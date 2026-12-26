"""P16-02 submission intake + durable execution tests.

Covers the upload attack matrix, eligibility enforcement (incl. real
PostgreSQL concurrency), idempotent submission, the failure taxonomy,
runner-queue job wiring, and the attempt-execution handler against a
stubbed runner client. Genuine gVisor-boundary execution remains
covered by ``tests/runner/test_live.py`` (RUNNER_LIVE=1, Linux host).
"""

import io
import stat
import threading
import zipfile
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.db import connection
from django.http import Http404
from django.test import Client, override_settings
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import CourseJoinRequest, StudentRegistration, User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.jobs import services as job_services
from apps.jobs import tasks as job_tasks
from apps.jobs.models import Job, JobItem
from apps.jobs.registry import get_handler, queue_for_kind
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.notifications.models import NotificationOutbox
from apps.projects import selection, services, submissions
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ManualScore,
    ProjectRelease,
    ProjectTest,
    ProjectVersion,
    TestRun,
)
from apps.projects.submissions import KIND_ATTEMPT_RUN
from apps.runner.client import RunnerError, RunnerUnavailable
from config.exceptions import ConflictError

BASE = "/api/v1/courses/{course}/code-projects"
LEARNER_BASE = "/api/v1/learner/courses/{course}/code-projects"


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
        points_possible=Decimal("10"),
    )


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def members(course: Course, instructor: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)


@pytest.fixture
def learner(db: None, course: Course) -> tuple[User, Enrollment]:
    """Approved learner login + linked active roster enrollment."""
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


def _published_project(
    course: Course,
    assignment: Assignment,
    owner: User,
    **kwargs: Any,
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


def _prepare(
    project: CodeProject, filename: str = "solution.py", data: bytes | None = None
) -> submissions.PreparedSubmission:
    return submissions.prepare_submission(
        project=project, filename=filename, data=data if data is not None else b"print(1)\n"
    )


def _zip_bytes(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in members.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _zip_with_info(name: str, content: bytes, **kwargs: Any) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        info = zipfile.ZipInfo(name)
        for key, value in kwargs.items():
            setattr(info, key, value)
        zf.writestr(info, content)
    return buf.getvalue()


# --- prepare_submission: attack matrix ---


def test_prepare_single_py_wraps_canonical_zip(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    project = _published_project(course, assignment, owner)
    prepared = _prepare(project, "solution.py", b"def main():\n    return 1\n")
    assert prepared.checksum
    with zipfile.ZipFile(io.BytesIO(prepared.archive_bytes)) as zf:
        assert zf.namelist() == ["solution.py"]
        assert zf.read("solution.py") == b"def main():\n    return 1\n"


def test_prepare_zip_and_embedded_requirements(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    project = _published_project(course, assignment, owner)
    data = _zip_bytes({"main.py": b"x = 1\n", "requirements.txt": b"requests>=2.0\n# comment\n"})
    prepared = _prepare(project, "proj.zip", data)
    assert prepared.archive_bytes == data
    assert "requests>=2.0" in prepared.requirements_text
    assert "#" not in prepared.requirements_text


def test_prepare_explicit_requirements_override_zip_member(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    project = _published_project(course, assignment, owner)
    data = _zip_bytes({"main.py": b"x=1\n", "requirements.txt": b"requests\n"})
    prepared = submissions.prepare_submission(
        project=project,
        filename="proj.zip",
        data=data,
        requirements_text="numpy\n",
    )
    assert "numpy" in prepared.requirements_text
    assert "requests" not in prepared.requirements_text


@pytest.mark.parametrize(
    "name",
    ["../evil.py", "a/../../evil.py", "/abs/evil.py", "a\\b.py", "..\\evil.py"],
)
def test_prepare_zip_rejects_traversal(
    private_root: Path, course: Course, assignment: Assignment, owner: User, name: str
) -> None:
    project = _published_project(course, assignment, owner)
    data = _zip_bytes({"ok.py": b"x=1\n", name: b"evil\n"})
    with pytest.raises(exceptions.ValidationError):
        _prepare(project, "proj.zip", data)


def test_prepare_zip_rejects_symlink(
    private_root: Path, course: Course, assignment: Assignment, owner: User
) -> None:
    project = _published_project(course, assignment, owner)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("main.py", b"x=1\n")
        info = zipfile.ZipInfo("link.py")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "main.py")
    with pytest.raises(exceptions.ValidationError):
        _prepare(project, "proj.zip", buf.getvalue())


def test_prepare_zip_rejects_special_file(
    private_root: Path, course: Course, assignment: Assignment, owner: User
) -> None:
    project = _published_project(course, assignment, owner)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("main.py", b"x=1\n")
        info = zipfile.ZipInfo("fifo.py")
        info.external_attr = (stat.S_IFIFO | 0o644) << 16
        zf.writestr(info, b"x")
    with pytest.raises(exceptions.ValidationError):
        _prepare(project, "proj.zip", buf.getvalue())


def test_prepare_zip_requires_python_file(
    private_root: Path, course: Course, assignment: Assignment, owner: User
) -> None:
    project = _published_project(course, assignment, owner)
    with pytest.raises(exceptions.ValidationError):
        _prepare(project, "proj.zip", _zip_bytes({"readme.txt": b"hi\n"}))
    with pytest.raises(exceptions.ValidationError):
        _prepare(project, "proj.zip", b"not a zip at all")


def test_prepare_zip_rejects_oversize_and_bomb(
    private_root: Path, course: Course, assignment: Assignment, owner: User
) -> None:
    project = _published_project(course, assignment, owner)
    # Single .py over the per-file cap.
    big_py = b"x" * (2 * 1024 * 1024 + 1)
    with pytest.raises(exceptions.ValidationError):
        _prepare(project, "big.py", big_py)
    # ZIP member over the per-file cap.
    with pytest.raises(exceptions.ValidationError):
        _prepare(project, "big.zip", _zip_bytes({"big.py": big_py}))
    # Archive bomb: one member declaring >16 MiB uncompressed.
    bomb = _zip_bytes({"bomb.py": b"\x00" * (17 * 1024 * 1024)})
    with pytest.raises(exceptions.ValidationError):
        _prepare(project, "bomb.zip", bomb)


def test_prepare_rejects_unsupported_extension(
    private_root: Path, course: Course, assignment: Assignment, owner: User
) -> None:
    project = _published_project(course, assignment, owner)
    for name in ("code.txt", "code.py.exe", "noext", "archive.tar.gz"):
        with pytest.raises(exceptions.ValidationError):
            _prepare(project, name, b"x")


def _zip_names(data: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return zf.namelist()


def test_prepare_zip_strips_common_wrapper_dirs(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    project = _published_project(course, assignment, owner)
    data = _zip_bytes(
        {
            "foo/bar/blah/main.py": b"print(1)\n",
            "foo/bar/blah/util.py": b"X = 1\n",
            "foo/bar/blah/README.md": b"hi\n",
        }
    )
    prepared = _prepare(project, "proj.zip", data)
    assert _zip_names(prepared.archive_bytes) == ["main.py", "util.py", "README.md"]


def test_prepare_zip_keeps_imported_module_dir(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    project = _published_project(course, assignment, owner)
    # ``blah`` is a package (has __init__.py) imported by main.py; only
    # the foo/bar wrapper is stripped.
    data = _zip_bytes(
        {
            "foo/bar/blah/__init__.py": b"",
            "foo/bar/blah/main.py": b"import blah\n",
            "foo/bar/blah/helper.py": b"Y = 2\n",
        }
    )
    prepared = _prepare(project, "proj.zip", data)
    assert _zip_names(prepared.archive_bytes) == [
        "blah/__init__.py",
        "blah/main.py",
        "blah/helper.py",
    ]


def test_prepare_zip_keeps_namespace_module_imported_by_name(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    project = _published_project(course, assignment, owner)
    data = _zip_bytes(
        {
            "wrap/pkg/mod.py": b"from pkg import util\n",
            "wrap/pkg/util.py": b"Z = 3\n",
        }
    )
    prepared = _prepare(project, "proj.zip", data)
    assert _zip_names(prepared.archive_bytes) == ["pkg/mod.py", "pkg/util.py"]


def test_prepare_zip_keeps_outermost_imported_package(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    project = _published_project(course, assignment, owner)
    # ``import outer.inner`` needs ``outer`` at the archive root, so no
    # stripping happens at all.
    data = _zip_bytes(
        {
            "outer/inner/main.py": b"import outer.inner\n",
            "outer/inner/util.py": b"W = 4\n",
        }
    )
    prepared = _prepare(project, "proj.zip", data)
    assert prepared.archive_bytes == data


def test_prepare_zip_no_strip_when_top_level_files_mixed(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    project = _published_project(course, assignment, owner)
    data = _zip_bytes({"main.py": b"x=1\n", "docs/guide.txt": b"hi\n"})
    prepared = _prepare(project, "proj.zip", data)
    assert prepared.archive_bytes == data


def test_prepare_zip_wrapper_requirements_becomes_top_level(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    project = _published_project(course, assignment, owner)
    data = _zip_bytes(
        {
            "proj/requirements.txt": b"requests>=2.0\n",
            "proj/main.py": b"import requests\n",
        }
    )
    prepared = _prepare(project, "proj.zip", data)
    assert _zip_names(prepared.archive_bytes) == ["requirements.txt", "main.py"]
    assert "requests>=2.0" in prepared.requirements_text


def test_prepare_zip_flat_archive_bytes_unchanged(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    project = _published_project(course, assignment, owner)
    data = _zip_bytes({"main.py": b"x=1\n", "pkg/util.py": b"y=2\n"})
    prepared = _prepare(project, "proj.zip", data)
    assert prepared.archive_bytes == data


def test_prepare_zip_filters_language_noise_before_wrapper_normalization(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    project = _published_project(course, assignment, owner)
    data = _zip_bytes(
        {
            "proj/main.py": b"print(1)\n",
            "proj/requirements.txt": b"requests>=2.0\n",
            "proj/.DS_Store": b"mac metadata",
            "proj/__MACOSX/._main.py": b"resource fork",
            "proj/__pycache__/main.cpython-313.pyc": b"bytecode",
            "proj/.venv/lib/python3.13/site-packages/pkg.py": b"environment",
            "proj/build/generated.py": b"generated",
        }
    )
    prepared = _prepare(project, "proj.zip", data)
    assert prepared.archive_bytes != data
    assert _zip_names(prepared.archive_bytes) == ["main.py", "requirements.txt"]
    assert "requests>=2.0" in prepared.requirements_text

    repeated = _prepare(project, "proj.zip", data)
    assert repeated.archive_bytes == prepared.archive_bytes
    assert repeated.checksum == prepared.checksum


def test_prepare_zip_ignored_source_does_not_satisfy_source_requirement(
    private_root: Path, course: Course, assignment: Assignment, owner: User
) -> None:
    project = _published_project(course, assignment, owner)
    data = _zip_bytes(
        {
            "README.md": b"hello\n",
            ".venv/lib/python3.13/site-packages/only.py": b"x=1\n",
        }
    )
    with pytest.raises(exceptions.ValidationError, match="at least one Python"):
        _prepare(project, "proj.zip", data)


def test_prepare_javascript_zip_filters_node_modules(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    project = _published_project(course, assignment, owner, language="javascript")
    data = _zip_bytes(
        {
            "proj/index.js": b"import { add } from './src/calc.js';\n",
            "proj/src/calc.js": b"export function add(a, b) { return a + b; }\n",
            "proj/node_modules/lodash/index.js": b"dependency artifact",
            "proj/coverage/index.html": b"coverage artifact",
            "proj/.DS_Store": b"mac metadata",
        }
    )
    prepared = _prepare(project, "proj.zip", data)
    assert _zip_names(prepared.archive_bytes) == ["index.js", "src/calc.js"]


def test_prepare_racket_project_single_rkt_and_dependencies(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    """Racket projects accept ``.rkt`` uploads and ``dependencies.txt``
    catalog manifests through the same prepare path (ADR 0088)."""
    project = _published_project(course, assignment, owner, language="racket")
    prepared = _prepare(project, "main.rkt", b"#lang racket\n(define (add a b) (+ a b))\n")
    assert _zip_names(prepared.archive_bytes) == ["main.rkt"]

    data = _zip_bytes(
        {
            "proj/src/main.rkt": b"#lang racket\n",
            "proj/dependencies.txt": b"data\nmath-lib:" + b"a" * 40 + b"\n",
        }
    )
    prepared = _prepare(project, "proj.zip", data)
    assert _zip_names(prepared.archive_bytes) == ["src/main.rkt", "dependencies.txt"]
    assert "data" in prepared.requirements_text
    assert ("a" * 40) in prepared.requirements_text

    with pytest.raises(exceptions.ValidationError):
        submissions.prepare_submission(
            project=project,
            filename="proj.zip",
            data=_zip_bytes(
                {"main.rkt": b"#lang racket\n", "dependencies.txt": b"https://evil.example/x\n"}
            ),
        )


def test_prepare_kotlin_project_single_kt_and_dependencies(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    """Kotlin projects accept ``.kt`` uploads and ``dependencies.txt``
    Maven manifests through the same prepare path (ADR 0104)."""
    project = _published_project(course, assignment, owner, language="kotlin")
    prepared = _prepare(project, "Main.kt", b'fun main() { println("hi") }\n')
    assert _zip_names(prepared.archive_bytes) == ["Main.kt"]

    data = _zip_bytes(
        {
            "proj/src/Main.kt": b"fun main() {}\n",
            "proj/dependencies.txt": b"com.google.guava:guava:33.4.8-jre\n",
        }
    )
    prepared = _prepare(project, "proj.zip", data)
    assert _zip_names(prepared.archive_bytes) == ["src/Main.kt", "dependencies.txt"]
    assert "com.google.guava:guava:33.4.8-jre" in prepared.requirements_text

    with pytest.raises(exceptions.ValidationError):
        submissions.prepare_submission(
            project=project,
            filename="proj.zip",
            data=_zip_bytes(
                {"Main.kt": b"fun main() {}\n", "dependencies.txt": b"https://evil.example/x.jar\n"}
            ),
        )


def test_prepare_swift_project_single_swift_and_no_dependencies(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    """Swift projects accept ``.swift`` uploads; any dependency manifest
    content is rejected (stdlib + XCTest only, ADR 0107)."""
    project = _published_project(course, assignment, owner, language="swift")
    prepared = _prepare(project, "main.swift", b'print("hi")\n')
    assert _zip_names(prepared.archive_bytes) == ["main.swift"]

    data = _zip_bytes(
        {
            "proj/src/calc.swift": b"func add(_ a: Int, _ b: Int) -> Int { a + b }\n",
            "proj/src/util.swift": b"func helper() -> Int { 1 }\n",
        }
    )
    prepared = _prepare(project, "proj.zip", data)
    assert _zip_names(prepared.archive_bytes) == ["calc.swift", "util.swift"]

    with pytest.raises(exceptions.ValidationError):
        submissions.prepare_submission(
            project=project,
            filename="proj.zip",
            data=_zip_bytes({"calc.swift": b"func add() {}\n", "dependencies.txt": b"Alamofire\n"}),
        )


@pytest.mark.parametrize(
    "req",
    [
        "pkg @ https://evil.example.com/x.whl",
        "https://evil.example.com/x.zip",
        "git+https://evil.example.com/repo.git",
        "-e git+https://evil.example.com/repo.git#egg=x",
        "--index-url https://evil.example.com/simple numpy",
        "numpy --find-links /tmp/wheels",
        "./localpkg",
        "numpy\\==1.0",
        "numpy $HOME",
    ],
)
def test_prepare_rejects_requirements_policy_violations(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    req: str,
) -> None:
    project = _published_project(course, assignment, owner)
    with pytest.raises(exceptions.ValidationError):
        submissions.prepare_submission(
            project=project,
            filename="solution.py",
            data=b"x=1\n",
            requirements_text=req + "\n",
        )


def test_prepare_rejects_instructor_package_conflict(
    private_root: Path, course: Course, assignment: Assignment, owner: User
) -> None:
    project = services.create_project(
        course=course, assignment=assignment, required_packages=["numpy>=1.0"]
    )
    services.create_test(
        project=project,
        name="unit",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("7.00"),
        source="x",
    )
    services.create_criterion(project=project, name="style", max_points=Decimal("3.00"))
    services.publish_project(project=project, actor=owner)
    project.refresh_from_db()
    # Naming an instructor-mandated package is an explicit rejection.
    for req in ("numpy==1.5", "NumPy[all]>=1.0", "numpy"):
        with pytest.raises(exceptions.ValidationError):
            submissions.prepare_submission(
                project=project,
                filename="solution.py",
                data=b"x=1\n",
                requirements_text=req + "\n",
            )
    # Adding unrelated packages is fine.
    prepared = submissions.prepare_submission(
        project=project,
        filename="solution.py",
        data=b"x=1\n",
        requirements_text="requests>=2.0\n",
    )
    assert "requests" in prepared.requirements_text


def test_prepare_flags_student_requirements_when_disabled(
    private_root: Path, course: Course, assignment: Assignment, owner: User
) -> None:
    """``allow_student_dependencies=False`` flags the form field and an
    embedded manifest member alike — including an empty explicit field
    masking a manifest inside the ZIP — while manifests with no
    requirement lines stay inert archive members. Rejection itself
    happens in ``submit_attempt`` under the project lock."""
    project = _published_project(course, assignment, owner, allow_student_dependencies=False)

    prepared = submissions.prepare_submission(
        project=project,
        filename="solution.py",
        data=b"x=1\n",
        requirements_text="requests>=2.0\n",
    )
    assert prepared.student_dependencies_present is True

    data = _zip_bytes({"main.py": b"x=1\n", "requirements.txt": b"requests>=2.0\n"})
    prepared = submissions.prepare_submission(project=project, filename="proj.zip", data=data)
    assert prepared.student_dependencies_present is True

    # An explicit field — even an empty or comment-only one — masks the
    # archive manifest, so the manifest is scanned independently.
    for explicit in ("", "# just a comment\n"):
        prepared = submissions.prepare_submission(
            project=project,
            filename="proj.zip",
            data=data,
            requirements_text=explicit,
        )
        assert prepared.student_dependencies_present is True

    # A manifest carrying only comments/blanks specifies no packages.
    data = _zip_bytes({"main.py": b"x=1\n", "requirements.txt": b"# nothing here\n\n"})
    prepared = submissions.prepare_submission(project=project, filename="proj.zip", data=data)
    assert prepared.requirements_text == ""
    assert prepared.student_dependencies_present is False
    # No requirements at all is fine.
    assert _prepare(project).student_dependencies_present is False


def test_submit_attempt_rejects_dependencies_when_disabled(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    """The disabled-dependencies policy is enforced under the project
    lock at attempt creation, not at upload-prepare time."""
    user, _e = learner
    project = _published_project(course, assignment, owner)
    prepared = submissions.prepare_submission(
        project=project,
        filename="solution.py",
        data=b"x=1\n",
        requirements_text="requests>=2.0\n",
    )
    assert prepared.student_dependencies_present is True
    project.allow_student_dependencies = False
    project.save(update_fields=["allow_student_dependencies"])

    with pytest.raises(exceptions.ValidationError):
        submissions.submit_attempt(user=user, project=project, prepared=prepared)
    assert CodeAttempt.objects.filter(project=project).count() == 0


def test_dependency_disable_preserves_idempotent_replay(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    """Retrying an already-accepted submission key after the instructor
    disables student dependencies returns the original attempt."""
    user, _e = learner
    project = _published_project(course, assignment, owner, allow_student_dependencies=True)
    prepared = submissions.prepare_submission(
        project=project,
        filename="solution.py",
        data=b"x=1\n",
        requirements_text="requests>=2.0\n",
    )
    first, created = submissions.submit_attempt(
        user=user, project=project, prepared=prepared, submission_key="dep-key"
    )
    assert created
    project.allow_student_dependencies = False
    project.save(update_fields=["allow_student_dependencies"])

    replay, created2 = submissions.submit_attempt(
        user=user, project=project, prepared=prepared, submission_key="dep-key"
    )
    assert not created2 and replay.pk == first.pk


def test_learner_submit_rejects_requirements_when_disabled(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    """The learner endpoint 400s on a ``requirements`` field and surfaces
    the flag on the project list so the UI can hide the input."""
    user, _e = learner
    project = _published_project(course, assignment, owner, allow_student_dependencies=False)
    client.force_login(user)

    listing = client.get(f"{LEARNER_BASE.format(course=course.pk)}/")
    assert listing.status_code == 200
    row = next(p for p in listing.json() if p["id"] == project.id)
    assert row["allow_student_dependencies"] is False

    resp = client.post(
        _submit_url(course, project),
        data={
            "file": SimpleUploadedFile("solution.py", b"print(1)\n", content_type="text/x-python"),
            "requirements": "requests>=2.0",
        },
    )
    assert resp.status_code == 400, resp.content
    assert "requirements" in resp.json()["field_errors"]

    # A manifest member inside the uploaded ZIP is rejected the same way.
    archive = _zip_bytes({"main.py": b"print(1)\n", "requirements.txt": b"requests>=2.0\n"})
    resp = client.post(
        _submit_url(course, project),
        data={"file": SimpleUploadedFile("proj.zip", archive, content_type="application/zip")},
    )
    assert resp.status_code == 400, resp.content
    assert "requirements" in resp.json()["field_errors"]
    assert CodeAttempt.objects.filter(project=project).count() == 0


# --- submit_attempt: eligibility + idempotency ---


def test_submit_creates_pending_attempt_and_runner_job(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    user, _enrollment = learner
    project = _published_project(course, assignment, owner)
    prepared = _prepare(project)
    attempt, created = submissions.submit_attempt(
        user=user, project=project, prepared=prepared, submission_key="key-1"
    )
    assert created
    assert attempt.state == CodeAttempt.State.PENDING
    assert attempt.attempt_number == 1
    assert attempt.archive_object_key
    assert attempt.archive_checksum == prepared.checksum
    assert attempt.project_version_id == project.active_version_id
    assert default_store_read(attempt.archive_object_key) == prepared.archive_bytes
    assert attempt.job_id is not None
    job = Job.objects.get(pk=attempt.job_id)
    assert job.kind == KIND_ATTEMPT_RUN
    assert job.course_id == course.id
    assert job.requested_by_id is None
    assert job.dispatch_pending is True
    item = JobItem.objects.get(job=job)
    assert item.key == f"attempt:{attempt.pk}"
    # The kind routes to the dedicated runner queue.
    assert queue_for_kind(KIND_ATTEMPT_RUN) == "runner"
    assert get_handler(KIND_ATTEMPT_RUN) is submissions.run_attempt_item
    receipt = NotificationOutbox.objects.get(kind="learner_submission_receipt")
    assert receipt.recipient_user_id == user.pk
    assert receipt.dedupe_key == f"submission-receipt:project-attempt:{attempt.pk}:{user.pk}"


def default_store_read(key: str) -> bytes:
    from apps.storage import default_store

    return default_store.open(key).read()


def test_submit_requires_approved_learner_enrollment(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    project = _published_project(course, assignment, owner)
    prepared = _prepare(project)
    # Staff member is not a learner.
    staff = User.objects.create_user(email="staff@example.com", password="pw")
    CourseMember.objects.create(course=course, user=staff, role=CourseMember.Role.INSTRUCTOR)
    with pytest.raises(Http404):
        submissions.submit_attempt(user=staff, project=project, prepared=prepared)
    # Unrelated user.
    other = User.objects.create_user(email="other@example.com", password="pw")
    with pytest.raises(Http404):
        submissions.submit_attempt(user=other, project=project, prepared=prepared)
    # Pending (unapproved) registration does not qualify.
    pending_user = User.objects.create_user(email="pending@example.com", password="pw")
    StudentRegistration.objects.create(
        email="pending@example.com",
        name="Pending",
        password_hash="x",
        status=StudentRegistration.Status.PENDING,
    )
    with pytest.raises(Http404):
        submissions.submit_attempt(user=pending_user, project=project, prepared=prepared)


def test_submit_rejects_unpublished_and_schedule(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    user, _e = learner
    project = services.create_project(course=course, assignment=assignment)
    prepared = _prepare(project)
    with pytest.raises(ConflictError):
        submissions.submit_attempt(user=user, project=project, prepared=prepared)

    # Published but not yet open.
    p2 = services.create_project(
        course=course,
        assignment=Assignment.objects.create(
            course=course,
            external_assignment_id="ext-p2",
            name="P2",
            points_possible=Decimal("10"),
        ),
        open_at=timezone.now() + timedelta(days=1),
    )
    services.create_test(
        project=p2,
        name="t",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("7.00"),
        source="x",
    )
    services.create_criterion(project=p2, name="c", max_points=Decimal("3.00"))
    services.publish_project(project=p2, actor=owner)
    p2.refresh_from_db()
    with pytest.raises(ConflictError):
        submissions.submit_attempt(user=user, project=p2, prepared=_prepare(p2))

    # Published but past due.
    p3 = services.create_project(
        course=course,
        assignment=Assignment.objects.create(
            course=course,
            external_assignment_id="ext-p3",
            name="P3",
            points_possible=Decimal("10"),
        ),
        due_at=timezone.now() - timedelta(hours=1),
    )
    services.create_test(
        project=p3,
        name="t",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("7.00"),
        source="x",
    )
    services.create_criterion(project=p3, name="c", max_points=Decimal("3.00"))
    services.publish_project(project=p3, actor=owner)
    p3.refresh_from_db()
    with pytest.raises(ConflictError):
        submissions.submit_attempt(user=user, project=p3, prepared=_prepare(p3))


def test_attempt_limit_and_infra_failure_refund(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    user, _enrollment = learner
    project = _published_project(course, assignment, owner, attempt_limit=1)
    prepared = _prepare(project)
    attempt, _ = submissions.submit_attempt(user=user, project=project, prepared=prepared)
    # Simulate an infrastructure failure: it must not consume the attempt.
    CodeAttempt.objects.filter(pk=attempt.pk).update(
        state=CodeAttempt.State.FAILED,
        failure_kind=CodeAttempt.FailureKind.INFRASTRUCTURE,
        finished_at=timezone.now(),
    )
    attempt2, created2 = submissions.submit_attempt(
        user=user, project=project, prepared=_prepare(project, "v2.py", b"y=2\n")
    )
    assert created2 and attempt2.attempt_number == 2
    # Now a real consuming attempt hits the limit.
    CodeAttempt.objects.filter(pk=attempt2.pk).update(
        state=CodeAttempt.State.COMPLETED, finished_at=timezone.now()
    )
    with pytest.raises(ConflictError):
        submissions.submit_attempt(
            user=user, project=project, prepared=_prepare(project, "v3.py", b"z=3\n")
        )


def test_cooldown_blocks_then_expires(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner, cooldown=timedelta(hours=1))
    submissions.submit_attempt(user=user, project=project, prepared=_prepare(project))
    with pytest.raises(ConflictError):
        submissions.submit_attempt(
            user=user, project=project, prepared=_prepare(project, "v2.py", b"y=2\n")
        )
    # Age the first attempt past the cooldown.
    CodeAttempt.objects.update(submitted_at=timezone.now() - timedelta(hours=2))
    attempt2, created2 = submissions.submit_attempt(
        user=user, project=project, prepared=_prepare(project, "v2.py", b"y=2\n")
    )
    assert created2 and attempt2.attempt_number == 2


def test_submission_key_idempotency(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    user, _e = learner
    project = _published_project(
        course, assignment, owner, attempt_limit=1, cooldown=timedelta(days=1)
    )
    prepared = _prepare(project)
    first, created1 = submissions.submit_attempt(
        user=user, project=project, prepared=prepared, submission_key="abc"
    )
    assert created1
    # Same key + same content replays the original attempt even though
    # limit/cooldown would now reject a new submission.
    second, created2 = submissions.submit_attempt(
        user=user, project=project, prepared=prepared, submission_key="abc"
    )
    assert not created2 and second.pk == first.pk
    # Same key + different content conflicts.
    other = _prepare(project, "other.py", b"different\n")
    with pytest.raises(ConflictError):
        submissions.submit_attempt(user=user, project=project, prepared=other, submission_key="abc")


def test_pending_identical_submission_dedupes(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner)
    prepared = _prepare(project)
    first, _ = submissions.submit_attempt(user=user, project=project, prepared=prepared)
    # A second submission of byte-identical content while the first is
    # still pending returns the in-flight attempt (unique-index race
    # safety net; sequential path also dedupes via checksum lookup).
    second, created2 = submissions.submit_attempt(
        user=user, project=project, prepared=_prepare(project)
    )
    assert not created2 and second.pk == first.pk
    assert CodeAttempt.objects.filter(project=project).count() == 1


# --- Eligibility race on real PostgreSQL ---


@pytest.mark.django_db(transaction=True)
def test_simultaneous_submissions_respect_attempt_limit(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two concurrent submissions with attempt_limit=1: exactly one wins."""
    user, _e = learner
    project = _published_project(course, assignment, owner, attempt_limit=1)
    prepared = _prepare(project)
    # transaction=True fires on_commit for real; don't hit a broker.
    monkeypatch.setattr("apps.projects.submissions._publish_attempt_job", lambda job_id: None)
    barrier = threading.Barrier(2)
    results: list[Any] = []
    errors: list[BaseException] = []

    def submit() -> None:
        try:
            barrier.wait(timeout=10)
            attempt, created = submissions.submit_attempt(
                user=user, project=project, prepared=prepared
            )
            results.append((attempt.pk, created))
        except BaseException as exc:
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=submit) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    # One created; the loser either deduped (same checksum, pending) or hit
    # the attempt limit — but never two consuming attempts.
    unexpected = [e for e in errors if not isinstance(e, ConflictError)]
    assert not unexpected, f"unexpected errors: {unexpected}"
    assert CodeAttempt.objects.filter(project=project).count() == 1
    assert sum(1 for _pk, c in results if c) == 1


# --- Execution handler ---


def _run_attempt(attempt: CodeAttempt) -> tuple[JobItem, Job]:
    assert attempt.job_id is not None
    job = Job.objects.get(pk=attempt.job_id)
    item = JobItem.objects.get(job=job)
    return item, job


def _record_run(calls: list[Any], payload: dict[str, Any]) -> dict[str, Any]:
    calls.append(payload)
    return _ok_response()


def _ok_response(tests: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "request_id": "x",
        "status": "ok",
        "resolved_requirements": "numpy==1.26.4\n",
        "tests": tests or [],
        "timing": {},
    }


def _submit_pending(private_root: Path, project: CodeProject, user: User) -> CodeAttempt:
    attempt, _ = submissions.submit_attempt(user=user, project=project, prepared=_prepare(project))
    return attempt


def test_handler_completes_attempt_with_test_runs(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _submit_pending(private_root, project, user)
    test = ProjectTest.objects.get(project=project)
    payload_seen: dict[str, Any] = {}

    def fake_run(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        payload_seen.update(payload)
        return _ok_response(
            [
                {
                    "id": str(test.id),
                    "kind": "unit_test",
                    "status": "passed",
                    "exit_code": 0,
                    "stdout": "ok",
                    "stderr": "",
                }
            ]
        )

    monkeypatch.setattr("apps.projects.submissions.RunnerClient.run", fake_run)
    item, job = _run_attempt(attempt)
    submissions.run_attempt_item(item, job)

    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.COMPLETED
    assert attempt.resolved_requirements == "numpy==1.26.4\n"
    run = TestRun.objects.get(attempt=attempt)
    assert run.test_ref == str(test.id)
    assert run.status == TestRun.Status.PASSED
    assert run.score == Decimal("7.00")
    assert run.details["stdout"] == "ok"
    # Payload carried the pinned snapshot, language, and merged requirements.
    assert payload_seen["kind"] == "evaluate"
    assert payload_seen["request_id"] == f"attempt-{attempt.pk}"
    assert payload_seen["language"] == "python"
    assert payload_seen["runtime_version"]
    assert payload_seen["tests"][0]["kind"] == "unit_test"


def test_run_payload_falls_back_for_pre_language_snapshot(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Versions published before ``language`` existed still run: the
    payload resolves ``python`` plus the legacy ``python_version``
    environment key."""
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _submit_pending(private_root, project, user)
    version = attempt.project_version
    snapshot = dict(version.snapshot)
    snapshot.pop("language", None)
    snapshot["environment"] = {"python_version": "3.9.21"}
    ProjectVersion.objects.filter(pk=version.pk).update(snapshot=snapshot)
    version.refresh_from_db()
    attempt.project_version = version
    payload_seen: dict[str, Any] = {}

    def fake_run(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        payload_seen.update(payload)
        return _ok_response([])

    monkeypatch.setattr("apps.projects.submissions.RunnerClient.run", fake_run)
    item, job = _run_attempt(attempt)
    submissions.run_attempt_item(item, job)
    assert payload_seen["language"] == "python"
    assert payload_seen["runtime_version"] == "3.9.21"


def test_handler_failed_test_scores_zero(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _submit_pending(private_root, project, user)
    test = ProjectTest.objects.get(project=project)
    monkeypatch.setattr(
        "apps.projects.submissions.RunnerClient.run",
        lambda self, payload: _ok_response(
            [{"id": str(test.id), "kind": "unit_test", "status": "failed", "exit_code": 1}]
        ),
    )
    item, job = _run_attempt(attempt)
    submissions.run_attempt_item(item, job)
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.COMPLETED
    run = TestRun.objects.get(attempt=attempt)
    assert run.status == TestRun.Status.FAILED
    assert run.score == Decimal("0.00")


def test_handler_partial_cases_score_proportionally(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Per-case outcomes earn proportional credit even when the test
    overall failed: 1 passed of 3 reported cases → 7.00 * 1/3 = 2.33.
    Skipped cases count in the denominator."""
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _submit_pending(private_root, project, user)
    test = ProjectTest.objects.get(project=project)
    monkeypatch.setattr(
        "apps.projects.submissions.RunnerClient.run",
        lambda self, payload: _ok_response(
            [
                {
                    "id": str(test.id),
                    "kind": "unit_test",
                    "status": "failed",
                    "exit_code": 1,
                    "cases": [
                        {"name": "test_a", "status": "passed"},
                        {"name": "test_b", "status": "failed"},
                        {"name": "test_c", "status": "skipped"},
                    ],
                }
            ]
        ),
    )
    item, job = _run_attempt(attempt)
    submissions.run_attempt_item(item, job)
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.COMPLETED
    run = TestRun.objects.get(attempt=attempt)
    assert run.status == TestRun.Status.FAILED
    assert run.score == Decimal("2.33")


def test_test_score_edges() -> None:
    """``_test_score``: error runs never score, caseless tests keep the
    all-or-nothing rule, and every reported case counts in the
    denominator."""
    score = submissions._test_score
    points = Decimal("10.00")
    passed = TestRun.Status.PASSED
    failed = TestRun.Status.FAILED
    error = TestRun.Status.ERROR
    cases = [{"status": "passed"}, {"status": "failed"}, {"status": "skipped"}]
    assert score(points, passed, {"cases": cases}) == Decimal("3.33")
    assert score(points, error, {"cases": [{"status": "passed"}]}) == Decimal("0")
    assert score(points, passed, {}) == Decimal("10.00")
    assert score(points, failed, {}) == Decimal("0")
    assert score(None, passed, {"cases": cases}) == Decimal("0")
    # A passing test whose cases are all skipped still scores zero —
    # nothing actually ran.
    assert score(
        points, passed, {"cases": [{"status": "skipped"}, {"status": "skipped"}]}
    ) == Decimal("0.00")


@pytest.mark.parametrize(
    "code,expected",
    [
        ("invalid_source", CodeAttempt.FailureKind.INVALID_SOURCE),
        ("invalid_requirements", CodeAttempt.FailureKind.DEPENDENCY_RESOLUTION),
        ("dependency_resolution", CodeAttempt.FailureKind.DEPENDENCY_RESOLUTION),
        ("execution_timeout", CodeAttempt.FailureKind.STUDENT_RUNTIME),
        ("compile_error", CodeAttempt.FailureKind.COMPILE_ERROR),
        ("infrastructure", CodeAttempt.FailureKind.INFRASTRUCTURE),
        ("something_new", CodeAttempt.FailureKind.INFRASTRUCTURE),
    ],
)
def test_handler_runner_error_taxonomy(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
    code: str,
    expected: str,
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _submit_pending(private_root, project, user)

    def fake_run(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "request_id": "x",
            "status": "error",
            "error": {"code": code, "message": "boom"},
            "resolved_requirements": None,
            "tests": [],
        }

    monkeypatch.setattr("apps.projects.submissions.RunnerClient.run", fake_run)
    item, job = _run_attempt(attempt)
    with pytest.raises(submissions.AttemptRunFailed):
        submissions.run_attempt_item(item, job)
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.FAILED
    assert attempt.failure_kind == expected
    assert TestRun.objects.filter(attempt=attempt).count() == 0


def test_handler_infrastructure_failure_does_not_consume_attempt(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner, attempt_limit=1)
    attempt = _submit_pending(private_root, project, user)

    def fake_run(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        raise RunnerUnavailable("unreachable", "runner down")

    monkeypatch.setattr("apps.projects.submissions.RunnerClient.run", fake_run)
    item, job = _run_attempt(attempt)
    with pytest.raises(submissions.AttemptRunFailed):
        submissions.run_attempt_item(item, job)
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.FAILED
    assert attempt.failure_kind == CodeAttempt.FailureKind.INFRASTRUCTURE
    # Infrastructure failure refunded the attempt: a new submission is allowed.
    attempt2, created2 = submissions.submit_attempt(
        user=user, project=project, prepared=_prepare(project, "v2.py", b"y=2\n")
    )
    assert created2 and attempt2.attempt_number == 2


def test_handler_runner_error_exception_maps_taxonomy(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _submit_pending(private_root, project, user)

    def fake_run(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        raise RunnerError("invalid_source", "bad archive")

    monkeypatch.setattr("apps.projects.submissions.RunnerClient.run", fake_run)
    item, job = _run_attempt(attempt)
    with pytest.raises(submissions.AttemptRunFailed):
        submissions.run_attempt_item(item, job)
    attempt.refresh_from_db()
    assert attempt.failure_kind == CodeAttempt.FailureKind.INVALID_SOURCE


def test_handler_idempotent_on_terminal_attempt(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _submit_pending(private_root, project, user)
    CodeAttempt.objects.filter(pk=attempt.pk).update(
        state=CodeAttempt.State.COMPLETED, finished_at=timezone.now()
    )
    calls: list[Any] = []
    monkeypatch.setattr(
        "apps.projects.submissions.RunnerClient.run",
        lambda self, payload: _record_run(calls, payload),
    )
    item, job = _run_attempt(attempt)
    submissions.run_attempt_item(item, job)
    assert calls == []


def test_handler_cancels_when_learner_link_revoked(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _submit_pending(private_root, project, user)
    CourseJoinRequest.objects.filter(registration__user=user).update(
        status=CourseJoinRequest.Status.REVOKED
    )
    calls: list[Any] = []
    monkeypatch.setattr(
        "apps.projects.submissions.RunnerClient.run",
        lambda self, payload: _record_run(calls, payload),
    )
    item, job = _run_attempt(attempt)
    submissions.run_attempt_item(item, job)
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.CANCELLED
    assert calls == []


def test_handler_persists_multiple_runs_and_bounds_details(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner)
    # Add a CLI test so the snapshot has two tests.
    services.create_test(
        project=project,
        name="cli",
        kind=ProjectTest.Kind.CLI,
        points=Decimal("3.00"),
        cases=[{"args": ["--help"], "expected_stdout": "usage\n"}],
    )
    # Rebalance totals: unit 7 + cli 3 + criterion 3 = 13 != 10 -> fix.
    services.update_test(
        test=ProjectTest.objects.get(project=project, name="unit"),
        points=Decimal("4.00"),
        points_set=True,
    )
    services.publish_project(project=project, actor=owner)
    project.refresh_from_db()
    attempt = _submit_pending(private_root, project, user)

    big = "x" * (40 * 1024)
    unit_test = ProjectTest.objects.get(project=project, name="unit")
    cli_test = ProjectTest.objects.get(project=project, name="cli")

    def fake_run(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        return _ok_response(
            [
                {
                    "id": str(unit_test.id),
                    "kind": "unit_test",
                    "status": "passed",
                    "exit_code": 0,
                    "stdout": big,
                    "stderr": "",
                    # Unit evals always carry per-case outcomes alongside
                    # the streams — the offload summary must keep both.
                    "cases": [{"name": "test_a", "status": "passed"}],
                },
                {
                    "id": str(cli_test.id),
                    "kind": "cli",
                    "status": "failed",
                    "cases": [{"index": 0, "status": "failed", "exit_code": 2}],
                },
            ]
        )

    monkeypatch.setattr("apps.projects.submissions.RunnerClient.run", fake_run)
    item, job = _run_attempt(attempt)
    submissions.run_attempt_item(item, job)
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.COMPLETED
    runs = {r.test_ref: r for r in TestRun.objects.filter(attempt=attempt)}
    assert set(runs) == {str(unit_test.id), str(cli_test.id)}
    unit_run = runs[str(unit_test.id)]
    # Oversized details are offloaded to private storage; the inline
    # stub keeps a bounded summary (status/exit_code/stream tails) so
    # student-visible reveals degrade instead of disappearing.
    assert unit_run.output_object_key
    assert unit_run.details.get("truncated") is True
    assert unit_run.details.get("exit_code") == 0
    assert unit_run.details.get("stdout") == big[-2000:]
    assert unit_run.details.get("cases") == [{"name": "test_a", "status": "passed"}]
    stored = default_store_read(unit_run.output_object_key)
    assert big.encode() in stored
    cli_run = runs[str(cli_test.id)]
    assert cli_run.status == TestRun.Status.FAILED
    assert cli_run.score == Decimal("0.00")


def test_cancelled_job_cancels_attempt_without_consuming_limit(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    """Instructor job cancel must terminal-state the attempt.

    Regression: a skipped JobItem used to leave the CodeAttempt
    ``pending`` forever — consuming the attempt limit/cooldown with no
    recovery path.
    """
    user, _e = learner
    project = _published_project(course, assignment, owner, attempt_limit=1)
    attempt = _submit_pending(private_root, project, user)
    assert attempt.job_id is not None
    job = Job.objects.get(pk=attempt.job_id)
    job_services.request_cancel(job)
    assert job_tasks._run_job_body(job.pk) is True
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.CANCELLED
    # The cancelled attempt never ran, so it does not consume the limit.
    attempt2, created2 = submissions.submit_attempt(
        user=user, project=project, prepared=_prepare(project, "v2.py", b"y=2\n")
    )
    assert created2 and attempt2.attempt_number == 2


def test_handler_unexpected_error_marks_infrastructure(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-runner exceptions must not strand the attempt ``pending``."""
    user, _e = learner
    project = _published_project(course, assignment, owner, attempt_limit=1)
    attempt = _submit_pending(private_root, project, user)

    def fake_run(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("unexpected transport bug")

    monkeypatch.setattr("apps.projects.submissions.RunnerClient.run", fake_run)
    item, job = _run_attempt(attempt)
    with pytest.raises(submissions.AttemptRunFailed):
        submissions.run_attempt_item(item, job)
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.FAILED
    assert attempt.failure_kind == CodeAttempt.FailureKind.INFRASTRUCTURE
    # Infrastructure failure refunded the attempt: resubmission allowed.
    attempt2, created2 = submissions.submit_attempt(
        user=user, project=project, prepared=_prepare(project, "v2.py", b"y=2\n")
    )
    assert created2 and attempt2.attempt_number == 2


# --- API surface ---


def _submit_url(course: Course, project: CodeProject) -> str:
    return f"{LEARNER_BASE.format(course=course.pk)}/{project.pk}/submissions/"


def _staff_attempts_url(course: Course, project: CodeProject) -> str:
    return f"{BASE.format(course=course.pk)}/{project.pk}/attempts/"


def test_learner_submit_and_status_api(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner)
    client.force_login(user)
    resp = client.post(
        _submit_url(course, project),
        data={
            "file": SimpleUploadedFile("solution.py", b"print(1)\n", content_type="text/x-python")
        },
    )
    assert resp.status_code == 201, resp.content
    body = resp.json()
    assert body["state"] == "pending"
    assert body["attempt_number"] == 1
    # Student payload never exposes internals; failure_detail stays empty
    # unless the failure is dependency_resolution (see below).
    assert "runs" not in body and body["failure_detail"] == ""

    detail = client.get(f"{_submit_url(course, project)}{body['id']}/")
    assert detail.status_code == 200
    assert detail.json()["id"] == body["id"]

    listing = client.get(_submit_url(course, project))
    assert listing.status_code == 200
    assert len(listing.json()) == 1

    projects = client.get(f"{LEARNER_BASE.format(course=course.pk)}/")
    assert projects.status_code == 200
    assert projects.json()[0]["id"] == project.id


def test_learner_submit_reports_human_readable_configured_upload_limit(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    user, _enrollment = learner
    project = _published_project(course, assignment, owner)
    client.force_login(user)
    with override_settings(CODE_PROJECT_MAX_SUBMISSION_BYTES=4):
        response = client.post(
            _submit_url(course, project),
            data={"file": SimpleUploadedFile("solution.py", b"print(1)\n")},
        )

    assert response.status_code == 400
    message = " ".join(response.json()["field_errors"]["file"])
    assert "4 bytes upload limit" in message
    assert "Choose a smaller ZIP or remove large files" in message


def test_learner_attempt_list_marks_selected_attempt_after_release(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    """The collapsed learner attempt list exposes the same post-release
    best-attempt selection shown inside the expanded results."""
    user, enrollment = learner
    project = _published_project(course, assignment, owner)
    version = project.active_version
    assert version is not None
    test = project.tests.get(name="unit")
    attempts = []
    for number in (1, 2):
        attempt = CodeAttempt.objects.create(
            project=project,
            project_version=version,
            enrollment=enrollment,
            attempt_number=number,
            state=CodeAttempt.State.COMPLETED,
            finished_at=timezone.now(),
        )
        attempts.append(attempt)
    for attempt, score in ((attempts[0], Decimal("2.00")), (attempts[1], Decimal("7.00"))):
        TestRun.objects.create(
            attempt=attempt,
            project_version=version,
            test_ref=str(test.id),
            name=test.name,
            kind=test.kind,
            points=Decimal("7.00"),
            status=TestRun.Status.PASSED if score > 0 else TestRun.Status.FAILED,
            score=score,
            details={"exit_code": 0},
        )
    criterion = project.manual_criteria.get()
    for attempt, score in ((attempts[0], Decimal("1.00")), (attempts[1], Decimal("2.00"))):
        ManualScore.objects.create(
            attempt=attempt,
            criterion_key=criterion.stable_key,
            criterion_name=criterion.name,
            max_points=criterion.max_points,
            score=score,
        )
    pending = CodeAttempt.objects.create(
        project=project,
        project_version=version,
        enrollment=enrollment,
        attempt_number=3,
        state=CodeAttempt.State.PENDING,
    )

    client.force_login(user)
    url = _submit_url(course, project)
    before = client.get(url)
    assert before.status_code == 200
    rows = {row["id"]: row for row in before.json()}
    assert all(row["selected_for_grade"] is False for row in rows.values())
    assert rows[attempts[0].id]["automated_total"] == "2.00"
    assert rows[attempts[1].id]["automated_total"] == "7.00"
    assert all(row["manual_total"] is None for row in rows.values())
    assert all(row["combined_total"] is None for row in rows.values())
    assert rows[pending.id]["automated_total"] is None

    ProjectRelease.objects.create(project=project, released_at=timezone.now(), released_by=owner)
    listing = client.get(url)
    assert listing.status_code == 200
    rows = {row["id"]: row for row in listing.json()}
    assert rows[attempts[0].id]["selected_for_grade"] is False
    assert rows[attempts[1].id]["selected_for_grade"] is True
    assert rows[attempts[0].id]["manual_total"] == "1.00"
    assert rows[attempts[0].id]["combined_total"] == "3.00"
    assert rows[attempts[1].id]["manual_total"] == "2.00"
    assert rows[attempts[1].id]["combined_total"] == "9.00"
    assert rows[pending.id]["automated_total"] is None
    assert rows[pending.id]["manual_total"] is None
    assert rows[pending.id]["combined_total"] is None

    detail = client.get(f"{url}{attempts[1].id}/")
    assert detail.status_code == 200
    assert detail.json()["selected_for_grade"] is True
    assert detail.json()["automated_total"] == "7.00"
    assert detail.json()["manual_total"] == "2.00"
    assert detail.json()["combined_total"] == "9.00"


def test_learner_project_list_marks_released_only_with_attempt(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    """``released`` means results are visible to *this* learner: the
    course-wide ProjectRelease exists AND they have an attempt to see.
    ``grade_released`` is the course-wide closure signal either way."""
    user, enrollment = learner
    project = _published_project(course, assignment, owner)
    client.force_login(user)
    url = f"{LEARNER_BASE.format(course=course.pk)}/"

    def project_row() -> dict[str, Any]:
        resp = client.get(url)
        assert resp.status_code == 200
        return next(p for p in resp.json() if p["id"] == project.id)

    assert project_row()["released"] is False
    assert project_row()["grade_released"] is False

    resp = client.post(
        _submit_url(course, project),
        data={
            "file": SimpleUploadedFile("solution.py", b"print(1)\n", content_type="text/x-python")
        },
    )
    assert resp.status_code == 201, resp.content

    ProjectRelease.objects.create(project=project, released_at=timezone.now(), released_by=owner)
    row = project_row()
    assert row["released"] is True
    assert row["grade_released"] is True

    # A learner with no attempt sees the course-wide closure but does not
    # have released results of their own.
    student2 = Student.objects.create(
        connection=enrollment.student.connection, provider_user_id="s2", name="Learner Two"
    )
    enrollment2 = Enrollment.objects.create(course=course, student=student2)
    user2 = User.objects.create_user(email="learner2@example.com", password="pw")
    approved_learner_link(user=user2, enrollment=enrollment2, name="Learner Two")
    client.force_login(user2)
    row = project_row()
    assert row["released"] is False
    assert row["grade_released"] is True

    # Release closes further learner submissions even though the project
    # window itself is still open.
    client.force_login(user)
    resp = client.post(
        _submit_url(course, project),
        data={
            "file": SimpleUploadedFile("solution.py", b"print(2)\n", content_type="text/x-python")
        },
    )
    assert resp.status_code == 409
    assert CodeAttempt.objects.filter(project=project).count() == 1


def test_learner_attempt_exposes_dependency_failure_detail(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """dependency_resolution failures show the learner the sanitized
    package-install tail (pip's ERROR line survives); other failure kinds
    keep failure_detail staff-only."""
    user, _e = learner
    project = _published_project(course, assignment, owner)
    client.force_login(user)

    pip_stderr = (
        "ERROR: Could not find a version that satisfies the requirement fakepkg\n"
        "ERROR: No matching distribution found for fakepkg\n"
    )
    attempt = _fail_attempt(
        private_root,
        project,
        user,
        monkeypatch,
        unavailable=False,
        runner_code="dependency_resolution",
        runner_message=(
            "package installation failed (exit 1): "
            "Collecting fakepkg\n"
            "--- stderr ---\n" + pip_stderr
        ),
    )
    attempt.refresh_from_db()
    # The actionable tail is kept within the field bound — not the head.
    assert attempt.failure_detail.endswith(pip_stderr)
    assert len(attempt.failure_detail) <= submissions.MAX_FAILURE_DETAIL_CHARS
    assert "ValueError" not in attempt.failure_detail

    # The learner sees only the stderr half of the runner's log tail.
    expected_detail = pip_stderr
    detail = client.get(f"{_submit_url(course, project)}{attempt.pk}/")
    assert detail.status_code == 200
    assert detail.json()["failure_detail"] == expected_detail
    listing = client.get(_submit_url(course, project))
    assert listing.json()[0]["failure_detail"] == expected_detail

    # A non-dependency failure on the same project stays hidden.
    attempt2 = _fail_attempt(
        private_root,
        project,
        user,
        monkeypatch,
        unavailable=False,
        runner_code="invalid_source",
        runner_message="bad archive internals",
    )
    resp = client.get(f"{_submit_url(course, project)}{attempt2.pk}/")
    assert resp.status_code == 200
    assert resp.json()["failure_kind"] == "invalid_source"
    assert resp.json()["failure_detail"] == ""


def test_learner_attempt_exposes_compile_failure_detail(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """compile_error failures show the learner the sanitized compiler
    output tail — the compilation stage ran before any test (ADR 0053)."""
    user, _e = learner
    project = _published_project(course, assignment, owner)
    client.force_login(user)

    compile_stderr = "javac: error: ';' expected\n"
    attempt = _fail_attempt(
        private_root,
        project,
        user,
        monkeypatch,
        unavailable=False,
        runner_code="compile_error",
        runner_message=(
            "compilation failed (exit 1): some compiler stdout\n--- stderr ---\n" + compile_stderr
        ),
    )
    attempt.refresh_from_db()
    assert attempt.failure_kind == CodeAttempt.FailureKind.COMPILE_ERROR
    detail = client.get(f"{_submit_url(course, project)}{attempt.pk}/")
    assert detail.status_code == 200
    assert detail.json()["failure_kind"] == "compile_error"
    assert detail.json()["failure_detail"] == compile_stderr


def test_attempt_limit_and_compile_failure_refund(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    """compile_error failures never consume the attempt limit, and —
    being deterministic — are not staff-retryable (ADR 0053)."""
    user, _e = learner
    project = _published_project(course, assignment, owner, attempt_limit=1)
    attempt, _ = submissions.submit_attempt(user=user, project=project, prepared=_prepare(project))
    CodeAttempt.objects.filter(pk=attempt.pk).update(
        state=CodeAttempt.State.FAILED,
        failure_kind=CodeAttempt.FailureKind.COMPILE_ERROR,
        finished_at=timezone.now(),
    )
    # The refunded failure does not block a fresh submission…
    attempt2, created2 = submissions.submit_attempt(
        user=user, project=project, prepared=_prepare(project, "v2.py", b"y=2\n")
    )
    assert created2 and attempt2.attempt_number == 2
    # …but the deterministic failure itself cannot be retried.
    attempt.refresh_from_db()
    with pytest.raises(ConflictError):
        submissions.retry_attempt(attempt=attempt)


def test_learner_project_reports_attempt_usage_and_cooldown(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    user, _e = learner
    project = _published_project(
        course, assignment, owner, attempt_limit=3, cooldown=timedelta(hours=1)
    )
    client.force_login(user)
    base = f"{LEARNER_BASE.format(course=course.pk)}/"

    def project_row() -> dict[str, Any]:
        resp = client.get(base)
        assert resp.status_code == 200
        return next(p for p in resp.json() if p["id"] == project.id)

    row = project_row()
    assert row["attempts_used"] == 0
    assert row["attempts_remaining"] == 3
    assert row["cooldown_until"] is None

    first, _ = submissions.submit_attempt(user=user, project=project, prepared=_prepare(project))
    # Age past the cooldown so a second submission is permitted.
    CodeAttempt.objects.filter(pk=first.pk).update(submitted_at=timezone.now() - timedelta(hours=2))
    first.refresh_from_db()
    second, _ = submissions.submit_attempt(
        user=user, project=project, prepared=_prepare(project, "v2.py", b"y=2\n")
    )

    row = project_row()
    assert row["attempts_used"] == 2
    assert row["attempts_remaining"] == 1
    expected_until = second.submitted_at + timedelta(hours=1)
    assert row["cooldown_until"] is not None
    assert datetime.fromisoformat(row["cooldown_until"].replace("Z", "+00:00")) == expected_until

    # A cancelled attempt refunds usage and moves cooldown_until back to
    # the newest *consuming* attempt.
    CodeAttempt.objects.filter(pk=second.pk).update(state=CodeAttempt.State.CANCELLED)
    row = project_row()
    assert row["attempts_used"] == 1
    assert row["attempts_remaining"] == 2
    expected_until = first.submitted_at + timedelta(hours=1)
    assert datetime.fromisoformat(row["cooldown_until"].replace("Z", "+00:00")) == expected_until

    # A refunded dependency-resolution failure also drops out of the
    # learner-facing usage/cooldown display (same consuming rule).
    CodeAttempt.objects.filter(pk=first.pk).update(
        state=CodeAttempt.State.FAILED,
        failure_kind=CodeAttempt.FailureKind.DEPENDENCY_RESOLUTION,
        finished_at=timezone.now(),
    )
    row = project_row()
    assert row["attempts_used"] == 0
    assert row["attempts_remaining"] == 3
    assert row["cooldown_until"] is None


def test_learner_project_includes_markdown_description(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    """Approved learners see the staff-authored Markdown description."""
    user, _e = learner
    project = _published_project(
        course, assignment, owner, description="# Brief\n\nImplement `fizzbuzz`."
    )
    client.force_login(user)
    resp = client.get(f"{LEARNER_BASE.format(course=course.pk)}/")
    assert resp.status_code == 200
    row = next(p for p in resp.json() if p["id"] == project.id)
    assert row["description"] == "# Brief\n\nImplement `fizzbuzz`."


def test_learner_project_list_excludes_unpublished_projects(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    """Draft and unpublished projects are not student-visible coursework."""
    user, _e = learner
    published = _published_project(course, assignment, owner)
    unpublished_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-unpublished",
        name="Unpublished project",
        points_possible=Decimal("10"),
    )
    unpublished = _published_project(course, unpublished_assignment, owner)
    services.unpublish_project(project=unpublished)
    draft_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-draft",
        name="Draft project",
        points_possible=Decimal("5"),
    )
    draft = services.create_project(course=course, assignment=draft_assignment)

    client.force_login(user)
    resp = client.get(f"{LEARNER_BASE.format(course=course.pk)}/")
    assert resp.status_code == 200
    project_ids = {p["id"] for p in resp.json()}
    assert published.id in project_ids
    assert unpublished.id not in project_ids
    assert draft.id not in project_ids


def test_learner_project_list_empty_when_only_drafts_exist(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    learner: Any,
) -> None:
    user, _e = learner
    services.create_project(course=course, assignment=assignment)
    client.force_login(user)
    resp = client.get(f"{LEARNER_BASE.format(course=course.pk)}/")
    assert resp.status_code == 200
    assert resp.json() == []


def test_learner_api_rejects_non_learner_and_guests(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    project = _published_project(course, assignment, owner)
    # Guest.
    assert client.post(_submit_url(course, project), data={}).status_code in (401, 403)
    # Staff member: project config surfaces exist for them, but learner
    # submission endpoints resolve through the learner scope → 404.
    client.force_login(instructor)
    assert client.get(_submit_url(course, project)).status_code == 404
    assert client.post(_submit_url(course, project), data={}).status_code == 404
    assert client.get(f"{LEARNER_BASE.format(course=course.pk)}/").status_code == 404


def test_staff_attempt_api(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt, _ = submissions.submit_attempt(user=user, project=project, prepared=_prepare(project))
    client.force_login(instructor)
    listing = client.get(_staff_attempts_url(course, project))
    assert listing.status_code == 200
    rows = listing.json()
    assert len(rows) == 1
    assert rows[0]["student_name"] == "Learner"
    assert rows[0]["state"] == "pending"
    assert "runs" not in rows[0]

    detail = client.get(f"{_staff_attempts_url(course, project)}{attempt.pk}/")
    assert detail.status_code == 200
    assert detail.json()["runs"] == []

    source = client.get(f"{_staff_attempts_url(course, project)}{attempt.pk}/source/")
    assert source.status_code == 200
    assert source["Content-Type"] == "application/zip"

    # Learner cannot reach staff surfaces.
    client.force_login(user)
    assert client.get(_staff_attempts_url(course, project)).status_code == 404


def test_staff_attempt_list_includes_grading_triage(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    """Staff can triage selection, automated/manual state, and provenance
    without opening every attempt; incomplete components never total as zero."""
    _user, enrollment = learner
    project = _published_project(course, assignment, owner)
    superseded_version = project.active_version
    assert superseded_version is not None
    services.publish_project(project=project, actor=owner)
    project.refresh_from_db()
    version = project.active_version
    assert version is not None and version.id != superseded_version.id
    test = project.tests.get(name="unit")
    criterion = project.manual_criteria.get()
    attempts = []
    for number in (1, 2):
        attempt = CodeAttempt.objects.create(
            project=project,
            project_version=version,
            enrollment=enrollment,
            attempt_number=number,
            state=CodeAttempt.State.COMPLETED,
            finished_at=timezone.now(),
        )
        attempts.append(attempt)
    for attempt, score in ((attempts[0], Decimal("2.00")), (attempts[1], Decimal("7.00"))):
        TestRun.objects.create(
            attempt=attempt,
            project_version=version,
            test_ref=str(test.id),
            name=test.name,
            kind=test.kind,
            points=Decimal("7.00"),
            status=TestRun.Status.PASSED,
            score=score,
            details={"exit_code": 0},
        )
    ManualScore.objects.create(
        attempt=attempts[0],
        criterion_key=criterion.stable_key,
        criterion_name=criterion.name,
        max_points=criterion.max_points,
        score=Decimal("1.00"),
    )
    # The higher-scoring attempt is selected even though its manual grade is
    # still missing; the missing manual score is not silently zero.
    attempts[1].submitted_on_behalf = True
    attempts[1].save(update_fields=["submitted_on_behalf"])
    other_student = Student.objects.create(
        connection=enrollment.student.connection,
        provider_user_id="s2",
        name="Other Learner",
    )
    other_enrollment = Enrollment.objects.create(course=course, student=other_student)
    automated_pending = CodeAttempt.objects.create(
        project=project,
        project_version=superseded_version,
        enrollment=other_enrollment,
        attempt_number=1,
        state=CodeAttempt.State.COMPLETED,
        finished_at=timezone.now(),
        consumes_attempt=False,
        archive_object_key="attempts/superseded.zip",
    )

    client.force_login(instructor)
    listing = client.get(_staff_attempts_url(course, project))
    assert listing.status_code == 200
    rows = {row["id"]: row for row in listing.json()}

    first = rows[attempts[0].id]
    assert first["selected_for_grade"] is False
    assert first["grading_state"] == "graded"
    assert first["automated_total"] == "2.00"
    assert first["manual_total"] == "1.00"
    assert first["combined_total"] == "3.00"
    assert first["submitted_on_behalf"] is False

    selected = rows[attempts[1].id]
    assert selected["selected_for_grade"] is True
    assert selected["grading_state"] == "manual_incomplete"
    assert selected["automated_complete"] is True
    assert selected["manual_complete"] is False
    assert selected["automated_total"] == "7.00"
    assert selected["manual_total"] is None
    assert selected["combined_total"] is None
    assert selected["submitted_on_behalf"] is True
    assert selected["consumes_attempt"] is True

    pending = rows[automated_pending.id]
    assert pending["selected_for_grade"] is False
    assert pending["grading_state"] == "automated_pending"
    assert pending["needs_regrade"] is True
    assert pending["automated_complete"] is False
    assert pending["manual_complete"] is False
    assert pending["automated_total"] is None
    assert pending["manual_total"] is None
    assert pending["combined_total"] is None
    assert pending["consumes_attempt"] is False

    detail = client.get(f"{_staff_attempts_url(course, project)}{attempts[1].pk}/")
    assert detail.status_code == 200
    assert detail.json()["selected_for_grade"] is True
    assert detail.json()["grading_state"] == "manual_incomplete"
    assert detail.json()["automated_total"] == "7.00"


def test_runs_cover_version_reuses_prefetched_runs(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    django_assert_num_queries: Any,
) -> None:
    """Attempt-list regrade checks must not issue one coverage query per row."""
    _user, enrollment = learner
    project = _published_project(course, assignment, owner)
    version = project.active_version
    assert version is not None
    test = project.tests.get(name="unit")
    attempt = CodeAttempt.objects.create(
        project=project,
        project_version=version,
        enrollment=enrollment,
        attempt_number=1,
        state=CodeAttempt.State.COMPLETED,
        finished_at=timezone.now(),
        archive_object_key="attempts/current.zip",
    )
    TestRun.objects.create(
        attempt=attempt,
        project_version=version,
        test_ref=str(test.id),
        name=test.name,
        kind=test.kind,
        points=Decimal("7.00"),
        status=TestRun.Status.PASSED,
        score=Decimal("7.00"),
        details={"exit_code": 0},
    )
    loaded = CodeAttempt.objects.prefetch_related("runs").get(pk=attempt.pk)
    with django_assert_num_queries(0):
        assert submissions._runs_cover_version(loaded, version) is True


def test_staff_attempt_api_hides_submitter_email_when_anonymous(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    instructor: User,
    members: None,
) -> None:
    """ADR 0065: the submitter's login email deanonymizes the learner —
    staff attempt payloads suppress it while the course anonymizes."""
    user, _e = learner
    project = _published_project(course, assignment, owner)
    submissions.submit_attempt(user=user, project=project, prepared=_prepare(project))
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])
    client.force_login(instructor)

    listing = client.get(_staff_attempts_url(course, project))
    rows = listing.json()
    assert rows[0]["student_name"] != "Learner"
    assert rows[0]["submitted_by_email"] is None
    assert "learner@example.com" not in listing.content.decode()


# --- Staff attempt retry (infrastructure failures only) ---


def _attempt_url(course: Course, project: CodeProject, attempt: CodeAttempt) -> str:
    return f"{_staff_attempts_url(course, project)}{attempt.pk}/retry/"


def _fail_attempt(
    private_root: Path,
    project: CodeProject,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
    *,
    unavailable: bool = True,
    runner_code: str | None = None,
    runner_message: str = "boom",
) -> CodeAttempt:
    """Submit then fail the attempt through the real handler path.

    ``unavailable=True`` simulates a transport failure (infrastructure);
    otherwise ``runner_code`` (default ``invalid_source``) is returned as
    a runner error response mapped through the failure taxonomy.
    """
    attempt = _submit_pending(private_root, project, user)
    code = runner_code or "invalid_source"
    if unavailable:

        def fake_run(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
            raise RunnerUnavailable("unreachable", "runner down")

    elif runner_code is None:

        def fake_run(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
            raise RunnerError("invalid_source", "bad archive")

    else:

        def fake_run(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
            return {
                "request_id": "x",
                "status": "error",
                "error": {"code": code, "message": runner_message},
                "resolved_requirements": None,
                "tests": [],
            }

    monkeypatch.setattr("apps.projects.submissions.RunnerClient.run", fake_run)
    _item, job = _run_attempt(attempt)
    # Drive the real job body so the item fails and the job reaches its
    # terminal failed state — the state a retry actually encounters.
    job_tasks._run_job_body(job.pk)
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.FAILED
    return attempt


def test_retry_infra_failure_requeues_same_attempt_and_reexecutes(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Happy path: failed/infrastructure → pending on the SAME attempt,
    fresh attempt_run job dispatched, and the stored archive re-executes
    through run_attempt_item to completion."""
    user, _e = learner
    project = _published_project(course, assignment, owner, attempt_limit=1)
    attempt = _fail_attempt(private_root, project, user, monkeypatch)
    assert attempt.failure_kind == CodeAttempt.FailureKind.INFRASTRUCTURE
    old_job_id = attempt.job_id
    assert old_job_id is not None
    assert Job.objects.get(pk=old_job_id).status == Job.Status.FAILED

    retried = submissions.retry_attempt(attempt=attempt)
    retried.refresh_from_db()
    assert retried.pk == attempt.pk
    assert retried.state == CodeAttempt.State.PENDING
    assert retried.failure_kind is None
    assert retried.failure_detail == ""
    assert retried.finished_at is None
    assert retried.attempt_number == attempt.attempt_number
    assert retried.consumes_attempt is False
    assert retried.job_id is not None and retried.job_id != old_job_id
    # No new attempt was created.
    assert CodeAttempt.objects.filter(project=project).count() == 1

    job = Job.objects.get(pk=retried.job_id)
    assert job.kind == KIND_ATTEMPT_RUN
    assert job.dedup_key == f"{KIND_ATTEMPT_RUN}:{attempt.pk}"
    assert job.status == Job.Status.PENDING
    assert job.dispatch_pending is True
    assert job.requested_by_id is None
    item = JobItem.objects.get(job=job)
    assert item.key == f"attempt:{attempt.pk}"
    assert item.status == JobItem.Status.PENDING

    # The retried attempt actually re-executes: stub the runner to
    # succeed and drive the new job's item through the real handler.
    test = ProjectTest.objects.get(project=project)

    def fake_run(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        return _ok_response(
            [
                {
                    "id": str(test.id),
                    "kind": "unit_test",
                    "status": "passed",
                    "exit_code": 0,
                    "stdout": "ok",
                    "stderr": "",
                }
            ]
        )

    monkeypatch.setattr("apps.projects.submissions.RunnerClient.run", fake_run)
    assert job_tasks._run_job_body(job.pk) is True
    job.refresh_from_db()
    assert job.status == Job.Status.SUCCEEDED
    retried.refresh_from_db()
    assert retried.state == CodeAttempt.State.COMPLETED
    assert TestRun.objects.filter(attempt=retried).count() == 1
    # The retried attempt never consumes: with attempt_limit=1 the
    # learner may still submit a fresh attempt afterwards.
    assert retried.consumes_attempt is False
    followup, created = submissions.submit_attempt(
        user=user, project=project, prepared=_prepare(project, "v2.py", b"y=2\n")
    )
    assert created and followup.attempt_number == 2


@pytest.mark.parametrize(
    "state,failure_kind",
    [
        (CodeAttempt.State.PENDING, None),
        (CodeAttempt.State.COMPLETED, None),
        (CodeAttempt.State.CANCELLED, None),
        (CodeAttempt.State.FAILED, CodeAttempt.FailureKind.INVALID_SOURCE),
        (CodeAttempt.State.FAILED, CodeAttempt.FailureKind.STUDENT_RUNTIME),
        (CodeAttempt.State.FAILED, CodeAttempt.FailureKind.COMPILE_ERROR),
        (CodeAttempt.State.FAILED, None),
    ],
)
def test_retry_rejects_non_retryable_attempts(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    state: str,
    failure_kind: str | None,
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _submit_pending(private_root, project, user)
    CodeAttempt.objects.filter(pk=attempt.pk).update(
        state=state, failure_kind=failure_kind, finished_at=timezone.now()
    )
    with pytest.raises(ConflictError):
        submissions.retry_attempt(attempt=attempt)
    attempt.refresh_from_db()
    assert attempt.state == state
    # No new job was dispatched for the rejected retry.
    assert Job.objects.filter(dedup_key=f"{KIND_ATTEMPT_RUN}:{attempt.pk}").count() == 1


def _terminal_attempt(private_root: Path, project: CodeProject, user: Any) -> CodeAttempt:
    """A submitted attempt flipped to a terminal state with its job done,
    like a finished (or failed) run the operator wants re-executed."""
    attempt = _submit_pending(private_root, project, user)
    CodeAttempt.objects.filter(pk=attempt.pk).update(
        state=CodeAttempt.State.COMPLETED, finished_at=timezone.now()
    )
    assert attempt.job_id is not None
    Job.objects.filter(pk=attempt.job_id).update(status=Job.Status.SUCCEEDED)
    attempt.refresh_from_db()
    return attempt


def test_rerun_attempt_command_requeues_completed_attempt(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    """The command force re-runs attempts the staff retry endpoint
    rejects: completed → pending on the SAME row, fresh attempt_run
    job, and consumes_attempt preserved (a re-run neither refunds nor
    re-charges the learner's attempt by default)."""
    user, _e = learner
    project = _published_project(course, assignment, owner, attempt_limit=1)
    attempt = _terminal_attempt(private_root, project, user)
    old_job_id = attempt.job_id

    call_command("rerun_attempt", str(course.id), str(project.id), str(attempt.pk))

    attempt.refresh_from_db()
    assert attempt.pk is not None
    assert attempt.state == CodeAttempt.State.PENDING
    assert attempt.failure_kind is None
    assert attempt.consumes_attempt is True
    assert attempt.job_id is not None and attempt.job_id != old_job_id
    job = Job.objects.get(pk=attempt.job_id)
    assert job.kind == KIND_ATTEMPT_RUN
    assert job.dedup_key == f"{KIND_ATTEMPT_RUN}:{attempt.pk}"
    assert CodeAttempt.objects.filter(project=project).count() == 1


def test_rerun_attempt_command_refund_flag_clears_consumes(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _terminal_attempt(private_root, project, user)

    call_command("rerun_attempt", str(course.id), str(project.id), str(attempt.pk), "--refund")

    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.PENDING
    assert attempt.consumes_attempt is False


def test_rerun_attempt_command_rejects_pending_attempt(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _submit_pending(private_root, project, user)
    assert attempt.state == CodeAttempt.State.PENDING

    with pytest.raises(CommandError, match="pending"):
        call_command("rerun_attempt", str(course.id), str(project.id), str(attempt.pk))


def test_rerun_attempt_command_rejects_missing_archive(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _terminal_attempt(private_root, project, user)
    CodeAttempt.objects.filter(pk=attempt.pk).update(archive_object_key="")

    with pytest.raises(CommandError, match="archive"):
        call_command("rerun_attempt", str(course.id), str(project.id), str(attempt.pk))


def test_rerun_attempt_command_rejects_wrong_course_or_project(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
) -> None:
    """The URL ids are a typo-check: an attempt from another
    course/project is refused rather than silently re-run."""
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _terminal_attempt(private_root, project, user)
    other_course = Course.objects.create(name="Other 102")

    with pytest.raises(CommandError, match="belongs to project"):
        call_command("rerun_attempt", str(course.id), str(project.id + 999), str(attempt.pk))
    with pytest.raises(CommandError, match="belongs to project"):
        call_command("rerun_attempt", str(other_course.id), str(project.id), str(attempt.pk))
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.COMPLETED


def test_retry_dependency_resolution_failure_requeues(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dependency-resolution failures are refunded like infrastructure
    failures, so staff may retry the same attempt (e.g. after a runner
    package-pipeline fix)."""
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _fail_attempt(
        private_root,
        project,
        user,
        monkeypatch,
        unavailable=False,
        runner_code="dependency_resolution",
    )
    assert attempt.failure_kind == CodeAttempt.FailureKind.DEPENDENCY_RESOLUTION
    retried = submissions.retry_attempt(attempt=attempt)
    retried.refresh_from_db()
    assert retried.state == CodeAttempt.State.PENDING
    assert retried.failure_kind is None
    assert retried.job_id is not None and retried.job_id != attempt.job_id
    job = Job.objects.get(pk=retried.job_id)
    assert JobItem.objects.filter(job=job, key=f"attempt:{attempt.pk}").exists()


def test_attempt_limit_and_dependency_failure_refund(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    """Dependency-resolution failures never consume the attempt limit."""
    user, _e = learner
    project = _published_project(course, assignment, owner, attempt_limit=1)
    attempt, _ = submissions.submit_attempt(user=user, project=project, prepared=_prepare(project))
    CodeAttempt.objects.filter(pk=attempt.pk).update(
        state=CodeAttempt.State.FAILED,
        failure_kind=CodeAttempt.FailureKind.DEPENDENCY_RESOLUTION,
        finished_at=timezone.now(),
    )
    attempt2, created2 = submissions.submit_attempt(
        user=user, project=project, prepared=_prepare(project, "v2.py", b"y=2\n")
    )
    assert created2 and attempt2.attempt_number == 2
    # A real consuming attempt still hits the limit.
    CodeAttempt.objects.filter(pk=attempt2.pk).update(
        state=CodeAttempt.State.COMPLETED, finished_at=timezone.now()
    )
    with pytest.raises(ConflictError):
        submissions.submit_attempt(
            user=user, project=project, prepared=_prepare(project, "v3.py", b"z=3\n")
        )


def test_cooldown_ignores_dependency_resolution_failure(
    private_root: Path, course: Course, assignment: Assignment, owner: User, learner: Any
) -> None:
    """A dependency-resolution failure does not start the cooldown either."""
    user, _e = learner
    project = _published_project(course, assignment, owner, cooldown=timedelta(hours=1))
    attempt, _ = submissions.submit_attempt(user=user, project=project, prepared=_prepare(project))
    CodeAttempt.objects.filter(pk=attempt.pk).update(
        state=CodeAttempt.State.FAILED,
        failure_kind=CodeAttempt.FailureKind.DEPENDENCY_RESOLUTION,
        finished_at=timezone.now(),
    )
    attempt2, created2 = submissions.submit_attempt(
        user=user, project=project, prepared=_prepare(project, "v2.py", b"y=2\n")
    )
    assert created2 and attempt2.attempt_number == 2


def test_retry_rejects_deterministic_failures(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real invalid_source failure through the handler is not retryable."""
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _fail_attempt(private_root, project, user, monkeypatch, unavailable=False)
    assert attempt.failure_kind == CodeAttempt.FailureKind.INVALID_SOURCE
    with pytest.raises(ConflictError):
        submissions.retry_attempt(attempt=attempt)


@pytest.mark.django_db(transaction=True)
def test_concurrent_retry_exactly_one_wins(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two simultaneous retries serialize on the attempt row lock."""
    user, _e = learner
    project = _published_project(course, assignment, owner)
    # transaction=True fires on_commit for real; don't hit a broker.
    monkeypatch.setattr("apps.projects.submissions._publish_attempt_job", lambda job_id: None)
    attempt = _fail_attempt(private_root, project, user, monkeypatch)
    barrier = threading.Barrier(2)
    results: list[int] = []
    errors: list[BaseException] = []

    def retry() -> None:
        try:
            barrier.wait(timeout=10)
            retried = submissions.retry_attempt(attempt=attempt)
            results.append(retried.pk)
        except BaseException as exc:
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=retry) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert len(results) == 1
    assert len(errors) == 1 and isinstance(errors[0], ConflictError)
    attempt.refresh_from_db()
    assert attempt.state == CodeAttempt.State.PENDING
    # Exactly one retry job exists for this attempt.
    jobs = Job.objects.filter(dedup_key=f"{KIND_ATTEMPT_RUN}:{attempt.pk}")
    assert jobs.count() == 2  # original failed job + the winning retry job
    assert jobs.filter(status=Job.Status.PENDING).count() == 1


def test_retry_allowed_when_attempt_limit_already_consumed(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A refunded failure frees the slot, and if the learner resubmitted
    and filled ``attempt_limit`` since, staff retry still succeeds — the
    retried attempt is flagged non-consuming so the instructor's action
    never affects the learner's remaining attempts."""
    user, _e = learner
    project = _published_project(course, assignment, owner, attempt_limit=1)
    failed = _fail_attempt(private_root, project, user, monkeypatch)
    # The learner resubmits (allowed because the failure was refunded)
    # and that attempt consumes the single slot.
    resubmitted, created = submissions.submit_attempt(
        user=user, project=project, prepared=_prepare(project, "v2.py", b"y=2\n")
    )
    assert created
    CodeAttempt.objects.filter(pk=resubmitted.pk).update(
        state=CodeAttempt.State.COMPLETED, finished_at=timezone.now()
    )
    retried = submissions.retry_attempt(attempt=failed)
    retried.refresh_from_db()
    assert retried.state == CodeAttempt.State.PENDING
    assert retried.consumes_attempt is False
    # The retried attempt does not add to the consuming count: still
    # exactly one consuming attempt (the resubmission), so a fresh
    # learner submission remains rejected at the limit.
    assert submissions._consuming_attempts(project, failed.enrollment).count() == 1
    with pytest.raises(ConflictError):
        submissions.submit_attempt(
            user=user, project=project, prepared=_prepare(project, "v3.py", b"z=3\n")
        )


def test_retry_does_not_consume_under_attempt_limit(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With headroom under ``attempt_limit``, retry succeeds — and the
    retried attempt still does not count toward the limit, so the
    learner keeps the full remaining allowance."""
    user, _e = learner
    project = _published_project(course, assignment, owner, attempt_limit=2)
    failed = _fail_attempt(private_root, project, user, monkeypatch)
    other, created = submissions.submit_attempt(
        user=user, project=project, prepared=_prepare(project, "v2.py", b"y=2\n")
    )
    assert created
    CodeAttempt.objects.filter(pk=other.pk).update(
        state=CodeAttempt.State.COMPLETED, finished_at=timezone.now()
    )
    retried = submissions.retry_attempt(attempt=failed)
    retried.refresh_from_db()
    assert retried.state == CodeAttempt.State.PENDING
    assert retried.consumes_attempt is False
    # Consuming count stays 1 (only the completed resubmission), so one
    # more learner submission fits under attempt_limit=2.
    assert submissions._consuming_attempts(project, failed.enrollment).count() == 1
    followup, created = submissions.submit_attempt(
        user=user, project=project, prepared=_prepare(project, "v3.py", b"z=3\n")
    )
    assert created and followup.attempt_number == 3


def test_retried_attempt_stays_non_consuming_after_deterministic_failure(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The exact regression: a retried attempt that re-fails with a
    deterministic kind (``invalid_source`` — normally consuming) must
    still not count toward the limit, and the learner keeps their slot."""
    user, _e = learner
    project = _published_project(course, assignment, owner, attempt_limit=1)
    failed = _fail_attempt(private_root, project, user, monkeypatch)
    retried = submissions.retry_attempt(attempt=failed)
    assert retried.job_id is not None
    job = Job.objects.get(pk=retried.job_id)

    def fake_run(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        raise RunnerError("invalid_source", "bad archive")

    monkeypatch.setattr("apps.projects.submissions.RunnerClient.run", fake_run)
    assert job_tasks._run_job_body(job.pk) is True
    retried.refresh_from_db()
    assert retried.state == CodeAttempt.State.FAILED
    assert retried.failure_kind == CodeAttempt.FailureKind.INVALID_SOURCE
    assert retried.consumes_attempt is False
    # Deterministic failure on a retried attempt still consumes nothing:
    # the learner may submit a fresh attempt under attempt_limit=1.
    assert submissions._consuming_attempts(project, retried.enrollment).count() == 0
    followup, created = submissions.submit_attempt(
        user=user, project=project, prepared=_prepare(project, "v2.py", b"y=2\n")
    )
    assert created and followup.attempt_number == 2


@pytest.mark.django_db(transaction=True)
def test_concurrent_retry_and_submit_both_succeed(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A staff retry and a learner resubmission racing under
    ``attempt_limit=1`` no longer contend: the retried attempt is
    flagged non-consuming, so the retry always proceeds and the
    resubmission wins the single consuming slot — the learner ends with
    exactly one consuming attempt and the retry still runs."""
    user, _e = learner
    project = _published_project(course, assignment, owner, attempt_limit=1)
    # transaction=True fires on_commit for real; don't hit a broker.
    monkeypatch.setattr("apps.projects.submissions._publish_attempt_job", lambda job_id: None)
    failed = _fail_attempt(private_root, project, user, monkeypatch)
    barrier = threading.Barrier(2)
    outcomes: list[str] = []
    errors: list[BaseException] = []

    def retry() -> None:
        try:
            barrier.wait(timeout=10)
            retried = submissions.retry_attempt(attempt=failed)
            outcomes.append(f"retry:{retried.state}")
        except BaseException as exc:
            errors.append(exc)
        finally:
            connection.close()

    def resubmit() -> None:
        try:
            barrier.wait(timeout=10)
            attempt, created = submissions.submit_attempt(
                user=user,
                project=project,
                prepared=_prepare(project, "v2.py", b"y=2\n"),
            )
            outcomes.append(f"submit:{attempt.state}:{created}")
        except BaseException as exc:
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=retry), threading.Thread(target=resubmit)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert errors == []
    assert sorted(outcomes) == ["retry:pending", "submit:pending:True"]
    failed.refresh_from_db()
    assert failed.state == CodeAttempt.State.PENDING
    assert failed.consumes_attempt is False
    # Exactly one consuming attempt (the resubmission) under the limit.
    consuming = submissions._consuming_attempts(project, failed.enrollment)
    assert consuming.count() == 1
    assert CodeAttempt.objects.filter(project=project).count() == 2


def test_staff_retry_attempt_api(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    instructor: User,
    members: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _fail_attempt(private_root, project, user, monkeypatch)

    client.force_login(instructor)
    resp = client.post(_attempt_url(course, project, attempt))
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["id"] == attempt.pk
    assert body["state"] == "pending"
    assert body["failure_kind"] is None
    assert body["job_id"] is not None and body["job_id"] != attempt.job_id
    assert "runs" in body

    # Second retry now conflicts: the attempt is pending, not failed.
    resp2 = client.post(_attempt_url(course, project, attempt))
    assert resp2.status_code == 409


def test_staff_retry_dependency_failure_api(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    instructor: User,
    members: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The retry endpoint accepts dependency-resolution failures too."""
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _fail_attempt(
        private_root,
        project,
        user,
        monkeypatch,
        unavailable=False,
        runner_code="dependency_resolution",
    )
    client.force_login(instructor)
    resp = client.post(_attempt_url(course, project, attempt))
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["state"] == "pending"
    assert body["failure_kind"] is None


def test_staff_retry_attempt_api_authz(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    instructor: User,
    members: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt = _fail_attempt(private_root, project, user, monkeypatch)

    # TA member may retry (same authz as other staff attempt endpoints).
    ta = User.objects.create_user(email="ta@example.com", password="pw")
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    client.force_login(ta)
    assert client.post(_attempt_url(course, project, attempt)).status_code == 200

    # Learner (approved registration, no CourseMember) → 404.
    client.force_login(user)
    assert client.post(_attempt_url(course, project, attempt)).status_code == 404
    # Unrelated user → 404.
    other = User.objects.create_user(email="other@example.com", password="pw")
    client.force_login(other)
    assert client.post(_attempt_url(course, project, attempt)).status_code == 404
    # Member of a different course → 404.
    other_course = Course.objects.create(name="Other 102")
    outsider = User.objects.create_user(email="outsider@example.com", password="pw")
    CourseMember.objects.create(
        course=other_course, user=outsider, role=CourseMember.Role.INSTRUCTOR
    )
    client.force_login(outsider)
    assert client.post(_attempt_url(course, project, attempt)).status_code == 404
    # Guest → unauthenticated.
    client.logout()
    assert client.post(_attempt_url(course, project, attempt)).status_code in (401, 403)


# --- Staff attempt sandbox debug (runner proxy) ---


def _debug_url(course: Course, project: CodeProject, attempt: CodeAttempt) -> str:
    return f"{_staff_attempts_url(course, project)}{attempt.pk}/debug/"


_DEBUG_PAYLOAD: dict[str, Any] = {
    "request_id": "attempt-1",
    "kind": "evaluate",
    "language": "python",
    "runtime_version": "3.13",
    "recorded_at": "2026-11-21T10:00:00Z",
    "status": "ok",
    "image": "cornmark-runner-sandbox:py3.13",
    "runtime": "runsc",
    "resolved_requirements": "requests==2.31.0\n",
    "timing": {"package_seconds": 1.5, "execution_seconds": 0.25},
    "total_seconds": 2.0,
    "containers": [
        {
            "stage": "exec",
            "name": "cornmark-exec-abc",
            "image": "cornmark-runner-sandbox:py3.13",
            "exit_code": 0,
            "timed_out": False,
            "duration_seconds": 0.2,
            "stdout": "all good",
            "stderr": "",
            "inspect": {"runtime": "runsc", "memory": 536870912},
        }
    ],
}


def test_staff_attempt_debug_api(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    instructor: User,
    members: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Instructor gets the runner debug record keyed attempt-<pk>."""
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt, _ = submissions.submit_attempt(user=user, project=project, prepared=_prepare(project))
    seen: list[str] = []

    def fake_debug(self: Any, request_id: str) -> dict[str, Any] | None:
        seen.append(request_id)
        return {**_DEBUG_PAYLOAD, "request_id": request_id}

    monkeypatch.setattr("apps.runner.client.RunnerClient.get_run_debug", fake_debug)
    client.force_login(instructor)
    resp = client.get(_debug_url(course, project, attempt))
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["status"] == "ok"
    assert body["containers"][0]["stage"] == "exec"
    assert seen == [f"attempt-{attempt.pk}"]


def test_staff_attempt_debug_api_ta_allowed_and_404_passthrough(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TA may read debug; a runner-side 404 surfaces as API 404."""
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt, _ = submissions.submit_attempt(user=user, project=project, prepared=_prepare(project))
    ta = User.objects.create_user(email="tad@example.com", password="pw")
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)

    monkeypatch.setattr(
        "apps.runner.client.RunnerClient.get_run_debug",
        lambda self, request_id: _DEBUG_PAYLOAD,
    )
    client.force_login(ta)
    assert client.get(_debug_url(course, project, attempt)).status_code == 200

    monkeypatch.setattr(
        "apps.runner.client.RunnerClient.get_run_debug",
        lambda self, request_id: None,
    )
    assert client.get(_debug_url(course, project, attempt)).status_code == 404


def test_staff_attempt_debug_api_runner_unavailable(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    instructor: User,
    members: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt, _ = submissions.submit_attempt(user=user, project=project, prepared=_prepare(project))

    def fake_debug(self: Any, request_id: str) -> dict[str, Any] | None:
        raise RunnerUnavailable("unreachable", "runner down")

    monkeypatch.setattr("apps.runner.client.RunnerClient.get_run_debug", fake_debug)
    client.force_login(instructor)
    resp = client.get(_debug_url(course, project, attempt))
    assert resp.status_code == 503
    assert resp.json()["code"] == "runner_unavailable"


def test_staff_attempt_debug_api_authz(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    learner: Any,
    instructor: User,
    members: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Same scoping as the staff attempt-detail endpoint: everyone
    outside course staff gets 404; guests get 401/403."""
    user, _e = learner
    project = _published_project(course, assignment, owner)
    attempt, _ = submissions.submit_attempt(user=user, project=project, prepared=_prepare(project))
    monkeypatch.setattr(
        "apps.runner.client.RunnerClient.get_run_debug",
        lambda self, request_id: _DEBUG_PAYLOAD,
    )

    # Learner (approved registration, no CourseMember) → 404.
    client.force_login(user)
    assert client.get(_debug_url(course, project, attempt)).status_code == 404
    # Unrelated user → 404.
    other = User.objects.create_user(email="other2@example.com", password="pw")
    client.force_login(other)
    assert client.get(_debug_url(course, project, attempt)).status_code == 404
    # Member of a different course → 404.
    other_course = Course.objects.create(name="Other 103")
    outsider = User.objects.create_user(email="outsider2@example.com", password="pw")
    CourseMember.objects.create(
        course=other_course, user=outsider, role=CourseMember.Role.INSTRUCTOR
    )
    client.force_login(outsider)
    assert client.get(_debug_url(course, project, attempt)).status_code == 404
    # Guest → unauthenticated.
    client.logout()
    assert client.get(_debug_url(course, project, attempt)).status_code in (401, 403)
    # Attempt in another project of the same course → 404 (scoped lookup).
    client.force_login(instructor)
    other_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-p2",
        name="Project 2",
        points_possible=Decimal("10"),
    )
    other_project = _published_project(course, other_assignment, owner)
    assert client.get(_debug_url(course, other_project, attempt)).status_code == 404


# --- ADR 0118: staff on-behalf submissions ---


def _on_behalf_url(course: Course, project: CodeProject) -> str:
    return f"{BASE.format(course=course.pk)}/{project.pk}/submissions/on-behalf/"


def test_submit_attempt_staff_on_behalf_bypasses_deadline(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    instructor: User,
    members: None,
    learner: Any,
) -> None:
    """Past due with late submissions disabled: the learner path 409s,
    the staff on-behalf path accepts and records provenance (ADR 0118)."""
    user, enrollment = learner
    project = _published_project(
        course, assignment, owner, due_at=timezone.now() - timedelta(hours=1)
    )
    prepared = _prepare(project)
    with pytest.raises(ConflictError):
        submissions.submit_attempt(user=user, project=project, prepared=_prepare(project))

    attempt, created = submissions.submit_attempt(
        user=instructor,
        project=project,
        prepared=prepared,
        enrollment=enrollment,
        staff_override=True,
        late_penalty_exempt=True,
    )
    assert created
    assert attempt.state == CodeAttempt.State.PENDING
    assert attempt.submitted_by_id == instructor.pk
    assert attempt.submitted_on_behalf is True
    assert attempt.late_penalty_exempt is True
    # Scope resolution is identical to a learner submission.
    assert attempt.enrollment_id == enrollment.pk
    assert attempt.attempt_number == 1


def test_submit_attempt_rejects_learner_submission_after_release_but_not_staff_correction(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    instructor: User,
    members: None,
    learner: Any,
) -> None:
    """Release closes learner intake even inside the deadline window;
    the audited staff-on-behalf correction path remains available."""
    user, enrollment = learner
    project = _published_project(course, assignment, owner)
    first, created = submissions.submit_attempt(
        user=user, project=project, prepared=_prepare(project, data=b"print(1)\n")
    )
    assert created
    ProjectRelease.objects.create(project=project, released_at=timezone.now(), released_by=owner)

    with pytest.raises(ConflictError, match="Grades have been released"):
        submissions.submit_attempt(
            user=user, project=project, prepared=_prepare(project, data=b"print(2)\n")
        )
    assert CodeAttempt.objects.filter(project=project, enrollment=enrollment).count() == 1

    correction, created = submissions.submit_attempt(
        user=instructor,
        project=project,
        prepared=_prepare(project, data=b"print(3)\n"),
        enrollment=enrollment,
        staff_override=True,
        late_penalty_exempt=True,
    )
    assert created
    assert correction.pk != first.pk
    assert correction.submitted_on_behalf is True


def test_submit_attempt_staff_override_keeps_open_date(
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    instructor: User,
    members: None,
    learner: Any,
) -> None:
    """The staff override skips only the acceptance deadline — a project
    that has not opened yet still rejects on-behalf submissions."""
    _user, enrollment = learner
    project = _published_project(
        course,
        assignment,
        owner,
        open_at=timezone.now() + timedelta(days=1),
    )
    with pytest.raises(ConflictError):
        submissions.submit_attempt(
            user=instructor,
            project=project,
            prepared=_prepare(project),
            enrollment=enrollment,
            staff_override=True,
        )
    assert not CodeAttempt.objects.filter(project=project).exists()


def test_staff_on_behalf_submission_api(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    instructor: User,
    members: None,
    learner: Any,
) -> None:
    user, enrollment = learner
    project = _published_project(
        course, assignment, owner, due_at=timezone.now() - timedelta(hours=1)
    )

    def forbidden_project_wide_selection(_project: CodeProject) -> set[int]:
        raise AssertionError("pending attempts must not recompute project-wide selection")

    monkeypatch.setattr(
        selection, "selected_attempt_ids_for_project", forbidden_project_wide_selection
    )
    client.force_login(instructor)
    resp = client.post(
        _on_behalf_url(course, project),
        data={
            "file": SimpleUploadedFile("solution.py", b"print(1)\n", content_type="text/x-python"),
            "enrollment_id": str(enrollment.pk),
            "apply_late_penalty": "false",
        },
    )
    assert resp.status_code == 201, resp.content
    body = resp.json()
    assert body["submitted_on_behalf"] is True
    assert body["selected_for_grade"] is False
    assert body["late_penalty_exempt"] is True
    assert body["submitted_by_email"] == instructor.email

    attempt = CodeAttempt.objects.get(pk=body["id"])
    assert attempt.submitted_by_id == instructor.pk
    assert attempt.enrollment_id == enrollment.pk

    # The learner sees the attempt as their own with the staff flag.
    client.force_login(user)
    listing = client.get(_submit_url(course, project))
    assert listing.status_code == 200
    row = listing.json()[0]
    assert row["submitted_on_behalf"] is True
    assert "late_penalty_exempt" not in row

    # Staff attempt list exposes provenance + waiver.
    client.force_login(instructor)
    staff_listing = client.get(_staff_attempts_url(course, project))
    staff_row = staff_listing.json()[0]
    assert staff_row["submitted_on_behalf"] is True
    assert staff_row["late_penalty_exempt"] is True
    assert staff_row["submitted_by_email"] == instructor.email


def test_staff_on_behalf_submission_api_validation(
    client: Client,
    private_root: Path,
    course: Course,
    assignment: Assignment,
    owner: User,
    instructor: User,
    members: None,
    learner: Any,
) -> None:
    _user, enrollment = learner
    project = _published_project(course, assignment, owner)
    client.force_login(instructor)
    upload = {
        "file": SimpleUploadedFile("solution.py", b"print(1)\n", content_type="text/x-python")
    }
    resp = client.post(_on_behalf_url(course, project), data=upload)
    assert resp.status_code == 400
    resp = client.post(
        _on_behalf_url(course, project),
        data={**upload, "enrollment_id": str(enrollment.pk + 9999)},
    )
    assert resp.status_code == 404
    assert not CodeAttempt.objects.filter(project=project).exists()

    # Non-members cannot use the endpoint at all.
    outsider = User.objects.create_user(email="outsider3@example.com", password="pw")
    client.force_login(outsider)
    resp = client.post(
        _on_behalf_url(course, project),
        data={**upload, "enrollment_id": str(enrollment.pk)},
    )
    assert resp.status_code == 404
