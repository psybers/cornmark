"""Deterministic fake-LMS fixture dataset (P01-03).

Everything here is synthetic: provider ``"fake"`` identities, courses,
assignments, roster learners, and submissions. Learner records are
provider-side data; the demo may bind one declared identity to a roster
enrollment through ``LEARNER_LOGIN_IDENTITIES`` (P01-04 seed, ADR 0045).
Staff login identities are declared separately in ``LOGIN_IDENTITIES``.

Scenario coverage required by PLAN.md Phase 1:
- a normal multi-page PDF submission,
- a missing submission (enrolled learner, no submission record),
- a submission with two PDF files,
- a replacement attempt (attempt 2 supersedes attempt 1),
- a graded zero score,
- import-error fixture *specifications* for scenarios whose import
  schemas arrive in Phase 2 (unsupported type, encrypted PDF, oversized).
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from apps.lms.adapter import (
    ProviderAssignment,
    ProviderCourse,
    ProviderFile,
    ProviderSubmission,
    ProviderUser,
)
from apps.lms.pdf_fixtures import PdfPage, build_pdf

PROVIDER = "fake"

# Stable external IDs keep fixture identity reproducible across resets.
COURSE_ID = "fake-course-bio101"
ASSIGNMENT_ID = "fake-assignment-exam1"

# Second course deliberately reuses ASSIGNMENT_ID as its external ID: provider
# IDs are not globally unique, so calls must be scoped by course (PLAN.md).
COURSE2_ID = "fake-course-bio202"
# Third course hosts the populated post-grading demo surfaces (rich
# multi-version scan exam, seeded quiz attempts, anonymous grading) so
# the workflow specs' pristine fixtures stay untouched.
COURSE3_ID = "fake-course-bio303"
PROJECT_ASSIGNMENT_ID = "fake-assignment-project1"
# Dedicated learner-dispute target so Phase 19 fixtures do not consume the
# clean "Exam 1 - Written" state used by the outline/rubric/grading specs.
EXAM2_ASSIGNMENT_ID = "fake-assignment-exam2"
PDF_ASSIGNMENT_ID = "fake-assignment-ps1"
# Phase 24 demo-seed target: claimed at seed time by a populated
# PdfAssignment (outline + group/individual uploads + selections +
# grades) so the demo shows the feature with data. "Problem Set 1 - PDF"
# stays unclaimed for the staff-create e2e flow.
PDF2_ASSIGNMENT_ID = "fake-assignment-ps2"
# Phase 29 demo-seed target: seed_demo claims this with a published quiz
# (auto-graded + manual questions) so the demo shows the feature with
# data and the quiz e2e can drive take → grade → release → export.
QUIZ_ASSIGNMENT_ID = "fake-assignment-quiz1"
# Populated-demo targets on course 3: a multi-version uploaded-scan exam
# (confirmed packets, published outline, graded + approved + released +
# exported, grouping run, regrade requests) and a quiz with seeded
# attempts/grades/release/regrade request.
EXAM3_ASSIGNMENT_ID = "fake-assignment-exam3"
QUIZ2_ASSIGNMENT_ID = "fake-assignment-quiz2"

INSTRUCTOR_PROVIDER_ID = "fake-user-instructor"
TA_PROVIDER_ID = "fake-user-ta"


# Login identities the demo seed creates as Django users. Passwords are
# set by the seed command, not stored here.
@dataclass(frozen=True)
class LoginIdentity:
    email: str
    first_name: str
    last_name: str
    role: str  # "instructor" | "ta" - becomes CourseMember.role at seed time


LOGIN_IDENTITIES: tuple[LoginIdentity, ...] = (
    LoginIdentity("instructor@demo.cornmark.com", "Ada", "Instructor", "instructor"),
    LoginIdentity("ta@demo.cornmark.com", "Terry", "Assistant", "ta"),
)


@dataclass(frozen=True)
class LearnerLoginIdentity:
    """Demo learner login bound to one roster student enrollment.

    ``provider_user_id`` selects the roster ``ProviderUser``; ``course_ids``
    are the provider course IDs whose active enrollments receive approved
    join requests. The seed creates the registration/login through the
    accounts services so the demo exercises the same learner scope as a
    real approved student.
    """

    email: str
    first_name: str
    last_name: str
    provider_user_id: str
    course_ids: tuple[str, ...]


LEARNER_LOGIN_IDENTITIES: tuple[LearnerLoginIdentity, ...] = (
    LearnerLoginIdentity(
        email="blake.student@demo.cornmark.com",
        first_name="Blake",
        last_name="Student",
        provider_user_id="fake-student-001",
        course_ids=(COURSE_ID, COURSE2_ID, COURSE3_ID),
    ),
)


@dataclass(frozen=True)
class PendingRegistration:
    """Self-registered student left in the instructor's pending queue.

    ``course_ids`` are the provider course IDs the join request targets;
    the seed leaves every request PENDING (never approves) so the
    registration review queue has demo rows.
    """

    email: str
    name: str
    course_ids: tuple[str, ...]


PENDING_REGISTRATIONS: tuple[PendingRegistration, ...] = (
    PendingRegistration(
        email="pending.one@demo.cornmark.com",
        name="Pending One",
        course_ids=(COURSE3_ID,),
    ),
    PendingRegistration(
        email="pending.two@demo.cornmark.com",
        name="Pending Two",
        course_ids=(COURSE3_ID, COURSE_ID),
    ),
    PendingRegistration(
        email="pending.three@demo.cornmark.com",
        name="Pending Three",
        course_ids=(COURSE_ID,),
    ),
)

# Provider-side staff identities (what the fake LMS reports for its users).
STAFF_PROVIDER_USERS: tuple[ProviderUser, ...] = (
    ProviderUser(
        provider_user_id=INSTRUCTOR_PROVIDER_ID,
        name="Ada Instructor",
        sis_user_id="W0000001",
        login_id="instructor@demo.cornmark.com",
        role="teacher",
    ),
    ProviderUser(
        provider_user_id=TA_PROVIDER_ID,
        name="Terry Assistant",
        sis_user_id="W0000002",
        login_id="ta@demo.cornmark.com",
        role="ta",
    ),
)

# Enrolled learners - provider records only. One declared demo login may
# carry the matching provider login_id so the ADR 0045 roster auto-match
# rule has a deterministic target; the rest stay provider-side only.
ROSTER: tuple[ProviderUser, ...] = (
    ProviderUser(
        provider_user_id="fake-student-001",
        name="Blake Student",
        sis_user_id="S0001001",
        login_id="blake.student@demo.cornmark.com",
        role="student",
    ),
    ProviderUser(
        provider_user_id="fake-student-002",
        name="Casey Learner",
        sis_user_id="S0001002",
        role="student",
    ),
    ProviderUser(
        provider_user_id="fake-student-003",
        name="Drew Missing",
        sis_user_id="S0001003",
        role="student",
    ),
    ProviderUser(
        provider_user_id="fake-student-004",
        name="Emery Zero",
        sis_user_id="S0001004",
        role="student",
    ),
    ProviderUser(
        provider_user_id="fake-student-005",
        name="Frank Files",
        sis_user_id="S0001005",
        role="student",
    ),
    ProviderUser(
        provider_user_id="fake-student-006",
        name="Gray Retry",
        sis_user_id="S0001006",
        role="student",
    ),
)

COURSES: tuple[ProviderCourse, ...] = (
    ProviderCourse(
        provider_course_id=COURSE_ID,
        name="Biology 101 - Cells and Genetics",
        course_code="BIOL-101",
        time_zone="America/Chicago",
        description="Introductory cell biology and genetics (synthetic fixture).",
        term_name="Spring 2026",
    ),
    ProviderCourse(
        provider_course_id=COURSE2_ID,
        name="Biology 202 - Molecular Biology",
        course_code="BIOL-202",
        time_zone="America/Chicago",
        description="Molecular biology seminar (synthetic fixture).",
        term_name="Fall 2025",
    ),
    ProviderCourse(
        provider_course_id=COURSE3_ID,
        name="Biology 303 - Physiology",
        course_code="BIOL-303",
        time_zone="America/Chicago",
        description="Physiology lab course (synthetic fixture).",
        term_name="Spring 2026",
    ),
)

ASSIGNMENTS: tuple[ProviderAssignment, ...] = (
    ProviderAssignment(
        provider_assignment_id=ASSIGNMENT_ID,
        course_id=COURSE_ID,
        name="Exam 1 - Written",
        points_possible=Decimal("100.0"),
        unlock_at=datetime(2026, 1, 10, 9, 0, tzinfo=UTC),
        due_at=datetime(2026, 1, 20, 23, 59, tzinfo=UTC),
    ),
    # Same external assignment ID as course 1's - only unique per course.
    ProviderAssignment(
        provider_assignment_id=ASSIGNMENT_ID,
        course_id=COURSE2_ID,
        name="Midterm - Written",
        points_possible=Decimal("120.0"),
    ),
    # Code-project fixture target: 10 automated + 10 manual points.
    ProviderAssignment(
        provider_assignment_id=PROJECT_ASSIGNMENT_ID,
        course_id=COURSE2_ID,
        name="Project 1 - Python",
        points_possible=Decimal("20.0"),
        unlock_at=datetime(2026, 1, 5, 9, 0, tzinfo=UTC),
        due_at=datetime(2026, 1, 25, 23, 59, tzinfo=UTC),
    ),
    # Phase 19 learner-dispute target: released outline/results live here so
    # Biology 101's "Exam 1 - Written" stays clean for workflow specs.
    ProviderAssignment(
        provider_assignment_id=EXAM2_ASSIGNMENT_ID,
        course_id=COURSE2_ID,
        name="Exam 2 - Written",
        points_possible=Decimal("100.0"),
        unlock_at=datetime(2026, 1, 26, 9, 0, tzinfo=UTC),
        due_at=datetime(2026, 2, 6, 23, 59, tzinfo=UTC),
    ),
    # Phase 21 gate target: an unclaimed Canvas assignment the staff UI can
    # turn into a PDF assignment. Lives in course 1 (full roster) so the
    # learner group flow has classmates to add. No dates -> the effective
    # window stays open so learners can upload in demo/e2e runs.
    ProviderAssignment(
        provider_assignment_id=PDF_ASSIGNMENT_ID,
        course_id=COURSE_ID,
        name="Problem Set 1 - PDF",
        points_possible=Decimal("25.0"),
        published=True,
    ),
    # Phase 24 demo-seed target: seed_demo claims this with a populated
    # PDF assignment. Same course as ps1 (full roster for groups).
    ProviderAssignment(
        provider_assignment_id=PDF2_ASSIGNMENT_ID,
        course_id=COURSE_ID,
        name="Problem Set 2 - PDF",
        points_possible=Decimal("25.0"),
        published=True,
    ),
    # Phase 29 demo-seed target: claimed at seed time by a published quiz.
    # No dates -> the effective window stays open so learners can attempt
    # in demo/e2e runs regardless of the current date.
    ProviderAssignment(
        provider_assignment_id=QUIZ_ASSIGNMENT_ID,
        course_id=COURSE_ID,
        name="Quiz 1 - Cells",
        points_possible=Decimal("10.0"),
        published=True,
    ),
    # Course-3 populated-demo targets (see the ID comments above).
    ProviderAssignment(
        provider_assignment_id=EXAM3_ASSIGNMENT_ID,
        course_id=COURSE3_ID,
        name="Exam 3 - Written",
        points_possible=Decimal("100.0"),
        published=True,
    ),
    ProviderAssignment(
        provider_assignment_id=QUIZ2_ASSIGNMENT_ID,
        course_id=COURSE3_ID,
        name="Quiz 2 - Physiology Check",
        points_possible=Decimal("12.0"),
        published=True,
    ),
)

_SUBMITTED = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)

# PDF fixture bytes are generated deterministically at import time.
EXAM_PDF_3PAGE = build_pdf(
    [
        PdfPage("Synthetic Exam - Page 1", ("Fixture content only.", "No real student data.")),
        PdfPage("Synthetic Exam - Page 2", ("Second page of the fixture packet.",)),
        PdfPage("Synthetic Exam - Page 3", ("Third page of the fixture packet.",)),
    ]
)
WORK_PDF_A = build_pdf(
    [PdfPage("Student Work - Part A", ("First file of a two-file submission.",))]
)
WORK_PDF_B = build_pdf(
    [
        PdfPage("Student Work - Part B", ("Second file of a two-file submission.",)),
        PdfPage("Student Work - Part B (continued)", ("Continuation page.",)),
    ]
)
RETRY_PDF_V1 = build_pdf([PdfPage("First Attempt", ("Superseded attempt.",))])
RETRY_PDF_V2 = build_pdf(
    [
        PdfPage("Replacement Attempt", ("Current attempt after resubmission.",)),
        PdfPage("Replacement Attempt - page 2", ("Additional work.",)),
    ]
)
# Course-2 midterm extras: two more enrolled students so the code
# project demo has non-login learner attempts and extension targets.
COURSE2_WORK_PDF_C = build_pdf(
    [PdfPage("Midterm Work - Part C", ("First file of a course-2 submission.",))]
)
COURSE2_WORK_PDF_D = build_pdf(
    [
        PdfPage("Midterm Work - Part D", ("Second file of a course-2 submission.",)),
        PdfPage("Midterm Work - Part D (continued)", ("Continuation page.",)),
    ]
)
ZERO_SCORE_PDF = build_pdf([PdfPage("Attempted Exam", ("Submitted but scored zero.",))])
EXAM2_PDF = build_pdf([PdfPage("Synthetic Exam 2 - Page 1", ("Dedicated regrade fixture.",))])

PDF_FILES: dict[str, bytes] = {
    "file-exam-scan-001": EXAM_PDF_3PAGE,
    "file-work-a": WORK_PDF_A,
    "file-work-b": WORK_PDF_B,
    "file-retry-v1": RETRY_PDF_V1,
    "file-retry-v2": RETRY_PDF_V2,
    "file-course2-work-c": COURSE2_WORK_PDF_C,
    "file-course2-work-d": COURSE2_WORK_PDF_D,
    "file-zero-score": ZERO_SCORE_PDF,
    "file-course2-scan": WORK_PDF_A,
    "file-exam2-scan": EXAM2_PDF,
}

SUBMISSIONS: tuple[ProviderSubmission, ...] = (
    # Normal multi-page PDF submission, ungraded.
    ProviderSubmission(
        provider_submission_id="fake-sub-001",
        course_id=COURSE_ID,
        assignment_id=ASSIGNMENT_ID,
        user_id="fake-student-001",
        attempt=1,
        workflow_state="submitted",
        submitted_at=_SUBMITTED,
        score=None,
        files=(
            ProviderFile(
                provider_file_id="file-exam-scan-001",
                filename="exam-scan.pdf",
                content_type="application/pdf",
                size_bytes=len(EXAM_PDF_3PAGE),
                attempt=1,
            ),
        ),
    ),
    # Graded zero score - distinct from missing/excused.
    ProviderSubmission(
        provider_submission_id="fake-sub-002",
        course_id=COURSE_ID,
        assignment_id=ASSIGNMENT_ID,
        user_id="fake-student-004",
        attempt=1,
        workflow_state="graded",
        submitted_at=_SUBMITTED,
        score=Decimal("0.0"),
        files=(
            ProviderFile(
                provider_file_id="file-zero-score",
                filename="exam-scan.pdf",
                content_type="application/pdf",
                size_bytes=len(ZERO_SCORE_PDF),
                attempt=1,
            ),
        ),
    ),
    # Two PDF files on one submission.
    ProviderSubmission(
        provider_submission_id="fake-sub-003",
        course_id=COURSE_ID,
        assignment_id=ASSIGNMENT_ID,
        user_id="fake-student-005",
        attempt=1,
        workflow_state="submitted",
        submitted_at=_SUBMITTED,
        score=None,
        files=(
            ProviderFile(
                provider_file_id="file-work-a",
                filename="work-part-a.pdf",
                content_type="application/pdf",
                size_bytes=len(WORK_PDF_A),
                attempt=1,
            ),
            ProviderFile(
                provider_file_id="file-work-b",
                filename="work-part-b.pdf",
                content_type="application/pdf",
                size_bytes=len(WORK_PDF_B),
                attempt=1,
            ),
        ),
    ),
    # Replacement attempt: attempt 1 superseded by attempt 2.
    ProviderSubmission(
        provider_submission_id="fake-sub-004a",
        course_id=COURSE_ID,
        assignment_id=ASSIGNMENT_ID,
        user_id="fake-student-006",
        attempt=1,
        workflow_state="submitted",
        submitted_at=_SUBMITTED,
        score=None,
        files=(
            ProviderFile(
                provider_file_id="file-retry-v1",
                filename="exam-attempt-1.pdf",
                content_type="application/pdf",
                size_bytes=len(RETRY_PDF_V1),
                attempt=1,
            ),
        ),
    ),
    ProviderSubmission(
        provider_submission_id="fake-sub-004b",
        course_id=COURSE_ID,
        assignment_id=ASSIGNMENT_ID,
        user_id="fake-student-006",
        attempt=2,
        workflow_state="submitted",
        submitted_at=datetime(2026, 1, 16, 9, 30, tzinfo=UTC),
        score=None,
        files=(
            ProviderFile(
                provider_file_id="file-retry-v2",
                filename="exam-attempt-2.pdf",
                content_type="application/pdf",
                size_bytes=len(RETRY_PDF_V2),
                attempt=2,
            ),
        ),
    ),
    # fake-student-002 has a pending (unsubmitted) placeholder; -003 has no
    # submission record at all (missing submission fixture).
    ProviderSubmission(
        provider_submission_id="fake-sub-005",
        course_id=COURSE_ID,
        assignment_id=ASSIGNMENT_ID,
        user_id="fake-student-002",
        attempt=1,
        workflow_state="pending",
        submitted_at=None,
        score=None,
    ),
    # Course 2 submission reusing the same external assignment ID - resolves
    # only when calls are scoped by course_id.
    ProviderSubmission(
        provider_submission_id="fake-sub-101",
        course_id=COURSE2_ID,
        assignment_id=ASSIGNMENT_ID,
        user_id="fake-student-001",
        attempt=1,
        workflow_state="submitted",
        submitted_at=_SUBMITTED,
        score=None,
        files=(
            ProviderFile(
                provider_file_id="file-course2-scan",
                filename="midterm-scan.pdf",
                content_type="application/pdf",
                size_bytes=len(WORK_PDF_A),
                attempt=1,
            ),
        ),
    ),
    # Two more course-2 midterm submissions so enrollments exist for
    # learners without logins (code-project attempt/extension targets).
    ProviderSubmission(
        provider_submission_id="fake-sub-102",
        course_id=COURSE2_ID,
        assignment_id=ASSIGNMENT_ID,
        user_id="fake-student-002",
        attempt=1,
        workflow_state="submitted",
        submitted_at=_SUBMITTED,
        score=None,
        files=(
            ProviderFile(
                provider_file_id="file-course2-work-c",
                filename="midterm-part-c.pdf",
                content_type="application/pdf",
                size_bytes=len(COURSE2_WORK_PDF_C),
                attempt=1,
            ),
        ),
    ),
    ProviderSubmission(
        provider_submission_id="fake-sub-103",
        course_id=COURSE2_ID,
        assignment_id=ASSIGNMENT_ID,
        user_id="fake-student-005",
        attempt=1,
        workflow_state="submitted",
        submitted_at=_SUBMITTED,
        score=None,
        files=(
            ProviderFile(
                provider_file_id="file-course2-work-d",
                filename="midterm-part-d.pdf",
                content_type="application/pdf",
                size_bytes=len(COURSE2_WORK_PDF_D),
                attempt=1,
            ),
        ),
    ),
    # Dedicated Phase 19 exam fixture for the declared learner.
    ProviderSubmission(
        provider_submission_id="fake-sub-201",
        course_id=COURSE2_ID,
        assignment_id=EXAM2_ASSIGNMENT_ID,
        user_id="fake-student-001",
        attempt=1,
        workflow_state="submitted",
        submitted_at=_SUBMITTED,
        score=None,
        files=(
            ProviderFile(
                provider_file_id="file-exam2-scan",
                filename="exam2-scan.pdf",
                content_type="application/pdf",
                size_bytes=len(EXAM2_PDF),
                attempt=1,
            ),
        ),
    ),
)

# Import-error fixture *specifications*. Phase 2's import pipeline defines
# the schemas these scenarios exercise; they are declared here so the fake
# adapter and demo data stay aligned with them.
IMPORT_ERROR_FIXTURES: tuple[dict[str, str], ...] = (
    {
        "key": "unsupported-file-type",
        "description": (
            "Submission attachment is not a PDF (e.g. image/zip); "
            "import must reject with a clear error."
        ),
        "expected_outcome": "rejected_with_error",
    },
    {
        "key": "encrypted-pdf",
        "description": "PDF requires a password; processing must fail safely and remain retryable.",
        "expected_outcome": "rejected_with_error",
    },
    {
        "key": "oversized-file",
        "description": (
            "Attachment exceeds configured file/page limits; rejected before processing."
        ),
        "expected_outcome": "rejected_with_error",
    },
)
