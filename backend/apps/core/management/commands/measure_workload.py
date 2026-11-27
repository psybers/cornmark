"""Representative workload measurement (PLAN.md Phase 10, P10-05).

Builds a synthetic ``--students`` x ``--questions`` workload through the
real service/job path — fake-LMS provider fixtures are extended in-process
(never persisted), roster/course-metadata/submission-import jobs run via
``_run_job_body`` (the same executor workers use), grading results are
saved through ``create_result``, and read endpoints are timed through
``APIRequestFactory``. An optional uploaded-exam path measures batch
split + OCR job wall time and peak RSS.

Everything created is tagged ``__measure__`` and removed on exit unless
``--keep`` is passed; provider fixture patching lives only in this
process. Output is a JSON report on stdout (and ``--json-file``).

This measures application-level cost on the dev host — it is evidence
for budget/capacity decisions, not a production SLA.
"""

import json
import os
import platform
import resource
import sys
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.accounts.models import User
from apps.assignments import services as assignment_services
from apps.courses.models import Course, CourseMember
from apps.exams import services as exam_services
from apps.exams.models import ExamPacket, IdentityRead, RegionKind
from apps.grading import services as grading_services
from apps.jobs.models import Job, JobItem
from apps.jobs.services import create_job
from apps.jobs.tasks import _run_job_body
from apps.lms import fixtures
from apps.lms.adapter import (
    ProviderAssignment,
    ProviderCourse,
    ProviderFile,
    ProviderPage,
    ProviderSubmission,
    ProviderUser,
)
from apps.lms.fake import FakeLMSAdapter
from apps.lms.models import (
    Assignment,
    LmsConnection,
    Student,
    SubmissionVersion,
)
from apps.lms.pdf_fixtures import PdfPage, build_pdf

MEASURE_TAG = "__measure__"
MEASURE_COURSE_ID = "measure-course-1"
MEASURE_CONNECTION_URL = "https://measure.fake.invalid"


@dataclass
class Stage:
    name: str
    wall_seconds: float
    detail: dict[str, Any] = field(default_factory=dict)


def _rss_mb() -> float:
    """Peak RSS of this process in MiB (ru_maxrss units differ by OS)."""
    raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes; Linux reports KiB.
    return raw / (1024 * 1024) if sys.platform == "darwin" else raw / 1024


def _children_rss_mb() -> float:
    raw = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return raw / (1024 * 1024) if sys.platform == "darwin" else raw / 1024


def _cpu_seconds() -> float:
    ru = resource.getrusage(resource.RUSAGE_SELF)
    return ru.ru_utime + ru.ru_stime


def _total_ram_mb() -> int | None:
    try:
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1048576)
    except (ValueError, OSError):
        return None


class Command(BaseCommand):
    help = "Measure representative grading/PDF workloads (P10-05)."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--students", type=int, default=100)
        parser.add_argument("--questions", type=int, default=10)
        parser.add_argument("--exam-packets", type=int, default=20)
        parser.add_argument("--skip-exam", action="store_true")
        parser.add_argument("--keep", action="store_true")
        parser.add_argument("--json-file", default="")

    # -- provider fixture injection -------------------------------------

    def _inject_fixtures(self, students: int, questions: int) -> None:
        """Extend the fake provider's module-level fixtures in-process."""
        measure_users = tuple(
            ProviderUser(
                provider_user_id=f"{MEASURE_TAG}-student-{i:03d}",
                name=f"{MEASURE_TAG} Student {i:03d}",
                sis_user_id=f"M{i:06d}",
                login_id=f"m{i:06d}",
                role="student",
            )
            for i in range(students)
        )
        # Multi-page submission PDF shared by all measure files (object
        # keys are record-PK-addressed, so identical bytes are fine).
        submission_pdf = build_pdf(
            [PdfPage(f"Exam page {p + 1}", (f"Work on page {p + 1}.",)) for p in range(4)]
        )
        measure_subs = tuple(
            ProviderSubmission(
                provider_submission_id=f"{MEASURE_TAG}-sub-{i:03d}",
                course_id=MEASURE_COURSE_ID,
                assignment_id=f"{MEASURE_TAG}-assignment-1",
                user_id=u.provider_user_id,
                attempt=1,
                workflow_state="submitted",
                submitted_at=timezone.now(),
                score=None,
                files=(
                    ProviderFile(
                        provider_file_id=f"{MEASURE_TAG}-file-{i:03d}",
                        filename="exam.pdf",
                        content_type="application/pdf",
                        size_bytes=len(submission_pdf),
                        attempt=1,
                    ),
                ),
            )
            for i, u in enumerate(measure_users)
        )
        fixtures.COURSES = (
            *fixtures.COURSES,
            ProviderCourse(
                provider_course_id=MEASURE_COURSE_ID,
                name=f"{MEASURE_TAG} course",
                course_code="MEAS",
            ),
        )
        # Leaf questions carry 10 points each; the provider maximum
        # must equal the published leaf total or publish_outline rejects.
        total_points = Decimal(10 * questions)
        fixtures.ASSIGNMENTS = (
            *fixtures.ASSIGNMENTS,
            ProviderAssignment(
                provider_assignment_id=f"{MEASURE_TAG}-assignment-1",
                course_id=MEASURE_COURSE_ID,
                name=f"{MEASURE_TAG} graded assignment",
                points_possible=total_points,
                published=True,
            ),
            ProviderAssignment(
                provider_assignment_id=f"{MEASURE_TAG}-assignment-exam",
                course_id=MEASURE_COURSE_ID,
                name=f"{MEASURE_TAG} uploaded exam",
                points_possible=total_points,
                published=True,
            ),
        )
        fixtures.SUBMISSIONS = (*fixtures.SUBMISSIONS, *measure_subs)
        fixtures.PDF_FILES.update(
            {f.provider_file_id: submission_pdf for s in measure_subs for f in s.files}
        )

        # list_roster only serves students for the demo course id;
        # teach the fake adapter to serve measure students for ours.
        original = FakeLMSAdapter.list_roster

        def measure_list_roster(
            self: Any, course_id: str, page: int | str = 1, per_page: int = 50
        ) -> ProviderPage[Any]:
            if course_id == MEASURE_COURSE_ID:
                users = list(fixtures.STAFF_PROVIDER_USERS) + list(measure_users)
                page_num = int(page)
                start = (page_num - 1) * per_page
                chunk = users[start : start + per_page]
                next_page = page_num + 1 if start + per_page < len(users) else None
                return ProviderPage(items=chunk, next_page=next_page)
            return original(self, course_id, page, per_page)

        FakeLMSAdapter.list_roster = measure_list_roster  # type: ignore[method-assign]

    # -- helpers ---------------------------------------------------------

    def _timed(self, name: str, fn: Any, stages: list[Stage], **detail: Any) -> Any:
        before_cpu = _cpu_seconds()
        before_rss = _rss_mb()
        before_children = _children_rss_mb()
        start = time.perf_counter()
        result = fn()
        wall = time.perf_counter() - start
        stages.append(
            Stage(
                name=name,
                wall_seconds=round(wall, 3),
                detail={
                    **detail,
                    "cpu_seconds": round(_cpu_seconds() - before_cpu, 3),
                    "peak_rss_mb": round(_rss_mb(), 1),
                    "rss_delta_mb": round(_rss_mb() - before_rss, 1),
                    "children_peak_rss_mb": round(_children_rss_mb(), 1),
                    "children_rss_delta_mb": round(_children_rss_mb() - before_children, 1),
                },
            )
        )
        self.stdout.write(f"  {name}: {wall:.2f}s")
        return result

    def _run_job(self, kind: str, *, actor: User, course: Course) -> Job:
        job, _created = create_job(kind=kind, actor=actor, course=course)
        _run_job_body(job.pk)
        job.refresh_from_db()
        counts = {
            s: JobItem.objects.filter(job=job, status=s).count() for s in JobItem.Status.values
        }
        self.stdout.write(f"    job {kind}: status={job.status} items={counts}")
        return job

    # -- main ------------------------------------------------------------

    def handle(self, *args: Any, **options: Any) -> None:
        students_n = options["students"]
        stages: list[Stage] = []
        report: dict[str, Any] = {
            "environment": {
                "platform": platform.platform(),
                "python": sys.version.split()[0],
                "cpu_count": os.cpu_count(),
                "total_ram_mb": _total_ram_mb(),
                "django_debug": settings.DEBUG,
            },
            "parameters": {
                "students": students_n,
                "questions": options["questions"],
                "exam_packets": options["exam_packets"],
            },
            "counts": {},
        }

        # A previous interrupted run may have left measure rows behind;
        # purge them before creating fresh ones.
        self._purge_measure_rows()

        instructor = get_user_model().objects.create_user(
            username=f"{MEASURE_TAG}-instructor",
            email=f"{MEASURE_TAG}@example.invalid",
            password="measure-only",
            is_staff=True,
        )
        connection = LmsConnection.objects.create(
            owner=instructor,
            provider=LmsConnection.Provider.FAKE,
            base_url=MEASURE_CONNECTION_URL,
            status=LmsConnection.Status.ACTIVE,
        )
        course = Course.objects.create(
            name=f"{MEASURE_TAG} course",
            lms_connection=connection,
            external_course_id=MEASURE_COURSE_ID,
            lms_provider=connection.provider,
            lms_institution=connection.base_url,
        )
        CourseMember.objects.create(
            course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR
        )

        self._inject_fixtures(students_n, options["questions"])
        try:
            self._measure(stages, report, instructor, course, options)
        finally:
            if not options["keep"]:
                self._teardown()
            else:
                self.stdout.write("--keep: measurement rows left in place.")

        payload = {
            "generated_at": timezone.now().isoformat(),
            "environment": report["environment"],
            "parameters": report["parameters"],
            "counts": report["counts"],
            "stages": [
                {"name": s.name, "wall_seconds": s.wall_seconds, **s.detail} for s in stages
            ],
        }
        text = json.dumps(payload, indent=2, default=str)
        self.stdout.write(text)
        if options["json_file"]:
            with open(options["json_file"], "w") as fh:
                fh.write(text + "\n")

    def _measure(
        self,
        stages: list[Stage],
        report: dict[str, Any],
        instructor: User,
        course: Course,
        options: dict[str, Any],
    ) -> None:
        # 1. Course metadata sync → Assignment rows for both measure
        #    assignments (graded + uploaded-exam).
        job = self._timed(
            "job:lms.course_metadata",
            lambda: self._run_job("lms.course_metadata", actor=instructor, course=course),
            stages,
        )
        assert job.status == Job.Status.SUCCEEDED, job.error

        # 2. Roster sync → Student/Enrollment rows for the students.
        job = self._timed(
            "job:lms.roster_sync",
            lambda: self._run_job("lms.roster_sync", actor=instructor, course=course),
            stages,
        )
        assert job.status == Job.Status.SUCCEEDED, job.error

        # 3. Submission import → versions + files (multi-page PDFs).
        job = self._timed(
            "job:lms.submission_import",
            lambda: self._run_job("lms.submission_import", actor=instructor, course=course),
            stages,
        )
        assert job.status == Job.Status.SUCCEEDED, job.error

        graded_assignment = Assignment.objects.get(
            course=course, external_assignment_id=f"{MEASURE_TAG}-assignment-1"
        )
        exam_assignment = Assignment.objects.get(
            course=course, external_assignment_id=f"{MEASURE_TAG}-assignment-exam"
        )

        versions = list(
            SubmissionVersion.objects.filter(
                submission__assignment=graded_assignment, superseded=False
            ).order_by("submission_id", "-attempt")
        )
        # Latest attempt per submission only.
        seen: set[int] = set()
        active_versions = []
        for v in versions:
            if v.submission_id not in seen:
                seen.add(v.submission_id)
                active_versions.append(v)

        # 4. Outline: root + N leaf questions (10 pts each = 100 total),
        #    manual-mode rubric config, publish.
        def build_outline() -> None:
            root = assignment_services.create_question(
                assignment=graded_assignment, title=f"{MEASURE_TAG} exam"
            )
            for i in range(options["questions"]):
                q = assignment_services.create_question(
                    assignment=graded_assignment,
                    title=f"{MEASURE_TAG} Q{i + 1}",
                    points=Decimal("10"),
                    parent_id=root.id,
                )
                assignment_services.update_rubric_config(
                    question=q,
                    scoring_mode_set=True,
                    scoring_mode="manual",
                    manual_base_set=True,
                    manual_base=Decimal("10"),
                )
            assignment_services.publish_outline(assignment=graded_assignment, actor=instructor)

        self._timed("setup:outline_publish", build_outline, stages)
        questions = list(graded_assignment.outline_questions.filter(parent__isnull=False))

        # 5. Grade every (version, leaf): students x questions results.
        def save_all_results() -> int:
            count = 0
            for v in active_versions:
                for q in questions:
                    grading_services.create_result(
                        version=v,
                        question=q,
                        actor=instructor,
                        manual_score=Decimal("7.5"),
                    )
                    count += 1
            return count

        n_results = self._timed(
            "grading:save_all_results",
            save_all_results,
            stages,
            versions=len(active_versions),
            questions=len(questions),
        )

        report["counts"].update(
            {
                "students": course.enrollments.count(),
                "submissions": graded_assignment.submissions.count(),
                "versions": SubmissionVersion.objects.filter(
                    submission__assignment=graded_assignment
                ).count(),
                "grading_results": n_results,
                "questions": len(questions),
            }
        )

        # 6. Read-side timings (service layer).
        self._timed(
            "read:grading_matrix",
            lambda: grading_services.grading_matrix(
                assignment=graded_assignment, page=1, page_size=200
            ),
            stages,
        )
        self._timed(
            "read:grading_queue",
            lambda: grading_services.grading_queue(assignment=graded_assignment),
            stages,
        )
        self._timed(
            "read:grading_progress",
            lambda: grading_services.grading_progress(assignment=graded_assignment),
            stages,
        )
        dataset = self._timed(
            "read:review_dataset",
            lambda: grading_services.review_dataset(assignment=graded_assignment),
            stages,
        )
        self._timed(
            "read:review_csv",
            lambda: grading_services.review_csv(assignment=graded_assignment, dataset=dataset),
            stages,
        )
        self._timed(
            "read:export_preview",
            lambda: grading_services.export_preview(assignment=graded_assignment),
            stages,
        )
        self._timed(
            "read:version_workspace",
            lambda: grading_services.version_workspace(version=active_versions[0]),
            stages,
        )

        # 7. API-level timings via APIRequestFactory (serialization +
        #    auth + view overhead on top of the services above).
        self._time_api(stages, instructor, course, graded_assignment, active_versions[0])

        # 8. Uploaded-exam path: template + multi-page batch → split job
        #    → OCR job. Measures PDF/OCR resource usage and progress.
        if not options["skip_exam"]:
            self._measure_exam(stages, report, instructor, exam_assignment)

    def _time_api(
        self,
        stages: list[Stage],
        instructor: User,
        course: Course,
        assignment: Assignment,
        version: SubmissionVersion,
    ) -> None:
        import importlib

        from rest_framework.test import APIRequestFactory, force_authenticate

        # Paginated responses build absolute ``next`` links, so the
        # request host must satisfy ALLOWED_HOSTS (``testserver`` does
        # not outside the test runner).
        factory = APIRequestFactory(HTTP_HOST="localhost")
        base = f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"

        # (name, method, path, view, extra view kwargs)
        probes = [
            (
                "api:roster",
                "get",
                f"/api/v1/courses/{course.pk}/roster/",
                "courses.CourseRosterView",
                {},
            ),
            (
                "api:jobs",
                "get",
                f"/api/v1/courses/{course.pk}/jobs/",
                "jobs.CourseJobListCreateView",
                {},
            ),
            (
                "api:grading_matrix",
                "get",
                f"{base}/grading/matrix/?page_size=200",
                "grading.GradingMatrixView",
                {},
            ),
            (
                "api:grading_queue",
                "get",
                f"{base}/grading/queue/",
                "grading.GradingQueueView",
                {},
            ),
            (
                "api:grading_progress",
                "get",
                f"{base}/grading/progress/",
                "grading.GradingProgressView",
                {},
            ),
            (
                "api:review",
                "get",
                f"{base}/grading/review/",
                "grading.ReviewTotalsView",
                {},
            ),
            (
                "api:review_csv",
                "get",
                f"{base}/grading/review/export/",
                "grading.ReviewExportView",
                {},
            ),
            (
                "api:export_preview",
                "get",
                f"{base}/grading/review/export-preview/",
                "grading.ExportPreviewView",
                {},
            ),
            (
                "api:version_workspace",
                "get",
                f"{base}/grading/versions/{version.pk}/workspace/",
                "grading.GradingVersionWorkspaceView",
                {"version_id": version.pk},
            ),
        ]
        for name, method, path, view_path, extra in probes:
            module_name, cls_name = view_path.rsplit(".", 1)
            view = getattr(importlib.import_module(f"apps.{module_name}.api"), cls_name).as_view()
            kwargs: dict[str, Any] = {"course_id": str(course.pk)}
            if "assignments" in path:
                kwargs["assignment_id"] = assignment.pk
            kwargs.update(extra)

            def call(
                _method: str = method,
                _path: str = path,
                _view: Any = view,
                _kwargs: dict[str, Any] = kwargs,
            ) -> int:
                request = getattr(factory, _method)(_path, {}, format="json")
                force_authenticate(request, user=instructor)
                response = _view(request, **_kwargs)
                return int(response.status_code)

            status = self._timed(name, call, stages)
            stages[-1].detail["http_status"] = status

    def _measure_exam(
        self,
        stages: list[Stage],
        report: dict[str, Any],
        instructor: User,
        assignment: Assignment,
    ) -> None:
        template_pdf = build_pdf(
            [
                PdfPage(f"Answer sheet p{p + 1}", ("Name: ________", "ID: ________"))
                for p in range(3)
            ]
        )

        def setup_template() -> Any:
            template = exam_services.create_template(
                assignment=assignment, actor=instructor, pdf_bytes=template_pdf
            )
            exam_services.create_revision(
                template=template,
                actor=instructor,
                regions=[
                    {
                        "kind": RegionKind.NAME.value,
                        "page": 0,
                        "rect": [0.07, 0.1, 0.6, 0.05],
                    },
                    {
                        "kind": RegionKind.ID.value,
                        "page": 0,
                        "rect": [0.07, 0.16, 0.6, 0.05],
                    },
                ],
            )
            return template

        template = self._timed("exam:template_setup", setup_template, stages)

        packets = int(report["parameters"]["exam_packets"])
        batch_pdf = build_pdf(
            [
                PdfPage(f"Packet {pkt} page {p + 1}", (f"Answers {pkt}-{p + 1}",))
                for pkt in range(1, packets + 1)
                for p in range(3)
            ]
        )

        def upload_batch() -> Any:
            batch, _created = exam_services.create_scan_batch(
                template=template,
                actor=instructor,
                pdf_bytes=batch_pdf,
                filename=f"{MEASURE_TAG}-batch.pdf",
            )
            exam_services.enqueue_batch_split(batch, actor=instructor)
            return batch

        batch = self._timed("exam:batch_upload_and_enqueue", upload_batch, stages)

        job = self._timed(
            "job:exams.batch_split",
            lambda: self._run_job("exams.batch_split", actor=instructor, course=assignment.course),
            stages,
        )
        assert job.status == Job.Status.SUCCEEDED, job.error
        packet_count = ExamPacket.objects.filter(batch=batch).count()
        report["counts"]["exam_packets"] = packet_count

        # Split leaves candidate packets; OCR is enqueued explicitly
        # (same as the API path) then executed by the same job body.
        exam_services.enqueue_ocr(assignment=assignment, actor=instructor)
        job = self._timed(
            "job:exams.ocr_match",
            lambda: self._run_job("exams.ocr_match", actor=instructor, course=assignment.course),
            stages,
            packets=packet_count,
        )
        report["counts"]["ocr_job_status"] = str(job.status)
        report["counts"]["identity_reads"] = IdentityRead.objects.filter(
            packet__batch=batch
        ).count()
        if job.status != Job.Status.SUCCEEDED:
            raise CommandError(f"exams.ocr_match job finished {job.status}: {job.error}")

    def _purge_measure_rows(self) -> None:
        """Delete any leftover measurement rows (idempotent teardown).

        Course and student provider IDs are only unique within a
        connection, so every lookup is scoped to the measurement
        connection itself — never matched globally.
        """
        from apps.exams.models import ExamTemplate

        instructor = get_user_model().objects.filter(email=f"{MEASURE_TAG}@example.invalid").first()
        if instructor is None:
            return
        connection = LmsConnection.objects.filter(
            owner=instructor,
            provider=LmsConnection.Provider.FAKE,
            base_url=MEASURE_CONNECTION_URL,
        ).first()
        if connection is not None:
            course = Course.objects.filter(
                lms_connection=connection, external_course_id=MEASURE_COURSE_ID
            ).first()
            if course is not None:
                # ExamTemplate.current_revision and TemplateVersion
                # .current_revision PROTECT TemplateRevision while
                # revisions cascade from the template — a delete cycle
                # the collector cannot order. Clearing the pointers
                # first lets the course cascade proceed.
                from apps.exams.models import TemplateVersion

                ExamTemplate.objects.filter(assignment__course=course).update(current_revision=None)
                TemplateVersion.objects.filter(template__assignment__course=course).update(
                    current_revision=None
                )
                course.delete()
            Student.objects.filter(
                connection=connection, provider_user_id__startswith=MEASURE_TAG
            ).delete()
            connection.delete()
        instructor.delete()

    def _teardown(self) -> None:
        """Remove everything the measurement created."""
        self._purge_measure_rows()
