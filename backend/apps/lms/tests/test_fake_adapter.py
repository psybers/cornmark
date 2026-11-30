"""Fake LMS adapter and fixture tests (P01-03).

Verifies the offline seam is deterministic, paginates, returns real
multi-page PDF bytes, covers the required submission scenarios, keeps
learners separate from login users, and never touches the network.
"""

from collections.abc import Callable
from decimal import Decimal

import pytest

from apps.lms import fixtures
from apps.lms.adapter import (
    LMSAdapter,
    LMSAuthError,
    LMSNotFoundError,
    LMSRateLimitError,
    ProviderPage,
    ProviderSubmission,
)
from apps.lms.fake import FakeLMSAdapter
from apps.lms.pdf_fixtures import build_pdf, count_pdf_pages


@pytest.fixture
def adapter() -> FakeLMSAdapter:
    return FakeLMSAdapter()


def _all_pages[T](fetch: Callable[..., ProviderPage[T]], **kwargs: object) -> list[T]:
    """Drain a paginated adapter method."""
    items: list[T] = []
    page: int | str = 1
    while True:
        result = fetch(page=page, **kwargs)
        items.extend(result.items)
        if result.next_page is None:
            return items
        page = result.next_page


def test_adapter_satisfies_protocol(adapter: FakeLMSAdapter) -> None:
    typed: LMSAdapter = adapter
    assert typed.get_self().provider == "fake"


def test_get_self_is_deterministic(adapter: FakeLMSAdapter) -> None:
    assert FakeLMSAdapter().get_self() == adapter.get_self()
    assert adapter.get_self().provider_user_id == fixtures.INSTRUCTOR_PROVIDER_ID


def test_courses_assignments_and_roster(adapter: FakeLMSAdapter) -> None:
    courses = _all_pages(adapter.list_courses)
    assert {c.provider_course_id for c in courses} == {
        fixtures.COURSE_ID,
        fixtures.COURSE2_ID,
        fixtures.COURSE3_ID,
    }

    assignments = _all_pages(adapter.list_assignments, course_id=fixtures.COURSE_ID)
    assert {a.provider_assignment_id for a in assignments} == {
        fixtures.ASSIGNMENT_ID,
        fixtures.PDF_ASSIGNMENT_ID,
        fixtures.PDF2_ASSIGNMENT_ID,
        fixtures.QUIZ_ASSIGNMENT_ID,
    }
    exam = next(a for a in assignments if a.provider_assignment_id == fixtures.ASSIGNMENT_ID)
    assert exam.points_possible == Decimal("100.0")

    roster = _all_pages(adapter.list_roster, course_id=fixtures.COURSE_ID)
    learner_ids = {u.provider_user_id for u in roster if u.role == "student"}
    assert learner_ids == {u.provider_user_id for u in fixtures.ROSTER}
    # Staff provider identities are listed alongside learners.
    assert fixtures.INSTRUCTOR_PROVIDER_ID in {u.provider_user_id for u in roster}


def test_pagination_walks_all_items(adapter: FakeLMSAdapter) -> None:
    page1 = adapter.list_roster(fixtures.COURSE_ID, page=1, per_page=3)
    assert len(page1.items) == 3
    assert page1.next_page == 2
    page2 = adapter.list_roster(fixtures.COURSE_ID, page=2, per_page=3)
    assert page2.next_page == 3
    page3 = adapter.list_roster(fixtures.COURSE_ID, page=3, per_page=3)
    assert page3.next_page is None
    # 2 staff + 6 learners = 8 items across 3 pages of 3.
    assert len(page1.items) + len(page2.items) + len(page3.items) == 8


def test_unknown_course_returns_empty(adapter: FakeLMSAdapter) -> None:
    page = adapter.list_roster("no-such-course")
    assert page.items == []
    assert page.next_page is None


def test_submissions_cover_required_scenarios(adapter: FakeLMSAdapter) -> None:
    subs = _all_pages(
        adapter.list_submissions,
        course_id=fixtures.COURSE_ID,
        assignment_id=fixtures.ASSIGNMENT_ID,
    )
    by_user: dict[str, list[ProviderSubmission]] = {}
    for s in subs:
        by_user.setdefault(s.user_id, []).append(s)

    # Multi-page PDF submission.
    scan = by_user["fake-student-001"][0]
    assert scan.attempt == 1
    assert len(scan.files) == 1
    assert (
        count_pdf_pages(adapter.get_file(fixtures.COURSE_ID, scan.files[0].provider_file_id)) == 3
    )

    # Graded zero score is distinct from missing/pending.
    zero = by_user["fake-student-004"][0]
    assert zero.score == Decimal("0.0")
    assert zero.workflow_state == "graded"

    # Two PDF files on one submission.
    two_files = by_user["fake-student-005"][0]
    assert len(two_files.files) == 2
    assert {f.filename for f in two_files.files} == {
        "work-part-a.pdf",
        "work-part-b.pdf",
    }

    # Replacement attempt: attempt 2 supersedes attempt 1.
    retry = sorted(by_user["fake-student-006"], key=lambda s: s.attempt)
    assert [s.attempt for s in retry] == [1, 2]
    assert retry[-1].files[0].attempt == 2

    # Missing submission: enrolled learner with no record at all.
    roster_ids = {u.provider_user_id for u in fixtures.ROSTER}
    submitted_ids = {s.user_id for s in subs if s.workflow_state != "pending"}
    assert "fake-student-003" in roster_ids
    assert "fake-student-003" not in submitted_ids


def test_import_error_fixture_specs_declared() -> None:
    keys = {spec["key"] for spec in fixtures.IMPORT_ERROR_FIXTURES}
    assert keys == {"unsupported-file-type", "encrypted-pdf", "oversized-file"}
    for spec in fixtures.IMPORT_ERROR_FIXTURES:
        assert spec["expected_outcome"] == "rejected_with_error"
        assert spec["description"]


def test_pdf_fixtures_are_real_multi_page_pdfs() -> None:
    pdf = fixtures.EXAM_PDF_3PAGE
    assert pdf.startswith(b"%PDF-1.4")
    assert pdf.rstrip().endswith(b"%%EOF")
    assert count_pdf_pages(pdf) == 3
    assert count_pdf_pages(fixtures.WORK_PDF_B) == 2
    # Deterministic: identical inputs produce identical bytes.
    assert build_pdf([]) == build_pdf([])


def test_learners_are_not_login_users() -> None:
    """Roster records stay provider-side; only declared demo learners link.

    ``LOGIN_IDENTITIES`` remains staff-only, and the single roster
    ``login_id`` present is the declared learner binding consumed by the
    seed's ADR 0045 roster match — never an application account by itself.
    """
    learner_logins = {i.email for i in fixtures.LEARNER_LOGIN_IDENTITIES}
    assert all(u.login_id is None or u.login_id in learner_logins for u in fixtures.ROSTER)
    assert {i.role for i in fixtures.LOGIN_IDENTITIES} == {"instructor", "ta"}


def test_get_file_and_failure_injection(adapter: FakeLMSAdapter) -> None:
    data = adapter.get_file(fixtures.COURSE_ID, "file-work-a")
    assert data == fixtures.WORK_PDF_A
    with pytest.raises(LMSNotFoundError):
        adapter.get_file(fixtures.COURSE_ID, "missing-file")

    adapter.fail_with(LMSRateLimitError("slow down"))
    with pytest.raises(LMSRateLimitError):
        adapter.list_courses()
    # Failure is consumed once; the next call succeeds.
    assert adapter.list_courses().items

    adapter.fail_with(LMSAuthError("revoked"))
    with pytest.raises(LMSAuthError):
        adapter.get_self()


def test_get_file_enforces_max_bytes(adapter: FakeLMSAdapter) -> None:
    from apps.lms.adapter import LMSFileTooLargeError

    with pytest.raises(LMSFileTooLargeError):
        adapter.get_file(fixtures.COURSE_ID, "file-work-a", max_bytes=10)
    assert adapter.get_file(fixtures.COURSE_ID, "file-work-a", max_bytes=10**9) == (
        fixtures.WORK_PDF_A
    )


def test_update_grade_records_payload_never_writes() -> None:
    adapter = FakeLMSAdapter()
    adapter.update_grade(
        fixtures.COURSE_ID, fixtures.ASSIGNMENT_ID, "fake-student-001", Decimal("87.5")
    )
    assert adapter.grade_updates == [
        {
            "connection_id": "fake-connection",
            "course_id": fixtures.COURSE_ID,
            "assignment_id": fixtures.ASSIGNMENT_ID,
            "user_id": "fake-student-001",
            "grade": Decimal("87.5"),
            "comment": None,
        }
    ]


def test_grade_write_on_submissionless_assignment_is_readable() -> None:
    """Quiz-linked assignments have no fixture submissions; a posted grade
    must still surface via list_submissions so export reconciliation
    read-back works in demo mode."""
    adapter = FakeLMSAdapter()
    adapter.update_grade(
        fixtures.COURSE_ID,
        fixtures.QUIZ_ASSIGNMENT_ID,
        "fake-student-006",
        Decimal("10.00"),
    )
    subs = _all_pages(
        adapter.list_submissions,
        course_id=fixtures.COURSE_ID,
        assignment_id=fixtures.QUIZ_ASSIGNMENT_ID,
    )
    assert len(subs) == 1
    assert subs[0].user_id == "fake-student-006"
    assert subs[0].score == Decimal("10.00")
    assert subs[0].workflow_state == "graded"


def test_ambiguous_external_ids_resolve_by_course_scope(
    adapter: FakeLMSAdapter,
) -> None:
    """The same external assignment ID exists in two courses; calls must
    return only the scoped course's data (PLAN.md ID-uniqueness rule)."""
    course1 = _all_pages(
        adapter.list_submissions,
        course_id=fixtures.COURSE_ID,
        assignment_id=fixtures.ASSIGNMENT_ID,
    )
    course2 = _all_pages(
        adapter.list_submissions,
        course_id=fixtures.COURSE2_ID,
        assignment_id=fixtures.ASSIGNMENT_ID,
    )
    assert {s.provider_submission_id for s in course1} == {
        "fake-sub-001",
        "fake-sub-002",
        "fake-sub-003",
        "fake-sub-004a",
        "fake-sub-004b",
        "fake-sub-005",
    }
    assert [s.provider_submission_id for s in course2] == [
        "fake-sub-101",
        "fake-sub-102",
        "fake-sub-103",
    ]
    assert all(s.course_id == fixtures.COURSE2_ID for s in course2)

    # Files are course-scoped too: course2's file is invisible under course1.
    assert adapter.get_file(fixtures.COURSE2_ID, "file-course2-scan") == fixtures.WORK_PDF_A
    with pytest.raises(LMSNotFoundError):
        adapter.get_file(fixtures.COURSE_ID, "file-course2-scan")


def test_connection_scope_and_unknown_assignment() -> None:
    adapter = FakeLMSAdapter(connection_id="conn-demo-1")
    adapter.update_grade(
        fixtures.COURSE_ID, fixtures.ASSIGNMENT_ID, "fake-student-001", Decimal("90.0")
    )
    assert adapter.grade_updates[0]["connection_id"] == "conn-demo-1"

    # The ambiguous assignment ID is valid in both courses...
    adapter.update_grade(
        fixtures.COURSE2_ID, fixtures.ASSIGNMENT_ID, "fake-student-001", Decimal("91.0")
    )
    assert len(adapter.grade_updates) == 2
    # ...but an unknown course/assignment pair is rejected.
    with pytest.raises(LMSNotFoundError):
        adapter.update_grade("no-such-course", fixtures.ASSIGNMENT_ID, "u", Decimal("1.0"))


def test_fake_adapter_never_touches_the_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Demo mode cannot contact a live LMS: every adapter call is
    in-memory, so any socket use is a bug (Phase 9 gate)."""
    import socket

    def _boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("fake adapter attempted a network connection")

    monkeypatch.setattr(socket.socket, "connect", _boom)
    monkeypatch.setattr(socket, "create_connection", _boom)

    adapter = FakeLMSAdapter()
    adapter.get_self()
    adapter.list_courses()
    adapter.list_assignments(fixtures.COURSE_ID)
    adapter.list_roster(fixtures.COURSE_ID)
    adapter.list_submissions(fixtures.COURSE_ID, fixtures.ASSIGNMENT_ID)
    adapter.get_file(fixtures.COURSE_ID, "file-work-a")
    adapter.update_grade(
        fixtures.COURSE_ID, fixtures.ASSIGNMENT_ID, "fake-student-001", Decimal("50.0")
    )
    assert adapter.grade_updates[-1]["grade"] == Decimal("50.0")
