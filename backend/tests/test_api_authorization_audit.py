"""Authorization audit: every API route must reject unauthorized callers.

Walks ``config.api_urls.urlpatterns`` against a fully seeded demo
dataset, so every path parameter resolves to a *real* record — a missing
membership/ownership check would return data or a validation error
instead of 404. Three layers:

1. Unauthenticated requests must get 401 on every non-public route.
2. An authenticated user with no memberships must get 404 on every
   supported method of every course/connection-scoped route — GETs and
   writes alike (only methods the view actually implements are
   exercised, so 405s cannot mask missing authorization).
3. Member/owner-scoped list endpoints may return an empty page; account
   and schema endpoints legitimately respond to any authenticated user.

Role-level enforcement (instructor vs TA) is covered by the per-app
authorization tests in ``apps/*/tests/``.
"""

import io
import re
import uuid
import zipfile
from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, override_settings
from django.urls import get_resolver
from django.urls.resolvers import RoutePattern
from django.utils import timezone

from apps.accounts.models import CourseJoinRequest, StudentRegistration
from apps.assessment_packages.models import AssessmentPackageArtifact
from apps.assignments.models import Question, RubricEntry
from apps.courses.models import Course, CourseMember
from apps.exams.models import ExamPacket, ExamTemplate, ScanBatch, TemplateRevision
from apps.grading.models import ExamRegradeRequest, ExportBatch, GradingResult
from apps.grouping.models import AnswerGroup, AnswerGroupRun
from apps.jobs.models import Job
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
from apps.pdfassignments.models import PdfAssignment
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ManualCriterion,
    ManualScore,
    ProjectExportBatch,
    ProjectExtension,
    ProjectSyncPrompt,
    ProjectTest,
    ProjectVersion,
    SourceAnnotation,
    TestRun,
)
from apps.quizzes.models import Quiz, QuizImage, QuizQuestion
from apps.storage import default_store

API_PREFIX = "/api/v1/"

# Intentionally unauthenticated endpoints (PLAN.md §4 / ADR 0003):
# - health: liveness probe, returns only {"status": "ok"}
# - config: public deployment flags (demo_mode) for the signed-out SPA
# - auth/csrf: CSRF bootstrap required before login
# - auth/login: the login endpoint itself (throttled + CSRF-checked)
# - auth/password-reset(+ /confirm/): signed-out credential recovery —
#   throttled + CSRF-checked; request responses are uniform whether or not
#   the email has an account, and the signed token is the reset capability
# - registrations/: M5 student self-registration (throttled + CSRF-checked,
#   uniform anti-enumeration responses; grants no access until approved)
# - invites/<token>/ (+ /join/): course join-code landing/submission —
#   the token is the capability; unknown/disabled tokens uniformly 404
PUBLIC_PATHS = {
    "/api/v1/health/",
    "/api/v1/config/",
    "/api/v1/auth/csrf/",
    "/api/v1/auth/login/",
    "/api/v1/auth/password-reset/",
    "/api/v1/auth/password-reset/confirm/",
    "/api/v1/registrations/",
    "/api/v1/invites/audit-token/",
    "/api/v1/invites/audit-token/join/",
    # lms/oauth/callback: the provider redirect target — the signed,
    # expiring `state` parameter plus the session owner match inside
    # complete_oauth_connection is the authorization (ADR 0091).
    "/api/v1/lms/oauth/callback/",
    # lti/*: platform-facing LTI 1.3 endpoints — launch JWTs and signed
    # picker state are the authorization (ADR 0096). jwks.json is the
    # public tool keyset; login/launch/deep-link are platform callbacks.
    "/api/v1/lti/jwks.json",
    "/api/v1/lti/login/",
    "/api/v1/lti/launch/",
    "/api/v1/lti/deep-link/courses/",
    "/api/v1/lti/deep-link/assignments/",
    "/api/v1/lti/deep-link/complete/",
}

# Authenticated users without memberships: account endpoints respond to
# any logged-in user; member/owner-scoped *list* endpoints return an
# empty page (they never leak other users' rows); the schema is visible
# to any authenticated user per PLAN.md's authenticated-by-default API.
NON_MEMBER_OK_PATHS = {
    "/api/v1/auth/me/",
    "/api/v1/auth/me/password/",
    "/api/v1/auth/logout/",
    # Notification preferences are user-scoped: any authenticated user
    # reads/patches only their own row (ADR 0096).
    "/api/v1/notifications/preferences/",
    "/api/v1/courses/",
    "/api/v1/lms/connections/",
    # OAuth callback is state-authorized, not membership-scoped (ADR 0091).
    "/api/v1/lms/oauth/callback/",
    # Learner scope returns only the caller's own approved-enrollment
    # links (empty for non-learners) — never other users' data.
    "/api/v1/learner/enrollments/",
    # Observer scope is likewise caller-scoped: only courses where the
    # caller holds an active observer grant (empty otherwise).
    "/api/v1/observer/courses/",
    "/api/v1/schema/",
    "/api/v1/schema/swagger/",
}

_PARAM_RE = re.compile(r"<(?:(?P<converter>[^:>]+):)?(?P<name>[^>]+)>")
_UNSAFE_METHODS = ("POST", "PUT", "PATCH", "DELETE")

RouteInfo = tuple[str, tuple[str, ...], type]
SeededParams = dict[str, dict[str, str]]

# Routes whose records belong to the uploaded-exam assignment (template,
# scan batches, packets); everything else uses the LMS-imported
# assignment that owns submissions/versions/grading rows.
_EXAM_ROUTE_TOKENS = (
    "exam-template",
    "exam-batches",
    "exam-packets",
    "exam-match",
    "exam-verification",
    "exam-ocr",
)


def _route_info() -> list[RouteInfo]:
    """(route, param names, view class) per API route."""
    resolver = get_resolver("config.api_urls")
    routes: list[RouteInfo] = []

    def walk(patterns: Any, prefix: str) -> None:
        for pattern in patterns:
            if isinstance(pattern.pattern, RoutePattern):
                route = prefix + str(pattern.pattern)
                callback = getattr(pattern, "callback", None)
                view_class = getattr(callback, "view_class", None)
                if view_class is not None:
                    names = tuple(m.group("name") for m in _PARAM_RE.finditer(route))
                    routes.append((route, names, view_class))
            url_patterns = getattr(pattern, "url_patterns", None)
            if url_patterns is not None:
                walk(list(url_patterns), prefix + str(pattern.pattern))

    walk(list(resolver.url_patterns), "")
    return sorted(set(routes))


@pytest.fixture(scope="module")
def api_routes() -> list[RouteInfo]:
    return _route_info()


@pytest.fixture
def seeded(tmp_path: Path) -> Iterator[SeededParams]:
    """Seed the demo dataset and map every URL parameter to a real record.

    Returns two substitution maps — ``exam`` for the uploaded-exam
    assignment (template/batches/packets) and ``lms`` for the
    LMS-imported assignment (submissions/versions/grading) — so detail
    lookups resolve to records that actually exist.
    """
    # The override stays active for the whole test so private-file
    # endpoints resolve the same PRIVATE_FILE_ROOT the seed wrote to.
    with override_settings(DEMO_MODE=True, DEBUG=True, PRIVATE_FILE_ROOT=tmp_path / "private"):
        call_command("seed_demo")

        exam_template = ExamTemplate.objects.select_related("assignment").first()
        assert exam_template is not None, "demo seed produced no exam template"
        exam_assignment = exam_template.assignment

        version = (
            SubmissionVersion.objects.select_related("submission__assignment__course")
            .order_by("pk")
            .first()
        )
        assert version is not None, "demo seed produced no submission versions"
        lms_assignment = version.submission.assignment
        lms_course = lms_assignment.course

        question = Question.objects.create(
            assignment=lms_assignment,
            title="Audit question",
            points=1,
            position=Question.objects.filter(
                assignment=lms_assignment, parent__isnull=True
            ).count(),
        )
        entry = RubricEntry.objects.create(
            question=question, kind=RubricEntry.Kind.ITEM, title="Audit entry", points=1
        )
        result = GradingResult.objects.create(version=version, question=question, score=0)

        scan_batch = ScanBatch.objects.filter(template=exam_template).first()
        assert scan_batch is not None
        packet = ExamPacket.objects.filter(batch=scan_batch).first()
        assert packet is not None
        revision = TemplateRevision.objects.filter(template=exam_template).first()
        assert revision is not None
        connection = LmsConnection.objects.order_by("pk").first()
        assert connection is not None

        submission = Submission.objects.filter(assignment=lms_assignment).first()
        assert submission is not None
        file_row = SubmissionFile.objects.filter(version__submission=submission).first()
        assert file_row is not None

        # Lightweight rows so the export-detail and job routes resolve real
        # records rather than falling through to a missing-object 404.
        export_batch = ExportBatch.objects.create(
            assignment=lms_assignment, grading_revision=0, destination={}
        )
        # Code-project rows so the P15-01 routes resolve real records.
        project = CodeProject.objects.create(course=lms_course, assignment=lms_assignment)
        project_test = ProjectTest.objects.create(
            project=project,
            name="Audit test",
            kind=ProjectTest.Kind.UNIT_TEST,
            points=1,
            source="def test_audit(): pass",
        )
        criterion = ManualCriterion.objects.create(
            project=project, name="Audit criterion", max_points=1
        )
        # CodeAttempt row so the P16-02 attempt routes resolve a real
        # record: staff attempt list/detail/source and the learner
        # attempt detail all take ``attempt_id``.
        student = Student.objects.create(
            connection=connection, provider_user_id="audit-student-1", name="Audit Student"
        )
        enrollment = Enrollment.objects.create(course=lms_course, student=student)
        staff_enrollment = StaffEnrollment.objects.create(
            course=lms_course,
            connection=connection,
            provider_user_id="audit-staff-1",
            name="Audit Staff",
            role=StaffEnrollment.Role.TA,
        )
        project_version = ProjectVersion.objects.create(
            project=project,
            version=1,
            snapshot={},
            checksum="0" * 64,
            published_at=timezone.now(),
        )
        attempt = CodeAttempt.objects.create(
            project=project,
            enrollment=enrollment,
            project_version=project_version,
            attempt_number=1,
            state=CodeAttempt.State.COMPLETED,
        )
        # P17-02: the staff/learner source-files routes 404 without a
        # stored archive, so seed a minimal ZIP in private storage.
        archive_buf = io.BytesIO()
        with zipfile.ZipFile(archive_buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("main.py", b"print('audit')\n")
        archive_bytes = archive_buf.getvalue()
        archive_key = f"audit/{uuid.uuid4().hex}/source.zip"
        default_store.put(archive_key, archive_bytes)
        attempt.archive_object_key = archive_key
        attempt.archive_checksum = "0" * 64
        attempt.archive_size = len(archive_bytes)
        attempt.save(update_fields=["archive_object_key", "archive_checksum", "archive_size"])
        # ADR 0069 row so the course extension routes resolve a real record.
        extension = ProjectExtension.objects.create(
            project=project, enrollment=enrollment, extra_attempts=1
        )
        # P17-01 rows so the results/score/annotation routes resolve real
        # records: criterion_key addresses ManualScore upsert/history,
        # annotation_id the annotation detail/history, run_id the
        # offloaded-output route.
        ManualScore.objects.create(
            attempt=attempt,
            criterion_key=criterion.stable_key,
            criterion_name=criterion.name,
            max_points=criterion.max_points,
            score=1,
            revision=1,
        )
        annotation = SourceAnnotation.objects.create(
            attempt=attempt,
            file_path="main.py",
            start_offset=0,
            end_offset=1,
            body="audit",
            author=None,
            revision=1,
        )
        test_run = TestRun.objects.create(
            attempt=attempt,
            project_version=project_version,
            test_ref=str(project_test.pk),
            name=project_test.name,
            kind=project_test.kind,
            points=project_test.points,
            status=TestRun.Status.PASSED,
            score=1,
        )
        # P17-02 row so the project export detail/reconcile/retry routes
        # resolve a real ProjectExportBatch (its ``batch_id`` converter is
        # distinct from the grading ExportBatch param).
        project_export_batch = ProjectExportBatch.objects.create(
            project=project,
            results_revision=0,
            version=1,
            destination={},
        )
        job = Job.objects.create(
            course=lms_course,
            kind="audit",
            dedup_key=f"audit-job-{uuid.uuid4().hex[:12]}",
            dispatch_pending=False,
        )
        registration = StudentRegistration.objects.create(
            email="audit-registration@example.com",
            name="Audit Registrant",
            password_hash="!",
        )
        # Pending join request so the learner cancel route resolves a real
        # record (``join_request_id``).
        join_request = CourseJoinRequest.objects.create(
            registration=registration, course=lms_course
        )
        # P13-01 row so the group detail/split routes resolve a real
        # AnswerGroup (``run_id`` stays the shared code-project TestRun
        # pk, matching the pre-existing ambiguity the audit tolerates).
        answer_run = AnswerGroupRun.objects.create(
            assignment=lms_assignment, question=question, status="succeeded"
        )
        answer_group = AnswerGroup.objects.create(run=answer_run, label="Audit group")
        # ADR 0075 row so the code-project sync-prompt resolve route
        # resolves a real prompt (``prompt_id``).
        sync_prompt = ProjectSyncPrompt.objects.create(
            project=project, field=ProjectSyncPrompt.Field.DUE_AT
        )
        # P19-01 row so the exam regrade-request detail/resolve routes
        # resolve a real record (``request_id``).
        assert version.submission.enrollment is not None
        regrade_request = ExamRegradeRequest.objects.create(
            assignment=lms_assignment,
            submission=version.submission,
            enrollment=version.submission.enrollment,
            version=version,
            question=question,
            reason="audit",
        )
        # P20-01 row so the pdf-assignment routes resolve a real record
        # (``pdf_id``); it needs its own unmapped LMS assignment.
        pdf_assignment = Assignment.objects.create(
            course=lms_course,
            external_assignment_id="audit-pdf-assignment",
            name="Audit PDF Assignment",
            points_possible=1,
        )
        pdf_row = PdfAssignment.objects.create(course=lms_course, assignment=pdf_assignment)
        # Quiz rows (M8) so the quiz/question routes resolve real records;
        # the quiz needs its own unmapped LMS assignment.
        quiz_assignment = Assignment.objects.create(
            course=lms_course,
            external_assignment_id="audit-quiz-assignment",
            name="Audit Quiz",
            points_possible=1,
        )
        quiz_row = Quiz.objects.create(course=lms_course, assignment=quiz_assignment)
        quiz_question = QuizQuestion.objects.create(
            quiz=quiz_row,
            title="Audit question",
            points=1,
            question_type=QuizQuestion.Type.ESSAY,
        )
        quiz_image = QuizImage.objects.create(
            quiz=quiz_row,
            object_key=f"quiz-images/{lms_course.pk}/{quiz_row.pk}/audit.png",
            content_type="image/png",
            size_bytes=1,
            sha256="0" * 64,
        )
        # ADR 0142 rows so export/import artifact detail routes resolve real
        # records of the appropriate kind.
        export_artifact = AssessmentPackageArtifact.objects.create(
            course=lms_course,
            kind=AssessmentPackageArtifact.Kind.EXPORT,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        import_artifact = AssessmentPackageArtifact.objects.create(
            course=lms_course,
            kind=AssessmentPackageArtifact.Kind.IMPORT,
            expires_at=timezone.now() + timedelta(hours=1),
        )

        # ADR 0137 row so the roster observer detail routes resolve a real
        # grant record (``grant_id``).
        from apps.courses.models import CourseObserverGrant, CourseObserverTarget

        observer_user = get_user_model().objects.create_user(
            email="audit-fixture-observer@example.com", password="x" * 12
        )
        observer_grant = CourseObserverGrant.objects.create(
            course=lms_course,
            user=observer_user,
            source=CourseObserverGrant.Source.MANUAL,
        )
        CourseObserverTarget.objects.create(grant=observer_grant, enrollment=enrollment)

        def params(course: Course, assignment: Assignment) -> dict[str, str]:
            member = CourseMember.objects.filter(course=course).order_by("pk").first()
            assert member is not None
            return {
                "course_id": str(course.pk),
                "assignment_id": str(assignment.pk),
                "member_id": str(member.pk),
                "question_id": str(question.pk),
                "entry_id": str(entry.pk),
                "result_id": str(result.pk),
                "version_id": str(version.pk),
                "file_id": str(file_row.pk),
                "submission_id": str(submission.pk),
                "connection_id": str(connection.pk),
                "revision_id": str(revision.pk),
                "page": "1",
                "packet_id": str(packet.pk),
                "scan_batch_id": str(scan_batch.pk),
                "export_batch_id": str(export_batch.pk),
                "project_export_batch_id": str(project_export_batch.pk),
                "job_id": str(job.pk),
                "registration_id": str(registration.pk),
                "join_request_id": str(join_request.pk),
                "token": "audit-token",
                "project_id": str(project.pk),
                "test_id": str(project_test.pk),
                "criterion_id": str(criterion.pk),
                "attempt_id": str(attempt.pk),
                "criterion_key": str(criterion.stable_key),
                "annotation_id": str(annotation.pk),
                "run_id": str(test_run.pk),
                "request_id": str(regrade_request.pk),
                "group_id": str(answer_group.pk),
                "prompt_id": str(sync_prompt.pk),
                "enrollment_id": str(enrollment.pk),
                "staff_enrollment_id": str(staff_enrollment.pk),
                "extension_id": str(extension.pk),
                "pdf_id": str(pdf_row.pk),
                "quiz_id": str(quiz_row.pk),
                "quiz_question_id": str(quiz_question.pk),
                "image_id": str(quiz_image.pk),
                "grant_id": str(observer_grant.pk),
                "export_artifact_id": str(export_artifact.pk),
                "import_artifact_id": str(import_artifact.pk),
            }

        yield {
            "exam": params(exam_assignment.course, exam_assignment),
            "lms": params(lms_course, lms_assignment),
        }


def _is_exam_route(route: str) -> bool:
    return any(token in route for token in _EXAM_ROUTE_TOKENS)


def _concrete(route: str, params: dict[str, str]) -> str:
    def repl(match: re.Match[str]) -> str:
        name = match.group("name")
        # ``batch_id`` is ambiguous: scan-batch routes want the
        # ScanBatch pk, export routes want the ExportBatch pk.
        if name == "batch_id":
            if "exam-batches" in route:
                key = "scan_batch_id"
            elif "code-projects" in route:
                key = "project_export_batch_id"
            else:
                key = "export_batch_id"
            return params[key]
        if name == "artifact_id":
            return params["export_artifact_id" if "/exports/" in route else "import_artifact_id"]
        return params[name]

    return _PARAM_RE.sub(repl, route)


def _supported_methods(view_class: type) -> list[str]:
    verbs = [m for m in ("get", "post", "put", "patch", "delete") if hasattr(view_class, m)]
    return [m.upper() for m in verbs] or ["GET"]


def _request(client: Client, method: str, path: str) -> Any:
    if method in _UNSAFE_METHODS:
        return client.generic(method, path, data="{}", content_type="application/json")
    return client.get(path)


def test_urlconf_audit_covers_expected_surface(api_routes: list[RouteInfo]) -> None:
    """Guard against the audit silently matching nothing."""
    assert len(api_routes) > 60, f"audit found suspiciously few routes: {api_routes}"


@pytest.mark.django_db
def test_every_api_route_rejects_unauthenticated_requests(
    api_routes: list[RouteInfo], client: Client, seeded: SeededParams
) -> None:
    failures: list[str] = []
    for route, _names, view_class in api_routes:
        params = seeded["exam" if _is_exam_route(route) else "lms"]
        path = urljoin(API_PREFIX, _concrete(route, params))
        if path in PUBLIC_PATHS:
            continue
        for method in _supported_methods(view_class):
            response = _request(client, method, path)
            if response.status_code != 401:
                failures.append(f"{method} {path} -> {response.status_code}")
    assert not failures, "unauthenticated requests not rejected with 401:\n" + "\n".join(failures)


@pytest.mark.django_db
def test_every_api_route_hides_data_from_non_members(
    api_routes: list[RouteInfo], client: Client, seeded: SeededParams
) -> None:
    user = get_user_model().objects.create_user(
        email="audit-nonmember@example.com", password="x" * 12
    )
    client.force_login(user)
    failures: list[str] = []
    for route, _names, view_class in api_routes:
        params = seeded["exam" if _is_exam_route(route) else "lms"]
        path = urljoin(API_PREFIX, _concrete(route, params))
        if path in PUBLIC_PATHS or path in NON_MEMBER_OK_PATHS:
            continue
        for method in _supported_methods(view_class):
            response = _request(client, method, path)
            if response.status_code != 404:
                failures.append(f"{method} {path} -> {response.status_code}")
    assert not failures, "non-member requests did not return 404:\n" + "\n".join(failures)


@pytest.mark.django_db
def test_seeded_records_resolve_for_members(
    api_routes: list[RouteInfo], client: Client, seeded: SeededParams
) -> None:
    """Positive control: the substituted IDs must resolve to real records.

    Without this, a wrong parameter (e.g. a user id where a member pk is
    expected) would still 404 for non-members and the audit would be
    vacuous. The demo instructor gets course membership from the seed.
    """
    instructor = get_user_model().objects.get(email="instructor@demo.cornmark.com")
    client.force_login(instructor)

    p = seeded["lms"]
    e = seeded["exam"]
    detail_gets = [
        f"courses/{p['course_id']}/",
        f"courses/{p['course_id']}/assignments/",
        f"courses/{p['course_id']}/roster/",
        f"courses/{p['course_id']}/roster/staff/",
        f"courses/{p['course_id']}/members/",
        f"courses/{p['course_id']}/members/{p['member_id']}/",
        f"courses/{p['course_id']}/jobs/{p['job_id']}/",
        f"courses/{p['course_id']}/registrations/",
        f"courses/{p['course_id']}/submission-files/{p['file_id']}/",
        f"courses/{p['course_id']}/assessment-packages/exports/{p['export_artifact_id']}/",
        f"courses/{p['course_id']}/assessment-packages/imports/{p['import_artifact_id']}/",
        f"courses/{p['course_id']}/assignments/{p['assignment_id']}/outline/",
        f"courses/{p['course_id']}/assignments/{p['assignment_id']}/grading/queue/",
        f"courses/{p['course_id']}/assignments/{p['assignment_id']}/grading/versions/{p['version_id']}/results/",
        f"courses/{p['course_id']}/code-projects/{p['project_id']}/attempts/",
        f"courses/{p['course_id']}/code-projects/{p['project_id']}/attempts/{p['attempt_id']}/",
        f"courses/{p['course_id']}/code-projects/{p['project_id']}/attempts/{p['attempt_id']}/results/",
        f"courses/{p['course_id']}/code-projects/{p['project_id']}/attempts/{p['attempt_id']}/scores/",
        f"courses/{p['course_id']}/code-projects/{p['project_id']}/attempts/{p['attempt_id']}/scores/{p['criterion_key']}/",
        f"courses/{p['course_id']}/code-projects/{p['project_id']}/attempts/{p['attempt_id']}/scores/{p['criterion_key']}/history/",
        f"courses/{p['course_id']}/code-projects/{p['project_id']}/attempts/{p['attempt_id']}/annotations/",
        f"courses/{p['course_id']}/code-projects/{p['project_id']}/attempts/{p['attempt_id']}/annotations/{p['annotation_id']}/",
        f"courses/{p['course_id']}/code-projects/{p['project_id']}/attempts/{p['attempt_id']}/annotations/{p['annotation_id']}/history/",
        f"courses/{p['course_id']}/code-projects/{p['project_id']}/release/",
        f"courses/{p['course_id']}/code-projects/{p['project_id']}/review/",
        f"courses/{p['course_id']}/code-projects/{p['project_id']}/exports/",
        f"courses/{p['course_id']}/code-projects/{p['project_id']}/exports/{p['project_export_batch_id']}/",
        f"courses/{p['course_id']}/code-projects/{p['project_id']}/attempts/{p['attempt_id']}/files/",
        f"courses/{p['course_id']}/code-project-extensions/",
        f"courses/{p['course_id']}/code-project-extensions/{p['extension_id']}/",
        f"courses/{e['course_id']}/assignments/{e['assignment_id']}/exam-template/",
        f"courses/{e['course_id']}/assignments/{e['assignment_id']}/exam-batches/{e['scan_batch_id']}/",
        f"courses/{e['course_id']}/assignments/{e['assignment_id']}/exam-packets/{e['packet_id']}/file/",
        f"lms/connections/{p['connection_id']}/",
        f"lms/connections/{p['connection_id']}/jobs/",
    ]
    failures = []
    for suffix in detail_gets:
        response = client.get(urljoin(API_PREFIX, suffix))
        if response.status_code == 404:
            failures.append(f"GET /api/v1/{suffix} -> 404 for seeded instructor")
    assert not failures, "seeded records did not resolve:\n" + "\n".join(failures)


@pytest.mark.django_db
def test_observer_every_enabled_learner_read_endpoint(
    client: Client, seeded: SeededParams, tmp_path: Path
) -> None:
    """Positive observer matrix for every learner read/private-file surface.

    The seed supplies realistic exam/project rows; this test completes the
    PDF-assignment and quiz fixtures, then replays every observer-enabled
    GET with the explicit target required by ADR 0137.
    """
    from apps.assignments import services as outline_services
    from apps.courses.models import CourseObserverGrant, CourseObserverTarget
    from apps.grading.models import ExamGradeRelease
    from apps.lms.pdf_fixtures import PdfPage, build_pdf
    from apps.pdfassignments import grades as pdf_grade_services
    from apps.pdfassignments import services as pdf_services
    from apps.pdfassignments import templates as template_services
    from apps.pdfassignments import uploads as pdf_uploads
    from apps.pdfassignments.models import PdfTemplate, SubmissionFormat
    from apps.projects.models import ProjectRelease
    from apps.quizzes import services as quiz_services
    from apps.quizzes.models import QuizAttempt, QuizResponse

    p = seeded["lms"]
    course = Course.objects.get(pk=int(p["course_id"]))
    enrollment = Enrollment.objects.get(pk=int(p["enrollment_id"]))
    instructor = get_user_model().objects.get(email="instructor@demo.cornmark.com")
    observer = get_user_model().objects.create_user(
        email="audit-observer@example.com", password="x" * 12
    )
    grant = CourseObserverGrant.objects.create(
        course=course,
        user=observer,
        source=CourseObserverGrant.Source.MANUAL,
    )
    CourseObserverTarget.objects.create(grant=grant, enrollment=enrollment)

    # Complete the project rows already created by the audit seed so the
    # learner project surface is published and post-release readable.
    project = CodeProject.objects.get(pk=int(p["project_id"]))
    project_version = ProjectVersion.objects.get(project=project, version=1)
    project.state = CodeProject.State.PUBLISHED
    project.active_version = project_version
    project.save(update_fields=["state", "active_version"])
    ProjectRelease.objects.get_or_create(
        project=project, defaults={"released_at": timezone.now(), "released_by": instructor}
    )

    # Give the observed enrollment real matched LMS-exam work on a dedicated
    # assignment: the audit LMS assignment is code-project-mapped and so is
    # legitimately excluded from exam surfaces. A leaf outline question marks
    # the new assignment exam-mapped, matching the staff isExamMapped signal.
    exam_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="observer-audit-exam",
        name="Observer Audit Exam",
        points_possible=Decimal("10.00"),
    )
    Question.objects.create(assignment=exam_assignment, title="Exam question", points=1)
    source_file = SubmissionFile.objects.get(pk=int(p["file_id"]))
    assert source_file.object_key
    exam_pdf = default_store.open(source_file.object_key).read()
    exam_submission = Submission.objects.create(
        assignment=exam_assignment,
        enrollment=enrollment,
        state=Submission.State.SUBMITTED,
    )
    exam_version = SubmissionVersion.objects.create(
        submission=exam_submission,
        attempt=1,
        source_type=SubmissionVersion.SourceType.LMS,
        provider_submission_id=f"observer-audit-{exam_submission.pk}",
    )
    exam_key = f"observer-audit/{uuid.uuid4().hex}/exam.pdf"
    default_store.put(exam_key, exam_pdf)
    exam_file = SubmissionFile.objects.create(
        version=exam_version,
        position=0,
        provider_file_id=f"observer-file-{exam_version.pk}",
        filename="exam.pdf",
        content_type="application/pdf",
        size_bytes=len(exam_pdf),
        object_key=exam_key,
        sha256="0" * 64,
        page_count=1,
    )
    ExamGradeRelease.objects.get_or_create(
        assignment=exam_assignment,
        defaults={"released_at": timezone.now(), "released_by": instructor},
    )

    # Publish the quiz and create a file answer owned by the observed
    # enrollment for the private download route.
    quiz = Quiz.objects.get(pk=int(p["quiz_id"]))
    quiz_services.publish_quiz(quiz=quiz)
    quiz.refresh_from_db()
    quiz_attempt = QuizAttempt.objects.create(quiz=quiz, enrollment=enrollment)
    quiz_file_key = f"observer-audit/{uuid.uuid4().hex}/answer.pdf"
    quiz_file_bytes = b"%PDF-1.4 observer audit answer"
    default_store.put(quiz_file_key, quiz_file_bytes)
    QuizResponse.objects.create(
        attempt=quiz_attempt,
        question_id=int(p["quiz_question_id"]),
        file_object_key=quiz_file_key,
        file_content_type="application/pdf",
        file_filename="answer.pdf",
        file_size=len(quiz_file_bytes),
    )

    # The audit quiz-image row never wrote bytes to private storage; the
    # private-image route 404s without them.
    quiz_image = QuizImage.objects.get(pk=int(p["image_id"]))
    default_store.put(quiz_image.object_key, b"\x89PNG\r\n\x1a\n observer audit image")

    # Build a published fixed-length PDF assignment with a template region,
    # accepted submission, and release so every learner PDF read is live.
    pdf = PdfAssignment.objects.get(pk=int(p["pdf_id"]))
    pdf.submission_format = SubmissionFormat.FIXED
    pdf.group_submissions = True
    pdf.group_max_size = 2
    pdf.save(update_fields=["submission_format", "group_submissions", "group_max_size"])
    pdf = pdf_services.publish_pdf_assignment(pdf=pdf)
    pdf.assignment.points_possible = Decimal("10.00")
    pdf.assignment.save(update_fields=["points_possible"])
    pdf_question = outline_services.create_question(
        assignment=pdf.assignment, title="Fixed problem", points="10"
    )
    outline_services.create_rubric_entry(
        question=pdf_question, kind="item", title="Core", points="10"
    )
    outline_services.publish_outline(assignment=pdf.assignment, actor=instructor)
    template_pdf = build_pdf([PdfPage("Observer audit template")])
    student_pdf = build_pdf([PdfPage("Observer audit template", ("student answer",))])
    template_services.create_template(pdf=pdf, actor=instructor, pdf_bytes=template_pdf)
    template = PdfTemplate.objects.get(pdf=pdf)
    template_services.create_revision(
        template=template,
        actor=instructor,
        expected_revision_id=template.current_revision_id,
        regions=[
            {
                "kind": "question",
                "page": 0,
                "rect": [0.05, 0.05, 0.85, 0.35],
                "question_id": pdf_question.pk,
            }
        ],
    )
    pdf_version, created = pdf_uploads.submit_pdf(
        pdf=pdf, enrollment=enrollment, data=student_pdf, filename="work.pdf"
    )
    assert created
    pdf_file = pdf_version.files.get()
    pdf_grade_services.release_pdf_grades(pdf=pdf, actor=instructor)

    client.force_login(observer)
    q = f"observed_enrollment={enrollment.pk}"
    base = f"learner/courses/{course.pk}"
    cases = [
        f"{base}/assignments/",
        f"{base}/assignments/{pdf.pk}/",
        f"{base}/assignments/{pdf.pk}/grades/",
        f"{base}/assignments/{pdf.pk}/grades/questions/{pdf_question.pk}/answer-crop/",
        f"{base}/assignments/{pdf.pk}/group/",
        f"{base}/assignments/{pdf.pk}/selections/",
        f"{base}/assignments/{pdf.pk}/submission/",
        f"{base}/assignments/{pdf.pk}/submission/files/{pdf_file.pk}/",
        f"{base}/assignments/{pdf.pk}/submission/files/{pdf_file.pk}/page-text/",
        f"{base}/assignments/{pdf.pk}/template/file/",
        f"{base}/code-projects/",
        f"{base}/code-projects/{project.pk}/group/",
        f"{base}/code-projects/{project.pk}/submissions/",
        f"{base}/code-projects/{project.pk}/submissions/{p['attempt_id']}/",
        f"{base}/code-projects/{project.pk}/submissions/{p['attempt_id']}/annotations/",
        f"{base}/code-projects/{project.pk}/submissions/{p['attempt_id']}/files/",
        f"{base}/code-projects/{project.pk}/submissions/{p['attempt_id']}/results/",
        f"{base}/exams/",
        f"{base}/exams/{exam_assignment.pk}/",
        f"{base}/exams/{exam_assignment.pk}/files/{exam_file.pk}/",
        f"{base}/exams/{exam_assignment.pk}/files/{exam_file.pk}/page-text/",
        f"{base}/quizzes/",
        f"{base}/quizzes/{quiz.pk}/",
        f"{base}/quizzes/{quiz.pk}/attempt/",
        f"{base}/quizzes/{quiz.pk}/attempt/responses/{p['quiz_question_id']}/file/download/",
        # Quiz Markdown images are learner-readable through the staff-shaped
        # private-image route; observer context must work there too.
        f"courses/{course.pk}/quizzes/{quiz.pk}/images/{p['image_id']}/",
    ]

    failures: list[str] = []
    for suffix in cases:
        response = client.get(f"{API_PREFIX}{suffix}?{q}")
        if response.status_code != 200:
            body = response.content[:240]
            failures.append(f"GET {suffix} -> {response.status_code}: {body!r}")
    assert not failures, "observer-enabled reads failed:\n" + "\n".join(failures)
