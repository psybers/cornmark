"""P32 grouping for fixed-length PDF assignments (ADR 0120).

Covers eligibility extension, run pinning, per-version region
resolution, the answer-evaluation pipeline reading student-upload
files, and template-revision staleness.
"""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.exams import ocr as exam_ocr
from apps.grouping import services
from apps.grouping.models import (
    AnswerGroup,
    AnswerGroupMember,
    AnswerRecognition,
    AnswerStatus,
    RunStatus,
)
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)
from apps.pdfassignments import services as pdf_services
from apps.pdfassignments import templates as template_services
from apps.pdfassignments.models import (
    PdfTemplate,
    PdfTemplateRevision,
    SubmissionFormat,
)
from apps.lms.pdf_fixtures import PdfPage, build_pdf


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner-pg@example.com", password="pw")


@pytest.fixture
def connection(db: None, owner: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://fake.example.com",
        status=LmsConnection.Status.ACTIVE,
    )


@pytest.fixture
def course(db: None, connection: LmsConnection) -> Course:
    return Course.objects.create(name="Bio 101", lms_connection=connection)


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-pg1",
        name="Fixed worksheet",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def instructor(db: None, course: Course) -> User:
    user = User.objects.create_user(email="instructor-pg@example.com", password="pw")
    CourseMember.objects.create(course=course, user=user, role=CourseMember.Role.INSTRUCTOR)
    return user


@pytest.fixture
def question(assignment: Assignment) -> Question:
    return Question.objects.create(
        assignment=assignment, title="Question 1", points=Decimal("5"), position=0
    )


@pytest.fixture
def fixed_pdf(course: Course, assignment: Assignment) -> Any:
    return pdf_services.create_pdf_assignment(
        course=course, assignment=assignment, submission_format=SubmissionFormat.FIXED
    )


TEMPLATE_BYTES = build_pdf([PdfPage("Template"), PdfPage("P2")])


@pytest.fixture
def revision(fixed_pdf: Any, instructor: User, question: Question) -> PdfTemplateRevision:
    template = template_services.create_template(
        pdf=fixed_pdf, actor=instructor, pdf_bytes=TEMPLATE_BYTES
    )
    rev = template_services.create_revision(
        template=template,
        actor=instructor,
        expected_revision_id=template.current_revision_id,
        regions=[
            {
                "kind": "question",
                "page": 0,
                "rect": [0.1, 0.6, 0.8, 0.3],
                "question_id": question.pk,
            }
        ],
    )
    return rev


def _student_upload(
    assignment: Assignment,
    course: Course,
    connection: LmsConnection,
    tag: str,
    *,
    revision: PdfTemplateRevision | None,
    page_count: int = 2,
    state: str = Submission.State.SUBMITTED,
    excused: bool = False,
    source_type: str = SubmissionVersion.SourceType.STUDENT_UPLOAD,
) -> SubmissionVersion:
    st = Student.objects.create(
        connection=connection, provider_user_id=f"u-{tag}", name=f"Student {tag}"
    )
    enrollment = Enrollment.objects.create(course=course, student=st)
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=state
    )
    version = SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=source_type,
        excused=excused,
        provider_submission_id=f"prov-{tag}",
        template_revision=revision,
    )
    key = f"uploads/{course.pk}/{assignment.pk}/{submission.pk}/{tag}.pdf"
    from apps.storage import default_store as store

    store.put(key, b"%PDF-student-upload")
    SubmissionFile.objects.create(
        version=version,
        position=0,
        provider_file_id=f"file-{tag}",
        filename=f"{tag}.pdf",
        content_type="application/pdf",
        size_bytes=100,
        object_key=key,
        sha256="f" * 64,
        page_count=page_count,
    )
    return version


# --- eligibility --------------------------------------------------------------


@pytest.mark.django_db
def test_eligible_versions_include_fixed_student_uploads(
    assignment: Assignment,
    fixed_pdf: Any,
    revision: PdfTemplateRevision,
    course: Course,
    connection: LmsConnection,
) -> None:
    good = _student_upload(assignment, course, connection, "ok", revision=revision)
    _student_upload(
        assignment, course, connection, "exc", revision=revision, excused=True
    )
    _student_upload(
        assignment, course, connection, "miss", revision=revision, state=Submission.State.MISSING
    )
    versions = services.eligible_versions(assignment=assignment)
    assert [v.pk for v in versions] == [good.pk]


@pytest.mark.django_db
def test_eligible_versions_exclude_variable_pdf(
    course: Course, connection: LmsConnection
) -> None:
    variable_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-var",
        name="Variable worksheet",
        points_possible=Decimal("10"),
    )
    pdf_services.create_pdf_assignment(course=course, assignment=variable_assignment)
    versions = services.eligible_versions(assignment=variable_assignment)
    assert versions == []


# --- run creation -------------------------------------------------------------


@pytest.mark.django_db
def test_create_run_rejects_variable_pdf(
    course: Course, connection: LmsConnection, instructor: User
) -> None:
    variable_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-var2",
        name="Variable worksheet",
        points_possible=Decimal("10"),
    )
    pdf_services.create_pdf_assignment(course=course, assignment=variable_assignment)
    q = Question.objects.create(
        assignment=variable_assignment, title="Q", points=Decimal("1"), position=0
    )
    with pytest.raises(exceptions.ValidationError):
        services.create_run(assignment=variable_assignment, question=q, actor=instructor)


@pytest.mark.django_db
def test_create_run_pins_pdf_template(
    assignment: Assignment,
    fixed_pdf: Any,
    revision: PdfTemplateRevision,
    question: Question,
    instructor: User,
    course: Course,
    connection: LmsConnection,
) -> None:
    version = _student_upload(assignment, course, connection, "pin", revision=revision)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    pins = run.pins or {}
    assert pins["template_source"] == "pdf_template"
    assert pins["template_revision_id"] == revision.pk
    assert pins["region"]["question_id"] == question.pk
    assert pins["region_error"] == ""
    vp = pins["version_regions"][str(revision.pk)]
    assert vp["revision_id"] == revision.pk
    assert vp["region"]["question_id"] == question.pk
    assert run.total_answers == 1
    assert run.status == RunStatus.QUEUED
    assert version.pk is not None


@pytest.mark.django_db
def test_create_run_no_region_marks_region_error(
    assignment: Assignment,
    fixed_pdf: Any,
    instructor: User,
    course: Course,
    connection: LmsConnection,
) -> None:
    # Template exists but marks no region for this question.
    other_question = Question.objects.create(
        assignment=assignment, title="Other", points=Decimal("5"), position=1
    )
    template = template_services.create_template(
        pdf=fixed_pdf, actor=instructor, pdf_bytes=TEMPLATE_BYTES
    )
    _student_upload(
        assignment,
        course,
        connection,
        "noreg",
        revision=None,
    )
    run = services.create_run(assignment=assignment, question=other_question, actor=instructor)
    assert (run.pins or {})["region_error"] == "no_marked_region"
    assert template.current_revision is not None


# --- answer evaluation --------------------------------------------------------


def _stub_pipeline(
    monkeypatch: pytest.MonkeyPatch,
    *,
    dark_coverage: float = 0.05,
    texts: list[str] | None = None,
) -> None:
    def fake_extract(pdf_bytes: bytes, **kwargs: Any) -> list[dict[str, Any]]:
        return [
            {
                "kind": str(r.get("kind", "region")),
                "png": b"PNG",
                "ink_png": None,
                "mask_png": None,
            }
            for r in kwargs["regions"]
        ]

    queue = list(texts or [])

    def fake_recognize(
        pngs: list[bytes], *, tag: str = "identity", mode: str = "full"
    ) -> list[dict[str, Any]]:
        if tag == "answer-noise":
            return [{"text": "", "confidence": 1.0} for _ in pngs]
        return [{"text": queue.pop(0) if queue else "", "confidence": 0.9} for _ in pngs]

    def fake_assess(pngs: list[bytes]) -> list[dict[str, Any]]:
        return [{"dark_coverage": dark_coverage, "red_coverage": 0.0} for _ in pngs]

    monkeypatch.setattr(services, "extract_crops", fake_extract)
    monkeypatch.setattr(exam_ocr, "recognize_crops", fake_recognize)
    monkeypatch.setattr(exam_ocr, "assess_crops", fake_assess)
    monkeypatch.setattr(exam_ocr, "engine_version", lambda: "3.10.0-test")


@pytest.fixture
def stored_template(revision: PdfTemplateRevision) -> None:
    from apps.storage import default_store as store

    store.put(revision.object_key, b"%PDF-fake-template")


@pytest.mark.django_db
def test_evaluate_answer_pdf_upload_groups_equivalent_answers(
    private_root: Path,
    assignment: Assignment,
    fixed_pdf: Any,
    revision: PdfTemplateRevision,
    stored_template: None,
    question: Question,
    instructor: User,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    v1 = _student_upload(assignment, course, connection, "eq1", revision=revision)
    v2 = _student_upload(assignment, course, connection, "eq2", revision=revision)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    run.status = RunStatus.RUNNING
    run.save(update_fields=["status"])
    _stub_pipeline(monkeypatch, texts=["1/2", "0.5"])
    for version in (v1, v2):
        services._persist_outcome(run, version, services._evaluate_answer(run, version))
    run.refresh_from_db()
    assert run.processed_answers == 2
    assert run.status == RunStatus.SUCCEEDED
    group = AnswerGroup.objects.get(run=run)
    assert set(
        AnswerGroupMember.objects.filter(group=group).values_list(
            "submission_version_id", flat=True
        )
    ) == {v1.pk, v2.pk}
    recs = AnswerRecognition.objects.filter(run=run)
    assert set(recs.values_list("comparison_key", flat=True)) == {"math:1/2"}
    # ADR 0120: packet provenance stays null/empty for student uploads.
    assert all(rec.packet_id is None for rec in recs)
    assert set(recs.values_list("packet_sha256", flat=True)) == {""}
    assert all(rec.crop_object_key for rec in recs)


@pytest.mark.django_db
def test_evaluate_answer_pdf_page_out_of_range(
    private_root: Path,
    assignment: Assignment,
    fixed_pdf: Any,
    revision: PdfTemplateRevision,
    stored_template: None,
    question: Question,
    instructor: User,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The region lives on page 0; a one-page upload is fine, but a
    # region beyond the document is unsupported — never cropped.
    region_revision = revision
    version = _student_upload(
        assignment, course, connection, "oor", revision=region_revision, page_count=2
    )
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    run.status = RunStatus.RUNNING
    run.save(update_fields=["status"])
    _stub_pipeline(monkeypatch, texts=["x"])
    # Force the region to a page beyond the upload's count.
    run.pins = dict(run.pins or {})
    run.pins["region"] = {**run.pins["region"], "page": 5}
    key = str(revision.pk)
    run.pins["version_regions"] = {
        key: {**run.pins["version_regions"][key], "region": {**run.pins["region"]}}
    }
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNSUPPORTED
    assert outcome["detail"] == "region_page_out_of_range"


@pytest.mark.django_db
def test_evaluate_answer_pdf_revision_missing_region(
    private_root: Path,
    assignment: Assignment,
    fixed_pdf: Any,
    instructor: User,
    question: Question,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Template exists but never marked the question → unsupported.
    template_services.create_template(pdf=fixed_pdf, actor=instructor, pdf_bytes=TEMPLATE_BYTES)
    version = _student_upload(assignment, course, connection, "noreg", revision=None)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    run.status = RunStatus.RUNNING
    run.save(update_fields=["status"])
    _stub_pipeline(monkeypatch, texts=["x"])
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNSUPPORTED
    assert outcome["detail"] == "no_marked_region"


# --- staleness ----------------------------------------------------------------


@pytest.mark.django_db
def test_template_revision_creation_marks_run_stale(
    assignment: Assignment,
    fixed_pdf: Any,
    revision: PdfTemplateRevision,
    stored_template: None,
    question: Question,
    instructor: User,
    course: Course,
    connection: LmsConnection,
) -> None:
    _student_upload(assignment, course, connection, "stale", revision=revision)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    assert run.stale is False
    template = PdfTemplate.objects.get(pdf=fixed_pdf)
    template_services.create_revision(
        template=template,
        actor=instructor,
        expected_revision_id=template.current_revision_id,
        regions=[],
    )
    run.refresh_from_db()
    assert run.stale is True


@pytest.mark.django_db
def test_compute_stale_reasons_fresh_pdf_run(
    assignment: Assignment,
    fixed_pdf: Any,
    revision: PdfTemplateRevision,
    stored_template: None,
    question: Question,
    instructor: User,
    course: Course,
    connection: LmsConnection,
) -> None:
    _student_upload(assignment, course, connection, "fresh", revision=revision)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    assert services.compute_stale_reasons(run) == []


# --- supports_answer_groups flags ---------------------------------------------


@pytest.mark.django_db
def test_supports_answer_groups_for_fixed_pdf(fixed_pdf: Any, assignment: Assignment) -> None:
    assignment.refresh_from_db()
    assert pdf_services.supports_answer_groups(assignment) is True


@pytest.mark.django_db
def test_supports_answer_groups_not_for_variable_pdf(course: Course) -> None:
    variable_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-var3",
        name="Variable",
        points_possible=Decimal("10"),
    )
    pdf_services.create_pdf_assignment(course=course, assignment=variable_assignment)
    variable_assignment.refresh_from_db()
    assert pdf_services.supports_answer_groups(variable_assignment) is False
