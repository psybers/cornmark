"""Idempotent demo seed/reset for the offline fixture dataset (P01-04).

``seed_demo`` materializes ``apps.lms.fixtures`` into the database so the
demo reproduces stable fixture identities without network access: demo
login users, the fake LMS connection, provider-mirrored courses with
memberships, roster students/enrollments, assignments, submission
versions, and private PDF files under ``PRIVATE_FILE_ROOT/demo/``.

``reset_demo`` deletes only demo-owned rows (everything reachable from a
``provider="fake"`` connection plus the fixture login users) and reseeds.
Both functions are invoked exclusively through the ``seed_demo`` /
``reset_demo`` management commands, which refuse to run unless
``settings.DEMO_MODE`` is enabled (``CORNMARK_DEMO_MODE=1``),
``settings.DEBUG`` is on, and the configured default database targets a
local host — so production or remote databases are never demo-reset even
if demo mode is mistakenly enabled there.
"""

import hashlib
import shutil
from pathlib import Path, PurePosixPath

from django.conf import settings
from django.contrib.sessions.models import Session
from django.db import transaction
from django.utils import timezone

from apps.accounts import services as registration_services
from apps.accounts.managers import normalize_email_address
from apps.accounts.models import CourseJoinRequest, StudentRegistration, User
from apps.courses.models import Course, CourseMember, parse_term_name
from apps.lms import fixtures
from apps.lms.adapter import ProviderSubmission
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    StaffEnrollment,
    Student,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)

# Documented development password for the fixture accounts; the commands
# are demo-mode-gated so this credential can never protect real data.
DEMO_PASSWORD = "cornmark-demo"

FAKE_BASE_URL = "fake://offline"
_DEMO_FILE_PREFIX = "demo"

_SUBMITTED_STATES = {"submitted", "graded"}


def _write_fixture_file(object_key: str, content: bytes) -> None:
    """Write fixture bytes under PRIVATE_FILE_ROOT, rejecting escapes."""
    root = Path(settings.PRIVATE_FILE_ROOT).resolve()
    target = (root / PurePosixPath(object_key)).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"Refusing to write outside private file root: {object_key}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)


def _remove_demo_file_tree() -> None:
    """Delete every file the demo seed wrote (the ``demo/`` prefix tree)."""
    root = Path(settings.PRIVATE_FILE_ROOT).resolve()
    tree = (root / _DEMO_FILE_PREFIX).resolve()
    if tree.is_relative_to(root):
        shutil.rmtree(tree, ignore_errors=True)


def _demo_users(password: str) -> dict[str, User]:
    users: dict[str, User] = {}
    for identity in fixtures.LOGIN_IDENTITIES:
        email = normalize_email_address(identity.email)
        user = User.objects.filter(email=email).first()
        if user is None:
            user = User.objects.create_user(
                email=email,
                password=password,
                first_name=identity.first_name,
                last_name=identity.last_name,
            )
        else:
            user.first_name = identity.first_name
            user.last_name = identity.last_name
            user.is_active = True
            user.is_staff = False
            user.is_superuser = False
            user.set_password(password)
            user.save()
        users[email] = user
    return users


def _demo_learner_links(
    *,
    password: str,
    courses: dict[str, Course],
    enrollments: dict[tuple[str, str], Enrollment],
    actor: User,
) -> dict[str, User]:
    """Create the declared learner login and approve its roster links.

    Learners go through the real registration/join services (ADR 0038/0045)
    rather than test helpers, so the demo login has the same approved
    ``CourseJoinRequest`` -> ``Enrollment`` scope as a real student.
    """
    users: dict[str, User] = {}
    for identity in fixtures.LEARNER_LOGIN_IDENTITIES:
        email = normalize_email_address(identity.email)
        registration = registration_services.submit_registration(
            email=email,
            name=f"{identity.first_name} {identity.last_name}",
            password=password,
        )
        sis_ids = {u.provider_user_id: u.sis_user_id for u in fixtures.ROSTER if u.sis_user_id}
        for course_id in identity.course_ids:
            course = courses[course_id]
            enrollment = enrollments.get((course_id, identity.provider_user_id))
            if enrollment is None:
                raise RuntimeError(f"Demo learner {email} has no active enrollment in {course_id}.")
            join_request = registration_services.request_join(
                registration=registration,
                course=course,
                invite=None,
                student_id=sis_ids.get(identity.provider_user_id, ""),
            )
            if join_request.status == CourseJoinRequest.Status.PENDING:
                join_request = registration_services.approve_join_request(
                    join_request=join_request,
                    enrollment=enrollment,
                    actor=actor,
                )
            if (
                join_request.status != CourseJoinRequest.Status.APPROVED
                or join_request.enrollment_id != enrollment.pk
            ):
                raise RuntimeError(f"Demo learner {email} did not approve into {course_id}.")
        user = registration.user or User.objects.get(email=email)
        user.first_name = identity.first_name
        user.last_name = identity.last_name
        user.is_active = True
        user.is_staff = False
        user.is_superuser = False
        user.set_password(password)
        user.save(
            update_fields=[
                "first_name",
                "last_name",
                "is_active",
                "is_staff",
                "is_superuser",
                "password",
            ]
        )
        # Keep the claim hash in sync for the approve -> recreate path even
        # though the live login uses ``user.password``.
        registration.password_hash = user.password
        registration.save(update_fields=["password_hash"])
        users[email] = user
    return users


def _enrolled_provider_ids(course_id: str) -> set[str]:
    """Provider user IDs enrolled in a fixture course.

    Mirrors roster sync (students on the course roster) plus any student
    referenced by that course's submissions.
    """
    ids = {u.provider_user_id for u in fixtures.ROSTER if u.role == "student"}
    if course_id == fixtures.COURSE2_ID:
        # The fake roster for course 2 lists staff only; enrollments come
        # from the students its submissions reference.
        ids = set()
    ids |= {s.user_id for s in fixtures.SUBMISSIONS if s.course_id == course_id}
    return ids


@transaction.atomic
def seed_demo(*, password: str = DEMO_PASSWORD) -> dict[str, int]:
    """Create/update all demo fixture rows. Idempotent; returns counts."""
    users = _demo_users(password)
    instructor = users[normalize_email_address(fixtures.LOGIN_IDENTITIES[0].email)]

    connection, _ = LmsConnection.objects.get_or_create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url=FAKE_BASE_URL,
        defaults={"status": LmsConnection.Status.ACTIVE},
    )

    courses: dict[str, Course] = {}
    for provider_course in fixtures.COURSES:
        lms_term, lms_year = parse_term_name(provider_course.term_name)
        course, _ = Course.objects.get_or_create(
            lms_connection=connection,
            external_course_id=provider_course.provider_course_id,
            defaults={
                "name": provider_course.name,
                "lms_provider": connection.provider,
                "lms_institution": connection.base_url,
                "lms_time_zone": provider_course.time_zone,
                "lms_description": provider_course.description or "",
                "lms_term": lms_term,
                "lms_year": lms_year,
            },
        )
        courses[provider_course.provider_course_id] = course
        # Demo enrollments are fixture-seeded, so mark the roster as
        # synced — exam-template upload requires a prior roster sync.
        if course.last_roster_sync_at is None:
            course.last_roster_sync_at = timezone.now()
            course.save(update_fields=["last_roster_sync_at"])

    # Both staff identities hold their fixture role in every demo course,
    # mirroring the fake provider roster which lists staff in both courses.
    for identity in fixtures.LOGIN_IDENTITIES:
        user = users[normalize_email_address(identity.email)]
        for course in courses.values():
            CourseMember.objects.update_or_create(
                course=course,
                user=user,
                defaults={"role": identity.role},
            )

    # Provider-reported staff rows mirror what roster sync caches
    # (ADR 0102); the fake roster lists them in every demo course.
    for provider_user in fixtures.STAFF_PROVIDER_USERS:
        for course in courses.values():
            StaffEnrollment.objects.update_or_create(
                course=course,
                connection=connection,
                provider_user_id=provider_user.provider_user_id,
                defaults={
                    "name": provider_user.name,
                    "sis_user_id": provider_user.sis_user_id,
                    "login_id": provider_user.login_id,
                    "role": provider_user.role,
                    "state": StaffEnrollment.State.ACTIVE,
                    "last_synced_at": timezone.now(),
                },
            )

    students: dict[str, Student] = {}
    for provider_user in fixtures.ROSTER:
        student, _ = Student.objects.get_or_create(
            connection=connection,
            provider_user_id=provider_user.provider_user_id,
            defaults={
                "name": provider_user.name,
                "sis_user_id": provider_user.sis_user_id,
                "login_id": provider_user.login_id,
            },
        )
        students[provider_user.provider_user_id] = student

    enrollments: dict[tuple[str, str], Enrollment] = {}
    for course_id, course in courses.items():
        for provider_user_id in sorted(_enrolled_provider_ids(course_id)):
            enrolled_student = students.get(provider_user_id)
            if enrolled_student is None:
                continue
            enrollment, _ = Enrollment.objects.get_or_create(
                course=course,
                student=enrolled_student,
                defaults={"state": Enrollment.State.ACTIVE},
            )
            enrollments[(course_id, provider_user_id)] = enrollment

    learner_users = _demo_learner_links(
        password=password,
        courses=courses,
        enrollments=enrollments,
        actor=instructor,
    )

    # Pending join requests: self-registered students left in the
    # instructor's approval queue (never approved by the seed).
    for spec in fixtures.PENDING_REGISTRATIONS:
        registration = registration_services.submit_registration(
            email=spec.email,
            name=spec.name,
            password=password,
            student_id=spec.student_id,
        )
        for course_id in spec.course_ids:
            registration_services.request_join(
                registration=registration,
                course=courses[course_id],
                invite=None,
                student_id=spec.student_id,
            )

    # Anonymous grading on the populated-demo course only: the workflow
    # specs assert real names on courses 1-2, so course 3 carries the
    # anonymized staff surfaces instead.
    rich_course = courses[fixtures.COURSE3_ID]
    if not rich_course.anonymous_grading:
        rich_course.anonymous_grading = True
        rich_course.save(update_fields=["anonymous_grading"])

    assignments: dict[tuple[str, str], Assignment] = {}
    for provider_assignment in fixtures.ASSIGNMENTS:
        course = courses[provider_assignment.course_id]
        assignment, _ = Assignment.objects.get_or_create(
            course=course,
            external_assignment_id=provider_assignment.provider_assignment_id,
            defaults={
                "name": provider_assignment.name,
                "points_possible": provider_assignment.points_possible,
                "published": provider_assignment.published,
                "unlock_at": provider_assignment.unlock_at,
                "due_at": provider_assignment.due_at,
            },
        )
        assignments[(provider_assignment.course_id, provider_assignment.provider_assignment_id)] = (
            assignment
        )

    # Phase 3 demo data: an uploaded-exam assignment with a template
    # revision, two READY scan batches, and candidate packets for the
    # Verify Matches walkthrough. Model-level seed — no workers needed.
    from apps.exams import demo_seed as exam_demo_seed

    exam_summary = exam_demo_seed.seed_exam_demo(
        course=courses[fixtures.COURSE_ID],
        assignment=assignments[(fixtures.COURSE_ID, fixtures.ASSIGNMENT_ID)],
        actor=instructor,
    )

    # One logical Submission per (assignment, enrollment); each provider
    # submission record maps to an immutable attempt version.
    grouped: dict[tuple[str, str, str], list[ProviderSubmission]] = {}
    for submission in fixtures.SUBMISSIONS:
        key = (submission.course_id, submission.assignment_id, submission.user_id)
        grouped.setdefault(key, []).append(submission)

    synced_at = timezone.now()
    for (course_id, assignment_id, user_id), attempts in grouped.items():
        sub_enrollment = enrollments.get((course_id, user_id))
        sub_assignment = assignments.get((course_id, assignment_id))
        if sub_enrollment is None or sub_assignment is None:
            continue
        state = (
            Submission.State.SUBMITTED
            if any(s.workflow_state in _SUBMITTED_STATES for s in attempts)
            else Submission.State.MISSING
        )
        submission_obj, _ = Submission.objects.get_or_create(
            assignment=sub_assignment,
            enrollment=sub_enrollment,
            defaults={"state": state},
        )
        if submission_obj.state != state:
            submission_obj.state = state
            submission_obj.save(update_fields=["state"])

        for attempt in sorted(attempts, key=lambda s: s.attempt):
            version, _ = SubmissionVersion.objects.get_or_create(
                submission=submission_obj,
                attempt=attempt.attempt,
                defaults={
                    "source_type": SubmissionVersion.SourceType.LMS,
                    "provider_submission_id": attempt.provider_submission_id,
                    "submitted_at": attempt.submitted_at,
                    "score": attempt.score,
                    "excused": attempt.excused,
                },
            )
            for position, provider_file in enumerate(attempt.files):
                content = fixtures.PDF_FILES[provider_file.provider_file_id]
                object_key = f"{_DEMO_FILE_PREFIX}/{provider_file.provider_file_id}.pdf"
                SubmissionFile.objects.get_or_create(
                    version=version,
                    provider_file_id=provider_file.provider_file_id,
                    defaults={
                        "position": position,
                        "filename": provider_file.filename,
                        "content_type": provider_file.content_type,
                        "size_bytes": len(content),
                        "object_key": object_key,
                        "sha256": hashlib.sha256(content).hexdigest(),
                        "status": SubmissionFile.Status.IMPORTED,
                    },
                )
                _write_fixture_file(object_key, content)

    # Enrolled students with no provider submission record are missing work.
    for (course_id, user_id), enrollment in enrollments.items():
        course_assignment = next(
            (a for (cid, _aid), a in assignments.items() if cid == course_id), None
        )
        if course_assignment is None:
            continue
        has_provider_submission = any(
            s.course_id == course_id and s.user_id == user_id for s in fixtures.SUBMISSIONS
        )
        if not has_provider_submission:
            Submission.objects.get_or_create(
                assignment=course_assignment,
                enrollment=enrollment,
                defaults={"state": Submission.State.MISSING},
            )
        enrollment.last_synced_at = synced_at
        enrollment.save(update_fields=["last_synced_at"])

    # Phase 19 demo data: a released exam grade the learner can dispute and
    # a published code project with a completed, released attempt. Both
    # seeds are model/service-layer and idempotent.
    from apps.grading import demo_seed as grading_demo_seed
    from apps.projects import demo_seed as project_demo_seed

    learner_identity = fixtures.LEARNER_LOGIN_IDENTITIES[0]
    learner_email = normalize_email_address(learner_identity.email)
    grading_summary = grading_demo_seed.seed_exam_grading_demo(
        assignment=assignments[(fixtures.COURSE2_ID, fixtures.EXAM2_ASSIGNMENT_ID)],
        enrollment=enrollments[(fixtures.COURSE2_ID, learner_identity.provider_user_id)],
        actor=instructor,
    )
    project_summary: dict[str, int] = {}
    project_assignment = assignments.get((fixtures.COURSE2_ID, fixtures.PROJECT_ASSIGNMENT_ID))
    project_enrollment = enrollments.get((fixtures.COURSE2_ID, learner_identity.provider_user_id))
    if project_assignment is not None and project_enrollment is not None:
        project_summary = project_demo_seed.seed_project_demo(
            course=courses[fixtures.COURSE2_ID],
            assignment=project_assignment,
            enrollment=project_enrollment,
            learner=learner_users[learner_email],
            actor=instructor,
            enrollments=enrollments,
        )

    # Phase 24 demo data: a populated PDF assignment (group + individual
    # uploads, page selections, graded results) on the dedicated spare
    # LMS assignment so "Problem Set 1 - PDF" stays unclaimed for the
    # staff-create e2e flow. Model/service-layer and idempotent.
    from apps.pdfassignments import demo_seed as pdf_demo_seed

    pdf_assignment = assignments.get((fixtures.COURSE_ID, fixtures.PDF2_ASSIGNMENT_ID))
    pdf_summary: dict[str, int] = {}
    if pdf_assignment is not None:
        pdf_summary = pdf_demo_seed.seed_pdf_assignment_demo(
            course=courses[fixtures.COURSE_ID],
            assignment=pdf_assignment,
            actor=instructor,
            enrollments=enrollments,
        )

    # Phase 29 demo data: a published quiz (auto-graded + manual
    # questions, no attempts) on the dedicated spare LMS assignment
    # so learners can take it and staff can grade/release/export.
    # Model/service-layer and idempotent.
    from apps.quizzes import demo_seed as quiz_demo_seed

    quiz_assignment = assignments.get((fixtures.COURSE_ID, fixtures.QUIZ_ASSIGNMENT_ID))
    quiz_summary: dict[str, int] = {}
    if quiz_assignment is not None:
        quiz_summary = quiz_demo_seed.seed_quiz_demo(
            course=courses[fixtures.COURSE_ID],
            assignment=quiz_assignment,
        )

    # Populated-demo course 3: a multi-version scan exam walked end to
    # end (confirmed packets, outline, grades, review approval, release,
    # export batch, grouping run, regrade requests) and a quiz with
    # seeded attempts/grades/release plus a pending learner dispute.
    # Dedicated fixtures keep the workflow specs' pristine state intact.
    rich_exam_summary: dict[str, int] = {}
    rich_exam_assignment = assignments.get((fixtures.COURSE3_ID, fixtures.EXAM3_ASSIGNMENT_ID))
    if rich_exam_assignment is not None:
        rich_exam_summary = exam_demo_seed.seed_rich_exam_demo(
            course=rich_course,
            assignment=rich_exam_assignment,
            actor=instructor,
            learner=learner_users[learner_email],
        )
    review_quiz_summary: dict[str, int] = {}
    review_quiz_assignment = assignments.get((fixtures.COURSE3_ID, fixtures.QUIZ2_ASSIGNMENT_ID))
    if review_quiz_assignment is not None:
        review_quiz_summary = quiz_demo_seed.seed_review_quiz_demo(
            course=rich_course,
            assignment=review_quiz_assignment,
            enrollments=enrollments,
            actor=instructor,
            learner=learner_users[learner_email],
        )

    return {
        "users": len(users) + len(learner_users),
        "connections": 1,
        "courses": len(courses),
        "memberships": CourseMember.objects.filter(course__in=courses.values()).count(),
        "students": Student.objects.filter(connection=connection).count(),
        "enrollments": Enrollment.objects.filter(course__in=courses.values()).count(),
        "assignments": Assignment.objects.filter(course__in=courses.values()).count(),
        "submissions": Submission.objects.filter(assignment__course__in=courses.values()).count(),
        "files": SubmissionFile.objects.filter(
            version__submission__assignment__course__in=courses.values()
        ).count(),
        **exam_summary,
        **grading_summary,
        **project_summary,
        **pdf_summary,
        **quiz_summary,
        **rich_exam_summary,
        **review_quiz_summary,
    }


def _fake_connections() -> list[LmsConnection]:
    return list(LmsConnection.objects.filter(provider=LmsConnection.Provider.FAKE))


@transaction.atomic
def reset_demo(*, password: str = DEMO_PASSWORD) -> dict[str, int]:
    """Delete demo-owned rows and reseed. Returns the seed summary."""
    connections = _fake_connections()
    demo_course_ids = list(
        Course.objects.filter(lms_connection__in=connections).values_list("pk", flat=True)
    )

    # Student-upload files (PDF assignments) live under ``uploads/`` rather
    # than the ``demo/`` fixture tree; delete each referenced object before
    # the rows cascade so reset leaves no orphaned private files.
    from apps.storage import default_store

    for object_key in SubmissionFile.objects.filter(
        version__submission__assignment__course_id__in=demo_course_ids
    ).values_list("object_key", flat=True):
        if object_key:
            default_store.delete(object_key)
    SubmissionFile.objects.filter(
        version__submission__assignment__course_id__in=demo_course_ids
    ).delete()
    SubmissionVersion.objects.filter(submission__assignment__course_id__in=demo_course_ids).delete()
    Submission.objects.filter(assignment__course_id__in=demo_course_ids).delete()
    Enrollment.objects.filter(course_id__in=demo_course_ids).delete()
    # Exam-template revisions are PROTECTed by ``current_revision`` on
    # both the template and each TemplateVersion; clear both pointers
    # before the assignment cascade can reach them.
    from apps.exams.models import ExamTemplate, TemplateRevision, TemplateVersion

    exam_templates = ExamTemplate.objects.filter(assignment__course_id__in=demo_course_ids)
    ExamTemplate.objects.filter(pk__in=exam_templates).update(current_revision=None)
    TemplateVersion.objects.filter(template__in=exam_templates).update(current_revision=None)
    TemplateRevision.objects.filter(template__in=exam_templates).delete()
    exam_templates.delete()
    Assignment.objects.filter(course_id__in=demo_course_ids).delete()
    Student.objects.filter(connection__in=connections).delete()
    # Deleting the courses cascades their memberships; deleting the
    # connections cascades anything still attached to them.
    Course.objects.filter(pk__in=demo_course_ids).delete()
    LmsConnection.objects.filter(pk__in=[c.pk for c in connections]).delete()

    demo_emails = [normalize_email_address(i.email) for i in fixtures.LOGIN_IDENTITIES]
    demo_emails += [normalize_email_address(i.email) for i in fixtures.LEARNER_LOGIN_IDENTITIES]
    demo_emails += [normalize_email_address(i.email) for i in fixtures.PENDING_REGISTRATIONS]
    # Registration/join rows cascade from their course/enrollment links, but
    # the claim row itself is email-keyed; remove it before the users so a
    # later seed cannot collide with the unique-open-registration rule.
    StudentRegistration.objects.filter(email__in=demo_emails).delete()
    User.objects.filter(email__in=demo_emails).delete()
    # Django sessions carry no FK to the user; flush them so reset also
    # revokes every outstanding demo (and other) session.
    Session.objects.all().delete()

    _remove_demo_file_tree()

    return seed_demo(password=password)
