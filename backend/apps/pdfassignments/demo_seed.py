"""Deterministic PDF-assignment fixture for the offline demo (P24-01).

``apps.lms.demo.seed_demo`` calls this after materializing provider
submissions so the demo shows the M7 feature populated: a group-enabled
PDF assignment with a published outline, a two-member group submission
(with a resubmission and a learner page selection), an individual
submission with a staff selection override, and graded results on every
active attempt — enough for the review/statistics/export walkthroughs.

Everything goes through the real services (``create_pdf_assignment``,
``groups.staff_create_group``, ``uploads.submit_pdf``,
``selections.set_pages``, ``grading_services.create_result``) so the
seeded rows satisfy the same invariants as live data. Idempotent: the
profile, outline publication, and submission set are each created only
when absent.
"""

from decimal import Decimal

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.assignments.models import OutlinePublication, Question, RubricEntry
from apps.courses.models import Course
from apps.grading import services as grading_services
from apps.grading.models import GradingResult
from apps.lms import fixtures
from apps.lms.models import Assignment, Enrollment, SubmissionVersion
from apps.pdfassignments import groups, selections, services, uploads
from apps.pdfassignments.models import (
    PageSelectionEntry,
    PdfAssignment,
    QuestionPageSelection,
)

_QUESTION_TITLE = "Problem 1"
_ITEM_TITLE = "Core answer"

# (provider_user_id, attempt PDFs) — group members share one submission;
# the second upload is a resubmission by the other member.
_GROUP_MEMBER_IDS = ("fake-student-001", "fake-student-002")
_INDIVIDUAL_ID = "fake-student-003"


def _enrollment(
    enrollments: dict[tuple[str, str], Enrollment], course_id: str, provider_user_id: str
) -> Enrollment:
    enrollment = enrollments.get((course_id, provider_user_id))
    if enrollment is None:
        raise RuntimeError(
            f"Demo PDF assignment has no enrollment for {provider_user_id} in {course_id}."
        )
    return enrollment


def _ensure_profile(*, course: Course, assignment: Assignment) -> PdfAssignment:
    pdf = PdfAssignment.objects.filter(assignment=assignment).first()
    if pdf is not None:
        return pdf
    return services.create_pdf_assignment(
        course=course,
        assignment=assignment,
        group_submissions=True,
        group_max_size=3,
        description="Upload your **problem set** as a single PDF (demo fixture).",
    )


def _ensure_outline(*, pdf: PdfAssignment, actor: User) -> tuple[Question, RubricEntry]:
    """Publish the one-leaf demo outline once; later seeds keep it."""
    if OutlinePublication.objects.filter(assignment=pdf.assignment).exists():
        question = Question.objects.get(
            assignment=pdf.assignment, title=_QUESTION_TITLE, parent__isnull=True
        )
        entry = RubricEntry.objects.get(question=question, title=_ITEM_TITLE)
        return question, entry
    question = outline_services.create_question(
        assignment=pdf.assignment,
        title=_QUESTION_TITLE,
        points=Decimal("25.00"),
        position=0,
    )
    entry = outline_services.create_rubric_entry(
        question=question,
        kind=RubricEntry.Kind.ITEM,
        title=_ITEM_TITLE,
        points=Decimal("25.00"),
    )
    outline_services.publish_outline(assignment=pdf.assignment, actor=actor)
    return question, entry


def _active_version(pdf: PdfAssignment, enrollment: Enrollment) -> SubmissionVersion:
    subject = uploads.learner_submission_for(pdf, enrollment)
    assert subject is not None
    version = grading_services.active_version(subject)
    assert version is not None
    return version


def seed_pdf_assignment_demo(
    *,
    course: Course,
    assignment: Assignment,
    actor: User,
    enrollments: dict[tuple[str, str], Enrollment],
) -> dict[str, int]:
    """Seed the demo PDF assignment; returns summary counts."""
    pdf = _ensure_profile(course=course, assignment=assignment)
    question, entry = _ensure_outline(pdf=pdf, actor=actor)
    # Learners only see published assignments (ADR 0098); publish is
    # idempotent so reseeds are unaffected.
    if pdf.state != PdfAssignment.State.PUBLISHED:
        pdf = services.publish_pdf_assignment(pdf=pdf)

    summary = {"pdf_assignments": 1}

    course_key = course.external_course_id
    assert course_key is not None
    member_enrollments = [_enrollment(enrollments, course_key, pid) for pid in _GROUP_MEMBER_IDS]
    individual = _enrollment(enrollments, course_key, _INDIVIDUAL_ID)

    # Guarded so reruns update in place; deleting seeded subjects
    # out-of-band between reseeds is not supported (reset_demo rebuilds).
    assignment_versions = SubmissionVersion.objects.filter(
        submission__assignment=assignment,
        source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD,
    )
    if not assignment_versions.exists():
        groups.staff_create_group(
            pdf=pdf,
            member_enrollment_ids=[e.pk for e in member_enrollments],
            actor=actor,
        )
        # Group attempt 1 by the first member, resubmission by the
        # second — both land on the shared group submission.
        uploads.submit_pdf(
            pdf=pdf,
            enrollment=member_enrollments[0],
            data=fixtures.WORK_PDF_A,
            filename="problem-set-a.pdf",
        )
        uploads.submit_pdf(
            pdf=pdf,
            enrollment=member_enrollments[1],
            data=fixtures.WORK_PDF_B,
            filename="problem-set-b.pdf",
        )
        # Individual submission on the 3-page fixture.
        uploads.submit_pdf(
            pdf=pdf,
            enrollment=individual,
            data=fixtures.EXAM_PDF_3PAGE,
            filename="problem-set-individual.pdf",
        )

    group_version = _active_version(pdf, member_enrollments[1])
    individual_version = _active_version(pdf, individual)

    # Page selections (ADR 0074): learner choice on the group attempt,
    # staff override on the individual attempt. Guarded per version so a
    # learner resubmission between reseeds still gets pages seeded.
    selection_specs = (
        (group_version, [2], PageSelectionEntry.Source.STUDENT, member_enrollments[1]),
        (individual_version, [1, 3], PageSelectionEntry.Source.STAFF, None),
    )
    for sel_version, pages, source, sel_enrollment in selection_specs:
        if QuestionPageSelection.objects.filter(version=sel_version, question=question).exists():
            continue
        selections.set_pages(
            pdf=pdf,
            version=sel_version,
            question_id=question.pk,
            pages=pages,
            actor=actor,
            source=source,
            enrollment=sel_enrollment,
        )

    # Grade every active attempt so review/statistics/export demos have
    # totals to show. Group members share one submission/version, so
    # grade each distinct active version exactly once.
    graded = set(
        GradingResult.objects.filter(
            version__in=(group_version, individual_version), question=question
        ).values_list("version_id", flat=True)
    )
    for version in (group_version, individual_version):
        if version.pk in graded:
            continue
        grading_services.create_result(
            version=version,
            question=question,
            actor=actor,
            selected_item_ids=[entry.pk],
        )

    version_count = SubmissionVersion.objects.filter(
        submission__assignment=assignment,
        source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD,
    ).count()
    return {**summary, "pdf_submissions": 2, "pdf_versions": version_count}
