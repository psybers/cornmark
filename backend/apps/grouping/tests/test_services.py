"""P12-01 grouping services: eligibility, states, exactly-once accounting."""

from decimal import Decimal
from typing import Any

import pytest
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.exams import ocr as exam_ocr
from apps.exams.models import (
    ExamPacket,
    ExamTemplate,
    PacketStatus,
    ScanBatch,
    TemplateRevision,
)
from apps.grouping import services
from apps.grouping.models import (
    AnswerGroup,
    AnswerGroupMember,
    AnswerKind,
    AnswerRecognition,
    AnswerStatus,
    GroupOrigin,
    RunStatus,
)
from apps.jobs.models import Job, JobItem
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)
from config.exceptions import ConflictError


@pytest.fixture
def private_root(tmp_path: Any, settings: Any) -> Any:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner-g@example.com", password="pw")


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
        external_assignment_id="ext-g1",
        name="Exam 1",
        points_possible=Decimal("10"),
        ingestion_mode="uploaded_scans",
    )


@pytest.fixture
def instructor(db: None, course: Course) -> User:
    user = User.objects.create_user(email="instructor-g@example.com", password="pw")
    CourseMember.objects.create(course=course, user=user, role=CourseMember.Role.INSTRUCTOR)
    return user


@pytest.fixture
def question(assignment: Assignment) -> Question:
    return Question.objects.create(
        assignment=assignment, title="Question 1", points=Decimal("5"), position=0
    )


@pytest.fixture
def template(assignment: Assignment, instructor: User) -> ExamTemplate:
    return ExamTemplate.objects.create(assignment=assignment, created_by=instructor)


def _make_revision(
    template: ExamTemplate,
    instructor: User,
    regions: list[dict[str, Any]] | None = None,
) -> TemplateRevision:
    """Attach a current revision; ``question_id`` patched to the real leaf."""
    rev = TemplateRevision.objects.create(
        template=template,
        revision=1,
        object_key=f"templates/{template.pk}/rev1.pdf",
        sha256="a" * 64,
        page_count=3,
        page_dimensions=[[612, 792]] * 3,
        regions=regions or [],
        created_by=instructor,
    )
    template.current_revision = rev
    template.save(update_fields=["current_revision"])
    return rev


def _region_for(question: Question) -> dict[str, Any]:
    return {
        "kind": "question",
        "page": 0,
        "rect": [0.1, 0.6, 0.8, 0.3],
        "question_id": question.pk,
    }


@pytest.fixture
def revision(template: ExamTemplate, instructor: User, question: Question) -> TemplateRevision:
    return _make_revision(template, instructor, regions=[_region_for(question)])


@pytest.fixture
def packet(template: ExamTemplate, assignment: Assignment, instructor: User) -> ExamPacket:
    batch = ScanBatch.objects.create(
        template=template,
        uploaded_by=instructor,
        object_key=f"batches/{template.pk}/scan.pdf",
        sha256="b" * 64,
        page_count=3,
        status="ready",
    )
    return ExamPacket.objects.create(
        template=template,
        assignment=assignment,
        batch=batch,
        packet_index=0,
        page_map=[0, 1, 2],
        object_key=f"packets/{template.pk}/p0.pdf",
        sha256="c" * 64,
        status=PacketStatus.CONFIRMED,
    )


def _student(connection: LmsConnection, course: Course, tag: str) -> Student:
    st = Student.objects.create(
        connection=connection, provider_user_id=f"u-{tag}", name=f"Student {tag}"
    )
    Enrollment.objects.create(course=course, student=st)
    return st


def _answer(
    assignment: Assignment,
    course: Course,
    connection: LmsConnection,
    tag: str,
    *,
    packet: ExamPacket | None = None,
    state: str = Submission.State.SUBMITTED,
    superseded: bool = False,
    excused: bool = False,
    source_type: str = SubmissionVersion.SourceType.UPLOADED_EXAM,
) -> SubmissionVersion:
    st = _student(connection, course, tag)
    enrollment = Enrollment.objects.get(course=course, student=st)
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=state
    )
    return SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=source_type,
        exam_packet=packet,
        superseded=superseded,
        excused=excused,
        provider_submission_id=f"prov-{tag}",
    )


# --- eligibility ---------------------------------------------------------------


@pytest.mark.django_db
def test_eligible_versions_requires_uploaded_scans(course: Course, question: Question) -> None:
    canvas_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-canvas",
        name="Canvas exam",
        points_possible=Decimal("10"),
        ingestion_mode="lms_submissions",
    )
    assert services.eligible_versions(assignment=canvas_assignment) == []
    # The uploaded-scans assignment has no submissions yet → empty too.
    assert (
        services.eligible_versions(assignment=Assignment.objects.get(pk=question.assignment_id))
        == []
    )


@pytest.mark.django_db
def test_eligible_versions_scopes_to_active_acknowledged(
    assignment: Assignment,
    course: Course,
    connection: LmsConnection,
    packet: ExamPacket,
) -> None:
    good = _answer(assignment, course, connection, "ok", packet=packet)
    # Missing and excluded submissions are not answers.
    _answer(assignment, course, connection, "miss", state=Submission.State.MISSING)
    _answer(assignment, course, connection, "excl", state=Submission.State.EXCLUDED)
    # Superseded and excused versions are not answers.
    _answer(assignment, course, connection, "sup", packet=packet, superseded=True)
    _answer(assignment, course, connection, "exc", packet=packet, excused=True)
    # A non-uploaded version stays in the universe but evaluates
    # ``unsupported`` (no exam packet) rather than being silently absent.
    canvas_version = _answer(
        assignment,
        course,
        connection,
        "cnv",
        packet=None,
        source_type=SubmissionVersion.SourceType.LMS,
    )
    versions = services.eligible_versions(assignment=assignment)
    assert {v.pk for v in versions} == {good.pk, canvas_version.pk}


@pytest.mark.django_db
def test_pending_replacement_keeps_acknowledged_version(
    assignment: Assignment,
    course: Course,
    connection: LmsConnection,
    packet: ExamPacket,
) -> None:
    st = _student(connection, course, "pend")
    enrollment = Enrollment.objects.get(course=course, student=st)
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    v1 = SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=SubmissionVersion.SourceType.UPLOADED_EXAM,
        exam_packet=packet,
        provider_submission_id="p1",
    )
    SubmissionVersion.objects.create(
        submission=submission,
        attempt=2,
        source_type=SubmissionVersion.SourceType.UPLOADED_EXAM,
        exam_packet=packet,
        provider_submission_id="p2",
    )
    submission.pending_replacement = True
    submission.save(update_fields=["pending_replacement"])
    versions = services.eligible_versions(assignment=assignment)
    assert [v.pk for v in versions] == [v1.pk]


# --- run creation ---------------------------------------------------------------


@pytest.mark.django_db
def test_create_run_rejects_canvas_ingestion(
    course: Course, question: Question, instructor: User
) -> None:
    canvas_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-canvas2",
        name="Canvas exam",
        points_possible=Decimal("10"),
    )
    q = Question.objects.create(
        assignment=canvas_assignment, title="Q", points=Decimal("1"), position=0
    )
    with pytest.raises(exceptions.ValidationError):
        services.create_run(assignment=canvas_assignment, question=q, actor=instructor)


@pytest.mark.django_db
def test_create_run_empty_universe_completes(
    assignment: Assignment, question: Question, instructor: User
) -> None:
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    assert run.status == RunStatus.SUCCEEDED
    assert run.total_answers == 0
    assert run.finished_at is not None


@pytest.mark.django_db
def test_create_run_pins_region_and_config(
    assignment: Assignment,
    question: Question,
    instructor: User,
    revision: TemplateRevision,
    packet: ExamPacket,
    course: Course,
    connection: LmsConnection,
) -> None:
    _answer(assignment, course, connection, "a1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    assert run.status == RunStatus.QUEUED
    assert run.total_answers == 1
    pins = run.pins
    assert pins["region"]["question_id"] == question.pk
    assert pins["template_revision_id"] == revision.pk
    assert pins["answer_kind"] == AnswerKind.SHORT_ANSWER
    assert pins["processing_version"] == services.GROUPING_PIPELINE_VERSION


@pytest.mark.django_db
def test_single_region_rule_multiple_regions_unsupported(
    assignment: Assignment,
    question: Question,
    instructor: User,
    template: ExamTemplate,
    course: Course,
    connection: LmsConnection,
    packet: ExamPacket,
) -> None:
    region = _region_for(question)
    _make_revision(
        template,
        instructor,
        regions=[region, dict(region, rect=[0.1, 0.1, 0.3, 0.2])],
    )
    version = _answer(assignment, course, connection, "a2", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    assert run.pins["region_error"] == "multiple_marked_regions"
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNSUPPORTED
    assert outcome["detail"] == "multiple_marked_regions"


@pytest.mark.django_db
def test_no_marked_region_unsupported(
    assignment: Assignment,
    question: Question,
    instructor: User,
    template: ExamTemplate,
    course: Course,
    connection: LmsConnection,
    packet: ExamPacket,
) -> None:
    _make_revision(template, instructor, regions=[])
    version = _answer(assignment, course, connection, "a3", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    assert run.pins["region_error"] == "no_marked_region"
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNSUPPORTED


@pytest.mark.django_db
def test_unconfirmed_packet_unsupported(
    assignment: Assignment,
    question: Question,
    instructor: User,
    revision: TemplateRevision,
    template: ExamTemplate,
    course: Course,
    connection: LmsConnection,
) -> None:
    batch = ScanBatch.objects.create(
        template=template,
        uploaded_by=instructor,
        object_key="batches/x.pdf",
        sha256="d" * 64,
        page_count=3,
        status="ready",
    )
    candidate = ExamPacket.objects.create(
        template=template,
        assignment=assignment,
        batch=batch,
        packet_index=0,
        page_map=[0, 1, 2],
        object_key="packets/x.pdf",
        sha256="e" * 64,
        status=PacketStatus.CANDIDATE,
    )
    version = _answer(assignment, course, connection, "a4", packet=candidate)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNSUPPORTED
    assert outcome["detail"] == "packet_not_confirmed"


# --- outcome persistence: exactly-once, six states --------------------------------


def _outcome(status: str, version: SubmissionVersion, **fields: Any) -> dict[str, Any]:
    return {
        "status": status,
        "detail": "",
        "packet": version.exam_packet,
        "packet_sha256": version.exam_packet.sha256 if version.exam_packet else "",
        "version_checksum": services._version_checksum(version, version.exam_packet),
        **fields,
    }


@pytest.mark.django_db
def test_persist_outcome_exactly_once_and_grouping(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    course: Course,
    connection: LmsConnection,
) -> None:
    v1 = _answer(assignment, course, connection, "g1", packet=packet)
    v2 = _answer(assignment, course, connection, "g2", packet=packet)
    v3 = _answer(assignment, course, connection, "g3", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    run.status = RunStatus.RUNNING
    run.save(update_fields=["status"])

    # Two answers share a comparison key → one machine group; the third
    # is a singleton → ungrouped. A blank stays blank.
    services._persist_outcome(
        run, v1, _outcome(AnswerStatus.UNGROUPED, v1, comparison_key="math:1/2")
    )
    services._persist_outcome(
        run, v2, _outcome(AnswerStatus.UNGROUPED, v2, comparison_key="math:1/2")
    )
    services._persist_outcome(
        run, v3, _outcome(AnswerStatus.UNGROUPED, v3, comparison_key="math:2/1")
    )
    run.refresh_from_db()
    assert run.processed_answers == 3
    assert run.status == RunStatus.SUCCEEDED

    recs = {r.submission_version_id: r for r in AnswerRecognition.objects.filter(run=run)}
    assert recs[v1.pk].status == AnswerStatus.GROUPED
    assert recs[v2.pk].status == AnswerStatus.GROUPED
    assert recs[v3.pk].status == AnswerStatus.UNGROUPED

    group = AnswerGroup.objects.get(run=run)
    assert group.origin == GroupOrigin.MACHINE
    assert group.machine_key == "math:1/2"
    assert group.label == "1/2"
    member_versions = set(
        AnswerGroupMember.objects.filter(group=group).values_list(
            "submission_version_id", flat=True
        )
    )
    assert member_versions == {v1.pk, v2.pk}

    # Redelivery is a no-op: no double counting, no regrouping churn.
    services._persist_outcome(
        run, v1, _outcome(AnswerStatus.UNGROUPED, v1, comparison_key="math:1/2")
    )
    run.refresh_from_db()
    assert run.processed_answers == 3
    assert AnswerGroup.objects.filter(run=run).count() == 1
    assert AnswerGroupMember.objects.filter(run=run).count() == 2


def test_suggested_group_label_simplifies_integer_math_keys() -> None:
    assert services._suggested_group_label("math:2/1") == "2"
    assert services._suggested_group_label("math:-3/1") == "-3"
    assert services._suggested_group_label("math:1/2") == "1/2"
    assert services._suggested_group_label("text:hello") == "hello"
    assert services._suggested_group_label("mc:A") == "A"
    assert services._suggested_group_label("sha256:abc") == ""


@pytest.mark.django_db
def test_persist_outcome_non_comparable_states(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    course: Course,
    connection: LmsConnection,
) -> None:
    versions = [_answer(assignment, course, connection, f"s{i}", packet=packet) for i in range(4)]
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    run.status = RunStatus.RUNNING
    run.save(update_fields=["status"])
    for version, status in zip(
        versions,
        (
            AnswerStatus.BLANK,
            AnswerStatus.UNREADABLE,
            AnswerStatus.UNSUPPORTED,
            AnswerStatus.FAILED,
        ),
        strict=True,
    ):
        services._persist_outcome(run, version, _outcome(status, version))
    run.refresh_from_db()
    assert run.processed_answers == 4
    assert run.status == RunStatus.SUCCEEDED
    statuses = set(AnswerRecognition.objects.filter(run=run).values_list("status", flat=True))
    assert statuses == {
        AnswerStatus.BLANK,
        AnswerStatus.UNREADABLE,
        AnswerStatus.UNSUPPORTED,
        AnswerStatus.FAILED,
    }
    # Non-comparable states never join groups.
    assert AnswerGroup.objects.filter(run=run).count() == 0
    assert AnswerGroupMember.objects.filter(run=run).count() == 0


@pytest.mark.django_db
def test_member_unique_per_run(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    course: Course,
    connection: LmsConnection,
) -> None:
    """An answer can never sit in two groups of one run (DB constraint)."""
    from django.db import IntegrityError, transaction

    v1 = _answer(assignment, course, connection, "u1", packet=packet)
    v2 = _answer(assignment, course, connection, "u2", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    run.status = RunStatus.RUNNING
    run.save(update_fields=["status"])
    for v in (v1, v2):
        services._persist_outcome(
            run, v, _outcome(AnswerStatus.UNGROUPED, v, comparison_key="math:1/1")
        )
    member = AnswerGroupMember.objects.get(run=run, submission_version=v1)
    other = AnswerGroup.objects.create(run=run, origin=GroupOrigin.MANUAL)
    with pytest.raises(IntegrityError), transaction.atomic():
        AnswerGroupMember.objects.create(
            run=run,
            group=other,
            submission_version=v1,
            version_checksum=member.version_checksum,
        )


@pytest.mark.django_db
def test_manual_groups_survive_recompute(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    course: Course,
    connection: LmsConnection,
) -> None:
    """Reviewed (manual/finalized) membership is never repartitioned."""
    v1 = _answer(assignment, course, connection, "m1", packet=packet)
    v2 = _answer(assignment, course, connection, "m2", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    run.status = RunStatus.RUNNING
    run.save(update_fields=["status"])
    for v in (v1, v2):
        services._persist_outcome(
            run, v, _outcome(AnswerStatus.UNGROUPED, v, comparison_key="math:1/2")
        )
    machine = AnswerGroup.objects.get(run=run, origin=GroupOrigin.MACHINE)
    machine.origin = GroupOrigin.MANUAL
    machine.save(update_fields=["origin"])
    # Reprocess v1 with a different key: membership in the manual group
    # is never repartitioned, so both answers keep their member rows.
    services._persist_outcome(
        run, v1, _outcome(AnswerStatus.UNGROUPED, v1, comparison_key="math:9/1")
    )
    run.refresh_from_db()
    assert AnswerGroupMember.objects.filter(run=run, submission_version=v1).exists()
    assert AnswerGroupMember.objects.filter(run=run, submission_version=v2).exists()
    assert AnswerGroup.objects.filter(run=run, origin=GroupOrigin.MACHINE).count() == 0
    rec1 = AnswerRecognition.objects.get(run=run, submission_version=v1)
    rec2 = AnswerRecognition.objects.get(run=run, submission_version=v2)
    assert {rec1.status, rec2.status} <= {
        AnswerStatus.GROUPED,
        AnswerStatus.UNGROUPED,
    }


# --- staleness -----------------------------------------------------------------


@pytest.mark.django_db
def test_update_config_marks_runs_stale(
    assignment: Assignment,
    question: Question,
    instructor: User,
) -> None:
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    assert run.stale is False
    config = services.update_config(
        assignment=assignment,
        question=question,
        actor=instructor,
        answer_kind=AnswerKind.MULTIPLE_CHOICE,
        options=["A", "B", "C", "D"],
    )
    run.refresh_from_db()
    assert run.stale is True
    assert "config" in run.stale_reason
    assert config.answer_kind == AnswerKind.MULTIPLE_CHOICE
    assert config.revision == 2


@pytest.mark.django_db
def test_update_config_revision_conflict(
    assignment: Assignment, question: Question, instructor: User
) -> None:
    services.update_config(
        assignment=assignment,
        question=question,
        actor=instructor,
        answer_kind=AnswerKind.SHORT_ANSWER,
    )
    with pytest.raises(ConflictError):
        services.update_config(
            assignment=assignment,
            question=question,
            actor=instructor,
            expected_revision=99,
            case_policy="preserve",
        )


@pytest.mark.django_db
def test_update_config_mc_requires_options(
    assignment: Assignment, question: Question, instructor: User
) -> None:
    with pytest.raises(exceptions.ValidationError):
        services.update_config(
            assignment=assignment,
            question=question,
            actor=instructor,
            answer_kind=AnswerKind.MULTIPLE_CHOICE,
            options=[],
        )


@pytest.mark.django_db
def test_mark_stale_for_assignment(
    assignment: Assignment, question: Question, instructor: User
) -> None:
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    count = services.mark_stale_for_assignment(assignment, reason="packet_membership")
    assert count == 1
    run.refresh_from_db()
    assert run.stale is True
    assert run.stale_reason == "packet_membership"


@pytest.mark.django_db
def test_compute_stale_reasons_detects_version_drift(
    assignment: Assignment,
    question: Question,
    instructor: User,
    revision: TemplateRevision,
    packet: ExamPacket,
    course: Course,
    connection: LmsConnection,
) -> None:
    version = _answer(assignment, course, connection, "d1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    run.status = RunStatus.RUNNING
    run.save(update_fields=["status"])
    services._persist_outcome(
        run, version, _outcome(AnswerStatus.UNGROUPED, version, comparison_key="math:1/1")
    )
    assert services.compute_stale_reasons(run) == []
    # Superseding the version makes the run stale.
    version.superseded = True
    version.save(update_fields=["superseded"])
    reasons = services.compute_stale_reasons(run)
    assert "submission_version" in reasons


@pytest.mark.django_db
def test_evaluate_answer_superseded_version_unsupported(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
) -> None:
    """A version that lost eligibility after dispatch is unsupported,
    never analyzed or grouped (contract §1 universe rule)."""
    version = _answer(assignment, course, connection, "sup1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    version.superseded = True
    version.save(update_fields=["superseded"])
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNSUPPORTED
    assert outcome["detail"] == "no_longer_eligible"


@pytest.mark.django_db
def test_enqueue_analysis_repins_universe_at_dispatch(
    assignment: Assignment,
    question: Question,
    instructor: User,
    revision: TemplateRevision,
    packet: ExamPacket,
    course: Course,
    connection: LmsConnection,
) -> None:
    """Eligibility shrinking between create_run and dispatch must not
    strand the run: total_answers tracks the dispatch-time universe."""
    v1 = _answer(assignment, course, connection, "sh1", packet=packet)
    v2 = _answer(assignment, course, connection, "sh2", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    assert run.total_answers == 2
    # v2's submission is excluded before dispatch.
    v2.submission.state = Submission.State.EXCLUDED
    v2.submission.save(update_fields=["state"])
    job, _ = services.enqueue_analysis(run, actor=instructor)
    run.refresh_from_db()
    assert run.total_answers == 1
    keys = set(JobItem.objects.filter(job=job).values_list("key", flat=True))
    assert keys == {f"{run.pk}:{v1.pk}"}
    # One processed answer now completes the run.
    services._persist_outcome(
        run, v1, _outcome(AnswerStatus.UNGROUPED, v1, comparison_key="math:1/1")
    )
    run.refresh_from_db()
    assert run.status == RunStatus.SUCCEEDED


@pytest.mark.django_db
def test_update_config_mc_kind_requires_options(
    assignment: Assignment, question: Question, instructor: User
) -> None:
    """Switching to multiple_choice with no options anywhere is rejected
    even when the options argument itself is omitted."""
    with pytest.raises(exceptions.ValidationError):
        services.update_config(
            assignment=assignment,
            question=question,
            actor=instructor,
            answer_kind=AnswerKind.MULTIPLE_CHOICE,
        )


# --- item processing ------------------------------------------------------------


@pytest.mark.django_db
def test_process_answer_item_terminal_run_noop(
    assignment: Assignment, question: Question, instructor: User
) -> None:
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    job = Job.objects.create(
        course=assignment.course,
        kind=services.KIND_GROUPING_RUN,
        dedup_key="grouping.answer_run:course:1",
        status=Job.Status.RUNNING,
        requested_by=instructor,
    )
    item = JobItem.objects.create(job=job, key=f"{run.pk}:999", position=1)
    services.process_answer_item(item, job)  # run SUCCEEDED → no-op
    assert AnswerRecognition.objects.count() == 0


@pytest.mark.django_db
def test_process_answer_item_cancelled_job_aborts(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    course: Course,
    connection: LmsConnection,
) -> None:
    from apps.jobs.tasks import JobAborted

    version = _answer(assignment, course, connection, "c1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    run.status = RunStatus.RUNNING
    run.save(update_fields=["status"])
    job = Job.objects.create(
        course=assignment.course,
        kind=services.KIND_GROUPING_RUN,
        dedup_key="grouping.answer_run:course:2",
        status=Job.Status.CANCELLED,
        requested_by=instructor,
    )
    item = JobItem.objects.create(job=job, key=f"{run.pk}:{version.pk}", position=1)
    with pytest.raises(JobAborted):
        services.process_answer_item(item, job)


@pytest.mark.django_db
def test_enqueue_analysis_dispatches_items(
    assignment: Assignment,
    question: Question,
    instructor: User,
    revision: TemplateRevision,
    packet: ExamPacket,
    course: Course,
    connection: LmsConnection,
) -> None:
    _answer(assignment, course, connection, "e1", packet=packet)
    _answer(assignment, course, connection, "e2", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    job, _created = services.enqueue_analysis(run, actor=instructor)
    run.refresh_from_db()
    assert run.status == RunStatus.RUNNING
    assert run.job_id == job.pk
    keys = set(JobItem.objects.filter(job=job).values_list("key", flat=True))
    assert keys == {f"{run.pk}:{v.pk}" for v in services.eligible_versions(assignment=assignment)}


# --- _evaluate_answer pipeline (sandbox boundary mocked) ------------------------
#
# Crop extraction and OCR stay inside their existing sandboxes; these
# tests stub the wrapper functions to exercise grouping orchestration:
# crop -> blank assessment -> recognition -> conservative comparison.


def _stub_pipeline(
    monkeypatch: pytest.MonkeyPatch,
    *,
    dark_coverage: float = 0.05,
    texts: list[str] | None = None,
    recognize_error: bool = False,
    mask_png: bytes | None = None,
    ink_png: bytes | None = None,
    calls: list[dict[str, Any]] | None = None,
) -> None:
    """Replace render/OCR wrappers; ``texts`` feeds answer reads in order."""

    def fake_extract(pdf_bytes: bytes, **kwargs: Any) -> list[dict[str, Any]]:
        return [
            {
                "kind": str(r.get("kind", "region")),
                "png": b"PNG",
                "ink_png": ink_png,
                "mask_png": mask_png,
            }
            for r in kwargs["regions"]
        ]

    queue = list(texts or [])

    def fake_recognize(
        pngs: list[bytes], *, tag: str = "identity", mode: str = "full"
    ) -> list[dict[str, Any]]:
        if calls is not None and tag != "answer-noise":
            calls.append({"pngs": list(pngs), "tag": tag, "mode": mode})
        if tag == "answer-noise":
            # The print-noise probe reads the blank template: no tokens.
            return [{"text": "", "confidence": 1.0} for _ in pngs]
        if recognize_error:
            return [{"error": "engine_down"} for _ in pngs]
        return [{"text": queue.pop(0) if queue else "", "confidence": 0.9} for _ in pngs]

    def fake_assess(pngs: list[bytes]) -> list[dict[str, Any]]:
        return [{"dark_coverage": dark_coverage, "red_coverage": 0.0} for _ in pngs]

    monkeypatch.setattr(services, "extract_crops", fake_extract)
    monkeypatch.setattr(exam_ocr, "recognize_crops", fake_recognize)
    monkeypatch.setattr(exam_ocr, "assess_crops", fake_assess)
    monkeypatch.setattr(exam_ocr, "engine_version", lambda: "3.10.0-test")


@pytest.fixture
def stored_files(private_root: Any, packet: ExamPacket, revision: TemplateRevision) -> None:
    from apps.storage import default_store as store

    store.put(packet.object_key, b"%PDF-fake-packet")
    store.put(revision.object_key, b"%PDF-fake-template")


@pytest.mark.django_db
def test_evaluate_answer_math_equivalent_answers_group(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``1/2`` and ``0.5`` are equivalent: one machine group, zero false splits."""
    v1 = _answer(assignment, course, connection, "eq1", packet=packet)
    v2 = _answer(assignment, course, connection, "eq2", packet=packet)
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
    assert set(recs.values_list("engine_version", flat=True)) == {"3.10.0-test"}


@pytest.mark.django_db
def test_evaluate_answer_blank_before_recognition(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blank is a coverage judgment made before any recognition runs."""
    version = _answer(assignment, course, connection, "bl1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    _stub_pipeline(monkeypatch, dark_coverage=0.0, texts=["should-not-be-read"])
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.BLANK
    assert outcome["detail"] == "no_response_detected"
    assert outcome["crop_object_key"]


@pytest.mark.django_db
def test_evaluate_answer_stores_ink_crop_variant(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    private_root: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The ink-enhanced crop is persisted beside the plain crop so the
    crop endpoint can serve ``?ink=enhance`` without re-rendering."""
    from apps.storage import default_store

    version = _answer(assignment, course, connection, "ink1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    _stub_pipeline(monkeypatch, texts=["0.5"], ink_png=b"INK-PNG")
    outcome = services._evaluate_answer(run, version)
    key = outcome["crop_object_key"]
    assert default_store.open(key).read() == b"PNG"
    ink_key = services.answer_ink_crop_key(key)
    assert default_store.open(ink_key).read() == b"INK-PNG"
    # No enhanced variant → nothing stored at the derived key.
    version2 = _answer(assignment, course, connection, "ink2", packet=packet)
    _stub_pipeline(monkeypatch, texts=["0.5"], ink_png=None)
    outcome2 = services._evaluate_answer(run, version2)
    assert not default_store.exists(services.answer_ink_crop_key(outcome2["crop_object_key"]))


@pytest.mark.django_db
def test_evaluate_answer_engine_error_is_failed(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    version = _answer(assignment, course, connection, "er1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    _stub_pipeline(monkeypatch, recognize_error=True)
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.FAILED
    assert outcome["detail"] == "engine_error"


@pytest.mark.django_db
def test_evaluate_answer_empty_recognition_is_unreadable(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    version = _answer(assignment, course, connection, "ur1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    _stub_pipeline(monkeypatch, texts=[""])
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNREADABLE
    assert outcome["detail"] == "empty_recognition"


@pytest.mark.django_db
def test_evaluate_answer_printed_text_only_is_unreadable(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A crop containing only printed form text is unreadable, not an answer."""
    version = _answer(assignment, course, connection, "pt1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)

    # Noise probe returns the printed label; the answer read matches it,
    # so noise subtraction empties the text.
    def fake_recognize(
        pngs: list[bytes], *, tag: str = "identity", mode: str = "full"
    ) -> list[dict[str, Any]]:
        return [{"text": "OPTION A", "confidence": 0.9} for _ in pngs]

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

    monkeypatch.setattr(services, "extract_crops", fake_extract)
    monkeypatch.setattr(exam_ocr, "recognize_crops", fake_recognize)
    monkeypatch.setattr(
        exam_ocr,
        "assess_crops",
        lambda pngs: [{"dark_coverage": 0.05, "red_coverage": 0.0} for _ in pngs],
    )
    monkeypatch.setattr(exam_ocr, "engine_version", lambda: "3.10.0-test")
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNREADABLE
    assert outcome["detail"] == "printed_text_only"


@pytest.mark.django_db
def test_evaluate_answer_short_answer_uses_masked_line_recognition(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Short answers read the ink-masked crop in recognition-only mode."""
    version = _answer(assignment, course, connection, "ml1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    calls: list[dict[str, Any]] = []
    _stub_pipeline(monkeypatch, texts=["2"], mask_png=b"MASK", calls=calls)
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNGROUPED
    answer_calls = [c for c in calls if c["tag"] == "answer-grouping"]
    assert answer_calls == [{"pngs": [b"MASK"], "tag": "answer-grouping", "mode": "line"}]


@pytest.mark.django_db
def test_evaluate_answer_short_answer_without_mask_falls_back(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No trustworthy ink mask → plain crop through the full pipeline."""
    version = _answer(assignment, course, connection, "fb1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    calls: list[dict[str, Any]] = []
    _stub_pipeline(monkeypatch, texts=["2"], calls=calls)
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNGROUPED
    answer_calls = [c for c in calls if c["tag"] == "answer-grouping"]
    assert answer_calls == [{"pngs": [b"PNG"], "tag": "answer-grouping", "mode": "full"}]


@pytest.mark.django_db
def test_evaluate_answer_older_pipeline_pin_keeps_plain_recognition(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Runs pinned to pre-v3 pipelines keep plain crop + full mode even
    when a mask would be available — the pin records the pipeline."""
    version = _answer(assignment, course, connection, "v2pin", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    run.pins = {**run.pins, "processing_version": "grouping-v2"}
    run.save(update_fields=["pins"])
    calls: list[dict[str, Any]] = []
    _stub_pipeline(monkeypatch, texts=["2"], mask_png=b"MASK", calls=calls)
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNGROUPED
    answer_calls = [c for c in calls if c["tag"] == "answer-grouping"]
    assert answer_calls == [{"pngs": [b"PNG"], "tag": "answer-grouping", "mode": "full"}]


@pytest.mark.django_db
def test_evaluate_answer_stated_answer_keys_on_post_equals(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """grouping-v4 keys "work = answer" reads on the stated result."""
    version = _answer(assignment, course, connection, "sa1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    _stub_pipeline(monkeypatch, texts=["1/2+1/2 = 1"], mask_png=b"MASK")
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNGROUPED
    assert outcome["comparison_key"] == "math:1/1"
    assert outcome["normalized_text"] == "1"
    assert outcome["raw_text"] == "1/2+1/2 = 1"


@pytest.mark.django_db
def test_evaluate_answer_stated_answer_gated_to_v4(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Runs pinned to grouping-v3 keep whole-text keys for "=" reads."""
    version = _answer(assignment, course, connection, "sa2", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    run.pins = {**run.pins, "processing_version": "grouping-v3"}
    run.save(update_fields=["pins"])
    _stub_pipeline(monkeypatch, texts=["1/2+1/2 = 1"], mask_png=b"MASK")
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNGROUPED
    assert outcome["comparison_key"] == "text:1/2+1/2 = 1"
    assert outcome["normalized_text"] == "1/2+1/2 = 1"
    assert outcome["raw_text"] == "1/2+1/2 = 1"


@pytest.mark.django_db
def test_evaluate_answer_empty_masked_line_retries_plain_crop(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty masked-line read gets one bounded plain+full retry —
    the ink mask can drop faint strokes the plain crop would read."""
    version = _answer(assignment, course, connection, "rt1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    calls: list[dict[str, Any]] = []
    _stub_pipeline(monkeypatch, texts=["", "2"], mask_png=b"MASK", calls=calls)
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNGROUPED
    answer_calls = [c for c in calls if c["tag"] == "answer-grouping"]
    assert answer_calls == [
        {"pngs": [b"MASK"], "tag": "answer-grouping", "mode": "line"},
        {"pngs": [b"PNG"], "tag": "answer-grouping", "mode": "full"},
    ]


@pytest.mark.django_db
def test_evaluate_answer_mc_never_uses_masked_line_mode(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Multiple-choice resolves via mark-regions (ADR 0050): no OCR call
    and no masked-crop request even on masked-line pipeline versions."""
    _mc_config(assignment, question, instructor)
    version = _answer(assignment, course, connection, "mc1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    extract_calls: list[dict[str, Any]] = []
    _stub_mc_pipeline(monkeypatch, score_sets=[[0.0, 0.4, 0.0, 0.0]], extract_calls=extract_calls)
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNGROUPED
    assert outcome["comparison_key"] == "mc:B"
    assert extract_calls and all(c.get("with_mask") is not True for c in extract_calls)


# --- authorization + job registration -------------------------------------------


@pytest.mark.django_db
def test_analysis_membership_admits_instructor_and_ta(
    course: Course, instructor: User, db: None
) -> None:
    ta = User.objects.create_user(email="ta-g@example.com", password="pw")
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    student_user = User.objects.create_user(email="student-g@example.com", password="pw")
    assert services.analysis_membership(course, instructor) is not None
    assert services.analysis_membership(course, ta) is not None
    assert services.analysis_membership(course, student_user) is None


@pytest.mark.django_db
def test_job_kind_registered_on_heavy_queue_with_ta_role() -> None:
    from django.conf import settings

    from apps.jobs.registry import (
        MAX_ITEM_PARALLELISM,
        get_item_parallelism,
        get_member_roles,
        queue_for_kind,
        registered_kinds,
    )

    assert services.KIND_GROUPING_RUN in registered_kinds()
    assert queue_for_kind(services.KIND_GROUPING_RUN) == "heavy"
    assert set(get_member_roles(services.KIND_GROUPING_RUN)) == {"instructor", "ta"}
    assert get_item_parallelism(services.KIND_GROUPING_RUN) == min(
        max(settings.GROUPING_ITEM_PARALLELISM, 1), MAX_ITEM_PARALLELISM
    )


# --- real PostgreSQL concurrency -------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_concurrent_persist_is_exactly_once(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    course: Course,
    connection: LmsConnection,
) -> None:
    """Duplicate item delivery: two workers persist the same answer.

    The run row lock serializes them; the unique (run, version)
    recognition row plus the created-only counter make the outcome
    exactly-once — processed_answers must be 1, never 2.
    """
    import threading

    from django.db import connection as db_connection

    version = _answer(assignment, course, connection, "cc1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    run.status = RunStatus.RUNNING
    run.save(update_fields=["status"])
    outcome = _outcome(AnswerStatus.UNGROUPED, version, comparison_key="math:1/2")
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            barrier.wait(timeout=10)
            services._persist_outcome(run, version, outcome)
        except BaseException as exc:
            errors.append(exc)
        finally:
            db_connection.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors
    run.refresh_from_db()
    assert run.processed_answers == 1
    assert AnswerRecognition.objects.filter(run=run, submission_version=version).count() == 1


# --- multiple-choice mark regions (ADR 0050) -------------------------------------


def _mc_regions(n: int = 4) -> list[dict[str, Any]]:
    return [{"rect": [round(0.05 * i, 6), 0.1, 0.08, 0.08]} for i in range(n)]


def _mc_config(
    assignment: Assignment,
    question: Question,
    instructor: User,
    *,
    options: list[str] | None = None,
    allow_multiple: bool = False,
    option_regions: list[dict[str, Any]] | None = None,
) -> Any:
    opts = options or ["A", "B", "C", "D"]
    regions = _mc_regions(len(opts)) if option_regions is None else option_regions
    return services.update_config(
        assignment=assignment,
        question=question,
        actor=instructor,
        answer_kind=AnswerKind.MULTIPLE_CHOICE,
        options=opts,
        allow_multiple=allow_multiple,
        option_regions=regions,
    )


def _stub_mc_pipeline(
    monkeypatch: pytest.MonkeyPatch,
    *,
    score_sets: list[list[float]] | None = None,
    dark_coverage: float = 0.05,
    extract_calls: list[dict[str, Any]] | None = None,
) -> None:
    """Render/blank stubs + mark scores per answer; OCR must never run."""

    def fake_extract(pdf_bytes: bytes, **kwargs: Any) -> list[dict[str, Any]]:
        if extract_calls is not None:
            extract_calls.append(dict(kwargs))
        return [
            {"kind": str(r.get("kind", "region")), "png": b"PNG", "ink_png": b"INK"}
            for r in kwargs["regions"]
        ]

    queue = list(score_sets or [])

    def fake_measure(
        *, student_png: bytes, ink_png: bytes | None, template_png: bytes, rects: list[list[float]]
    ) -> dict[str, Any]:
        scores = queue.pop(0) if queue else [0.0] * len(rects)
        return {"scores": [{"score": float(s), "red": 0.0, "excess": float(s)} for s in scores]}

    def fake_assess(pngs: list[bytes]) -> list[dict[str, Any]]:
        # ink_png is present in the fake crop, so blankness reads the
        # red-ink metric — keep both metrics at the stubbed coverage.
        return [{"dark_coverage": dark_coverage, "red_coverage": dark_coverage} for _ in pngs]

    def no_ocr(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("OCR must not run for multiple-choice answers")

    monkeypatch.setattr(services, "extract_crops", fake_extract)
    monkeypatch.setattr("apps.grouping.marks.measure_marks", fake_measure)
    monkeypatch.setattr(services, "template_region_png", lambda rev, region: b"TPL")
    monkeypatch.setattr(exam_ocr, "assess_crops", fake_assess)
    monkeypatch.setattr(exam_ocr, "recognize_crops", no_ocr)


@pytest.mark.django_db
def test_update_config_option_regions_rules(
    assignment: Assignment, question: Question, instructor: User
) -> None:
    """Region count must equal option count; non-MC rejects regions."""
    with pytest.raises(exceptions.ValidationError):
        _mc_config(
            assignment,
            question,
            instructor,
            option_regions=_mc_regions(3),  # 3 regions vs 4 options
        )
    with pytest.raises(exceptions.ValidationError):
        services.update_config(
            assignment=assignment,
            question=question,
            actor=instructor,
            option_regions=_mc_regions(1),
        )
    with pytest.raises(exceptions.ValidationError):
        services.update_config(
            assignment=assignment,
            question=question,
            actor=instructor,
            option_regions=[{"rect": [0.0, 0.0, 0.1, 2.0]}],
        )
    # Valid save stores canonical rects and bumps the revision.
    config = _mc_config(assignment, question, instructor)
    assert config.option_regions == _mc_regions(4)
    assert config.revision == 2


@pytest.mark.django_db
def test_evaluate_answer_mc_groups_by_marked_option(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two answers marking option B share ``mc:B``; option D differs."""
    _mc_config(assignment, question, instructor)
    v_b1 = _answer(assignment, course, connection, "mb1", packet=packet)
    v_b2 = _answer(assignment, course, connection, "mb2", packet=packet)
    v_d1 = _answer(assignment, course, connection, "md1", packet=packet)
    v_d2 = _answer(assignment, course, connection, "md2", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    run.status = RunStatus.RUNNING
    run.save(update_fields=["status"])
    assert run.pins["option_regions"] == _mc_regions(4)
    _stub_mc_pipeline(
        monkeypatch,
        score_sets=[
            [0.0, 0.4, 0.0, 0.0],
            [0.0, 0.5, 0.0, 0.0],
            [0.0, 0.0, 0.0, 0.3],
            [0.0, 0.0, 0.0, 0.35],
        ],
    )
    for version in (v_b1, v_b2, v_d1, v_d2):
        services._persist_outcome(run, version, services._evaluate_answer(run, version))
    recs = {r.submission_version_id: r for r in AnswerRecognition.objects.filter(run=run)}
    assert recs[v_b1.pk].comparison_key == "mc:B"
    assert recs[v_b2.pk].comparison_key == "mc:B"
    assert recs[v_d1.pk].comparison_key == "mc:D"
    assert recs[v_d2.pk].comparison_key == "mc:D"
    assert recs[v_b1.pk].engine == "mark-regions"
    assert recs[v_b1.pk].normalized_text == "B"
    groups = {g.machine_key: g for g in AnswerGroup.objects.filter(run=run)}
    assert len(groups) == 2
    assert groups["mc:B"].label == "B"
    assert groups["mc:D"].label == "D"


@pytest.mark.django_db
def test_evaluate_answer_mc_no_mark_is_unreadable(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mc_config(assignment, question, instructor)
    version = _answer(assignment, course, connection, "mn1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    _stub_mc_pipeline(monkeypatch, score_sets=[[0.0, 0.01, 0.0, 0.0]])
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNREADABLE
    assert outcome["detail"] == "no_option_marked"


@pytest.mark.django_db
def test_evaluate_answer_mc_multiple_marks_single_vs_multi(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two marks are unreadable evidence on single-choice; with
    ``allow_multiple`` they group as the option set."""
    _mc_config(assignment, question, instructor)
    v1 = _answer(assignment, course, connection, "mm1", packet=packet)
    v2 = _answer(assignment, course, connection, "mm2", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    _stub_mc_pipeline(monkeypatch, score_sets=[[0.4, 0.0, 0.4, 0.0], [0.4, 0.0, 0.0, 0.0]])
    outcome1 = services._evaluate_answer(run, v1)
    assert outcome1["status"] == AnswerStatus.UNREADABLE
    assert outcome1["detail"] == "multiple_marks"
    assert outcome1["normalized_text"] == "A,C"
    outcome2 = services._evaluate_answer(run, v2)
    assert outcome2["status"] == AnswerStatus.UNGROUPED
    assert outcome2["comparison_key"] == "mc:A"

    # Same answer under an allow_multiple config resolves to the set key.
    services.update_config(
        assignment=assignment,
        question=question,
        actor=instructor,
        allow_multiple=True,
    )
    run2 = services.create_run(assignment=assignment, question=question, actor=instructor)
    _stub_mc_pipeline(monkeypatch, score_sets=[[0.4, 0.0, 0.4, 0.0]])
    outcome3 = services._evaluate_answer(run2, v1)
    assert outcome3["status"] == AnswerStatus.UNGROUPED
    assert outcome3["comparison_key"] == "mc:A,C"
    assert outcome3["normalized_text"] == "A,C"


@pytest.mark.django_db
def test_evaluate_answer_mc_without_regions_unsupported(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MC config with no saved option regions cannot resolve marks."""
    services.update_config(
        assignment=assignment,
        question=question,
        actor=instructor,
        answer_kind=AnswerKind.MULTIPLE_CHOICE,
        options=["A", "B"],
    )
    version = _answer(assignment, course, connection, "nr1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    _stub_mc_pipeline(monkeypatch)
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNSUPPORTED
    assert outcome["detail"] == "no_option_regions"


@pytest.mark.django_db
def test_evaluate_answer_mc_blank_before_marks(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mc_config(assignment, question, instructor)
    version = _answer(assignment, course, connection, "mb1", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    _stub_mc_pipeline(monkeypatch, dark_coverage=0.0)
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.BLANK
    assert outcome["detail"] == "no_response_detected"


@pytest.mark.django_db
def test_detect_option_suggestions_uses_template_region_and_label_ocr(
    assignment: Assignment,
    question: Question,
    instructor: User,
    revision: TemplateRevision,
    stored_files: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Detection renders the blank template region, finds boxes, OCRs labels."""
    seen: dict[str, Any] = {}

    def fake_png(rev: TemplateRevision, region: dict[str, Any], *, dpi: float = 150.0) -> bytes:
        seen["region"] = region
        return b"REGION-PNG"

    def fake_layout(png: bytes) -> dict[str, Any]:
        seen["png"] = png
        return {
            "regions": [[0.1, 0.2, 0.08, 0.08], [0.3, 0.2, 0.08, 0.08]],
            "label_crops": [b"LABEL-1", b"LABEL-2"],
        }

    def fake_ocr(
        pngs: list[bytes], *, tag: str = "identity", mode: str = "full"
    ) -> list[dict[str, Any]]:
        seen["ocr"] = {"pngs": pngs, "tag": tag, "mode": mode}
        return [{"text": "A. First"}, {"text": "B. Second"}]

    monkeypatch.setattr(services, "template_region_png", fake_png)
    monkeypatch.setattr("apps.grouping.marks.detect_option_layout", fake_layout)
    monkeypatch.setattr("apps.exams.ocr.recognize_crops", fake_ocr)
    result = services.detect_option_suggestions(assignment=assignment, question=question)
    assert result == {
        "regions": [
            {"rect": [0.1, 0.2, 0.08, 0.08]},
            {"rect": [0.3, 0.2, 0.08, 0.08]},
        ],
        "options": ["A", "B"],
        "detected_options": 2,
    }
    assert seen["png"] == b"REGION-PNG"
    assert seen["region"]["question_id"] == question.pk
    assert seen["ocr"] == {
        "pngs": [b"LABEL-1", b"LABEL-2"],
        "tag": "option-labels",
        "mode": "line",
    }


@pytest.mark.django_db
def test_detect_option_suggestions_falls_back_when_label_ocr_fails(
    assignment: Assignment,
    question: Question,
    instructor: User,
    revision: TemplateRevision,
    stored_files: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(services, "template_region_png", lambda *a, **kw: b"REGION-PNG")
    monkeypatch.setattr(
        "apps.grouping.marks.detect_option_layout",
        lambda png: {
            "regions": [[0.1, 0.2, 0.08, 0.08], [0.3, 0.2, 0.08, 0.08]],
            "label_crops": [b"LABEL-1", b"LABEL-2"],
        },
    )

    def fail_ocr(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        raise exam_ocr.OcrError("engine unavailable")

    monkeypatch.setattr("apps.exams.ocr.recognize_crops", fail_ocr)
    result = services.detect_option_suggestions(assignment=assignment, question=question)
    assert result["options"] == ["A", "B"]
    assert result["detected_options"] == 0


@pytest.mark.django_db
def test_detect_option_suggestions_maps_partial_label_ocr(
    assignment: Assignment,
    question: Question,
    instructor: User,
    revision: TemplateRevision,
    stored_files: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing crops and per-crop engine errors keep positional alignment."""
    seen: dict[str, Any] = {}

    def fake_ocr(
        pngs: list[bytes], *, tag: str = "identity", mode: str = "full"
    ) -> list[dict[str, Any]]:
        seen["pngs"] = pngs
        return [{"text": "A. First"}, {"error": "engine"}]

    monkeypatch.setattr(services, "template_region_png", lambda *a, **kw: b"REGION-PNG")
    monkeypatch.setattr(
        "apps.grouping.marks.detect_option_layout",
        lambda png: {
            "regions": [
                [0.1, 0.2, 0.08, 0.08],
                [0.3, 0.2, 0.08, 0.08],
                [0.5, 0.2, 0.08, 0.08],
            ],
            "label_crops": [b"L1", None, b"L3"],
        },
    )
    monkeypatch.setattr("apps.exams.ocr.recognize_crops", fake_ocr)
    result = services.detect_option_suggestions(assignment=assignment, question=question)
    # Only the two real crops are OCRed; results map back to regions 0/2.
    assert seen["pngs"] == [b"L1", b"L3"]
    assert result["options"] == ["A", "B", "C"]
    assert result["detected_options"] == 1


@pytest.mark.django_db
def test_detect_option_suggestions_requires_marked_region(
    assignment: Assignment, question: Question
) -> None:
    """No template/region → ValidationError (API maps to 400)."""
    with pytest.raises(exceptions.ValidationError):
        services.detect_option_suggestions(assignment=assignment, question=question)


@pytest.mark.django_db
def test_update_config_clears_orphaned_option_regions(
    assignment: Assignment, question: Question, instructor: User
) -> None:
    """Changing kind or option count without resending regions clears
    them instead of leaving every MC answer unsupported."""
    config = _mc_config(assignment, question, instructor)
    assert config.option_regions
    # Switch to short answer (API clients that omit option_regions).
    config = services.update_config(
        assignment=assignment,
        question=question,
        actor=instructor,
        answer_kind=AnswerKind.SHORT_ANSWER,
    )
    assert config.option_regions == []
    # Back to MC with a different option count → regions cleared.
    config = services.update_config(
        assignment=assignment,
        question=question,
        actor=instructor,
        answer_kind=AnswerKind.MULTIPLE_CHOICE,
        options=["A", "B", "C"],
        option_regions=_mc_regions(3),
    )
    assert len(config.option_regions) == 3
    config = services.update_config(
        assignment=assignment,
        question=question,
        actor=instructor,
        options=["A", "B", "C", "D", "E"],
    )
    assert config.option_regions == []
    # Same-count option edits keep the positional regions.
    config = services.update_config(
        assignment=assignment,
        question=question,
        actor=instructor,
        options=["W", "X", "Y", "Z", "V"],
        option_regions=_mc_regions(5),
    )
    config = services.update_config(
        assignment=assignment,
        question=question,
        actor=instructor,
        options=["a", "b", "c", "d", "e"],
    )
    assert len(config.option_regions) == 5


@pytest.mark.django_db
def test_evaluate_answer_mc_oversized_selection_key_is_bounded(
    assignment: Assignment,
    question: Question,
    instructor: User,
    packet: ExamPacket,
    revision: TemplateRevision,
    stored_files: None,
    course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A many-option multi-select must not overflow the 500-char
    comparison_key/normalized_text columns."""
    n = 60
    options = [f"choice-label-{i:02d}-extended" for i in range(n)]
    regions = [{"rect": [round(0.015 * i, 6), 0.9, 0.01, 0.05]} for i in range(n)]
    _mc_config(
        assignment,
        question,
        instructor,
        options=options,
        allow_multiple=True,
        option_regions=regions,
    )
    version = _answer(assignment, course, connection, "mbig", packet=packet)
    run = services.create_run(assignment=assignment, question=question, actor=instructor)
    _stub_mc_pipeline(monkeypatch, score_sets=[[0.4] * n])
    outcome = services._evaluate_answer(run, version)
    assert outcome["status"] == AnswerStatus.UNGROUPED
    assert outcome["comparison_key"].startswith("sha256:")
    assert len(outcome["comparison_key"]) <= 500
    assert len(outcome["normalized_text"]) <= 1000
    assert len(outcome["raw_text"]) <= 1000
