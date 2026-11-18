"""Demo seed/reset tests (P01-04).

Verifies the demo-mode guard, idempotent fixture materialization, scoped
reset, session revocation, and that seeded accounts work through the real
auth/session API.
"""

import hashlib
import json
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest
from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, override_settings

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.lms import demo, fixtures
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)

CSRF_URL = "/api/v1/auth/csrf/"
LOGIN_URL = "/api/v1/auth/login/"
ME_URL = "/api/v1/auth/me/"
COURSES_URL = "/api/v1/courses/"


@pytest.fixture
def demo_env(tmp_path: Path) -> Iterator[Path]:
    """Enable demo mode in a debug configuration with isolated file storage.

    pytest-django forces ``DEBUG=False`` (production posture); the demo
    commands require it on, so tests opt back in explicitly.
    """
    with override_settings(DEMO_MODE=True, DEBUG=True, PRIVATE_FILE_ROOT=tmp_path / "private"):
        yield tmp_path / "private"


def _json(response: Any) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(response.content))


def _login(client: Client, email: str, password: str = demo.DEMO_PASSWORD) -> Any:
    token = str(_json(client.get(CSRF_URL))["csrf_token"])
    return client.post(
        LOGIN_URL,
        data=json.dumps({"email": email, "password": password}),
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
    )


def _course_results(response_body: dict[str, Any]) -> list[dict[str, Any]]:
    results = response_body.get("results", response_body)
    return cast(list[dict[str, Any]], results)


def test_seed_refuses_without_demo_mode(db: None) -> None:
    with pytest.raises(CommandError, match="Demo mode is disabled"):
        call_command("seed_demo")
    with pytest.raises(CommandError, match="Demo mode is disabled"):
        call_command("reset_demo")


def test_seed_refuses_in_production(db: None, demo_env: Path) -> None:
    """Demo mode alone must not unlock seed/reset on a production config."""
    with override_settings(DEMO_MODE=True, DEBUG=False):
        with pytest.raises(CommandError, match="DEBUG disabled"):
            call_command("seed_demo")
        with pytest.raises(CommandError, match="DEBUG disabled"):
            call_command("reset_demo")
    assert not User.objects.exists()


@pytest.mark.filterwarnings("ignore:Overriding setting DATABASES")
def test_seed_refuses_remote_database(db: None, demo_env: Path) -> None:
    """Demo mode + debug must not unlock seed/reset on a remote DB host."""
    remote_databases = {
        "default": {
            **settings.DATABASES["default"],
            "HOST": "db.production.internal",
        }
    }
    with override_settings(DATABASES=remote_databases):
        with pytest.raises(CommandError, match="local development database"):
            call_command("seed_demo")
        with pytest.raises(CommandError, match="local development database"):
            call_command("reset_demo")
    assert not User.objects.exists()


def test_seed_materializes_fixture_data(db: None, demo_env: Path) -> None:
    call_command("seed_demo")

    instructor = User.objects.get(email="instructor@demo.gradely.test")
    ta = User.objects.get(email="ta@demo.gradely.test")
    for user in (instructor, ta):
        assert user.check_password(demo.DEMO_PASSWORD)
        assert user.is_active and not user.is_staff and not user.is_superuser

    connection = LmsConnection.objects.get()
    assert connection.provider == "fake"
    assert connection.owner == instructor

    courses = Course.objects.filter(lms_connection=connection)
    assert courses.count() == len(fixtures.COURSES)
    assert {c.external_course_id for c in courses} == {
        fixtures.COURSE_ID,
        fixtures.COURSE2_ID,
    }
    members = CourseMember.objects.filter(course__in=courses)
    assert members.count() == 4
    assert set(members.filter(user=instructor).values_list("role", flat=True)) == {"instructor"}
    assert set(members.filter(user=ta).values_list("role", flat=True)) == {"ta"}

    assert Student.objects.filter(connection=connection).count() == len(fixtures.ROSTER)
    # Course 1 enrolls the whole roster; course 2 only the student its
    # submission references.
    assert Enrollment.objects.filter(course__in=courses).count() == len(fixtures.ROSTER) + 1

    assignments = Assignment.objects.filter(course__in=courses)
    assert assignments.count() == len(fixtures.ASSIGNMENTS)
    points = {
        (a.course.external_course_id, a.external_assignment_id): a.points_possible
        for a in assignments
    }
    for provider_assignment in fixtures.ASSIGNMENTS:
        assert (
            points[(provider_assignment.course_id, provider_assignment.provider_assignment_id)]
            == provider_assignment.points_possible
        )

    # Six logical submissions in course 1 (five provider records plus the
    # fully-missing student) and one in course 2.
    submissions = Submission.objects.filter(assignment__course__in=courses)
    assert submissions.count() == len(fixtures.ROSTER) + 1
    missing = Submission.objects.get(
        assignment__course__external_course_id=fixtures.COURSE_ID,
        enrollment__student__provider_user_id="fake-student-003",
    )
    assert missing.state == Submission.State.MISSING
    assert missing.versions.count() == 0

    # The graded-zero fixture keeps its zero score and the retry fixture
    # keeps both attempts.
    zero_version = SubmissionVersion.objects.get(
        submission__enrollment__student__provider_user_id="fake-student-004"
    )
    assert zero_version.score == Decimal("0")
    retry_versions = SubmissionVersion.objects.filter(
        submission__enrollment__student__provider_user_id="fake-student-006"
    ).order_by("attempt")
    assert [v.attempt for v in retry_versions] == [1, 2]

    files = SubmissionFile.objects.filter(version__submission__assignment__course__in=courses)
    assert files.count() == sum(len(s.files) for s in fixtures.SUBMISSIONS)
    for submission_file in files:
        content = fixtures.PDF_FILES[submission_file.provider_file_id]
        assert submission_file.sha256 == hashlib.sha256(content).hexdigest()
        assert submission_file.size_bytes == len(content)
        assert submission_file.object_key is not None
        assert (demo_env / submission_file.object_key).read_bytes() == content


def test_seed_is_idempotent(db: None, demo_env: Path) -> None:
    call_command("seed_demo")
    course_pks = list(Course.objects.values_list("pk", flat=True))
    user_pks = list(User.objects.values_list("pk", flat=True))

    call_command("seed_demo")

    assert list(Course.objects.values_list("pk", flat=True)) == course_pks
    assert list(User.objects.values_list("pk", flat=True)) == user_pks
    assert User.objects.count() == len(fixtures.LOGIN_IDENTITIES)
    assert Course.objects.count() == len(fixtures.COURSES)
    assert SubmissionFile.objects.count() == sum(len(s.files) for s in fixtures.SUBMISSIONS)


def test_seed_custom_password(db: None, demo_env: Path) -> None:
    call_command("seed_demo", password="custom-demo-pw")
    user = User.objects.get(email="instructor@demo.gradely.test")
    assert user.check_password("custom-demo-pw")


def test_reset_restores_fixture_state_and_preserves_other_data(db: None, demo_env: Path) -> None:
    call_command("seed_demo")
    # Mutate demo state and add non-demo data that must survive.
    User.objects.get(email="ta@demo.gradely.test").set_password("changed")
    Student.objects.filter(provider_user_id="fake-student-003").delete()
    User.objects.create_user(email="real@example.com", password="pw")
    Course.objects.create(name="Real Course")

    call_command("reset_demo")

    assert User.objects.filter(email="real@example.com").exists()
    assert Course.objects.filter(name="Real Course", lms_connection__isnull=True).exists()
    assert User.objects.get(email="ta@demo.gradely.test").check_password(demo.DEMO_PASSWORD)
    assert Student.objects.filter(provider_user_id="fake-student-003").exists()
    assert LmsConnection.objects.filter(provider="fake").count() == 1
    # Demo rows were rebuilt, not duplicated.
    assert Submission.objects.count() == len(fixtures.ROSTER) + 1


def test_reset_revokes_sessions(db: None, demo_env: Path) -> None:
    call_command("seed_demo")
    client = Client(enforce_csrf_checks=True)
    assert _login(client, "instructor@demo.gradely.test").status_code == 200
    assert client.get(ME_URL).status_code == 200
    assert Session.objects.exists()

    call_command("reset_demo")

    assert not Session.objects.exists()
    assert client.get(ME_URL).status_code == 401


def test_seeded_accounts_use_real_auth_api(db: None, demo_env: Path) -> None:
    call_command("seed_demo")
    client = Client(enforce_csrf_checks=True)

    response = _login(client, "instructor@demo.gradely.test")
    assert response.status_code == 200
    payload = _json(response)
    assert payload["email"] == "instructor@demo.gradely.test"
    assert "sessionid" not in json.dumps(payload)

    courses = _course_results(_json(client.get(COURSES_URL)))
    assert len(courses) == len(fixtures.COURSES)
    assert {c["role"] for c in courses} == {"instructor"}

    # The TA logs in separately and sees the ta role on the same courses.
    ta_client = Client(enforce_csrf_checks=True)
    assert _login(ta_client, "ta@demo.gradely.test").status_code == 200
    ta_courses = _course_results(_json(ta_client.get(COURSES_URL)))
    assert {c["role"] for c in ta_courses} == {"ta"}


def test_reset_replaces_private_pdf_files(db: None, demo_env: Path) -> None:
    call_command("seed_demo")
    expected = sum(len(s.files) for s in fixtures.SUBMISSIONS)
    # Exam demo data adds one PDF per template revision, scan batch,
    # and packet under the same demo/ prefix.
    from apps.exams.models import ExamPacket, ScanBatch, TemplateRevision

    expected += (
        TemplateRevision.objects.count()
        + ScanBatch.objects.count()
        + ExamPacket.objects.count()
    )
    assert len(list(demo_env.rglob("*.pdf"))) == expected
    # A stray file under the demo prefix is removed by reset.
    stray = demo_env / "demo" / "stray.pdf"
    stray.write_bytes(b"not a fixture")

    call_command("reset_demo")

    written = sorted(p.relative_to(demo_env).as_posix() for p in demo_env.rglob("*.pdf"))
    assert stray.relative_to(demo_env).as_posix() not in written
    assert len(written) == expected
    for submission_file in SubmissionFile.objects.all():
        assert submission_file.object_key is not None
        assert (demo_env / submission_file.object_key).read_bytes() == fixtures.PDF_FILES[
            submission_file.provider_file_id
        ]
