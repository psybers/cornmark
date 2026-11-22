"""Workload measurement command smoke test (P10-05).

Runs the command at minimal scale and verifies the report shape,
end-to-end job success, API probe health, and complete teardown. The
fake-provider fixtures the command mutates are process-global, so they
are restored explicitly.
"""

import json
from collections.abc import Iterator
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command

from apps.accounts.models import User
from apps.courses.models import Course
from apps.lms import fixtures
from apps.lms.fake import FakeLMSAdapter
from apps.lms.models import LmsConnection, Student


@pytest.fixture
def restored_fixtures() -> Iterator[None]:
    saved = (
        fixtures.COURSES,
        fixtures.ASSIGNMENTS,
        fixtures.SUBMISSIONS,
        dict(fixtures.PDF_FILES),
        FakeLMSAdapter.list_roster,
    )
    yield
    (
        fixtures.COURSES,
        fixtures.ASSIGNMENTS,
        fixtures.SUBMISSIONS,
        pdf_files,
        roster,
    ) = saved
    fixtures.PDF_FILES.clear()
    fixtures.PDF_FILES.update(pdf_files)
    FakeLMSAdapter.list_roster = roster  # type: ignore[method-assign]


@pytest.mark.django_db
def test_measure_workload_smoke(tmp_path: Path, restored_fixtures: None) -> None:
    report_path = tmp_path / "report.json"
    out = StringIO()
    call_command(
        "measure_workload",
        students=55,
        questions=1,
        exam_packets=1,
        json_file=str(report_path),
        stdout=out,
    )

    report = json.loads(report_path.read_text())
    assert report["parameters"] == {"students": 55, "questions": 1, "exam_packets": 1}
    assert report["counts"]["students"] == 55
    assert report["counts"]["submissions"] == 55
    assert report["counts"]["grading_results"] == 55
    assert report["counts"]["exam_packets"] == 1
    assert report["counts"]["ocr_job_status"] == "succeeded"

    stages = {s["name"]: s for s in report["stages"]}
    # 55 students force the roster endpoint onto page 2, exercising the
    # absolute-URI ``next`` link path; every API probe must return 200.
    for name in (
        "api:roster",
        "api:jobs",
        "api:grading_matrix",
        "api:grading_queue",
        "api:grading_progress",
        "api:review",
        "api:review_csv",
        "api:export_preview",
        "api:version_workspace",
    ):
        assert stages[name]["http_status"] == 200, name
    for name in ("job:lms.course_metadata", "job:lms.roster_sync", "job:lms.submission_import"):
        assert stages[name]["wall_seconds"] >= 0

    # Teardown removed every measurement row.
    assert not Course.objects.filter(external_course_id="measure-course-1").exists()
    assert not User.objects.filter(email="__measure__@example.invalid").exists()
    assert not LmsConnection.objects.filter(base_url__contains="measure.fake").exists()
    assert not Student.objects.filter(provider_user_id__startswith="__measure__").exists()


@pytest.mark.django_db
def test_measure_workload_teardown_is_connection_scoped(
    tmp_path: Path, restored_fixtures: None
) -> None:
    """Provider IDs are unique only per connection: rows on another
    connection that happen to share the measure IDs must survive."""
    other_instructor = User.objects.create_user(email="other-instructor@example.com", password="pw")
    other_connection = LmsConnection.objects.create(
        owner=other_instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://other.fake.invalid",
    )
    other_course = Course.objects.create(
        name="Other course",
        lms_connection=other_connection,
        external_course_id="measure-course-1",
    )
    other_student = Student.objects.create(
        connection=other_connection,
        provider_user_id="__measure__-student-999",
        name="Decoy Student",
    )

    report_path = tmp_path / "report.json"
    call_command(
        "measure_workload",
        students=2,
        questions=1,
        exam_packets=1,
        json_file=str(report_path),
        stdout=StringIO(),
    )

    # refresh_from_db raises DoesNotExist if teardown removed them.
    other_course.refresh_from_db()
    other_student.refresh_from_db()
    assert other_course.name == "Other course"
    assert other_student.name == "Decoy Student"


@pytest.mark.django_db
def test_measure_workload_fails_when_ocr_job_fails(
    tmp_path: Path, restored_fixtures: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed OCR job must exit the command unsuccessfully so
    automation cannot treat an incomplete run as a pass."""
    from apps.exams import ocr as ocr_module

    def _boom(_pngs: list[bytes]) -> list[dict[str, object]]:
        raise RuntimeError("simulated OCR failure")

    monkeypatch.setattr(ocr_module, "recognize_crops", _boom)

    with pytest.raises(CommandError, match=r"exams\.ocr_match"):
        call_command(
            "measure_workload",
            students=2,
            questions=1,
            exam_packets=1,
            json_file=str(tmp_path / "report.json"),
            stdout=StringIO(),
        )

    # Teardown still ran despite the failure.
    assert not Course.objects.filter(external_course_id="measure-course-1").exists()
