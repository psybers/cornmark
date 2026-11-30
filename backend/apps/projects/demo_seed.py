"""Deterministic code-project fixture for the offline demo.

``apps.lms.demo.seed_demo`` calls this after learner identities exist so the
demo has a published project with one completed, released attempt for the
Phase 19 project-side regrade path. Publishing is done at the model layer —
the same immutable ``ProjectVersion`` snapshot shape ``publish_project``
writes — so seeding stays deterministic and does not require a runner or
Celery worker.
"""

import hashlib
import json
from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.courses.models import Course
from apps.lms.models import Assignment, Enrollment
from apps.projects import results, services, submissions
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ManualCriterion,
    ProjectExtension,
    ProjectTest,
    ProjectVersion,
    TestRun,
)
from apps.storage import default_store

_PROJECT_TEST_NAME = "Unit tests"
_PROJECT_CRITERION_NAME = "Code clarity"
_PROJECT_DESCRIPTION = (
    "Implement ``add`` in ``solution.py`` and explain the approach in "
    "``README.md``. Synthetic demo fixture only."
)
_PROJECT_SOURCE = b"def add(a, b):\n    return a + b\n"
# Distinct bytes so the pending resubmission dedupe constraint (unique
# archive checksum among pending attempts) never collides.
_PROJECT_SOURCE_V2 = b'def add(a, b):\n    """Return the sum of a and b."""\n    return a + b\n'
_PROJECT_SOURCE_PENDING = b"def add(a, b):\n    return a + b  # in progress\n"


def _get_or_create_project(*, course: Course, assignment: Assignment) -> CodeProject:
    existing = CodeProject.objects.filter(assignment=assignment).first()
    if existing is not None:
        return existing
    return services.create_project(
        course=course,
        assignment=assignment,
        language="python",
        open_at=assignment.unlock_at,
        due_at=assignment.due_at,
        attempt_limit=3,
        description=_PROJECT_DESCRIPTION,
    )


def _ensure_draft_items(project: CodeProject) -> tuple[ProjectTest, ManualCriterion]:
    test = project.tests.filter(name=_PROJECT_TEST_NAME).first()
    if test is None:
        test = services.create_test(
            project=project,
            name=_PROJECT_TEST_NAME,
            kind=ProjectTest.Kind.UNIT_TEST,
            points=Decimal("10.00"),
            visibility=ProjectTest.Visibility.VISIBLE,
            source="def test_add():\n    assert add(1, 2) == 3\n",
            revealed_fields=["output"],
        )
    criterion = project.manual_criteria.filter(name=_PROJECT_CRITERION_NAME).first()
    if criterion is None:
        criterion = services.create_criterion(
            project=project,
            name=_PROJECT_CRITERION_NAME,
            max_points=Decimal("10.00"),
        )
    return test, criterion


def _snapshot_checksum(snapshot: dict[str, Any]) -> str:
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _ensure_published_version(project: CodeProject, actor: User) -> ProjectVersion:
    """Append the fixture's immutable version without enqueueing jobs."""
    with transaction.atomic():
        locked = CodeProject.objects.select_for_update().get(pk=project.pk)
        totals = services.configuration_totals(locked)
        if totals["publish_blockers"]:
            raise ValueError(
                "Demo project cannot publish: " + "; ".join(totals["publish_blockers"])
            )
        snapshot = services.configuration_snapshot(locked)
        checksum = _snapshot_checksum(snapshot)
        if locked.state == CodeProject.State.PUBLISHED:
            active = locked.active_version
            if active is not None and active.checksum == checksum:
                return active
        last = (
            ProjectVersion.objects.filter(project=locked)
            .order_by("-version")
            .values_list("version", flat=True)
            .first()
        )
        version = ProjectVersion.objects.create(
            project=locked,
            version=(last or 0) + 1,
            snapshot=snapshot,
            checksum=checksum,
            published_at=timezone.now(),
            published_by=actor,
        )
        locked.state = CodeProject.State.PUBLISHED
        locked.active_version = version
        locked.results_revision += 1
        services._bump(locked, ["state", "active_version", "results_revision"])
        return version


def _ensure_attempt(
    *,
    project: CodeProject,
    version: ProjectVersion,
    enrollment: Enrollment,
    learner: User | None,
    attempt_number: int = 1,
    submission_key: str = "demo-seed",
    source: bytes = _PROJECT_SOURCE,
    filename: str = "solution.py",
    state: str = CodeAttempt.State.COMPLETED,
    failure_kind: str | None = None,
    failure_detail: str = "",
    consumes_attempt: bool = True,
) -> CodeAttempt:
    attempt = CodeAttempt.objects.filter(
        project=project,
        enrollment=enrollment,
        attempt_number=attempt_number,
    ).first()
    if attempt is not None:
        return attempt
    prepared = submissions.prepare_submission(
        project=project,
        filename=filename,
        data=source,
    )
    object_key = (
        f"demo/projects/{project.pk}/submissions/demo-attempt-{enrollment.pk}-{attempt_number}.zip"
    )
    default_store.put(object_key, prepared.archive_bytes)
    terminal = state != CodeAttempt.State.PENDING
    return CodeAttempt.objects.create(
        project=project,
        enrollment=enrollment,
        submitted_by=learner,
        project_version=version,
        attempt_number=attempt_number,
        submission_key=submission_key,
        archive_object_key=object_key,
        archive_checksum=prepared.checksum,
        archive_size=len(prepared.archive_bytes),
        requirements_text=prepared.requirements_text,
        state=state,
        failure_kind=failure_kind,
        failure_detail=failure_detail,
        consumes_attempt=consumes_attempt,
        finished_at=timezone.now() if terminal else None,
    )


def _ensure_results(
    *,
    attempt: CodeAttempt,
    version: ProjectVersion,
    test: ProjectTest,
    criterion: ManualCriterion,
    actor: User,
    test_status: str = TestRun.Status.FAILED,
    test_score: str = "0.00",
    test_details: dict[str, Any] | None = None,
    manual_score: str | None = "6.00",
    manual_comment: str = "Clear structure; add a short docstring.",
) -> None:
    if test_details is None:
        test_details = {
            "status": "failed",
            "exit_code": 1,
            "stdout": "",
            "stderr": "AssertionError: expected 3\n",
            "truncated": False,
            "cases": [
                {
                    "index": 0,
                    "name": "test_add",
                    "status": "failed",
                    "error_code": "assertion",
                }
            ],
        }
    TestRun.objects.get_or_create(
        attempt=attempt,
        project_version=version,
        test_ref=str(test.id),
        defaults={
            "name": test.name,
            "kind": test.kind,
            "points": test.points,
            "status": test_status,
            "score": Decimal(test_score),
            "details": test_details,
        },
    )
    if (
        manual_score is not None
        and not attempt.manual_scores.filter(criterion_key=criterion.stable_key).exists()
    ):
        results.upsert_manual_score(
            attempt=attempt,
            actor=actor,
            criterion_key=criterion.stable_key,
            score=Decimal(manual_score),
            comment=manual_comment,
            expected_revision=0,
        )
    results.release_project(project=attempt.project, actor=actor)


def _ensure_extension(
    *,
    project: CodeProject,
    enrollment: Enrollment,
    actor: User,
    extra_attempts: int | None,
    extended_due_at: Any,
) -> None:
    if ProjectExtension.objects.filter(project=project, enrollment=enrollment).exists():
        return
    ProjectExtension.objects.create(
        project=project,
        enrollment=enrollment,
        extra_attempts=extra_attempts,
        extended_due_at=extended_due_at,
        created_by=actor,
    )


def seed_project_demo(
    *,
    course: Course,
    assignment: Assignment,
    enrollment: Enrollment,
    learner: User,
    actor: User,
    enrollments: dict[tuple[str, str], Enrollment] | None = None,
) -> dict[str, int]:
    """Seed the published project + a diverse attempt portfolio.

    Safe to re-run: project/test/criterion rows are reused by natural keys,
    the version is appended only while unpublished, and attempt/run/score/
    extension/release rows are created idempotently. Beyond the original
    completed released attempt this adds a passing resubmission, an
    in-flight pending attempt, a classmate's completed attempt plus a
    refunded compile-error failure, and per-student deadline/attempt
    extensions so the extensions surface has demo rows.
    """
    project = _get_or_create_project(course=course, assignment=assignment)
    test, criterion = _ensure_draft_items(project)
    version = _ensure_published_version(project, actor)
    attempt = _ensure_attempt(
        project=project,
        version=version,
        enrollment=enrollment,
        learner=learner,
    )
    _ensure_results(
        attempt=attempt,
        version=version,
        test=test,
        criterion=criterion,
        actor=actor,
    )

    # Second completed attempt: tests pass, slightly better manual score.
    retry = _ensure_attempt(
        project=project,
        version=version,
        enrollment=enrollment,
        learner=learner,
        attempt_number=2,
        submission_key="demo-seed-v2",
        source=_PROJECT_SOURCE_V2,
    )
    if retry.state == CodeAttempt.State.COMPLETED:
        _ensure_results(
            attempt=retry,
            version=version,
            test=test,
            criterion=criterion,
            actor=actor,
            test_status=TestRun.Status.PASSED,
            test_score="10.00",
            test_details={
                "status": "passed",
                "exit_code": 0,
                "stdout": "1 passed\n",
                "stderr": "",
                "truncated": False,
                "cases": [{"index": 0, "name": "test_add", "status": "passed"}],
            },
            manual_score="8.00",
            manual_comment="Passing tests; explanation could be tighter.",
        )

    # Third attempt still in flight: exercises the pending state and the
    # attempt-limit surface (limit 3, one pending slot left).
    _ensure_attempt(
        project=project,
        version=version,
        enrollment=enrollment,
        learner=learner,
        attempt_number=3,
        submission_key="demo-seed-pending",
        source=_PROJECT_SOURCE_PENDING,
        state=CodeAttempt.State.PENDING,
    )

    # A classmate's portfolio: one completed attempt plus a refunded
    # compile-error failure (non-consuming) so failure kinds show up.
    classmate = None
    course_key = course.external_course_id
    if enrollments is not None and course_key is not None:
        classmate = enrollments.get((course_key, "fake-student-002"))
    if classmate is not None:
        classmate_attempt = _ensure_attempt(
            project=project,
            version=version,
            enrollment=classmate,
            learner=None,
            attempt_number=1,
            submission_key="demo-seed-classmate",
        )
        if classmate_attempt.state == CodeAttempt.State.COMPLETED:
            _ensure_results(
                attempt=classmate_attempt,
                version=version,
                test=test,
                criterion=criterion,
                actor=actor,
                manual_score="5.00",
                manual_comment="Works, but the README explanation is missing.",
            )
        _ensure_attempt(
            project=project,
            version=version,
            enrollment=classmate,
            learner=None,
            attempt_number=2,
            submission_key="demo-seed-classmate-v2",
            source=b"def add(a, b)\n    return a + b\n",
            state=CodeAttempt.State.FAILED,
            failure_kind=CodeAttempt.FailureKind.COMPILE_ERROR,
            failure_detail="SyntaxError: expected ':' (line 1)",
            consumes_attempt=False,
        )

    # Extensions: the demo learner gets extra attempts + a later deadline
    # (they are at the attempt limit with one pending); the classmate gets
    # a deadline extension only.
    now = timezone.now()
    _ensure_extension(
        project=project,
        enrollment=enrollment,
        actor=actor,
        extra_attempts=2,
        extended_due_at=now + timedelta(days=21),
    )
    if classmate is not None:
        _ensure_extension(
            project=project,
            enrollment=classmate,
            actor=actor,
            extra_attempts=None,
            extended_due_at=now + timedelta(days=14),
        )

    results.release_project(project=project, actor=actor)
    return {
        "code_projects": 1,
        "code_attempts": CodeAttempt.objects.filter(project=project).count(),
        "project_extensions": ProjectExtension.objects.filter(project=project).count(),
        "project_releases": 1 if results.is_released(project) else 0,
    }
