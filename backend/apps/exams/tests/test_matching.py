"""P03-04 Verify Matches: confirm/override/unconfirm, collisions, bulk."""

from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.exams import matching, services
from apps.exams.models import (
    ExamPacket,
    PacketStatus,
)
from apps.jobs.models import JobItem
from apps.jobs.services import create_job
from apps.lms.fixtures import EXAM_PDF_3PAGE
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)
from apps.lms.pdf_fixtures import PdfPage, build_pdf
from apps.storage import default_store
from config.exceptions import ConflictError

SCAN_6PAGE = build_pdf([PdfPage(f"Scan p{i}", (f"packet page {i}",)) for i in range(6)])


@pytest.fixture
def private_root(tmp_path: Any, settings: Any) -> Any:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner2@example.com", password="pw")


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
    return Course.objects.create(
        name="Bio 101",
        lms_connection=connection,
        external_course_id="c1",
        last_roster_sync_at=timezone.now(),
    )


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-a1",
        name="Exam 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor2@example.com", password="pw")


@pytest.fixture
def template(private_root: Any, assignment: Assignment, instructor: User) -> Any:
    tpl = services.create_template(
        assignment=assignment, actor=instructor, pdf_bytes=EXAM_PDF_3PAGE
    )
    services.create_revision(
        template=tpl,
        actor=instructor,
        regions=[{"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]}],
    )
    tpl.refresh_from_db()
    return tpl


@pytest.fixture
def packets(private_root: Any, template: Any, instructor: User) -> list[ExamPacket]:
    batch, _ = services.create_scan_batch(template=template, actor=instructor, pdf_bytes=SCAN_6PAGE)
    job, _ = create_job(
        kind=services.KIND_BATCH_SPLIT,
        actor=None,
        course=template.assignment.course,
    )
    item = JobItem.objects.get(job=job, key=str(batch.pk))
    services.split_scan_batch(item, job)
    return list(ExamPacket.objects.filter(batch=batch).order_by("packet_index"))


@pytest.fixture
def student_a(connection: LmsConnection, course: Course) -> Student:
    st = Student.objects.create(connection=connection, provider_user_id="u-a", name="Alice A")
    Enrollment.objects.create(course=course, student=st)
    return st


@pytest.fixture
def student_b(connection: LmsConnection, course: Course) -> Student:
    st = Student.objects.create(connection=connection, provider_user_id="u-b", name="Bob B")
    Enrollment.objects.create(course=course, student=st)
    return st


def _enrollment(student: Student, course: Course) -> Enrollment:
    return Enrollment.objects.get(course=course, student=student)


# --- service: confirm -----------------------------------------------------


@pytest.mark.django_db
def test_confirm_creates_submission_version_and_file(
    packets: list[ExamPacket],
    student_a: Student,
    course: Course,
    instructor: User,
) -> None:
    packet = packets[0]
    enrollment = _enrollment(student_a, course)
    matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)
    packet.refresh_from_db()
    assert packet.status == PacketStatus.CONFIRMED
    assert packet.enrollment_id == enrollment.pk
    assert packet.match_version == 2
    assert packet.match_history[0]["action"] == "confirm"

    submission = Submission.objects.get(assignment=packet.assignment, enrollment=enrollment)
    assert submission.state == Submission.State.SUBMITTED
    version = SubmissionVersion.objects.get(submission=submission)
    assert version.source_type == SubmissionVersion.SourceType.UPLOADED_EXAM
    assert version.exam_packet_id == packet.pk
    assert version.attempt == 1
    f = SubmissionFile.objects.get(version=version)
    assert f.status == SubmissionFile.Status.IMPORTED
    assert f.object_key == packet.object_key
    assert f.sha256 == packet.sha256
    assert f.page_count == 3
    assert default_store.open(f.object_key).read() == default_store.open(packet.object_key).read()


@pytest.mark.django_db
def test_confirm_is_idempotent_for_same_enrollment(
    packets: list[ExamPacket],
    student_a: Student,
    course: Course,
    instructor: User,
) -> None:
    packet = packets[0]
    enrollment = _enrollment(student_a, course)
    matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)
    matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)
    assert SubmissionVersion.objects.filter(exam_packet=packet).count() == 1


@pytest.mark.django_db
def test_confirm_rejects_student_collision(
    packets: list[ExamPacket],
    student_a: Student,
    course: Course,
    instructor: User,
) -> None:
    enrollment = _enrollment(student_a, course)
    matching.confirm_packet(packet=packets[0], enrollment=enrollment, actor=instructor)
    with pytest.raises(ConflictError):
        matching.confirm_packet(packet=packets[1], enrollment=enrollment, actor=instructor)
    packets[1].refresh_from_db()
    assert packets[1].status == PacketStatus.CANDIDATE


@pytest.mark.django_db
def test_confirm_rejects_wrong_course_enrollment(
    packets: list[ExamPacket],
    student_a: Student,
    instructor: User,
    connection: LmsConnection,
) -> None:
    other_course = Course.objects.create(
        name="Other",
        lms_connection=connection,
        external_course_id="c2",
        last_roster_sync_at=timezone.now(),
    )
    st = Student.objects.create(connection=connection, provider_user_id="u-x", name="X")
    other_enr = Enrollment.objects.create(course=other_course, student=st)
    with pytest.raises(matching.MatchError):
        matching.confirm_packet(packet=packets[0], enrollment=other_enr, actor=instructor)


@pytest.mark.django_db
def test_confirm_rejects_inactive_enrollment(
    packets: list[ExamPacket],
    student_a: Student,
    course: Course,
    instructor: User,
) -> None:
    enrollment = _enrollment(student_a, course)
    enrollment.state = Enrollment.State.INACTIVE
    enrollment.save()
    with pytest.raises(matching.MatchError):
        matching.confirm_packet(packet=packets[0], enrollment=enrollment, actor=instructor)


@pytest.mark.django_db
def test_stale_match_version_conflicts(
    packets: list[ExamPacket],
    student_a: Student,
    course: Course,
    instructor: User,
) -> None:
    packet = packets[0]
    enrollment = _enrollment(student_a, course)
    with pytest.raises(ConflictError):
        matching.confirm_packet(
            packet=packet,
            enrollment=enrollment,
            actor=instructor,
            expected_match_version=99,
        )


@pytest.mark.django_db
def test_override_moves_packet_and_supersedes_old_version(
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    course: Course,
    instructor: User,
) -> None:
    packet = packets[0]
    enr_a = _enrollment(student_a, course)
    enr_b = _enrollment(student_b, course)
    matching.confirm_packet(packet=packet, enrollment=enr_a, actor=instructor)
    matching.confirm_packet(packet=packet, enrollment=enr_b, actor=instructor)
    packet.refresh_from_db()
    assert packet.enrollment_id == enr_b.pk
    assert packet.match_version == 3

    sub_a = Submission.objects.get(assignment=packet.assignment, enrollment=enr_a)
    assert sub_a.state == Submission.State.MISSING
    old_version = SubmissionVersion.objects.get(submission=sub_a, exam_packet=packet)
    assert old_version.superseded is True

    sub_b = Submission.objects.get(assignment=packet.assignment, enrollment=enr_b)
    assert sub_b.state == Submission.State.SUBMITTED
    new_version = SubmissionVersion.objects.get(
        submission=sub_b, exam_packet=packet, superseded=False
    )
    assert new_version.attempt == 1
    # History preserved: two versions reference the same packet.
    assert SubmissionVersion.objects.filter(exam_packet=packet).count() == 2


# --- unconfirm ------------------------------------------------------------


@pytest.mark.django_db
def test_unconfirm_returns_packet_to_candidate(
    packets: list[ExamPacket],
    student_a: Student,
    course: Course,
    instructor: User,
) -> None:
    packet = packets[0]
    enrollment = _enrollment(student_a, course)
    matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)
    assignment = Assignment.objects.get(pk=packet.assignment_id)
    revision_after_confirm = assignment.grading_revision

    matching.unconfirm_packet(packet=packet, actor=instructor)

    packet.refresh_from_db()
    assert packet.status == PacketStatus.CANDIDATE
    assert packet.enrollment is None
    assert packet.confirmed_by is None
    assert packet.confirmed_at is None
    assert packet.match_history[-1]["action"] == "unconfirm"
    # The version created at confirmation stays as superseded history.
    version = SubmissionVersion.objects.get(exam_packet=packet)
    assert version.superseded is True
    sub = Submission.objects.get(assignment=packet.assignment, enrollment=enrollment)
    assert sub.state == Submission.State.MISSING
    assignment.refresh_from_db()
    assert assignment.grading_revision == revision_after_confirm + 1


@pytest.mark.django_db
def test_reconfirm_after_unconfirm(
    packets: list[ExamPacket],
    student_a: Student,
    course: Course,
    instructor: User,
) -> None:
    packet = packets[0]
    enrollment = _enrollment(student_a, course)
    matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)
    matching.unconfirm_packet(packet=packet, actor=instructor)
    matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)
    packet.refresh_from_db()
    assert packet.status == PacketStatus.CONFIRMED
    assert packet.enrollment_id == enrollment.pk
    versions = SubmissionVersion.objects.filter(exam_packet=packet).order_by("attempt")
    assert versions.count() == 2
    assert versions[0].superseded is True
    assert versions[1].superseded is False
    assert versions[1].attempt == 2


@pytest.mark.django_db
def test_unconfirm_rejects_non_confirmed(
    packets: list[ExamPacket],
    instructor: User,
) -> None:
    for packet in packets:
        with pytest.raises(matching.MatchError, match="confirmed"):
            matching.unconfirm_packet(packet=packet, actor=instructor)


@pytest.mark.django_db
def test_unconfirm_stale_match_version_conflicts(
    packets: list[ExamPacket],
    student_a: Student,
    course: Course,
    instructor: User,
) -> None:
    packet = packets[0]
    enrollment = _enrollment(student_a, course)
    matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)
    with pytest.raises(ConflictError):
        matching.unconfirm_packet(packet=packet, actor=instructor, expected_match_version=99)


# --- bulk -----------------------------------------------------------------


@pytest.mark.django_db
def test_bulk_apply_mixed_results(
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
    course: Course,
    instructor: User,
) -> None:
    assignment = packets[0].assignment
    enr_a = _enrollment(student_a, course)
    out = matching.bulk_apply_matches(
        assignment=assignment,
        actor=instructor,
        items=[
            {
                "packet_id": packets[0].pk,
                "action": "confirm",
                "enrollment_id": enr_a.pk,
                "expected_match_version": 1,
            },
            {
                "packet_id": packets[1].pk,
                "action": "confirm",
                "enrollment_id": enr_a.pk,  # collision → per-item failure
                "expected_match_version": 1,
            },
            {
                "packet_id": packets[1].pk,
                "action": "unconfirm",
                "expected_match_version": 99,  # stale → per-item failure
            },
        ],
    )
    assert out["applied"] == 1
    assert out["failed"] == 2
    assert out["results"][0]["ok"] is True
    assert out["results"][1]["conflict"] is True
    assert out["results"][2]["conflict"] is True


# --- API ------------------------------------------------------------------


def _member(course: Course, user: User, role: str) -> None:
    CourseMember.objects.create(course=course, user=user, role=role)


def _base(course: Course, assignment: Assignment) -> str:
    return f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"


@pytest.mark.django_db
def test_api_packet_list_filters_and_fields(
    client: Client,
    private_root: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packets: list[ExamPacket],
    student_a: Student,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    enrollment = _enrollment(student_a, course)
    matching.confirm_packet(packet=packets[0], enrollment=enrollment, actor=instructor)
    resp = client.get(f"{_base(course, assignment)}/exam-packets/")
    assert resp.status_code == 200
    body = resp.json()
    rows = body["results"] if isinstance(body, dict) else body
    assert len(rows) == 2
    confirmed = [r for r in rows if r["status"] == "confirmed"]
    assert len(confirmed) == 1
    assert confirmed[0]["student_name"] == "Alice A"
    assert confirmed[0]["enrollment_id"] == enrollment.pk

    resp2 = client.get(f"{_base(course, assignment)}/exam-packets/?status=candidate")
    rows2 = resp2.json()["results"]
    assert all(r["status"] == "candidate" for r in rows2)
    assert len(rows2) == 1

    # q search on confirmed student name
    resp3 = client.get(f"{_base(course, assignment)}/exam-packets/?q=Alice")
    assert len(resp3.json()["results"]) == 1
    resp4 = client.get(f"{_base(course, assignment)}/exam-packets/?q=Bob")
    assert len(resp4.json()["results"]) == 0

    # Batch filtering uses the scan batch's database identifier, while
    # packet_number is the one-based number staff see on packet cards.
    batch_id = packets[1].batch_id
    resp5 = client.get(
        f"{_base(course, assignment)}/exam-packets/?batch={batch_id}&packet_number=2"
    )
    rows5 = resp5.json()["results"]
    assert [r["id"] for r in rows5] == [packets[1].pk]
    resp6 = client.get(
        f"{_base(course, assignment)}/exam-packets/?batch={batch_id}&packet_number=1"
    )
    assert [r["id"] for r in resp6.json()["results"]] == [packets[0].pk]
    resp_invalid = client.get(f"{_base(course, assignment)}/exam-packets/?packet_number=0")
    assert resp_invalid.status_code == 400
    resp_unicode_digit = client.get(
        f"{_base(course, assignment)}/exam-packets/?packet_number=%C2%B2"
    )
    assert resp_unicode_digit.status_code == 400
    resp_unicode_batch = client.get(f"{_base(course, assignment)}/exam-packets/?batch=%C2%B2")
    assert resp_unicode_batch.status_code == 200

    # packet_index is a signed database integer while staff use one-based
    # numbers, so 2_147_483_648 is the largest meaningful packet number.
    packets[1].packet_index = 2_147_483_647
    packets[1].save(update_fields=["packet_index"])
    resp_max = client.get(
        f"{_base(course, assignment)}/exam-packets/?batch={batch_id}&packet_number=2147483648"
    )
    assert [r["id"] for r in resp_max.json()["results"]] == [packets[1].pk]
    resp_beyond_max = client.get(
        f"{_base(course, assignment)}/exam-packets/?batch={batch_id}&packet_number=2147483649"
    )
    assert resp_beyond_max.status_code == 200
    assert resp_beyond_max.json()["results"] == []


@pytest.mark.django_db
def test_api_confirm_and_bulk(
    client: Client,
    private_root: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    enr_a = _enrollment(student_a, course)
    enr_b = _enrollment(student_b, course)
    base = _base(course, assignment)

    resp = client.post(
        f"{base}/exam-packets/{packets[0].pk}/confirm/",
        data={"enrollment_id": enr_a.pk},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    assert resp.json()["status"] == "confirmed"

    # Collision → 409.
    resp2 = client.post(
        f"{base}/exam-packets/{packets[1].pk}/confirm/",
        data={"enrollment_id": enr_a.pk},
        content_type="application/json",
    )
    assert resp2.status_code == 409

    # The exclude endpoint was removed — packets are only confirmed or
    # left unconfirmed.
    resp3 = client.post(
        f"{base}/exam-packets/{packets[1].pk}/exclude/",
        data={"reason": "duplicate page"},
        content_type="application/json",
    )
    assert resp3.status_code == 404

    # Bulk: confirm packet 1 to Bob with correct version.
    packet1 = ExamPacket.objects.get(pk=packets[1].pk)
    resp4 = client.post(
        f"{base}/exam-match-bulk/",
        data={
            "items": [
                {
                    "packet_id": packet1.pk,
                    "action": "confirm",
                    "enrollment_id": enr_b.pk,
                    "expected_match_version": packet1.match_version,
                }
            ]
        },
        content_type="application/json",
    )
    assert resp4.status_code == 200
    body = resp4.json()
    assert body["applied"] == 1 and body["failed"] == 0


@pytest.mark.django_db
def test_api_packet_file_and_crops(
    client: Client,
    private_root: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
    packets: list[ExamPacket],
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    base = _base(course, assignment)
    resp = client.get(f"{base}/exam-packets/{packets[0].pk}/file/")
    assert resp.status_code == 200
    assert resp["Content-Type"] == "application/pdf"
    assert resp.content.startswith(b"%PDF")

    resp2 = client.get(f"{base}/exam-packets/{packets[0].pk}/crops/")
    assert resp2.status_code == 200
    crops = resp2.json()["crops"]
    # Only page 0 has a name region in the fixture template.
    name_crops = [c for c in crops if c["kind"] == "name"]
    assert len(name_crops) == 1
    assert name_crops[0]["page"] == 0
    assert name_crops[0]["rect"] == [0.1, 0.1, 0.5, 0.08]
    import base64

    png = base64.b64decode(name_crops[0]["image"])
    assert png.startswith(b"\x89PNG")


@pytest.mark.django_db
def test_api_ta_can_match_packets_and_read_evidence(
    client: Client,
    private_root: Any,
    course: Course,
    assignment: Assignment,
    packets: list[ExamPacket],
    student_a: Student,
    student_b: Student,
) -> None:
    ta = User.objects.create_user(email="ta3@example.com", password="pw")
    _member(course, ta, CourseMember.Role.TA)
    client.force_login(ta)
    enr_a = _enrollment(student_a, course)
    enr_b = _enrollment(student_b, course)
    base = _base(course, assignment)

    assert client.get(f"{base}/exam-packets/").status_code == 200
    assert client.get(f"{base}/exam-verification/").status_code == 200
    assert client.get(f"{base}/exam-packets/{packets[0].pk}/file/").status_code == 200
    assert client.get(f"{base}/exam-packets/{packets[0].pk}/crops/").status_code == 200
    assert client.get(f"{base}/exam-packets/{packets[0].pk}/match-suggestion/").status_code == 200

    resp = client.post(
        f"{base}/exam-packets/{packets[0].pk}/confirm/",
        data={"enrollment_id": enr_a.pk},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    assert resp.json()["status"] == "confirmed"

    packet1 = ExamPacket.objects.get(pk=packets[1].pk)
    bulk = client.post(
        f"{base}/exam-match-bulk/",
        data={
            "items": [
                {
                    "packet_id": packet1.pk,
                    "action": "confirm",
                    "enrollment_id": enr_b.pk,
                    "expected_match_version": packet1.match_version,
                }
            ]
        },
        content_type="application/json",
    )
    assert bulk.status_code == 200, bulk.content
    assert bulk.json()["applied"] == 1
    assert bulk.json()["failed"] == 0

    unconfirm = client.post(
        f"{base}/exam-packets/{packets[1].pk}/unconfirm/",
        data={"expected_match_version": packet1.match_version + 1},
        content_type="application/json",
    )
    assert unconfirm.status_code == 200, unconfirm.content
    assert unconfirm.json()["status"] == "candidate"


@pytest.mark.django_db(transaction=True)
def test_concurrent_confirms_for_same_enrollment_serialize(
    packets: list[ExamPacket],
    student_a: Student,
    course: Course,
    instructor: User,
) -> None:
    """Two candidate packets racing to confirm the same student.

    Both serialize on the assignment row lock; the loser must see the
    winner's confirmed packet and raise ConflictError rather than
    double-confirming the enrollment.
    """
    import threading

    from django.db import connection

    enrollment = _enrollment(student_a, course)
    packet_a, packet_b = packets[0], packets[1]
    barrier = threading.Barrier(2)
    outcomes: dict[str, str] = {}

    def confirmer(key: str, packet: ExamPacket) -> None:
        try:
            barrier.wait(timeout=10)
            matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)
            outcomes[key] = "ok"
        except ConflictError:
            outcomes[key] = "conflict"
        except Exception as exc:  # pragma: no cover - diagnostic only
            outcomes[key] = f"err:{exc}"
        finally:
            connection.close()

    threads = [
        threading.Thread(target=confirmer, args=("a", packet_a)),
        threading.Thread(target=confirmer, args=("b", packet_b)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads)

    assert sorted(outcomes.values()) == ["conflict", "ok"]
    confirmed = ExamPacket.objects.filter(
        assignment=packet_a.assignment,
        enrollment=enrollment,
        status=PacketStatus.CONFIRMED,
    )
    assert confirmed.count() == 1
