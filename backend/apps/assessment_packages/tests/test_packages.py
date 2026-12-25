"""Portable assessment-package service and security tests."""

import io
import zipfile
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.assessment_packages import services
from apps.assessment_packages.models import AssessmentPackageImportResult
from apps.assessment_packages.package import PackageError, read_package
from apps.courses.models import Course, CourseMember
from apps.jobs.tasks import _run_job_body
from apps.lms.models import Assignment
from apps.pdfassignments.services import create_pdf_assignment
from apps.projects.models import CodeProject, ManualCriterion, ProjectTest
from apps.projects.services import create_project
from apps.quizzes.images import upload_quiz_image
from apps.quizzes.models import Quiz, QuizQuestion
from apps.quizzes.services import create_quiz

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def course(db: None, instructor: User) -> Course:
    course = Course.objects.create(name="Portable source")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    return course


@pytest.fixture
def target_course(db: None, instructor: User) -> Course:
    course = Course.objects.create(name="Portable target")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    return course


def _assignment(course: Course, name: str, points: str = "10") -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id=f"ext-{course.id}-{name}",
        name=name,
        points_possible=Decimal(points),
    )


def _run_job(job_id: int) -> None:
    assert _run_job_body(job_id) is True


def test_zip_reader_rejects_path_traversal() -> None:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", "{}")
        archive.writestr("../evil", "x")
    with pytest.raises(PackageError, match="unsafe file path"):
        read_package(output.getvalue())


def test_project_export_import_roundtrip(
    private_root: Path, course: Course, target_course: Course, instructor: User
) -> None:
    source_assignment = _assignment(course, "Project source", "12")
    project = create_project(
        course=course,
        assignment=source_assignment,
        language="python",
        description="Build the calculator",
        required_packages=["pytest"],
        allow_student_dependencies=True,
    )
    ProjectTest.objects.create(
        project=project,
        name="adds numbers",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("7"),
        visibility=ProjectTest.Visibility.VISIBLE,
        timeout_seconds=30,
        source="def test_add():\n    assert True\n",
        revealed_fields=["output", "source"],
        position=0,
    )
    ManualCriterion.objects.create(
        project=project, name="Style", max_points=Decimal("5"), position=0
    )

    package_bytes = services.build_package_bytes(
        course=course,
        refs=[{"kind": "code_project", "id": project.id}],
        include_settings=True,
    )
    artifact = services.stage_import(
        course=target_course, actor=instructor, filename="project.cornmark.zip", data=package_bytes
    )
    assert artifact.summary["assessments"][0]["counts"] == {"tests": 1, "manual_criteria": 1}
    job, _created = services.start_import(
        artifact=artifact,
        actor=instructor,
        selections=[{"assessment_key": "a1", "create_new": True}],
        apply_teaching_defaults=True,
    )
    _run_job(job.id)

    imported = CodeProject.objects.get(course=target_course)
    assert imported.state == CodeProject.State.DRAFT
    assert imported.assignment.name == "Project source"
    assert imported.assignment.points_possible == Decimal("12")
    assert imported.description == "Build the calculator"
    assert imported.required_packages == ["pytest"]
    assert imported.allow_student_dependencies is True
    assert imported.tests.count() == 1
    assert imported.manual_criteria.count() == 1
    assert imported.tests.get().source.startswith("def test_add")
    result = AssessmentPackageImportResult.objects.get(artifact=artifact)
    assert result.status == AssessmentPackageImportResult.Status.SUCCEEDED
    assert result.created_object_id == imported.id
    target_course.refresh_from_db()
    assert target_course.rubric_default_scoring_mode == course.rubric_default_scoring_mode


def test_quiz_images_and_questions_roundtrip(
    private_root: Path, course: Course, target_course: Course, instructor: User
) -> None:
    source_assignment = _assignment(course, "Quiz source")
    source = create_quiz(
        course=course,
        assignment=source_assignment,
        description="Before you start",
        time_limit_minutes=20,
        paginate_by_group=True,
    )
    image = upload_quiz_image(
        quiz=source,
        data=PNG_BYTES,
        filename="diagram.png",
        content_type="image/png",
        user=instructor,
    )
    image_url = f"/api/v1/courses/{course.id}/quizzes/{source.id}/images/{image.id}/"
    source.description = f"Use this image ![diagram]({image_url})"
    source.save(update_fields=["description"])
    question = QuizQuestion.objects.create(
        quiz=source,
        position=0,
        title="Choose",
        body=f"Pick from ![diagram]({image_url})",
        question_type=QuizQuestion.Type.TRUE_FALSE,
        points=Decimal("10"),
        expected={"answer": True},
    )

    package_bytes = services.build_package_bytes(
        course=course, refs=[{"kind": "quiz", "id": source.id}], include_settings=True
    )
    artifact = services.stage_import(
        course=target_course, actor=instructor, filename="quiz.cornmark.zip", data=package_bytes
    )
    target = _assignment(target_course, "Quiz target")
    job, _created = services.start_import(
        artifact=artifact,
        actor=instructor,
        selections=[{"assessment_key": "a1", "target_assignment_id": target.id}],
        apply_teaching_defaults=False,
    )
    _run_job(job.id)

    imported = Quiz.objects.get(course=target_course, assignment=target)
    assert imported.state == Quiz.State.DRAFT
    assert imported.time_limit_minutes == 20
    assert imported.paginate_by_group is True
    assert imported.images.count() == 1
    imported_image = imported.images.get()
    new_url = (
        f"/api/v1/courses/{target_course.id}/quizzes/{imported.id}/images/{imported_image.id}/"
    )
    assert new_url in imported.description
    assert image_url not in imported.description
    copied_question = imported.questions.get()
    assert copied_question.title == question.title
    assert copied_question.expected == {"answer": True}
    assert new_url in copied_question.body


def test_partial_import_independent_failure(
    private_root: Path, course: Course, target_course: Course, instructor: User
) -> None:
    quiz_assignment = _assignment(course, "Quiz part")
    quiz = create_quiz(course=course, assignment=quiz_assignment)
    project_assignment = _assignment(course, "Project part")
    project = create_project(course=course, assignment=project_assignment)
    package_bytes = services.build_package_bytes(
        course=course,
        refs=[{"kind": "quiz", "id": quiz.id}, {"kind": "code_project", "id": project.id}],
        include_settings=True,
    )
    artifact = services.stage_import(
        course=target_course, actor=instructor, filename="both.cornmark.zip", data=package_bytes
    )
    quiz_target = _assignment(target_course, "Quiz target")
    project_target = _assignment(target_course, "Project target")
    job, _created = services.start_import(
        artifact=artifact,
        actor=instructor,
        selections=[
            {"assessment_key": "a1", "target_assignment_id": quiz_target.id},
            {"assessment_key": "a2", "target_assignment_id": project_target.id},
        ],
        apply_teaching_defaults=False,
    )
    # Simulate a race after planning: the quiz target becomes configured
    # before the worker reaches that item. The project item must still succeed.
    create_pdf_assignment(course=target_course, assignment=quiz_target)
    _run_job(job.id)

    results = {
        r.assessment_key: r for r in AssessmentPackageImportResult.objects.filter(artifact=artifact)
    }
    assert results["a1"].status == AssessmentPackageImportResult.Status.FAILED
    assert results["a2"].status == AssessmentPackageImportResult.Status.SUCCEEDED
    assert CodeProject.objects.filter(course=target_course, assignment=project_target).exists()
    job.refresh_from_db()
    assert job.status == job.Status.FAILED


def test_policy_settings_can_be_omitted_while_structure_roundtrips(
    private_root: Path, course: Course, target_course: Course, instructor: User
) -> None:
    source_assignment = _assignment(course, "Scheduled quiz")
    source = create_quiz(
        course=course,
        assignment=source_assignment,
        open_at=timezone.now() + timedelta(days=1),
        due_at=timezone.now() + timedelta(days=2),
        time_limit_minutes=15,
    )
    data = services.build_package_bytes(
        course=course, refs=[{"kind": "quiz", "id": source.id}], include_settings=False
    )
    artifact = services.stage_import(
        course=target_course, actor=instructor, filename="quiz.zip", data=data
    )
    target = _assignment(target_course, "Unscheduled target")
    job, _created = services.start_import(
        artifact=artifact,
        actor=instructor,
        selections=[{"assessment_key": "a1", "target_assignment_id": target.id}],
        apply_teaching_defaults=False,
    )
    _run_job(job.id)
    imported = Quiz.objects.get(course=target_course, assignment=target)
    assert imported.time_limit_minutes == 15
    assert imported.open_at is None
    assert imported.due_at is None
    assert imported.allow_late_submissions is False


def test_ta_import_permissions_and_existing_target(
    private_root: Path, course: Course, target_course: Course, instructor: User
) -> None:
    """TAs can import into existing targets, but instructor-only actions stay closed."""
    from rest_framework import exceptions

    ta = User.objects.create_user(email="import-ta@example.com", password="pw")
    CourseMember.objects.create(course=target_course, user=ta, role=CourseMember.Role.TA)
    source_assignment = _assignment(course, "Quiz source")
    quiz = create_quiz(course=course, assignment=source_assignment)
    data = services.build_package_bytes(
        course=course, refs=[{"kind": "quiz", "id": quiz.id}], include_settings=True
    )
    artifact = services.stage_import(course=target_course, actor=ta, filename="quiz.zip", data=data)

    with pytest.raises(exceptions.PermissionDenied):
        services.start_import(
            artifact=artifact,
            actor=ta,
            selections=[{"assessment_key": "a1", "target_assignment_id": 1}],
            apply_teaching_defaults=True,
        )
    with pytest.raises(exceptions.PermissionDenied):
        services.start_import(
            artifact=artifact,
            actor=ta,
            selections=[{"assessment_key": "a1", "create_new": True}],
            apply_teaching_defaults=False,
        )

    target = _assignment(target_course, "TA target")
    job, _created = services.start_import(
        artifact=artifact,
        actor=ta,
        selections=[{"assessment_key": "a1", "target_assignment_id": target.id}],
        apply_teaching_defaults=False,
    )
    _run_job(job.id)
    assert Quiz.objects.filter(
        course=target_course, assignment=target, state=Quiz.State.DRAFT
    ).exists()
    result = AssessmentPackageImportResult.objects.get(artifact=artifact)
    assert result.status == AssessmentPackageImportResult.Status.SUCCEEDED


def test_staged_import_expires_and_cleanup(
    private_root: Path, course: Course, instructor: User, settings: Any
) -> None:
    assignment = _assignment(course, "Quiz")
    quiz = create_quiz(course=course, assignment=assignment)
    data = services.build_package_bytes(
        course=course, refs=[{"kind": "quiz", "id": quiz.id}], include_settings=True
    )
    artifact = services.stage_import(course=course, actor=instructor, filename="q.zip", data=data)
    key = artifact.object_key
    artifact.expires_at = timezone.now() - timedelta(minutes=1)
    artifact.save(update_fields=["expires_at"])
    from apps.assessment_packages.tasks import cleanup_expired_artifacts
    from apps.storage import default_store

    assert cleanup_expired_artifacts() == 1
    artifact.refresh_from_db()
    assert artifact.object_key == ""
    assert not default_store.exists(key)


def test_exam_template_and_outline_roundtrip(
    private_root: Path, course: Course, target_course: Course, instructor: User
) -> None:
    from apps.assignments.services import create_question
    from apps.exams.models import ExamTemplate
    from apps.exams.services import create_template
    from apps.lms.fixtures import EXAM_PDF_3PAGE

    target_course.last_roster_sync_at = timezone.now()
    target_course.save(update_fields=["last_roster_sync_at"])
    source_assignment = _assignment(course, "Exam source", "10")
    template = create_template(
        assignment=source_assignment, actor=instructor, pdf_bytes=EXAM_PDF_3PAGE
    )
    leaf = create_question(assignment=source_assignment, title="Q1", points="10")
    # Signed draft rubric/manual values are legitimate editor state and must
    # survive the portable decimal-string representation unchanged.
    from apps.assignments.models import RubricEntry

    leaf.scoring_mode = "deductive"
    leaf.save(update_fields=["scoring_mode"])
    RubricEntry.objects.create(
        question=leaf,
        kind=RubricEntry.Kind.ITEM,
        title="Penalty",
        points=Decimal("-1.25"),
        position=0,
    )
    manual = create_question(assignment=source_assignment, title="Manual", points="1")
    manual.scoring_mode = "manual"
    manual.manual_base = Decimal("-0.50")
    manual.allow_negative = True
    manual.save(update_fields=["scoring_mode", "manual_base", "allow_negative"])
    version = template.versions.get()
    version.applicable_questions = [leaf.id]
    version.save(update_fields=["applicable_questions"])
    revision = version.current_revision
    assert revision is not None
    revision.regions = [
        {"kind": "question", "page": 0, "rect": [0.1, 0.1, 0.5, 0.3], "question_id": leaf.id}
    ]
    revision.save(update_fields=["regions"])

    data = services.build_package_bytes(
        course=course, refs=[{"kind": "exam", "id": source_assignment.id}], include_settings=True
    )
    artifact = services.stage_import(
        course=target_course, actor=instructor, filename="exam.zip", data=data
    )
    target = _assignment(target_course, "Exam target", "10")
    job, _created = services.start_import(
        artifact=artifact,
        actor=instructor,
        selections=[{"assessment_key": "a1", "target_assignment_id": target.id}],
        apply_teaching_defaults=False,
    )
    _run_job(job.id)

    imported_template = ExamTemplate.objects.get(assignment=target)
    imported_version = imported_template.versions.get()
    imported_revision = imported_version.current_revision
    assert imported_revision is not None
    assert imported_revision.page_count == revision.page_count
    assert imported_revision.sha256 == revision.sha256
    copied_leaf = target.outline_questions.get(title="Q1")
    assert copied_leaf.scoring_mode == "deductive"
    assert copied_leaf.rubric_entries.get(title="Penalty").points == Decimal("-1.25")
    copied_manual = target.outline_questions.get(title="Manual")
    assert copied_manual.scoring_mode == "manual"
    assert copied_manual.manual_base == Decimal("-0.50")
    assert copied_manual.allow_negative is True
    assert imported_version.applicable_questions == [copied_leaf.id]
    assert imported_revision.regions[0]["question_id"] == copied_leaf.id
    target.refresh_from_db()
    assert target.ingestion_mode == "uploaded_scans"


def test_fixed_pdf_template_roundtrip(
    private_root: Path, course: Course, target_course: Course, instructor: User
) -> None:
    from apps.assignments.services import create_question
    from apps.lms.fixtures import EXAM_PDF_3PAGE
    from apps.pdfassignments.models import PdfAssignment, PdfTemplate, SubmissionFormat
    from apps.pdfassignments.templates import create_template

    source_assignment = _assignment(course, "PDF source", "10")
    pdf = create_pdf_assignment(
        course=course,
        assignment=source_assignment,
        submission_format=SubmissionFormat.FIXED,
        description="Upload your work",
    )
    leaf = create_question(assignment=source_assignment, title="Q1", points="10")
    template = create_template(pdf=pdf, actor=instructor, pdf_bytes=EXAM_PDF_3PAGE)
    revision = template.current_revision
    assert revision is not None
    revision.regions = [
        {"kind": "question", "page": 0, "rect": [0.1, 0.1, 0.5, 0.3], "question_id": leaf.id}
    ]
    revision.save(update_fields=["regions"])

    data = services.build_package_bytes(
        course=course, refs=[{"kind": "pdf_assignment", "id": pdf.id}], include_settings=True
    )
    artifact = services.stage_import(
        course=target_course, actor=instructor, filename="pdf.zip", data=data
    )
    target = _assignment(target_course, "PDF target", "10")
    job, _created = services.start_import(
        artifact=artifact,
        actor=instructor,
        selections=[{"assessment_key": "a1", "target_assignment_id": target.id}],
        apply_teaching_defaults=False,
    )
    _run_job(job.id)

    imported = PdfAssignment.objects.get(course=target_course, assignment=target)
    assert imported.state == PdfAssignment.State.DRAFT
    assert imported.submission_format == SubmissionFormat.FIXED
    imported_template = PdfTemplate.objects.get(pdf=imported)
    imported_revision = imported_template.current_revision
    assert imported_revision is not None
    assert imported_revision.sha256 == revision.sha256
    copied_leaf = target.outline_questions.get(title="Q1")
    assert imported_revision.regions[0]["question_id"] == copied_leaf.id
    assert imported.description == "Upload your work"


def test_zip_reader_normalizes_corrupt_member_errors() -> None:
    """Corrupt/deflated members must surface as PackageError, never 500s."""
    from apps.assessment_packages.package import (
        FORMAT,
        FORMAT_VERSION,
        asset_manifest_entry,
        write_package,
    )

    asset_id = "asset1"
    data = PNG_BYTES
    meta = asset_manifest_entry(
        asset_id=asset_id,
        assessment_key="a1",
        filename="image.png",
        content_type="image/png",
        data=data,
        extension="png",
    )
    good = write_package(
        assessments=[
            {
                "key": "a1",
                "kind": "quiz",
                "name": "Quiz",
                "points_possible": "10",
                "settings": {},
                "payload": {},
                "assets": [meta],
            }
        ],
        assets={asset_id: data},
        includes_settings=True,
    )
    # Flip bytes inside the stored asset payload so the CRC no longer matches.
    corrupted = bytearray(good)
    offset = bytes(good).find(PNG_BYTES[:16])
    assert offset > 0
    corrupted[offset + 20] ^= 0xFF
    with pytest.raises(PackageError, match="not a valid CornMark package"):
        read_package(bytes(corrupted))
    assert FORMAT == "cornmark-assessment-package" and FORMAT_VERSION == 1


def test_write_package_preflights_reader_limits() -> None:
    """Generation must refuse packages the reader/importer would reject."""
    import json

    from apps.assessment_packages.package import MAX_ASSETS, write_package

    base: dict[str, Any] = {
        "key": "a1",
        "kind": "quiz",
        "name": "Quiz",
        "points_possible": "10",
        "settings": {},
        "payload": {},
        "assets": [],
    }
    with pytest.raises(PackageError, match="between 1 and 100"):
        write_package(assessments=[], assets={}, includes_settings=True)
    with pytest.raises(PackageError, match="between 1 and 100"):
        write_package(
            assessments=[dict(base, key=f"a{i}") for i in range(101)],
            assets={},
            includes_settings=True,
        )
    too_many_assets = dict(base)
    too_many_assets["assets"] = [
        {
            "id": f"asset{i}",
            "path": f"assets/a1/asset{i}.png",
            "filename": "x.png",
            "content_type": "image/png",
            "size_bytes": 1,
            "sha256": "0" * 64,
        }
        for i in range(1, MAX_ASSETS + 2)
    ]
    with pytest.raises(PackageError, match="too many files"):
        write_package(
            assessments=[too_many_assets],
            assets={f"asset{i}": b"x" for i in range(1, MAX_ASSETS + 2)},
            includes_settings=True,
        )
    huge = dict(base)
    huge["payload"] = {"blob": "x" * (5 * 1024 * 1024)}
    with pytest.raises(PackageError, match="too large"):
        write_package(assessments=[huge], assets={}, includes_settings=True)
    assert json.dumps({}) == "{}"


def test_export_roundtrip_preflight_rejects_extreme_content() -> None:
    """Structural caps shared with importers fail at export time."""
    from apps.assessment_packages.transfer import validate_export_roundtrip

    with pytest.raises(PackageError, match="template versions"):
        validate_export_roundtrip(
            "exam",
            {
                "outline": {"questions": []},
                "template": {"versions": [{"key": f"v{i}"} for i in range(101)]},
            },
        )
    with pytest.raises(PackageError, match="too many images"):
        validate_export_roundtrip(
            "quiz",
            {"questions": [], "images": [{"asset_id": f"asset{i}"} for i in range(101)]},
        )
    # Content within the caps passes quietly.
    validate_export_roundtrip("exam", {"outline": {"questions": []}, "template": {"versions": []}})
    validate_export_roundtrip("quiz", {"questions": [], "images": []})
