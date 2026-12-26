"""P15-01 code-project tests: domain invariants, publish versioning, API authz."""

import hashlib
import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from django.test import Client
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.projects import languages, services
from apps.projects.api import project_document
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ManualCriterion,
    ProjectLanguageConfig,
    ProjectTest,
    ProjectVersion,
)
from config.exceptions import ConflictError

BASE = "/api/v1/courses/{course}/code-projects"


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner@example.com", password="pw")


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-p1",
        name="Project 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="ta@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="outsider@example.com", password="pw")


@pytest.fixture
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


@pytest.fixture
def project(course: Course, assignment: Assignment) -> CodeProject:
    return services.create_project(course=course, assignment=assignment)


def _url(course: Course) -> str:
    return BASE.format(course=course.pk) + "/"


def _detail(course: Course, project: CodeProject) -> str:
    return f"{_url(course)}{project.pk}/"


def _publishable(project: CodeProject) -> CodeProject:
    """Give the project a config whose combined total matches the LMS max."""
    services.create_test(
        project=project,
        name="unit",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("7.00"),
        source="def test_x(): pass",
    )
    services.create_criterion(project=project, name="style", max_points=Decimal("3.00"))
    return project


# --- model/service: creation and field validation ---


def test_create_project_links_existing_assignment(course: Course, assignment: Assignment) -> None:
    project = services.create_project(
        course=course,
        assignment=assignment,
        open_at=timezone.now(),
        due_at=timezone.now() + timedelta(days=7),
        attempt_limit=3,
        cooldown=timedelta(hours=1),
        required_packages=["numpy>=1.0"],
    )
    assert project.state == CodeProject.State.DRAFT
    assert project.assignment_id == assignment.id
    assert project.required_packages == ["numpy>=1.0"]
    # Student dependencies are disallowed unless the instructor opts in.
    assert project.allow_student_dependencies is False


def test_create_project_rejects_foreign_assignment(course: Course, assignment: Assignment) -> None:
    other_course = Course.objects.create(name="Other")
    foreign = Assignment.objects.create(
        course=other_course, external_assignment_id="x", name="X", points_possible=Decimal("1")
    )
    with pytest.raises(exceptions.ValidationError):
        services.create_project(course=course, assignment=foreign)
    # Same-course second project on one assignment conflicts.
    services.create_project(course=course, assignment=assignment)
    with pytest.raises(ConflictError):
        services.create_project(course=course, assignment=assignment)


def test_create_project_language_defaults_and_rejects_unknown(
    course: Course, assignment: Assignment
) -> None:
    project = services.create_project(course=course, assignment=assignment)
    assert project.language == "python"
    other = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-p2",
        name="Project 2",
        points_possible=Decimal("10"),
    )
    with pytest.raises(exceptions.ValidationError):
        services.create_project(course=course, assignment=other, language="cobol")


def test_project_language_change_rejects_unknown(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    """``language`` is changeable (ADR 0105) but only to a registered,
    enabled language; unknown names are a validation error."""
    client.force_login(instructor)
    resp = client.post(
        _url(course),
        data=json.dumps({"assignment_id": assignment.id}),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    assert resp.json()["language"] == "python"
    project_id = resp.json()["id"]
    resp = client.patch(
        f"{_url(course)}{project_id}/",
        data=json.dumps({"language": "cobol", "expected_revision": resp.json()["revision"]}),
        content_type="application/json",
    )
    assert resp.status_code == 400, resp.content
    assert CodeProject.objects.get(pk=project_id).language == "python"


def test_project_language_change_api_requires_confirm_when_tests_exist(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    """PATCH language deletes draft tests only after explicit confirmation."""
    client.force_login(instructor)
    resp = client.post(
        _url(course),
        data=json.dumps({"assignment_id": assignment.id, "required_packages": ["numpy"]}),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    project_id = resp.json()["id"]
    base = f"{_url(course)}{project_id}"
    resp = client.post(
        f"{base}/tests/",
        data=json.dumps(
            {
                "name": "unit",
                "kind": "unit_test",
                "points": "5.00",
                "source": "def test_x(): pass",
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    doc = client.get(f"{base}/").json()
    resp = client.patch(
        f"{base}/",
        data=json.dumps({"language": "java", "expected_revision": doc["revision"]}),
        content_type="application/json",
    )
    assert resp.status_code == 400, resp.content
    assert "confirm_language_change" in resp.json()["field_errors"]["language"][0]
    resp = client.patch(
        f"{base}/",
        data=json.dumps(
            {
                "language": "java",
                "confirm_language_change": True,
                "expected_revision": doc["revision"],
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["language"] == "java"
    assert body["required_packages"] == []
    assert body["tests"] == []


def _submission(project: CodeProject, owner: User) -> CodeAttempt:
    """Publish the project and record one attempt against it."""
    _publishable(project)
    version = services.publish_project(project=project, actor=owner)
    connection = LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://lang.fake.invalid",
    )
    student = Student.objects.create(connection=connection, provider_user_id="s1", name="Learner")
    enrollment = Enrollment.objects.create(course=project.course, student=student)
    return CodeAttempt.objects.create(
        project=project,
        enrollment=enrollment,
        project_version=version,
        attempt_number=1,
        state=CodeAttempt.State.COMPLETED,
    )


def test_update_project_language_deletes_tests_and_resets_packages(
    project: CodeProject,
) -> None:
    """A confirmed language change wipes language-specific draft tests
    and the dependency manifest; manual criteria carry over."""
    services.update_project(
        project=project,
        required_packages=["numpy>=1.0"],
        required_packages_set=True,
    )
    services.create_test(
        project=project,
        name="unit",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("5"),
        source="def test_x(): pass",
    )
    services.create_criterion(project=project, name="style", max_points=Decimal("5"))
    project.refresh_from_db()

    # Without confirmation the tests block the change.
    with pytest.raises(exceptions.ValidationError):
        services.update_project(project=project, language="java", language_set=True)
    project.refresh_from_db()
    assert project.language == "python"
    assert project.tests.count() == 1

    services.update_project(
        project=project,
        language="java",
        language_set=True,
        confirm_language_change=True,
    )
    project.refresh_from_db()
    assert project.language == "java"
    assert project.required_packages == []
    assert project.tests.count() == 0
    assert project.manual_criteria.count() == 1


def test_update_project_language_blocked_by_submissions(project: CodeProject, owner: User) -> None:
    """Any attempt pins the language the project was authored against."""
    _submission(project, owner)
    project.refresh_from_db()
    with pytest.raises(ConflictError, match="language"):
        services.update_project(
            project=project,
            language="java",
            language_set=True,
            confirm_language_change=True,
        )
    project.refresh_from_db()
    assert project.language == "python"
    document = project_document(project)
    assert document["can_change_language"] is False
    assert document["language_change_blocker"] == (
        "The language cannot be changed after submissions exist."
    )


def test_update_project_language_blocked_while_published(project: CodeProject, owner: User) -> None:
    """A published version pins its snapshot language; intake validates
    against ``project.language`` — changing under it would split the
    two. Unpublish first; the change then succeeds."""
    _publishable(project)
    services.publish_project(project=project, actor=owner)
    project.refresh_from_db()
    with pytest.raises(ConflictError, match="Unpublish"):
        services.update_project(
            project=project,
            language="java",
            language_set=True,
            confirm_language_change=True,
        )
    project.refresh_from_db()
    assert project.language == "python"
    document = project_document(project)
    assert document["can_change_language"] is False
    assert document["language_change_blocker"] == (
        "Unpublish the project before changing its language."
    )
    services.unpublish_project(project=project)
    services.update_project(
        project=project,
        language="java",
        language_set=True,
        confirm_language_change=True,
    )
    project.refresh_from_db()
    assert project.language == "java"
    assert project.tests.count() == 0


def test_update_project_language_requires_enabled_target(
    project: CodeProject,
) -> None:
    """The admin availability gate applies to changes, not just creation."""
    ProjectLanguageConfig.objects.create(name="java", enabled=False)
    with pytest.raises(exceptions.ValidationError):
        services.update_project(project=project, language="java", language_set=True)
    project.refresh_from_db()
    assert project.language == "python"


def test_update_project_language_same_value_is_noop(project: CodeProject) -> None:
    """Resubmitting the current language neither deletes tests nor needs
    the confirmation flag — even if that language was since disabled."""
    ProjectLanguageConfig.objects.update_or_create(name="python", defaults={"enabled": False})
    services.create_test(
        project=project,
        name="unit",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("5"),
        source="def test_x(): pass",
    )
    services.update_project(project=project, language="python", language_set=True)
    project.refresh_from_db()
    assert project.tests.count() == 1


def test_create_project_validates_schedule_and_packages(
    course: Course, assignment: Assignment
) -> None:
    now = timezone.now()
    with pytest.raises(exceptions.ValidationError):
        services.create_project(
            course=course, assignment=assignment, open_at=now, due_at=now - timedelta(days=1)
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_project(course=course, assignment=assignment, required_packages="numpy")
    with pytest.raises(exceptions.ValidationError):
        services.create_project(course=course, assignment=assignment, attempt_limit=0)


def test_required_packages_validated_against_language_policy(
    course: Course, assignment: Assignment
) -> None:
    """Policy-invalid requirement lines fail at authoring time, not at
    every submission intake or the version's env build."""
    with pytest.raises(exceptions.ValidationError):
        services.create_project(course=course, assignment=assignment, required_packages=["foo/bar"])
    # A newline inside one item would be stored as a single requirement
    # but validated as multiple lines — reject it outright.
    with pytest.raises(exceptions.ValidationError):
        services.create_project(
            course=course, assignment=assignment, required_packages=["numpy\npytest"]
        )
    project = services.create_project(course=course, assignment=assignment)
    with pytest.raises(exceptions.ValidationError):
        services.update_project(
            project=project,
            required_packages=["git+https://example.com/repo.git"],
            required_packages_set=True,
        )
    assert project.required_packages == []
    # C forbids external packages entirely (ADR 0061).
    c_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-c",
        name="C project",
        points_possible=Decimal("5"),
    )
    with pytest.raises(exceptions.ValidationError):
        services.create_project(
            course=course, assignment=c_assignment, language="c", required_packages=["zlib"]
        )


def test_publish_revalidates_required_packages(project: CodeProject, owner: User) -> None:
    """A project row whose packages bypassed authoring validation
    (written directly, predating the check) cannot publish a version
    whose env build is guaranteed to fail."""
    _publishable(project)
    CodeProject.objects.filter(pk=project.pk).update(
        required_packages=["git+https://example.com/repo.git"]
    )
    project.refresh_from_db()
    with pytest.raises(exceptions.ValidationError):
        services.publish_project(project=project, actor=owner)
    assert ProjectVersion.objects.filter(project=project).count() == 0


def test_project_description_create_update_and_validation(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    """Description is a live Markdown setting on create/PATCH."""
    client.force_login(instructor)
    resp = client.post(
        _url(course),
        data=json.dumps(
            {
                "assignment_id": assignment.id,
                "description": "# Brief\n\nImplement `fizzbuzz`.",
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    assert resp.json()["description"] == "# Brief\n\nImplement `fizzbuzz`."
    project_id = resp.json()["id"]
    revision = resp.json()["revision"]

    # Overlong descriptions are rejected; revision is unchanged by the
    # failed mutation.
    resp = client.patch(
        f"{_url(course)}{project_id}/",
        data=json.dumps(
            {
                "description": "x" * (services.MAX_PROJECT_DESCRIPTION_CHARS + 1),
                "expected_revision": revision,
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 400, resp.content
    assert "description" in resp.json()["field_errors"]
    assert CodeProject.objects.get(pk=project_id).description == "# Brief\n\nImplement `fizzbuzz`."

    resp = client.patch(
        f"{_url(course)}{project_id}/",
        data=json.dumps({"description": "", "expected_revision": revision}),
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    assert resp.json()["description"] == ""
    assert CodeProject.objects.get(pk=project_id).description == ""


def test_publish_snapshot_records_description(project: CodeProject, owner: User) -> None:
    """The published version snapshot captures the description live at publish."""
    services.update_project(project=project, description="# Brief", description_set=True)
    _publishable(project)
    version = services.publish_project(project=project, actor=owner)
    assert version.snapshot["configuration"]["description"] == "# Brief"


def test_allow_student_dependencies_lifecycle(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    owner: User,
) -> None:
    """The toggle is a live setting: create, PATCH, snapshot, duplicate."""
    project = services.create_project(
        course=course, assignment=assignment, allow_student_dependencies=False
    )
    assert project.allow_student_dependencies is False

    client.force_login(instructor)
    resp = client.patch(
        _detail(course, project),
        data=json.dumps({"allow_student_dependencies": True}),
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    assert resp.json()["allow_student_dependencies"] is True
    project.refresh_from_db()
    assert project.allow_student_dependencies is True

    _publishable(project)
    version = services.publish_project(project=project, actor=owner)
    assert version.snapshot["configuration"]["allow_student_dependencies"] is True

    other_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-p2",
        name="Project 2",
        points_possible=Decimal("10"),
    )
    copy = services.duplicate_project(source=project, course=course, assignment=other_assignment)
    assert copy.allow_student_dependencies is True


def test_assignment_list_marks_code_project_linked_assignment(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    other = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-p2",
        name="Exam 1",
        points_possible=Decimal("10"),
    )
    services.create_project(course=course, assignment=assignment)
    client.force_login(instructor)

    resp = client.get(f"/api/v1/courses/{course.pk}/assignments/")

    assert resp.status_code == 200, resp.content
    rows = {row["id"]: row for row in resp.json()["results"]}
    assert rows[str(assignment.pk)]["has_code_project"] is True
    assert rows[str(other.pk)]["has_code_project"] is False


# --- tests and criteria draft rules ---


def test_test_kind_rules(project: CodeProject) -> None:
    with pytest.raises(exceptions.ValidationError):
        services.create_test(
            project=project,
            name="t",
            kind=ProjectTest.Kind.UNIT_TEST,
            points=Decimal("1"),
            source="",
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_test(
            project=project,
            name="t",
            kind=ProjectTest.Kind.CLI,
            points=Decimal("1"),
            cases=[],
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_test(
            project=project,
            name="t",
            kind=ProjectTest.Kind.UNIT_TEST,
            points=Decimal("1"),
            source="x",
            cases=[{"a": 1}],
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_test(
            project=project,
            name="t",
            kind=ProjectTest.Kind.CLI,
            points=Decimal("1"),
            cases=[{"args": []}],
            source="print(1)",
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_test(
            project=project,
            name="t",
            kind=ProjectTest.Kind.UNIT_TEST,
            points=Decimal("1"),
            source="x",
            timeout_seconds=10**9,
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_test(
            project=project,
            name="t",
            kind=ProjectTest.Kind.UNIT_TEST,
            points=Decimal("1.005"),
            source="x",
        )
    # Reveal fields are validated per kind: "actual" is function-only.
    with pytest.raises(exceptions.ValidationError):
        services.create_test(
            project=project,
            name="t",
            kind=ProjectTest.Kind.CLI,
            points=Decimal("1"),
            cases=[{"args": []}],
            revealed_fields=["actual"],
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_test(
            project=project,
            name="t",
            kind=ProjectTest.Kind.FUNCTION,
            points=Decimal("1"),
            cases=[{"arguments": [], "expected": {"literal": "1"}}],
            target_function="f",
            revealed_fields="arguments",
        )
    # Function tests require a valid target function name.
    fn_case = [{"arguments": [{"literal": "1"}], "expected": {"literal": "2"}}]
    with pytest.raises(exceptions.ValidationError):
        services.create_test(
            project=project,
            name="fn",
            kind=ProjectTest.Kind.FUNCTION,
            points=Decimal("2"),
            cases=fn_case,
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_test(
            project=project,
            name="fn",
            kind=ProjectTest.Kind.FUNCTION,
            points=Decimal("2"),
            cases=fn_case,
            target_function="not an identifier!",
        )
    # Non-function kinds must not carry a target function.
    with pytest.raises(exceptions.ValidationError):
        services.create_test(
            project=project,
            name="cli",
            kind=ProjectTest.Kind.CLI,
            points=Decimal("1"),
            cases=[{"args": []}],
            target_function="main",
        )
    ok = services.create_test(
        project=project,
        name="fn",
        kind=ProjectTest.Kind.FUNCTION,
        points=Decimal("2"),
        cases=fn_case,
        target_function="add",
        revealed_fields=["arguments", "expected", "actual"],
    )
    assert ok.position == 0
    assert ok.target_function == "add"
    assert ok.revealed_fields == ["arguments", "expected", "actual"]


def test_criterion_stable_key_survives_edits(project: CodeProject) -> None:
    criterion = services.create_criterion(project=project, name="Style", max_points=Decimal("2.50"))
    key = criterion.stable_key
    services.update_criterion(
        criterion=criterion,
        name="Renamed",
        max_points=Decimal("3.00"),
        max_points_set=True,
    )
    criterion.refresh_from_db()
    assert criterion.stable_key == key
    assert criterion.name == "Renamed"
    with pytest.raises(exceptions.ValidationError):
        services.update_criterion(criterion=criterion, max_points=Decimal("0"), max_points_set=True)
    with pytest.raises(exceptions.ValidationError):
        services.create_criterion(project=project, name="x", max_points=Decimal("-1"))


# --- publish lifecycle ---


def test_publish_creates_immutable_snapshot(project: CodeProject, owner: User) -> None:
    _publishable(project)
    version = services.publish_project(project=project, actor=owner)
    project.refresh_from_db()
    assert version.version == 1
    assert project.state == CodeProject.State.PUBLISHED
    assert project.active_version_id == version.id
    snapshot = version.snapshot
    assert snapshot["project_id"] == project.id
    assert snapshot["configuration"]["attempt_limit"] is None
    assert len(snapshot["tests"]) == 1
    assert snapshot["tests"][0]["kind"] == "unit_test"
    assert snapshot["tests"][0]["target_function"] == ""
    assert snapshot["manual_criteria"][0]["stable_key"] == str(
        ManualCriterion.objects.get(project=project).stable_key
    )
    assert snapshot["totals"]["combined_total"] == "10.00"
    assert snapshot["environment"]["runtime_version"]
    assert snapshot["language"] == "python"
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
    assert version.checksum == hashlib.sha256(canonical.encode()).hexdigest()


def test_publish_blocked_on_empty_and_points_mismatch(project: CodeProject, owner: User) -> None:
    with pytest.raises(exceptions.ValidationError):
        services.publish_project(project=project, actor=owner)
    services.create_test(
        project=project,
        name="t",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("4.00"),
        source="x",
    )
    with pytest.raises(exceptions.ValidationError) as exc:
        services.publish_project(project=project, actor=owner)
    assert "do not match" in str(exc.value.detail)


def test_republish_appends_version_and_snapshot_stays_immutable(
    project: CodeProject, owner: User
) -> None:
    _publishable(project)
    v1 = services.publish_project(project=project, actor=owner)
    # Draft edits after publish do not touch the published snapshot.
    services.update_test(
        test=ProjectTest.objects.get(project=project),
        points=Decimal("5.00"),
        points_set=True,
    )
    services.create_criterion(project=project, name="extra", max_points=Decimal("5.00"))
    # Now 5 + 3 + 5 = 13 != 10 -> blocked until fixed.
    with pytest.raises(exceptions.ValidationError):
        services.publish_project(project=project, actor=owner)
    services.delete_criterion(criterion=ManualCriterion.objects.get(project=project, name="extra"))
    # Rebalance: test 5.00 + style 5.00 = 10.00.
    services.update_criterion(
        criterion=ManualCriterion.objects.get(project=project, name="style"),
        max_points=Decimal("5.00"),
        max_points_set=True,
    )
    v2 = services.publish_project(project=project, actor=owner)
    assert v2.version == 2
    assert v1.snapshot["tests"][0]["points"] == "7.00"
    assert v2.snapshot["tests"][0]["points"] == "5.00"
    assert v1.snapshot["manual_criteria"][0]["max_points"] == "3.00"
    assert v2.snapshot["manual_criteria"][0]["max_points"] == "5.00"
    assert ProjectVersion.objects.filter(project=project).count() == 2


def test_unpublish_and_delete_rules(project: CodeProject, owner: User) -> None:
    _publishable(project)
    services.publish_project(project=project, actor=owner)
    assert project_document(project)["delete_blocker"] is None
    # Published version history does not block deletion — it cascades.
    services.delete_project(project=project)
    assert not CodeProject.objects.filter(pk=project.pk).exists()
    assert not ProjectVersion.objects.filter(project_id=project.pk).exists()
    # Never-published project deletes cleanly.
    fresh = services.create_project(
        course=project.course,
        assignment=Assignment.objects.create(
            course=project.course,
            external_assignment_id="e2",
            name="P2",
            points_possible=Decimal("1"),
        ),
    )
    services.delete_project(project=fresh)
    assert not CodeProject.objects.filter(pk=fresh.pk).exists()


@pytest.mark.parametrize(
    "state",
    [
        CodeAttempt.State.PENDING,
        CodeAttempt.State.COMPLETED,
        CodeAttempt.State.FAILED,
        CodeAttempt.State.CANCELLED,
    ],
)
def test_delete_blocked_by_submissions(project: CodeProject, owner: User, state: str) -> None:
    """Any attempt — even a refunded/failed/cancelled one — pins the project."""
    _publishable(project)
    version = services.publish_project(project=project, actor=owner)
    connection = LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://delete.fake.invalid",
    )
    student = Student.objects.create(connection=connection, provider_user_id="s1", name="Learner")
    enrollment = Enrollment.objects.create(course=project.course, student=student)
    CodeAttempt.objects.create(
        project=project,
        enrollment=enrollment,
        project_version=version,
        attempt_number=1,
        state=state,
    )
    project.refresh_from_db()
    with pytest.raises(ConflictError, match="submissions"):
        services.delete_project(project=project)
    # The detail document advertises the block so the UI can explain why
    # delete is unavailable.
    document = project_document(project)
    assert document["can_delete"] is False
    assert document["delete_blocker"] == "Projects with submissions cannot be deleted."


def test_revision_conflict_raises_409(project: CodeProject) -> None:
    services.update_project(project=project, attempt_limit=2)
    project.refresh_from_db()
    assert project.revision == 1
    with pytest.raises(ConflictError):
        services.update_project(project=project, attempt_limit=5, expected_revision=0)
    # Child mutations bump the shared project revision too.
    test = services.create_test(
        project=project,
        name="t",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("1"),
        source="x",
    )
    project.refresh_from_db()
    assert project.revision == 2
    with pytest.raises(ConflictError):
        services.delete_test(test=test, expected_revision=1)


# --- API: authorization matrix ---


def test_requires_login(client: Client, course: Course) -> None:
    assert client.get(_url(course)).status_code in (401, 403)


def test_nonmember_gets_404(client: Client, course: Course, outsider: User) -> None:
    client.force_login(outsider)
    assert client.get(_url(course)).status_code == 404
    assert client.post(_url(course), data={}, content_type="application/json").status_code == 404


def test_approved_learner_gets_no_project_access(
    client: Client, course: Course, assignment: Assignment, members: None
) -> None:
    """Learners hold no CourseMember row: every project surface is 404."""
    project = services.create_project(course=course, assignment=assignment)
    connection = LmsConnection.objects.create(
        owner=User.objects.get(email="instructor@example.com"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://learner.fake.invalid",
    )
    student = Student.objects.create(connection=connection, provider_user_id="s1", name="Learner")
    enrollment = Enrollment.objects.create(course=course, student=student)
    learner = User.objects.create_user(email="learner@example.com", password="pw")
    approved_learner_link(user=learner, enrollment=enrollment, name="Learner")
    client.force_login(learner)
    assert client.get(_url(course)).status_code == 404
    assert client.get(_detail(course, project)).status_code == 404
    assert client.post(f"{_detail(course, project)}publish/").status_code == 404


def test_ta_can_configure_and_publish(
    client: Client, course: Course, assignment: Assignment, ta: User, members: None
) -> None:
    """Deliberate M5 broadening: TAs get full project-config rights."""
    client.force_login(ta)
    resp = client.post(
        _url(course),
        data=json.dumps({"assignment_id": assignment.id, "attempt_limit": 2}),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    project_id = resp.json()["id"]
    base = f"{_url(course)}{project_id}"
    resp = client.post(
        f"{base}/tests/",
        data=json.dumps(
            {
                "name": "unit",
                "kind": "unit_test",
                "points": "7.00",
                "source": "def test_x(): pass",
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 201
    resp = client.post(
        f"{base}/criteria/",
        data=json.dumps({"name": "style", "max_points": "3.00"}),
        content_type="application/json",
    )
    assert resp.status_code == 201
    doc = resp.json()
    assert doc["totals"]["points_match"] is True
    resp = client.post(f"{base}/publish/", data="{}", content_type="application/json")
    assert resp.status_code == 200
    assert resp.json()["state"] == "published"
    assert resp.json()["active_version"]["version"] == 1
    # Version list + detail.
    resp = client.get(f"{base}/versions/")
    assert resp.status_code == 200
    assert resp.json()[0]["version"] == 1
    version_id = resp.json()[0]["id"]
    resp = client.get(f"{base}/versions/{version_id}/")
    assert resp.status_code == 200
    assert resp.json()["snapshot"]["totals"]["combined_total"] == "10.00"


def test_instructor_publish_blocked_until_points_match(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    client.force_login(instructor)
    resp = client.post(
        _url(course),
        data=json.dumps({"assignment_id": assignment.id}),
        content_type="application/json",
    )
    project_id = resp.json()["id"]
    base = f"{_url(course)}{project_id}"
    resp = client.post(f"{base}/publish/", data="{}", content_type="application/json")
    assert resp.status_code == 400
    client.post(
        f"{base}/tests/",
        data=json.dumps({"name": "t", "kind": "unit_test", "points": "4.00", "source": "x"}),
        content_type="application/json",
    )
    resp = client.post(f"{base}/publish/", data="{}", content_type="application/json")
    assert resp.status_code == 400
    assert "do not match" in resp.json()["detail"]


def test_revision_conflict_via_api(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    client.force_login(instructor)
    resp = client.post(
        _url(course),
        data=json.dumps({"assignment_id": assignment.id, "attempt_limit": 1}),
        content_type="application/json",
    )
    project = CodeProject.objects.get(pk=resp.json()["id"])
    detail = _detail(course, project)
    resp = client.patch(
        detail,
        data=json.dumps({"attempt_limit": 3, "expected_revision": 0}),
        content_type="application/json",
    )
    # Project was created at revision 0; the first PATCH with a stale
    # explicit revision still matches — use a wrong one instead.
    assert resp.status_code == 200
    project.refresh_from_db()
    resp = client.patch(
        detail,
        data=json.dumps({"attempt_limit": 4, "expected_revision": 0}),
        content_type="application/json",
    )
    assert resp.status_code == 409
    assert resp.json()["revision"] == project.revision


def test_project_is_scoped_to_course(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    """A project id from another course is invisible (404, not 403)."""
    other_course = Course.objects.create(name="Other course")
    CourseMember.objects.create(
        course=other_course, user=instructor, role=CourseMember.Role.INSTRUCTOR
    )
    other_assignment = Assignment.objects.create(
        course=other_course,
        external_assignment_id="o",
        name="O",
        points_possible=Decimal("1"),
    )
    foreign = services.create_project(course=other_course, assignment=other_assignment)
    client.force_login(instructor)
    assert client.get(_detail(course, foreign)).status_code == 404
    assert client.get(_url(other_course)).json()[0]["id"] == foreign.id


# --- Language availability (ProjectLanguageConfig) ---


def test_code_languages_endpoint_lists_enabled_only(
    client: Client, course: Course, instructor: User, members: None
) -> None:
    """GET code-languages returns enabled languages with label overrides."""
    client.force_login(instructor)
    url = f"/api/v1/courses/{course.id}/code-languages/"
    resp = client.get(url)
    assert resp.status_code == 200, resp.content
    assert {o["name"] for o in resp.json()} == {
        "c",
        "cpp",
        "go",
        "haskell",
        "java",
        "javascript",
        "kotlin",
        "prolog",
        "python",
        "racket",
        "rust",
        "swift",
        "typescript",
    }

    config = ProjectLanguageConfig.objects.get(name="python")
    config.enabled = False
    config.save()
    resp = client.get(url)
    assert resp.status_code == 200, resp.content
    # Languages without config rows → still enabled by default.
    assert [o["name"] for o in resp.json()] == [
        "c",
        "cpp",
        "go",
        "haskell",
        "java",
        "javascript",
        "kotlin",
        "prolog",
        "racket",
        "rust",
        "swift",
        "typescript",
    ]

    config.label = "Python 3"
    config.save()
    config.enabled = True
    config.save()
    resp = client.get(url)
    options = {o["name"]: o["label"] for o in resp.json()}
    assert options == {
        "c": "C",
        "cpp": "C++",
        "go": "Go",
        "haskell": "Haskell",
        "java": "Java",
        "javascript": "JavaScript",
        "kotlin": "Kotlin",
        "prolog": "Prolog",
        "python": "Python 3",
        "racket": "Racket",
        "rust": "Rust",
        "swift": "Swift",
        "typescript": "TypeScript",
    }

    placeholders = {o["name"]: o["required_packages_placeholder"] for o in resp.json()}
    assert placeholders["python"] == "numpy>=1.26\npandas"
    assert placeholders["java"] == "com.google.guava:guava:33.3.1-jre"
    assert placeholders["javascript"] == "lodash@4.17.21"
    assert placeholders["typescript"] == "lodash@4.17.21"
    assert placeholders["haskell"] == "aeson==2.2.5.1\ntext"
    assert placeholders["kotlin"] == "org.jetbrains.kotlinx:kotlinx-coroutines-core:1.10.2"
    assert placeholders["c"] == "(C projects do not support external packages)"
    assert placeholders["cpp"] == "(C++ projects do not support external packages)"
    assert "checksum" in placeholders["racket"]
    assert placeholders["prolog"] == "(Prolog projects do not support external packages)"
    assert 'serde = "1"' in placeholders["rust"]
    assert placeholders["go"] == "github.com/stretchr/testify@v1.10.0"
    assert placeholders["swift"] == "(Swift projects do not support external packages)"


def test_code_languages_endpoint_requires_membership(
    client: Client, course: Course, assignment: Assignment
) -> None:
    client.force_login(User.objects.create_user(email="outsider@example.com", password="pw"))
    resp = client.get(f"/api/v1/courses/{course.id}/code-languages/")
    assert resp.status_code in (403, 404)


def test_create_project_rejects_disabled_language(course: Course, assignment: Assignment) -> None:
    """A disabled language cannot be selected for a new project."""
    config = ProjectLanguageConfig.objects.get(name="python")
    config.enabled = False
    config.save()
    with pytest.raises(exceptions.ValidationError):
        services.create_project(course=course, assignment=assignment, language="python")
    config.enabled = True
    config.save()
    project = services.create_project(course=course, assignment=assignment, language="python")
    assert project.language == "python"


def test_disabled_language_keeps_existing_project_usable(
    course: Course, assignment: Assignment
) -> None:
    """Disabling a language does not break existing projects."""
    project = services.create_project(course=course, assignment=assignment, language="python")
    for name in (
        "python",
        "java",
        "c",
        "cpp",
        "javascript",
        "kotlin",
        "typescript",
        "haskell",
        "racket",
        "prolog",
        "go",
        "rust",
        "swift",
    ):
        config = ProjectLanguageConfig.objects.get_or_create(name=name)[0]
        config.enabled = False
        config.save()
    project.refresh_from_db()
    assert project.language == "python"
    assert languages.enabled_language_names() == set()
    assert languages.get_language("python") is not None


def test_language_archive_ignore_rules_are_language_specific() -> None:
    python = languages.get_language("python")
    javascript = languages.get_language("javascript")
    typescript = languages.get_language("typescript")
    java = languages.get_language("java")
    kotlin = languages.get_language("kotlin")
    rust = languages.get_language("rust")
    c = languages.get_language("c")

    assert python.is_ignored_archive_member("proj/__pycache__/main.pyc")
    assert python.is_ignored_archive_member("proj/.venv/lib/site-packages/pkg.py")
    assert python.is_ignored_archive_member("proj/.DS_Store")
    assert python.is_ignored_archive_member("proj/__MACOSX/._main.py")
    assert python.is_ignored_archive_member("proj/dist/generated.py")
    assert not python.is_ignored_archive_member("proj/node_modules/pkg/index.js")
    assert not python.is_ignored_archive_member("proj/target/main.py")

    assert javascript.is_ignored_archive_member("proj/node_modules/pkg/index.js")
    assert javascript.is_ignored_archive_member("proj/coverage/index.html")
    assert typescript.is_ignored_archive_member("proj/node_modules/pkg/index.js")
    assert not javascript.is_ignored_archive_member("proj/.venv/lib/pkg.py")

    assert java.is_ignored_archive_member("proj/target/classes/Main.class")
    assert kotlin.is_ignored_archive_member("proj/.gradle/cache.bin")
    assert rust.is_ignored_archive_member("proj/target/debug/app")
    assert not c.is_ignored_archive_member("proj/target/main.c")
    assert c.is_ignored_archive_member("proj/objects/main.o")

    # Component matching is case-insensitive because these artifacts are
    # produced on case-insensitive developer filesystems as well as Linux.
    assert python.is_ignored_archive_member("PROJ/__PYCACHE__/MAIN.PYC")


def test_java_language_adapter_rules() -> None:
    """JavaProjectLanguage: .java sources, Maven coords, idents."""
    lang = languages.get_language("java")
    assert lang.name == "java" and lang.label == "Java"
    assert lang.runtime_version() == "25"
    assert lang.is_source_filename("Main.java")
    assert not lang.is_source_filename("main.py")
    assert lang.is_source_member("com/example/Main.java")
    assert lang.requirements_member_name() == "dependencies.txt"
    assert lang.validate_dependencies("com.google.guava:guava:33.4.8-jre") == [
        "com.google.guava:guava:33.4.8-jre"
    ]
    from cornmark_runner.requirements import RequirementsError

    with pytest.raises(RequirementsError):
        lang.validate_dependencies("com.google.guava:guava")
    assert lang.dependency_key("Com.Google.Guava:Guava:1") == "Com.Google.Guava:Guava"
    assert lang.is_valid_target_function("add")
    assert lang.is_valid_target_function("_private$")
    assert not lang.is_valid_target_function("add-these")
    assert not lang.is_valid_target_function("")


def test_java_normalize_archive_strips_wrapper(tmp_path: Path) -> None:
    """Wrapper dirs are stripped wholesale — Java has no import roots."""
    import io
    import zipfile

    lang = languages.get_language("java")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("proj/src/com/example/Main.java", "class Main {}")
        zf.writestr("proj/src/com/example/Util.java", "class Util {}")
        zf.writestr("proj/dependencies.txt", "com.x:y:1")
    buf.seek(0)
    files = [i for i in __import__("zipfile").ZipFile(buf).infolist() if not i.is_dir()]
    buf.seek(0)
    out = lang.normalize_archive(buf.read(), files)
    names = set(__import__("zipfile").ZipFile(io.BytesIO(out)).namelist())
    # Only the common ``proj/`` wrapper is stripped; ``src/`` remains —
    # Java packages are declared in-source, not inferred from dirs.
    assert "src/com/example/Main.java" in names
    assert "dependencies.txt" in names
    assert not any(n.startswith("proj/") for n in names)


def test_create_java_project(course: Course, assignment: Assignment) -> None:
    project = services.create_project(course=course, assignment=assignment, language="java")
    assert project.language == "java"


def test_kotlin_language_adapter_rules() -> None:
    """KotlinProjectLanguage: .kt sources, Maven coords, JVM idents (ADR 0104)."""
    lang = languages.get_language("kotlin")
    assert lang.name == "kotlin" and lang.label == "Kotlin"
    assert lang.runtime_version() == "2.4.21"
    assert lang.is_source_filename("Main.kt")
    assert not lang.is_source_filename("main.java")
    assert lang.is_source_member("com/example/Main.kt")
    assert lang.requirements_member_name() == "dependencies.txt"
    assert lang.validate_dependencies("org.jetbrains.kotlinx:kotlinx-coroutines-core:1.10.2") == [
        "org.jetbrains.kotlinx:kotlinx-coroutines-core:1.10.2"
    ]
    from cornmark_runner.requirements import RequirementsError

    with pytest.raises(RequirementsError):
        lang.validate_dependencies("org.jetbrains.kotlinx:kotlinx-coroutines-core")
    assert lang.dependency_key("Org.Jetbrains.Kotlinx:Kotlinx-Coroutines-Core:1") == (
        "Org.Jetbrains.Kotlinx:Kotlinx-Coroutines-Core"
    )
    assert lang.is_valid_target_function("add")
    assert lang.is_valid_target_function("_private$")
    assert not lang.is_valid_target_function("add-these")
    assert not lang.is_valid_target_function("")


def test_kotlin_normalize_archive_strips_wrapper(tmp_path: Path) -> None:
    """Kotlin inherits Java's wrapper stripping — packages are in-source."""
    import io
    import zipfile

    lang = languages.get_language("kotlin")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("proj/src/com/example/Main.kt", "fun main() {}")
        zf.writestr("proj/src/com/example/Util.kt", "object Util {}")
        zf.writestr("proj/dependencies.txt", "com.x:y:1")
    buf.seek(0)
    files = [i for i in __import__("zipfile").ZipFile(buf).infolist() if not i.is_dir()]
    buf.seek(0)
    out = lang.normalize_archive(buf.read(), files)
    names = set(__import__("zipfile").ZipFile(io.BytesIO(out)).namelist())
    assert "src/com/example/Main.kt" in names
    assert "dependencies.txt" in names
    assert not any(n.startswith("proj/") for n in names)


def test_create_kotlin_project(course: Course, assignment: Assignment) -> None:
    project = services.create_project(course=course, assignment=assignment, language="kotlin")
    assert project.language == "kotlin"


def test_c_language_adapter_rules() -> None:
    """CProjectLanguage: .c/.h sources, no packages, C idents (ADR 0061)."""
    lang = languages.get_language("c")
    assert lang.name == "c" and lang.label == "C"
    assert lang.runtime_version() == "14"
    assert lang.is_source_filename("main.c")
    assert lang.is_source_filename("util.h")
    assert not lang.is_source_filename("main.py")
    assert lang.is_source_member("src/util.h")
    assert lang.requirements_member_name() == "dependencies.txt"
    # C accepts no dependencies: any non-comment manifest content fails.
    assert lang.validate_dependencies(None) == []
    assert lang.validate_dependencies("# only a comment\n") == []
    from cornmark_runner.requirements import RequirementsError

    with pytest.raises(RequirementsError):
        lang.validate_dependencies("zlib")
    assert lang.is_valid_target_function("add")
    assert lang.is_valid_target_function("_private")
    assert not lang.is_valid_target_function("add-these")
    assert not lang.is_valid_target_function("")


def test_c_normalize_archive_strips_wrapper(tmp_path: Path) -> None:
    """Wrapper dirs are stripped wholesale — same rule as Java."""
    import io
    import zipfile

    lang = languages.get_language("c")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("proj/src/main.c", "int main(void) { return 0; }")
        zf.writestr("proj/src/util.c", "int add(int a, int b) { return a + b; }")
        zf.writestr("proj/src/util.h", "int add(int a, int b);")
        zf.writestr("proj/notes.txt", "wrapper marker")
    buf.seek(0)
    files = [i for i in zipfile.ZipFile(buf).infolist() if not i.is_dir()]
    buf.seek(0)
    out = lang.normalize_archive(buf.read(), files)
    names = set(zipfile.ZipFile(io.BytesIO(out)).namelist())
    assert "src/main.c" in names
    assert "src/util.h" in names
    assert not any(n.startswith("proj/") for n in names)


def test_create_c_project(course: Course, assignment: Assignment) -> None:
    project = services.create_project(course=course, assignment=assignment, language="c")
    assert project.language == "c"


def test_cpp_language_adapter_rules() -> None:
    """CppProjectLanguage: .cpp/.hpp sources, no packages, C idents (ADR 0062)."""
    lang = languages.get_language("cpp")
    assert lang.name == "cpp" and lang.label == "C++"
    assert lang.runtime_version() == "14"
    assert lang.is_source_filename("main.cpp")
    assert lang.is_source_filename("main.C")
    assert lang.is_source_filename("util.hpp")
    assert not lang.is_source_filename("main.c")
    assert not lang.is_source_filename("main.py")
    assert lang.is_source_member("src/util.hxx")
    assert lang.requirements_member_name() == "dependencies.txt"
    # C++ accepts no dependencies: any non-comment manifest content fails.
    assert lang.validate_dependencies(None) == []
    assert lang.validate_dependencies("# only a comment\n") == []
    from cornmark_runner.requirements import RequirementsError

    with pytest.raises(RequirementsError):
        lang.validate_dependencies("zlib")
    assert lang.is_valid_target_function("add")
    assert lang.is_valid_target_function("_private")
    assert not lang.is_valid_target_function("add-these")
    assert not lang.is_valid_target_function("ns::add")
    assert not lang.is_valid_target_function("main")
    assert not lang.is_valid_target_function("")


def test_cpp_normalize_archive_strips_wrapper(tmp_path: Path) -> None:
    """Wrapper dirs are stripped wholesale — same rule as C/Java."""
    import io
    import zipfile

    lang = languages.get_language("cpp")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("proj/src/main.cpp", "int main() { return 0; }")
        zf.writestr("proj/src/util.cpp", "int add(int a, int b) { return a + b; }")
        zf.writestr("proj/src/util.hpp", "int add(int a, int b);")
        zf.writestr("proj/notes.txt", "wrapper marker")
    buf.seek(0)
    files = [i for i in zipfile.ZipFile(buf).infolist() if not i.is_dir()]
    buf.seek(0)
    out = lang.normalize_archive(buf.read(), files)
    names = set(zipfile.ZipFile(io.BytesIO(out)).namelist())
    assert "src/main.cpp" in names
    assert "src/util.hpp" in names
    assert not any(n.startswith("proj/") for n in names)


def test_create_cpp_project(course: Course, assignment: Assignment) -> None:
    project = services.create_project(course=course, assignment=assignment, language="cpp")
    assert project.language == "cpp"


def test_racket_language_adapter_rules() -> None:
    """RacketProjectLanguage: .rkt sources, catalog deps, Racket idents (ADR 0093)."""
    lang = languages.get_language("racket")
    assert lang.name == "racket" and lang.label == "Racket"
    assert lang.runtime_version() == "9.3"
    assert lang.is_source_filename("main.rkt")
    assert lang.is_source_filename("MAIN.RKT")
    assert not lang.is_source_filename("main.py")
    assert lang.is_source_member("src/util.rkt")
    assert lang.requirements_member_name() == "dependencies.txt"
    assert lang.validate_dependencies("data") == ["data"]
    assert lang.validate_dependencies(f"math-lib:{'a' * 40}") == [f"math-lib:{'a' * 40}"]
    from cornmark_runner.requirements import RequirementsError

    with pytest.raises(RequirementsError):
        lang.validate_dependencies("https://evil.example/pkg")
    with pytest.raises(RequirementsError):
        lang.validate_dependencies("git+https://github.com/x/y")
    assert lang.dependency_key("Data:deadbeef") == "data"
    assert lang.is_valid_target_function("add")
    assert lang.is_valid_target_function("add-these")
    assert lang.is_valid_target_function("+")
    assert not lang.is_valid_target_function("")
    assert not lang.is_valid_target_function("add these")


def test_racket_normalize_archive_strips_wrapper() -> None:
    """Wrapper dirs are stripped wholesale — same rule as Java/C/C++."""
    import io
    import zipfile

    lang = languages.get_language("racket")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("proj/src/main.rkt", "#lang racket")
        zf.writestr("proj/src/util.rkt", "#lang racket")
        zf.writestr("proj/dependencies.txt", "data")
    buf.seek(0)
    files = [i for i in zipfile.ZipFile(buf).infolist() if not i.is_dir()]
    buf.seek(0)
    out = lang.normalize_archive(buf.read(), files)
    names = set(zipfile.ZipFile(io.BytesIO(out)).namelist())
    assert "src/main.rkt" in names
    assert "src/util.rkt" in names
    assert "dependencies.txt" in names
    assert not any(n.startswith("proj/") for n in names)


def test_create_racket_project(course: Course, assignment: Assignment) -> None:
    project = services.create_project(course=course, assignment=assignment, language="racket")
    assert project.language == "racket"


def test_javascript_language_adapter_rules() -> None:
    """JavaScriptProjectLanguage: .js/.mjs/.cjs sources, npm specs, JS idents (ADR 0088)."""
    lang = languages.get_language("javascript")
    assert lang.name == "javascript" and lang.label == "JavaScript"
    assert lang.runtime_version() == "22"
    assert lang.is_source_filename("index.js")
    assert lang.is_source_filename("mod.mjs")
    assert lang.is_source_filename("legacy.cjs")
    assert not lang.is_source_filename("index.jsx")
    assert not lang.is_source_filename("main.py")
    assert lang.is_source_member("src/index.js")
    assert lang.requirements_member_name() == "dependencies.txt"
    assert lang.validate_dependencies("lodash@4.17.21\n@scope/pkg") == [
        "lodash@4.17.21",
        "@scope/pkg",
    ]
    from cornmark_runner.requirements import RequirementsError

    with pytest.raises(RequirementsError):
        lang.validate_dependencies("https://evil.example/x.tgz")
    assert lang.dependency_key("Lodash@4") == "lodash"
    assert lang.dependency_key("@Scope/Pkg@^1") == "@scope/pkg"
    assert lang.is_valid_target_function("add")
    assert lang.is_valid_target_function("_private$")
    assert not lang.is_valid_target_function("add-these")
    assert not lang.is_valid_target_function("")


def test_javascript_normalize_archive_strips_wrapper(tmp_path: Path) -> None:
    """Wrapper dirs are stripped wholesale — same rule as Java/C."""
    import io
    import zipfile

    lang = languages.get_language("javascript")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("proj/src/index.js", "export function add() {}")
        zf.writestr("proj/src/util.js", "export const x = 1;")
        zf.writestr("proj/package.json", '{"type": "module"}')
        zf.writestr("proj/notes.txt", "wrapper marker")
    buf.seek(0)
    files = [i for i in zipfile.ZipFile(buf).infolist() if not i.is_dir()]
    buf.seek(0)
    out = lang.normalize_archive(buf.read(), files)
    names = set(zipfile.ZipFile(io.BytesIO(out)).namelist())
    assert "src/index.js" in names
    assert "package.json" in names
    assert not any(n.startswith("proj/") for n in names)


def test_create_javascript_project(course: Course, assignment: Assignment) -> None:
    project = services.create_project(course=course, assignment=assignment, language="javascript")
    assert project.language == "javascript"


def test_typescript_language_adapter_rules() -> None:
    """TypeScriptProjectLanguage: .ts/.mts/.cts sources, npm specs, JS idents (ADR 0090)."""
    lang = languages.get_language("typescript")
    assert lang.name == "typescript" and lang.label == "TypeScript"
    assert lang.runtime_version() == "22"
    assert lang.is_source_filename("index.ts")
    assert lang.is_source_filename("mod.mts")
    assert lang.is_source_filename("legacy.cts")
    # .d.ts declaration files are types-only — not runnable source.
    assert not lang.is_source_filename("types.d.ts")
    assert not lang.is_source_filename("mod.d.mts")
    assert not lang.is_source_filename("index.js")
    assert not lang.is_source_filename("main.py")
    assert lang.is_source_member("src/index.ts")
    assert not lang.is_source_member("src/types.d.ts")
    assert lang.requirements_member_name() == "dependencies.txt"
    assert lang.validate_dependencies("lodash@4.17.21\n@scope/pkg") == [
        "lodash@4.17.21",
        "@scope/pkg",
    ]
    from cornmark_runner.requirements import RequirementsError

    with pytest.raises(RequirementsError):
        lang.validate_dependencies("https://evil.example/x.tgz")
    assert lang.dependency_key("Lodash@4") == "lodash"
    assert lang.is_valid_target_function("add")
    assert lang.is_valid_target_function("_private$")
    assert not lang.is_valid_target_function("add-these")
    assert not lang.is_valid_target_function("")


def test_typescript_normalize_archive_strips_wrapper(tmp_path: Path) -> None:
    """Same common-prefix rule as JavaScript."""
    import io
    import zipfile

    lang = languages.get_language("typescript")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("proj/src/index.ts", "export function add() {}")
        zf.writestr("proj/src/util.ts", "export const x: number = 1;")
        zf.writestr("proj/package.json", '{"type": "module"}')
        zf.writestr("proj/notes.txt", "wrapper marker")
    buf.seek(0)
    files = [i for i in zipfile.ZipFile(buf).infolist() if not i.is_dir()]
    buf.seek(0)
    out = lang.normalize_archive(buf.read(), files)
    names = set(zipfile.ZipFile(io.BytesIO(out)).namelist())
    assert "src/index.ts" in names
    assert "package.json" in names
    assert not any(n.startswith("proj/") for n in names)


def test_create_typescript_project(course: Course, assignment: Assignment) -> None:
    project = services.create_project(course=course, assignment=assignment, language="typescript")
    assert project.language == "typescript"


def test_haskell_language_adapter_rules() -> None:
    """HaskellProjectLanguage: .hs sources, Hackage specs, Haskell idents (ADR 0092)."""
    lang = languages.get_language("haskell")
    assert lang.name == "haskell" and lang.label == "Haskell"
    assert lang.runtime_version() == "9.12.4"
    assert lang.is_source_filename("Main.hs")
    assert lang.is_source_filename("calc.HS")
    assert not lang.is_source_filename("main.py")
    assert not lang.is_source_filename("Main.lhs")
    assert lang.is_source_member("src/Calc.hs")
    assert lang.requirements_member_name() == "dependencies.txt"
    assert getattr(lang, "environment_uses_merged_requirements", False) is True
    assert lang.validate_dependencies("text\naeson==2.2.5.1") == ["text", "aeson==2.2.5.1"]
    from cornmark_runner.requirements import RequirementsError

    with pytest.raises(RequirementsError):
        lang.validate_dependencies("git+https://example.com/repo")
    assert lang.dependency_key("Text==1.0") == "text"
    assert lang.is_valid_target_function("add")
    assert lang.is_valid_target_function("foldl'")
    assert not lang.is_valid_target_function("main")
    assert not lang.is_valid_target_function("add-these")
    assert not lang.is_valid_target_function("")


def test_haskell_normalize_archive_strips_wrapper() -> None:
    """Wrapper dirs are stripped wholesale, like the other compiled langs."""
    import io
    import zipfile

    lang = languages.get_language("haskell")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("proj/src/Calc.hs", "module Calc where\n")
        zf.writestr("proj/src/Util.hs", "module Util where\n")
        zf.writestr("proj/dependencies.txt", "text")
    buf.seek(0)
    files = [i for i in zipfile.ZipFile(buf).infolist() if not i.is_dir()]
    buf.seek(0)
    out = lang.normalize_archive(buf.read(), files)
    names = set(zipfile.ZipFile(io.BytesIO(out)).namelist())
    assert "src/Calc.hs" in names
    assert "dependencies.txt" in names
    assert not any(n.startswith("proj/") for n in names)


def test_create_haskell_project(course: Course, assignment: Assignment) -> None:
    project = services.create_project(
        course=course,
        assignment=assignment,
        language="haskell",
        required_packages=["text"],
    )
    assert project.language == "haskell"
    assert project.required_packages == ["text"]


def test_prolog_language_adapter_rules() -> None:
    """PrologProjectLanguage: .pl/.plt/.pro sources, name/arity targets,
    no packages (ADR 0094)."""
    lang = languages.get_language("prolog")
    assert lang.name == "prolog" and lang.label == "Prolog"
    assert lang.is_source_filename("main.pl")
    assert lang.is_source_filename("tests/calc.plt")
    assert lang.is_source_filename("solver.pro")
    assert not lang.is_source_filename("main.py")
    assert lang.is_source_member("src/calc.pl")
    assert lang.requirements_member_name() == "dependencies.txt"
    from cornmark_runner.requirements import RequirementsError

    with pytest.raises(RequirementsError, match="Prolog"):
        lang.validate_dependencies("library(lists)")
    assert lang.is_valid_target_function("add/2")
    assert lang.is_valid_target_function("'my pred'/3")
    assert not lang.is_valid_target_function("add")
    assert not lang.is_valid_target_function("/2")


def test_prolog_normalize_archive_strips_wrapper() -> None:
    """Wrapper dirs are stripped wholesale — same rule as C/C++/Java."""
    import io
    import zipfile

    lang = languages.get_language("prolog")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("proj/src/calc.pl", "add(X, Y, Z) :- Z is X + Y.\n")
        zf.writestr("proj/src/util.pl", "helper(X) :- X = 1.\n")
    files = zipfile.ZipFile(io.BytesIO(buf.getvalue())).infolist()
    out = lang.normalize_archive(buf.getvalue(), files)
    names = set(zipfile.ZipFile(io.BytesIO(out)).namelist())
    assert names == {"calc.pl", "util.pl"}


def test_create_prolog_project(course: Course, assignment: Assignment) -> None:
    project = services.create_project(course=course, assignment=assignment, language="prolog")
    assert project.language == "prolog"


def test_rust_language_adapter_rules() -> None:
    """RustProjectLanguage: .rs sources, Cargo deps, module::name targets
    (ADR 0108)."""
    lang = languages.get_language("rust")
    assert lang.name == "rust" and lang.label == "Rust"
    assert lang.is_source_filename("main.rs")
    assert lang.is_source_filename("src/utils.RS")
    assert not lang.is_source_filename("main.py")
    assert lang.is_source_member("src/lib.rs")
    assert lang.requirements_member_name() == "dependencies.txt"
    # Cargo deps must be declared in the run's manifest, so run
    # payloads carry the merged instructor+student set (ADR 0108).
    assert getattr(lang, "environment_uses_merged_requirements", False) is True
    assert lang.is_valid_target_function("add")
    assert lang.is_valid_target_function("utils::add")
    assert not lang.is_valid_target_function("add/2")
    assert not lang.is_valid_target_function("a::b::c")


def test_rust_normalize_archive_strips_wrapper() -> None:
    """Wrapper dirs are stripped wholesale — same rule as C/C++/Java."""
    import io
    import zipfile

    lang = languages.get_language("rust")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("proj/src/main.rs", "fn main() {}\n")
        zf.writestr("proj/src/utils.rs", "pub fn add() {}\n")
    files = zipfile.ZipFile(io.BytesIO(buf.getvalue())).infolist()
    out = lang.normalize_archive(buf.getvalue(), files)
    names = set(zipfile.ZipFile(io.BytesIO(out)).namelist())
    assert names == {"main.rs", "utils.rs"}


def test_create_rust_project(course: Course, assignment: Assignment) -> None:
    project = services.create_project(
        course=course, assignment=assignment, language="rust", required_packages=["serde"]
    )
    assert project.language == "rust"
    assert project.required_packages == ["serde"]


def test_go_language_adapter_rules() -> None:
    """GoProjectLanguage: .go sources, module pins, ident targets."""
    lang = languages.get_language("go")
    assert lang.name == "go" and lang.label == "Go"
    assert lang.runtime_version() == "1.25"
    assert lang.is_source_filename("main.go")
    assert lang.is_source_filename("cmd/app/main.go")
    assert not lang.is_source_filename("main.py")
    assert lang.is_source_member("pkg/util/helper.go")
    assert lang.requirements_member_name() == "dependencies.txt"
    assert lang.validate_dependencies("github.com/x/y@v1.0.0") == ["github.com/x/y@v1.0.0"]
    from cornmark_runner.requirements import RequirementsError

    with pytest.raises(RequirementsError):
        lang.validate_dependencies("github.com/x/y")
    assert lang.is_valid_target_function("Add")
    assert not lang.is_valid_target_function("main")
    assert not lang.is_valid_target_function("init")
    assert not lang.is_valid_target_function("not-an-ident")


def test_swift_language_adapter_rules() -> None:
    """SwiftProjectLanguage: .swift sources, plain func-name targets,
    no packages (ADR 0107)."""
    lang = languages.get_language("swift")
    assert lang.name == "swift" and lang.label == "Swift"
    assert lang.is_source_filename("main.swift")
    assert lang.is_source_filename("Sources/Calc.swift")
    assert not lang.is_source_filename("main.py")
    assert not lang.is_source_filename(".swift")
    assert lang.is_source_member("src/calc.swift")
    assert lang.requirements_member_name() == "dependencies.txt"
    from cornmark_runner.requirements import RequirementsError

    with pytest.raises(RequirementsError, match="Swift"):
        lang.validate_dependencies("Alamofire")
    assert lang.is_valid_target_function("add")
    assert lang.is_valid_target_function("isValid")
    assert not lang.is_valid_target_function("add/2")
    assert not lang.is_valid_target_function("my func")


def test_swift_normalize_archive_strips_wrapper() -> None:
    """Wrapper dirs are stripped wholesale — same rule as C/C++/Java."""
    import io
    import zipfile

    lang = languages.get_language("swift")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("proj/src/calc.swift", "func add(_ a: Int, _ b: Int) -> Int { a + b }\n")
        zf.writestr("proj/src/util.swift", "func helper() -> Int { 1 }\n")
    files = zipfile.ZipFile(io.BytesIO(buf.getvalue())).infolist()
    out = lang.normalize_archive(buf.getvalue(), files)
    names = set(zipfile.ZipFile(io.BytesIO(out)).namelist())
    assert names == {"calc.swift", "util.swift"}


def test_create_swift_project(course: Course, assignment: Assignment) -> None:
    project = services.create_project(course=course, assignment=assignment, language="swift")
    assert project.language == "swift"


def test_language_config_admin_superuser_only(db: None) -> None:
    """The Django admin surface for language config is superuser-only."""
    from django.test import Client as DjangoClient
    from django.urls import reverse

    staff = User.objects.create_user(email="staff@example.com", password="pw", is_staff=True)
    c = DjangoClient()
    c.force_login(staff)
    assert c.get(reverse("admin:projects_projectlanguageconfig_changelist")).status_code == 403

    root = User.objects.create_superuser(email="root@example.com", password="pw")
    c.force_login(root)
    assert c.get(reverse("admin:projects_projectlanguageconfig_changelist")).status_code == 200


def test_create_project_api_rejects_disabled_language(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    """POST code-projects returns 400 for a disabled language — explicit
    and via the omitted-language default."""
    client.force_login(instructor)
    config = ProjectLanguageConfig.objects.get(name="python")
    config.enabled = False
    config.save()
    for payload in (
        {"assignment_id": assignment.id, "language": "python"},
        {"assignment_id": assignment.id},
    ):
        resp = client.post(_url(course), data=json.dumps(payload), content_type="application/json")
        assert resp.status_code == 400, resp.content
    config.enabled = True
    config.save()
    resp = client.post(
        _url(course),
        data=json.dumps({"assignment_id": assignment.id}),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content


def test_list_reports_submission_progress(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    """List rows count distinct active submitters over active enrollments."""
    project = services.create_project(course=course, assignment=assignment)
    _publishable(project)
    version = services.publish_project(project=project, actor=instructor)
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://progress.fake.invalid",
    )
    enrollments = [
        Enrollment.objects.create(
            course=course,
            student=Student.objects.create(
                connection=connection, provider_user_id=f"s{i}", name=f"Learner {i}"
            ),
            state=state,
        )
        for i, state in enumerate(
            [
                Enrollment.State.ACTIVE,
                Enrollment.State.ACTIVE,
                Enrollment.State.ACTIVE,
                Enrollment.State.INACTIVE,
            ]
        )
    ]
    # Three active learners submit (one twice, one with a terminally
    # failed attempt — any state counts as a submission); an inactive
    # enrollment's historical attempt counts in neither numerator nor
    # denominator.
    for enrollment, number, state in (
        (enrollments[0], 1, CodeAttempt.State.COMPLETED),
        (enrollments[0], 2, CodeAttempt.State.COMPLETED),
        (enrollments[1], 1, CodeAttempt.State.COMPLETED),
        (enrollments[2], 1, CodeAttempt.State.FAILED),
        (enrollments[3], 1, CodeAttempt.State.COMPLETED),
    ):
        CodeAttempt.objects.create(
            project=project,
            enrollment=enrollment,
            project_version=version,
            attempt_number=number,
            state=state,
        )
    client.force_login(instructor)
    resp = client.get(_url(course))
    assert resp.status_code == 200
    (row,) = resp.json()
    assert row["submitted_count"] == 3
    assert row["enrolled_count"] == 3


def test_language_config_admin_rejects_unknown_name(db: None) -> None:
    """The admin form only accepts names registered in languages.py."""
    from django.test import Client as DjangoClient
    from django.urls import reverse

    root = User.objects.create_superuser(email="root@example.com", password="pw")
    c = DjangoClient()
    c.force_login(root)
    resp = c.post(
        reverse("admin:projects_projectlanguageconfig_add"),
        data={"name": "cobol", "label": "", "enabled": "on"},
    )
    assert resp.status_code == 200
    assert "Unknown language" in resp.content.decode()
    assert not ProjectLanguageConfig.objects.filter(name="cobol").exists()


# --- duplication ---


def _duplicate_url(course: Course) -> str:
    return f"{_url(course)}duplicate/"


def test_duplicate_project_copies_settings_tests_and_criteria(
    course: Course, assignment: Assignment, owner: User
) -> None:
    """The copy carries every draft setting and test/criterion row."""
    source = services.create_project(
        course=course,
        assignment=assignment,
        open_at=timezone.now(),
        due_at=timezone.now() + timedelta(days=7),
        attempt_limit=3,
        cooldown=timedelta(hours=1),
        required_packages=["numpy>=1.0"],
        description="# Brief",
        group_submissions=True,
        group_max_size=4,
    )
    services.create_test(
        project=source,
        name="unit",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("4.00"),
        source="def test_x(): pass",
        visibility=ProjectTest.Visibility.VISIBLE,
        revealed_fields=["output"],
    )
    services.create_test(
        project=source,
        name="cli",
        kind=ProjectTest.Kind.CLI,
        points=Decimal("3.00"),
        cases=[{"args": [], "expected_stdout": "hi"}],
    )
    services.create_criterion(project=source, name="style", max_points=Decimal("3.00"))
    # 4 + 3 + 3 = 10 matches the assignment maximum, so the source can
    # publish — the copy must still start as an unpublished draft.
    version = services.publish_project(project=source, actor=owner)
    assert version.version == 1

    target_course = Course.objects.create(name="Bio 102")
    target_assignment = Assignment.objects.create(
        course=target_course,
        external_assignment_id="ext-p1-copy",
        name="Project 1 (copy)",
        points_possible=Decimal("10.00"),
    )
    copy = services.duplicate_project(
        source=source, course=target_course, assignment=target_assignment
    )

    assert copy.course_id == target_course.id
    assert copy.state == CodeProject.State.DRAFT
    assert copy.active_version_id is None
    assert copy.language == source.language
    assert copy.open_at == source.open_at
    assert copy.due_at == source.due_at
    assert copy.attempt_limit == 3
    assert copy.cooldown == timedelta(hours=1)
    assert copy.required_packages == ["numpy>=1.0"]
    assert copy.description == "# Brief"
    assert copy.group_submissions is True
    assert copy.group_max_size == 4

    src_tests = list(source.tests.order_by("position"))
    dst_tests = list(copy.tests.order_by("position"))
    assert len(dst_tests) == len(src_tests) == 2
    for src, dst in zip(src_tests, dst_tests, strict=True):
        assert dst.name == src.name
        assert dst.kind == src.kind
        assert dst.points == src.points
        assert dst.visibility == src.visibility
        assert dst.timeout_seconds == src.timeout_seconds
        assert dst.source == src.source
        assert dst.cases == src.cases
        assert dst.target_function == src.target_function
        assert dst.revealed_fields == src.revealed_fields
        assert dst.position == src.position

    src_criteria = list(source.manual_criteria.order_by("position"))
    dst_criteria = list(copy.manual_criteria.order_by("position"))
    assert len(dst_criteria) == len(src_criteria) == 1
    assert dst_criteria[0].name == src_criteria[0].name
    assert dst_criteria[0].max_points == src_criteria[0].max_points
    # Fresh stable identities — the copy never shares score carry-forward keys.
    assert dst_criteria[0].stable_key != src_criteria[0].stable_key

    # No history: no versions, attempts, or other submission state.
    assert ProjectVersion.objects.filter(project=copy).count() == 0
    assert CodeAttempt.objects.filter(project=copy).count() == 0


def test_duplicate_project_via_api_same_and_cross_course(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    """Staff can duplicate within the course or into another course they belong to."""
    client.force_login(instructor)
    resp = client.post(
        _url(course),
        data=json.dumps({"assignment_id": assignment.id, "attempt_limit": 2}),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    source_id = resp.json()["id"]
    client.post(
        f"{_detail(course, CodeProject.objects.get(pk=source_id))}tests/",
        data=json.dumps(
            {"name": "unit", "kind": "unit_test", "points": "10.00", "source": "x = 1"}
        ),
        content_type="application/json",
    )

    # Same-course duplicate onto a second assignment.
    second = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-p2",
        name="Project 2",
        points_possible=Decimal("10"),
    )
    resp = client.post(
        _duplicate_url(course),
        data=json.dumps({"source_project_id": source_id, "assignment_id": second.id}),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    doc = resp.json()
    assert doc["state"] == "draft"
    assert doc["active_version"] is None
    assert doc["attempt_limit"] == 2
    assert [t["name"] for t in doc["tests"]] == ["unit"]
    copy = CodeProject.objects.get(pk=doc["id"])
    assert copy.course_id == course.id
    assert ProjectVersion.objects.filter(project=copy).count() == 0

    # Cross-course duplicate into a course the instructor also belongs to.
    other_course = Course.objects.create(name="Other course")
    CourseMember.objects.create(
        course=other_course, user=instructor, role=CourseMember.Role.INSTRUCTOR
    )
    other_assignment = Assignment.objects.create(
        course=other_course,
        external_assignment_id="o1",
        name="O Project",
        points_possible=Decimal("10"),
    )
    resp = client.post(
        _duplicate_url(other_course),
        data=json.dumps({"source_project_id": source_id, "assignment_id": other_assignment.id}),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    assert resp.json()["assignment_name"] == "O Project"
    assert CodeProject.objects.get(pk=resp.json()["id"]).course_id == other_course.id


def test_duplicate_project_requires_membership_on_both_sides(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    ta: User,
    members: None,
) -> None:
    """Non-members get 404 for either side; assignment must be in target."""
    project = services.create_project(course=course, assignment=assignment)
    foreign_course = Course.objects.create(name="Foreign")
    foreign_assignment = Assignment.objects.create(
        course=foreign_course,
        external_assignment_id="f1",
        name="F",
        points_possible=Decimal("1"),
    )
    # The instructor is not a member of foreign_course: both directions 404.
    client.force_login(instructor)
    resp = client.post(
        _duplicate_url(foreign_course),
        data=json.dumps({"source_project_id": project.id, "assignment_id": foreign_assignment.id}),
        content_type="application/json",
    )
    assert resp.status_code == 404
    # Target-side membership is fine but the source project is invisible.
    outsider_course = Course.objects.create(name="Outsider target")
    outsider_assignment = Assignment.objects.create(
        course=outsider_course,
        external_assignment_id="ot1",
        name="OT",
        points_possible=Decimal("1"),
    )
    hidden_source_course = Course.objects.create(name="Hidden source")
    hidden_assignment = Assignment.objects.create(
        course=hidden_source_course,
        external_assignment_id="h1",
        name="H",
        points_possible=Decimal("1"),
    )
    hidden = services.create_project(course=hidden_source_course, assignment=hidden_assignment)
    CourseMember.objects.create(
        course=outsider_course, user=instructor, role=CourseMember.Role.INSTRUCTOR
    )
    resp = client.post(
        _duplicate_url(outsider_course),
        data=json.dumps({"source_project_id": hidden.id, "assignment_id": outsider_assignment.id}),
        content_type="application/json",
    )
    assert resp.status_code == 404

    # The TA is a member of ``course`` only: cannot pull a project from a
    # course they don't belong to, and cannot target a foreign course.
    other_course = Course.objects.create(name="TA foreign target")
    other_assignment = Assignment.objects.create(
        course=other_course,
        external_assignment_id="t1",
        name="T",
        points_possible=Decimal("1"),
    )
    client.force_login(ta)
    resp = client.post(
        _duplicate_url(other_course),
        data=json.dumps({"source_project_id": project.id, "assignment_id": other_assignment.id}),
        content_type="application/json",
    )
    assert resp.status_code == 404

    # Assignment ids are course-scoped: a foreign-course assignment 404s.
    client.force_login(instructor)
    resp = client.post(
        _duplicate_url(course),
        data=json.dumps({"source_project_id": project.id, "assignment_id": foreign_assignment.id}),
        content_type="application/json",
    )
    assert resp.status_code == 404


def test_duplicate_project_ta_target_can_copy_from_instructor_course(
    client: Client, course: Course, ta: User, members: None
) -> None:
    """A TA in the target course can copy from a course they instruct."""
    source_course = Course.objects.create(name="TA-led source")
    CourseMember.objects.create(course=source_course, user=ta, role=CourseMember.Role.INSTRUCTOR)
    source_assignment = Assignment.objects.create(
        course=source_course,
        external_assignment_id="ext-ta-source-project",
        name="Source project",
        points_possible=Decimal("10"),
    )
    project = services.create_project(course=source_course, assignment=source_assignment)
    hidden_course = Course.objects.create(name="Hidden source")
    hidden_assignment = Assignment.objects.create(
        course=hidden_course,
        external_assignment_id="ext-hidden-ta-source-project",
        name="Hidden source project",
        points_possible=Decimal("10"),
    )
    hidden_project = services.create_project(course=hidden_course, assignment=hidden_assignment)
    services.create_test(
        project=project,
        name="unit",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("10.00"),
        source="x = 1",
    )
    second = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-p2",
        name="Project 2",
        points_possible=Decimal("10"),
    )
    client.force_login(ta)
    resp = client.post(
        _duplicate_url(course),
        data=json.dumps({"source_project_id": hidden_project.id, "assignment_id": second.id}),
        content_type="application/json",
    )
    assert resp.status_code == 404

    resp = client.post(
        _duplicate_url(course),
        data=json.dumps({"source_project_id": project.id, "assignment_id": second.id}),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    assert [t["name"] for t in resp.json()["tests"]] == ["unit"]


def test_duplicate_project_rejects_ta_only_source(
    client: Client, course: Course, assignment: Assignment, ta: User, members: None
) -> None:
    project = services.create_project(course=course, assignment=assignment)
    second = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-p2",
        name="Project 2",
        points_possible=Decimal("10"),
    )
    client.force_login(ta)
    resp = client.post(
        _duplicate_url(course),
        data=json.dumps({"source_project_id": project.id, "assignment_id": second.id}),
        content_type="application/json",
    )
    assert resp.status_code == 403


def test_duplicate_project_rejects_linked_assignment(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    """Duplicating onto an assignment that already has a project conflicts."""
    source = services.create_project(course=course, assignment=assignment)
    client.force_login(instructor)
    resp = client.post(
        _duplicate_url(course),
        data=json.dumps({"source_project_id": source.id, "assignment_id": assignment.id}),
        content_type="application/json",
    )
    assert resp.status_code == 409


def test_patch_unlinked_assignment_max_points(
    client: Client,
    course: Course,
    assignment: Assignment,
    project: CodeProject,
    instructor: User,
    members: None,
) -> None:
    assignment.lms_linked = False
    assignment.save(update_fields=["lms_linked"])
    client.force_login(instructor)

    response = client.patch(
        _detail(course, project),
        data=json.dumps({"points_possible": "12.5", "expected_revision": project.revision}),
        content_type="application/json",
    )

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["points_possible"] == "12.50"
    assert body["lms_linked"] is False
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("12.50")
    project.refresh_from_db()
    assert project.revision == body["revision"]


def test_patch_linked_assignment_max_points_rejected(
    client: Client,
    course: Course,
    assignment: Assignment,
    project: CodeProject,
    instructor: User,
    members: None,
) -> None:
    client.force_login(instructor)
    response = client.patch(
        _detail(course, project),
        data=json.dumps({"points_possible": "12.50", "expected_revision": project.revision}),
        content_type="application/json",
    )

    assert response.status_code == 400, response.content
    assert "points_possible" in response.json()["field_errors"]
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("10.00")


def test_ta_can_patch_unlinked_project_max_points(
    client: Client,
    course: Course,
    assignment: Assignment,
    project: CodeProject,
    ta: User,
    members: None,
) -> None:
    assignment.lms_linked = False
    assignment.save(update_fields=["lms_linked"])
    client.force_login(ta)

    response = client.patch(
        _detail(course, project),
        data=json.dumps({"points_possible": "11.00", "expected_revision": project.revision}),
        content_type="application/json",
    )

    assert response.status_code == 200, response.content
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("11.00")


def test_patch_unlinked_project_max_points_rejects_after_attempt(
    client: Client,
    course: Course,
    assignment: Assignment,
    project: CodeProject,
    instructor: User,
    members: None,
) -> None:
    assignment.lms_linked = False
    assignment.save(update_fields=["lms_linked"])
    _submission(project, instructor)
    client.force_login(instructor)
    project.refresh_from_db()

    response = client.patch(
        _detail(course, project),
        data=json.dumps({"points_possible": "11.00", "expected_revision": project.revision}),
        content_type="application/json",
    )

    assert response.status_code == 400, response.content
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("10.00")
