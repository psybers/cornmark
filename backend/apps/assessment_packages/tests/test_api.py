"""Assessment-package API authorization and validation tests."""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from apps.accounts.models import User
from apps.assessment_packages import services
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment
from apps.quizzes.models import Quiz
from apps.quizzes.services import create_quiz


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="pkg-instructor@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="pkg-ta@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="pkg-outsider@example.com", password="pw")


@pytest.fixture
def course(db: None, instructor: User, ta: User) -> Course:
    course = Course.objects.create(name="Package API course")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    return course


@pytest.fixture
def quiz(course: Course) -> Quiz:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id=f"pkg-api-{course.id}",
        name="Quiz",
        points_possible=Decimal("10"),
    )
    return create_quiz(course=course, assignment=assignment)


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _exports_url(course: Course) -> str:
    return f"/api/v1/courses/{course.id}/assessment-packages/exports/"


def test_exportable_staff_but_export_create_instructor_only(
    course: Course, quiz: Quiz, instructor: User, ta: User, outsider: User
) -> None:
    exportable_url = f"/api/v1/courses/{course.id}/assessment-packages/exportable/"
    response = _client(ta).get(exportable_url)
    assert response.status_code == 200
    rows = response.json()
    assert rows == [
        {
            "kind": "quiz",
            "id": quiz.id,
            "assignment_id": quiz.assignment_id,
            "name": "Quiz",
            "points_possible": "10.00",
        }
    ]

    body = {"assessments": [{"kind": "quiz", "id": quiz.id}], "include_settings": True}
    assert (
        _client(ta).post(_exports_url(course), body, content_type="application/json").status_code
        == 403
    )
    assert _client(outsider).get(exportable_url).status_code == 404
    response = _client(instructor).post(_exports_url(course), body, content_type="application/json")
    assert response.status_code == 202
    payload = response.json()
    assert payload["artifact"]["job"]["kind"] == "assessment_packages.export"


def test_import_stage_rejects_malformed_zip_and_is_staff_scoped(
    course: Course, instructor: User, ta: User, outsider: User
) -> None:
    url = f"/api/v1/courses/{course.id}/assessment-packages/imports/"
    upload = SimpleUploadedFile("bad.cornmark.zip", b"not a zip", content_type="application/zip")
    response = _client(ta).post(url, {"file": upload})
    assert response.status_code == 400
    assert "file" in json.dumps(response.json()).lower() or response.json()["field_errors"]
    assert (
        _client(outsider)
        .post(
            url,
            {
                "file": SimpleUploadedFile(
                    "bad.cornmark.zip", b"not a zip", content_type="application/zip"
                )
            },
        )
        .status_code
        == 404
    )


def test_export_download_requires_instructor_and_complete_artifact(
    private_root: Path, course: Course, quiz: Quiz, instructor: User, ta: User
) -> None:
    data = services.build_package_bytes(
        course=course, refs=[{"kind": "quiz", "id": quiz.id}], include_settings=True
    )
    artifact = services.stage_import(course=course, actor=instructor, filename="q.zip", data=data)
    # A staged import must never be served through the export download route.
    response = _client(instructor).get(
        f"/api/v1/courses/{course.id}/assessment-packages/exports/{artifact.id}/download/"
    )
    assert response.status_code == 404

    export_artifact, job, _created = services.create_export(
        course=course,
        actor=instructor,
        refs=[{"kind": "quiz", "id": quiz.id}],
        include_settings=True,
    )
    url = f"/api/v1/courses/{course.id}/assessment-packages/exports/{export_artifact.id}/download/"
    # Bytes do not exist until the generation worker finishes.
    assert _client(instructor).get(url).status_code == 404
    services._handle_export_item(job.items.get(), job)
    export_artifact.refresh_from_db()
    assert _client(ta).get(url).status_code == 403
    response = _client(instructor).get(url)
    assert response.status_code == 200
    assert response["Content-Type"] == "application/zip"
    assert "attachment" in response["Content-Disposition"]
    assert response["Cache-Control"] == "private, no-store"
    assert response["X-Content-Type-Options"] == "nosniff"
