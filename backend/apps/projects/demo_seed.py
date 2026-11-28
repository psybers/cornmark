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
    learner: User,
) -> CodeAttempt:
    attempt = CodeAttempt.objects.filter(
        project=project,
        enrollment=enrollment,
        attempt_number=1,
    ).first()
    if attempt is not None:
        return attempt
    prepared = submissions.prepare_submission(
        project=project,
        filename="solution.py",
        data=_PROJECT_SOURCE,
    )
    object_key = f"demo/projects/{project.pk}/submissions/demo-attempt-1.zip"
    default_store.put(object_key, prepared.archive_bytes)
    return CodeAttempt.objects.create(
        project=project,
        enrollment=enrollment,
        submitted_by=learner,
        project_version=version,
        attempt_number=1,
        submission_key="demo-seed",
        archive_object_key=object_key,
        archive_checksum=prepared.checksum,
        archive_size=len(prepared.archive_bytes),
        requirements_text=prepared.requirements_text,
        state=CodeAttempt.State.COMPLETED,
        resolved_requirements="",
        finished_at=timezone.now(),
    )


def _ensure_results(
    *,
    attempt: CodeAttempt,
    version: ProjectVersion,
    test: ProjectTest,
    criterion: ManualCriterion,
    actor: User,
) -> None:
    TestRun.objects.get_or_create(
        attempt=attempt,
        project_version=version,
        test_ref=str(test.id),
        defaults={
            "name": test.name,
            "kind": test.kind,
            "points": test.points,
            "status": TestRun.Status.FAILED,
            "score": Decimal("0.00"),
            "details": {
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
            },
        },
    )
    if not attempt.manual_scores.filter(criterion_key=criterion.stable_key).exists():
        results.upsert_manual_score(
            attempt=attempt,
            actor=actor,
            criterion_key=criterion.stable_key,
            score=Decimal("6.00"),
            comment="Clear structure; add a short docstring.",
            expected_revision=0,
        )
    results.release_project(project=attempt.project, actor=actor)


def seed_project_demo(
    *,
    course: Course,
    assignment: Assignment,
    enrollment: Enrollment,
    learner: User,
    actor: User,
) -> dict[str, int]:
    """Seed the published project + completed released attempt.

    Safe to re-run: project/test/criterion rows are reused by natural keys,
    the version is appended only while unpublished, and attempt/run/score/
    release rows are created idempotently.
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
    return {
        "code_projects": 1,
        "code_attempts": CodeAttempt.objects.filter(project=project).count(),
        "project_releases": 1 if results.is_released(project) else 0,
    }
