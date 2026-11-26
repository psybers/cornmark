"""P13-01 manual group edits: CAS revisions, ops, audit, authz, races."""

from decimal import Decimal
from typing import Any

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.grouping import services
from apps.grouping.models import (
    AnswerGroup,
    AnswerGroupEdit,
    AnswerGroupEditAction,
    AnswerGroupMember,
    AnswerGroupRun,
    AnswerRecognition,
    AnswerStatus,
    GroupOrigin,
    RunStatus,
)
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)
from config.exceptions import ConflictError


@pytest.fixture
def connection(db: None) -> LmsConnection:
    owner = User.objects.create_user(email="owner-ge@example.com", password="pw")
    return LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://fake.example.com",
        status=LmsConnection.Status.ACTIVE,
    )


@pytest.fixture
def course(db: None, connection: LmsConnection) -> Course:
    return Course.objects.create(name="Bio 101", lms_connection=connection)


@pytest.fixture
def assignment(db: None, course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-ge1",
        name="Exam 1",
        points_possible=Decimal("10"),
        ingestion_mode="uploaded_scans",
    )


@pytest.fixture
def question(db: None, assignment: Assignment) -> Question:
    return Question.objects.create(
        assignment=assignment, title="Question 1", points=Decimal("5"), position=0
    )


@pytest.fixture
def instructor(db: None, course: Course) -> User:
    user = User.objects.create_user(email="instructor-ge@example.com", password="pw")
    CourseMember.objects.create(course=course, user=user, role=CourseMember.Role.INSTRUCTOR)
    return user


@pytest.fixture
def ta(db: None, course: Course) -> User:
    user = User.objects.create_user(email="ta-ge@example.com", password="pw")
    CourseMember.objects.create(course=course, user=user, role=CourseMember.Role.TA)
    return user


@pytest.fixture
def outsider(db: None, connection: LmsConnection) -> User:
    other = Course.objects.create(name="Other", lms_connection=connection)
    user = User.objects.create_user(email="outsider-ge@example.com", password="pw")
    CourseMember.objects.create(course=other, user=user, role=CourseMember.Role.INSTRUCTOR)
    return user


def _run(assignment: Assignment, question: Question, **kwargs: Any) -> AnswerGroupRun:
    defaults: dict[str, Any] = {
        "assignment": assignment,
        "question": question,
        "status": RunStatus.SUCCEEDED,
        "pins": {"answer_kind": "short_answer"},
        "total_answers": 0,
        "processed_answers": 0,
    }
    defaults.update(kwargs)
    return AnswerGroupRun.objects.create(**defaults)


def _answer(
    run: AnswerGroupRun,
    course: Course,
    connection: LmsConnection,
    tag: str,
    *,
    status: str = AnswerStatus.UNGROUPED,
    comparison_key: str = "",
) -> tuple[SubmissionVersion, AnswerRecognition]:
    st = Student.objects.create(
        connection=connection, provider_user_id=f"u-{tag}", name=f"Student {tag}"
    )
    enrollment = Enrollment.objects.create(course=course, student=st)
    submission = Submission.objects.create(
        assignment=run.assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    version = SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=SubmissionVersion.SourceType.UPLOADED_EXAM,
        provider_submission_id=f"prov-{tag}",
    )
    rec = AnswerRecognition.objects.create(
        run=run,
        submission_version=version,
        question=run.question,
        status=status,
        comparison_key=comparison_key,
        version_checksum="c" * 64,
    )
    return version, rec


def _group(run: AnswerGroupRun, version_ids: list[int], **kwargs: Any) -> AnswerGroup:
    """Build a group with members; returns the group."""
    defaults: dict[str, Any] = {
        "run": run,
        "origin": GroupOrigin.MACHINE,
        "machine_key": "k" + str(AnswerGroup.objects.filter(run=run).count()),
        "position": AnswerGroup.objects.filter(run=run).count(),
    }
    defaults.update(kwargs)
    group = AnswerGroup.objects.create(**defaults)
    for i, vid in enumerate(version_ids):
        rec = AnswerRecognition.objects.get(run=run, submission_version_id=vid)
        AnswerGroupMember.objects.create(
            run=run,
            group=group,
            submission_version_id=vid,
            packet=rec.packet,
            version_checksum=rec.version_checksum,
            origin=defaults["origin"],
            position=i,
        )
        rec.status = AnswerStatus.GROUPED
        rec.save(update_fields=["status"])
    return group


def _groups_url(course: Course, assignment: Assignment, run: AnswerGroupRun) -> str:
    return (
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/answer-group-runs/{run.pk}/groups/"
    )


def _group_url(
    course: Course,
    assignment: Assignment,
    run: AnswerGroupRun,
    group: AnswerGroup,
    suffix: str = "",
) -> str:
    return _groups_url(course, assignment, run) + f"{group.pk}/{suffix}"


def _answers_url(course: Course, assignment: Assignment, run: AnswerGroupRun) -> str:
    return (
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/answer-group-runs/{run.pk}/answers/"
    )


# --- create manual group -------------------------------------------------------


@pytest.mark.django_db
def test_create_manual_group_via_api(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
) -> None:
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "a1")
    v2, _ = _answer(run, course, connection, "a2")
    v3, _ = _answer(run, course, connection, "a3")
    client.force_login(instructor)
    resp = client.post(
        _groups_url(course, assignment, run),
        data={"label": "Same work", "submission_version_ids": [v1.pk, v2.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    groups = resp.json()["results"]
    assert len(groups) == 1
    assert groups[0]["origin"] == "manual"
    assert groups[0]["label"] == "Same work"
    assert {m["submission_version_id"] for m in groups[0]["members"]} == {v1.pk, v2.pk}
    # Statuses flipped to grouped; v3 stays ungrouped.
    assert AnswerRecognition.objects.get(run=run, submission_version=v1).status == "grouped"
    assert AnswerRecognition.objects.get(run=run, submission_version=v3).status == "ungrouped"
    # Audit row written.
    edit = AnswerGroupEdit.objects.get(run=run)
    assert edit.action == AnswerGroupEditAction.CREATE
    assert edit.actor == instructor


@pytest.mark.django_db
def test_create_manual_group_rejects_grouped_and_unknown(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
) -> None:
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "b1")
    _answer(run, course, connection, "b2", status=AnswerStatus.BLANK)
    _group(run, [v1.pk])
    client.force_login(instructor)
    # Already-grouped answer → 409.
    resp = client.post(
        _groups_url(course, assignment, run),
        data={"submission_version_ids": [v1.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 409
    # Unknown version → 404.
    resp = client.post(
        _groups_url(course, assignment, run),
        data={"submission_version_ids": [999999]},
        content_type="application/json",
    )
    assert resp.status_code == 404


@pytest.mark.django_db
def test_create_manual_group_accepts_non_comparable(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
) -> None:
    """Contract §6 reviewer override: a manual group may be seeded from
    non-comparable answers, same as an explicit move."""
    run = _run(assignment, question)
    vb, _ = _answer(run, course, connection, "nb1", status=AnswerStatus.BLANK)
    vu, _ = _answer(run, course, connection, "nb2", status=AnswerStatus.UNREADABLE)
    client.force_login(instructor)
    resp = client.post(
        _groups_url(course, assignment, run),
        data={"label": "Unreadable pair", "submission_version_ids": [vb.pk, vu.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    groups = resp.json()["results"]
    assert len(groups) == 1
    assert {m["submission_version_id"] for m in groups[0]["members"]} == {vb.pk, vu.pk}
    assert AnswerRecognition.objects.get(run=run, submission_version=vb).status == "grouped"
    assert AnswerRecognition.objects.get(run=run, submission_version=vu).status == "grouped"


@pytest.mark.django_db
def test_ta_can_edit_groups(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    ta: User,
    connection: LmsConnection,
) -> None:
    """Contract §6: TAs edit groups like instructors."""
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "t1")
    v2, _ = _answer(run, course, connection, "t2")
    group = _group(run, [v1.pk], origin=GroupOrigin.MANUAL, machine_key="")
    client.force_login(ta)
    resp = client.post(
        _groups_url(course, assignment, run),
        data={"submission_version_ids": [v2.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 201
    resp = client.patch(
        _group_url(course, assignment, run, group),
        data={"expected_revision": group.revision, "label": "TA label"},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content


# --- label / finalize ----------------------------------------------------------


@pytest.mark.django_db
def test_patch_label_and_finalize_cas(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
) -> None:
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "l1")
    v2, _ = _answer(run, course, connection, "l2")
    group = _group(run, [v1.pk, v2.pk])
    assert group.origin == GroupOrigin.MACHINE
    client.force_login(instructor)
    url = _group_url(course, assignment, run, group)

    # Stale revision → 409.
    resp = client.patch(
        url,
        data={"expected_revision": 999, "label": "x"},
        content_type="application/json",
    )
    assert resp.status_code == 409

    # Label edit → origin becomes manual, machine_key kept for lineage.
    resp = client.patch(
        url,
        data={"expected_revision": group.revision, "label": "Reviewed"},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    group.refresh_from_db()
    assert group.label == "Reviewed"
    assert group.origin == GroupOrigin.MANUAL
    assert group.machine_key != ""
    rev = group.revision

    # Finalize-only keeps origin and sets finalized.
    resp = client.patch(
        url,
        data={"expected_revision": rev, "finalized": True},
        content_type="application/json",
    )
    assert resp.status_code == 200
    group.refresh_from_db()
    assert group.finalized is True

    # Empty patch → 400.
    resp = client.patch(
        url, data={"expected_revision": group.revision}, content_type="application/json"
    )
    assert resp.status_code == 400


# --- merge ---------------------------------------------------------------------


@pytest.mark.django_db
def test_merge_groups(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
) -> None:
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "m1")
    v2, _ = _answer(run, course, connection, "m2")
    v3, _ = _answer(run, course, connection, "m3")
    v4, _ = _answer(run, course, connection, "m4")
    g1 = _group(run, [v1.pk, v2.pk])
    g2 = _group(run, [v3.pk, v4.pk], origin=GroupOrigin.MANUAL, machine_key="")
    client.force_login(instructor)
    merge_url = _groups_url(course, assignment, run) + "merge/"

    # Missing revision for one group → 409.
    resp = client.post(
        merge_url,
        data={
            "group_ids": [g1.pk, g2.pk],
            "expected_revisions": {str(g1.pk): g1.revision},
        },
        content_type="application/json",
    )
    assert resp.status_code == 409

    resp = client.post(
        merge_url,
        data={
            "group_ids": [g1.pk, g2.pk],
            "expected_revisions": {str(g1.pk): g1.revision, str(g2.pk): g2.revision},
            "label": "Merged",
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    groups = resp.json()["results"]
    assert len(groups) == 1
    survivor = groups[0]
    assert survivor["origin"] == "manual"
    assert survivor["machine_key"] == ""
    assert survivor["label"] == "Merged"
    assert {m["submission_version_id"] for m in survivor["members"]} == {
        v1.pk,
        v2.pk,
        v3.pk,
        v4.pk,
    }
    assert survivor["id"] in (g1.pk, g2.pk)
    assert not AnswerGroup.objects.filter(pk__in=[g1.pk, g2.pk]).exclude(pk=survivor["id"]).exists()
    edit = AnswerGroupEdit.objects.get(run=run, action=AnswerGroupEditAction.MERGE)
    assert set(edit.group_ids) == {g1.pk, g2.pk}


# --- split ---------------------------------------------------------------------


@pytest.mark.django_db
def test_split_group(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
) -> None:
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "s1")
    v2, _ = _answer(run, course, connection, "s2")
    v3, _ = _answer(run, course, connection, "s3")
    group = _group(run, [v1.pk, v2.pk, v3.pk])
    client.force_login(instructor)
    url = _group_url(course, assignment, run, group, "split/")

    # Member not in group → 400.
    other, _ = _answer(run, course, connection, "s4")
    resp = client.post(
        url,
        data={"expected_revision": group.revision, "submission_version_ids": [other.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 400

    resp = client.post(
        url,
        data={
            "expected_revision": group.revision,
            "submission_version_ids": [v2.pk, v3.pk],
            "label": "Split off",
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    groups = {g["id"]: g for g in resp.json()["results"]}
    assert len(groups) == 2
    source = groups[group.pk]
    new_group = next(g for gid, g in groups.items() if gid != group.pk)
    assert {m["submission_version_id"] for m in source["members"]} == {v1.pk}
    assert {m["submission_version_id"] for m in new_group["members"]} == {v2.pk, v3.pk}
    assert new_group["origin"] == "manual"
    assert source["origin"] == "manual"
    assert source["machine_key"] == ""


@pytest.mark.django_db
def test_split_all_members_deletes_source(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
) -> None:
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "sa1")
    group = _group(run, [v1.pk])
    client.force_login(instructor)
    resp = client.post(
        _group_url(course, assignment, run, group, "split/"),
        data={"expected_revision": group.revision, "submission_version_ids": [v1.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    results = resp.json()["results"]
    assert len(results) == 1
    assert results[0]["id"] != group.pk
    assert not AnswerGroup.objects.filter(pk=group.pk).exists()


# --- move ----------------------------------------------------------------------


@pytest.mark.django_db
def test_move_answer_between_groups_and_ungrouped(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
) -> None:
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "mv1")
    v2, _ = _answer(run, course, connection, "mv2")
    v3, _ = _answer(run, course, connection, "mv3")
    g1 = _group(run, [v1.pk, v2.pk])
    g2 = _group(run, [v3.pk], origin=GroupOrigin.MANUAL, machine_key="")
    client.force_login(instructor)
    move_url = _answers_url(course, assignment, run) + "move/"

    # Move v1 from g1 into g2 — both revisions required.
    resp = client.post(
        move_url,
        data={
            "submission_version_id": v1.pk,
            "target_group_id": g2.pk,
            "expected_revisions": {str(g1.pk): g1.revision},
        },
        content_type="application/json",
    )
    assert resp.status_code == 409  # target revision missing

    resp = client.post(
        move_url,
        data={
            "submission_version_id": v1.pk,
            "target_group_id": g2.pk,
            "expected_revisions": {str(g1.pk): g1.revision, str(g2.pk): g2.revision},
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    g1.refresh_from_db()
    g2.refresh_from_db()
    assert g1.origin == GroupOrigin.MANUAL and g1.machine_key == ""
    assert g2.origin == GroupOrigin.MANUAL
    assert set(g1.members.values_list("submission_version_id", flat=True)) == {v2.pk}
    assert set(g2.members.values_list("submission_version_id", flat=True)) == {v3.pk, v1.pk}

    # Move v2 out to ungrouped.
    resp = client.post(
        move_url,
        data={
            "submission_version_id": v2.pk,
            "target_group_id": None,
            "expected_revisions": {str(g1.pk): g1.revision},
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    assert AnswerRecognition.objects.get(run=run, submission_version=v2).status == "ungrouped"
    # g1 emptied → deleted.
    assert not AnswerGroup.objects.filter(pk=g1.pk).exists()


@pytest.mark.django_db
def test_move_ungrouped_into_group(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
) -> None:
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "mu1")
    v2, _ = _answer(run, course, connection, "mu2")
    group = _group(run, [v1.pk], origin=GroupOrigin.MANUAL, machine_key="")
    client.force_login(instructor)
    move_url = _answers_url(course, assignment, run) + "move/"
    resp = client.post(
        move_url,
        data={
            "submission_version_id": v2.pk,
            "target_group_id": group.pk,
            "expected_revisions": {str(group.pk): group.revision},
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    assert set(group.members.values_list("submission_version_id", flat=True)) == {v1.pk, v2.pk}
    assert AnswerRecognition.objects.get(run=run, submission_version=v2).status == "grouped"


@pytest.mark.django_db
def test_move_answers_bulk_between_groups(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
) -> None:
    """``submission_version_ids`` moves a selected set in one call:
    members leave the source, join the target, statuses resync, and a
    single MOVE audit entry records the batch."""
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "b1")
    v2, _ = _answer(run, course, connection, "b2")
    v3, _ = _answer(run, course, connection, "b3")
    v4, _ = _answer(run, course, connection, "b4")
    g1 = _group(run, [v1.pk, v2.pk, v3.pk])
    g2 = _group(run, [v4.pk], origin=GroupOrigin.MANUAL, machine_key="")
    client.force_login(instructor)
    move_url = _answers_url(course, assignment, run) + "move/"

    # Missing target revision → 409, nothing moves.
    resp = client.post(
        move_url,
        data={
            "submission_version_ids": [v1.pk, v2.pk],
            "target_group_id": g2.pk,
            "expected_revisions": {str(g1.pk): g1.revision},
        },
        content_type="application/json",
    )
    assert resp.status_code == 409

    resp = client.post(
        move_url,
        data={
            "submission_version_ids": [v1.pk, v2.pk],
            "target_group_id": g2.pk,
            "expected_revisions": {str(g1.pk): g1.revision, str(g2.pk): g2.revision},
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    g1.refresh_from_db()
    g2.refresh_from_db()
    assert set(g1.members.values_list("submission_version_id", flat=True)) == {v3.pk}
    assert set(g2.members.values_list("submission_version_id", flat=True)) == {
        v4.pk,
        v1.pk,
        v2.pk,
    }
    assert AnswerRecognition.objects.get(run=run, submission_version=v1).status == "grouped"
    edit = AnswerGroupEdit.objects.filter(run=run, action=AnswerGroupEditAction.MOVE).latest("id")
    assert edit.detail["submission_version_ids"] == [v1.pk, v2.pk]
    assert edit.detail["target_group_id"] == g2.pk

    # Bulk move back to ungrouped empties nothing here but ungroups both.
    g2.refresh_from_db()
    resp = client.post(
        move_url,
        data={
            "submission_version_ids": [v1.pk, v2.pk],
            "target_group_id": None,
            "expected_revisions": {str(g2.pk): g2.revision},
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    assert AnswerRecognition.objects.get(run=run, submission_version=v1).status == "ungrouped"
    assert AnswerRecognition.objects.get(run=run, submission_version=v2).status == "ungrouped"


@pytest.mark.django_db
def test_move_non_comparable_answer_into_group(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
) -> None:
    """A reviewer may override the machine: unreadable/failed answers can
    be moved into a group explicitly, then moved back out."""
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "nc1")
    v2, rec2 = _answer(run, course, connection, "nc2", status=AnswerStatus.UNREADABLE)
    rec2.detail = "no_option_marked"
    rec2.save(update_fields=["detail"])
    group = _group(run, [v1.pk], origin=GroupOrigin.MANUAL, machine_key="")
    client.force_login(instructor)
    move_url = _answers_url(course, assignment, run) + "move/"

    resp = client.post(
        move_url,
        data={
            "submission_version_id": v2.pk,
            "target_group_id": group.pk,
            "expected_revisions": {str(group.pk): group.revision},
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    assert set(group.members.values_list("submission_version_id", flat=True)) == {
        v1.pk,
        v2.pk,
    }
    assert AnswerRecognition.objects.get(run=run, submission_version=v2).status == "grouped"

    # Moving back out returns it to ungrouped (original outcome detail
    # is retained on the recognition row).
    group.refresh_from_db()
    resp = client.post(
        move_url,
        data={
            "submission_version_id": v2.pk,
            "target_group_id": None,
            "expected_revisions": {str(group.pk): group.revision},
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    rec = AnswerRecognition.objects.get(run=run, submission_version=v2)
    assert rec.status == "ungrouped"
    assert rec.detail == "no_option_marked"


# --- delete ---------------------------------------------------------------------


@pytest.mark.django_db
def test_delete_group_returns_members_to_ungrouped(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
) -> None:
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "d1")
    v2, _ = _answer(run, course, connection, "d2")
    v3, _ = _answer(run, course, connection, "d3")
    v4, _ = _answer(run, course, connection, "d4")
    group = _group(run, [v1.pk, v2.pk], finalized=True)
    other = _group(run, [v3.pk, v4.pk], origin=GroupOrigin.MANUAL, machine_key="")
    client.force_login(instructor)

    resp = client.delete(
        _group_url(course, assignment, run, group),
        data={"expected_revision": group.revision},
        content_type="application/json",
    )

    assert resp.status_code == 200, resp.content
    results = resp.json()["results"]
    assert [g["id"] for g in results] == [other.pk]
    assert not AnswerGroup.objects.filter(pk=group.pk).exists()
    assert not AnswerGroupMember.objects.filter(run=run, group=group).exists()
    for vid in (v1.pk, v2.pk):
        rec = AnswerRecognition.objects.get(run=run, submission_version_id=vid)
        assert rec.status == AnswerStatus.UNGROUPED
    assert AnswerRecognition.objects.get(run=run, submission_version_id=v3).status == (
        AnswerStatus.GROUPED
    )

    answers = client.get(_answers_url(course, assignment, run)).json()["results"]
    by_version = {a["submission_version_id"]: a for a in answers}
    assert by_version[v1.pk]["status"] == "ungrouped"
    assert by_version[v1.pk]["group_id"] is None
    assert by_version[v2.pk]["status"] == "ungrouped"
    assert by_version[v2.pk]["group_id"] is None
    assert by_version[v3.pk]["group_id"] == other.pk

    edit = AnswerGroupEdit.objects.get(run=run, action=AnswerGroupEditAction.DELETE)
    assert edit.actor == instructor
    assert edit.group_ids == [group.pk]
    assert edit.before[str(group.pk)]["members"] == sorted([v1.pk, v2.pk])
    assert edit.after[str(group.pk)] == {"id": group.pk, "deleted": True}


@pytest.mark.django_db
def test_delete_group_requires_current_revision(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
) -> None:
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "dr1")
    v2, _ = _answer(run, course, connection, "dr2")
    group = _group(run, [v1.pk, v2.pk])
    client.force_login(instructor)

    resp = client.delete(
        _group_url(course, assignment, run, group),
        data={"expected_revision": group.revision + 1},
        content_type="application/json",
    )

    assert resp.status_code == 409
    group.refresh_from_db()
    assert AnswerGroup.objects.filter(pk=group.pk).exists()
    assert AnswerGroupMember.objects.filter(group=group).count() == 2
    assert AnswerRecognition.objects.get(run=run, submission_version_id=v1).status == (
        AnswerStatus.GROUPED
    )
    assert not AnswerGroupEdit.objects.filter(run=run).exists()


# --- machine-recompute preservation ---------------------------------------------


@pytest.mark.django_db
def test_manual_edits_survive_recompute(
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
    course: Course,
) -> None:
    """_recompute_machine_groups must not destroy human-reviewed groups."""
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "r1", comparison_key="math:1/2")
    v2, _ = _answer(run, course, connection, "r2", comparison_key="math:1/2")
    v3, _ = _answer(run, course, connection, "r3", comparison_key="math:1/2")
    # Simulate the machine pass grouping all three, then a human split.
    machine = _group(run, [v1.pk, v2.pk, v3.pk])
    services.split_group(
        run=run,
        group_id=machine.pk,
        actor=instructor,
        expected_revision=machine.revision,
        member_version_ids=[v3.pk],
        label="Odd one",
    )
    services._recompute_machine_groups(run)
    groups = list(AnswerGroup.objects.filter(run=run).order_by("position"))
    assert len(groups) == 2
    member_sets = [set(g.members.values_list("submission_version_id", flat=True)) for g in groups]
    assert {v1.pk, v2.pk} in member_sets
    assert {v3.pk} in member_sets
    # The ungrouped comparison key did NOT re-form a machine group around v3.
    assert all(g.origin == GroupOrigin.MANUAL for g in groups)


@pytest.mark.django_db
def test_unfinalized_machine_group_replaced_on_recompute(
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
    course: Course,
) -> None:
    """Untouched machine proposals still repartition (baseline behavior)."""
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "u1", comparison_key="math:1/2")
    v2, _ = _answer(run, course, connection, "u2", comparison_key="math:1/2")
    _group(run, [v1.pk, v2.pk])
    # Wipe memberships to simulate fresh state, then recompute.
    AnswerGroupMember.objects.filter(run=run).delete()
    AnswerRecognition.objects.filter(run=run).update(status=AnswerStatus.UNGROUPED)
    services._recompute_machine_groups(run)
    groups = list(AnswerGroup.objects.filter(run=run))
    assert len(groups) == 1
    assert groups[0].origin == GroupOrigin.MACHINE
    assert groups[0].machine_key == "math:1/2"


# --- active-run guard -----------------------------------------------------------


@pytest.mark.django_db
def test_group_edits_rejected_while_run_is_active(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
) -> None:
    """Queued/running runs reject every mutation with 409.

    Mid-run edits would be silently repartitioned by the next
    ``_recompute_machine_groups`` pass (reviewed moves re-proposed,
    retained ``machine_key`` lineage colliding with the per-run unique
    constraint), so edits wait for a terminal run state.
    """
    run = _run(assignment, question, status=RunStatus.RUNNING)
    v1, _ = _answer(run, course, connection, "act1")
    v2, _ = _answer(run, course, connection, "act2")
    v3, _ = _answer(run, course, connection, "act3")
    g1 = _group(run, [v1.pk])
    g2 = _group(run, [v2.pk])
    client.force_login(instructor)

    resp = client.post(
        _groups_url(course, assignment, run),
        data={"submission_version_ids": [v3.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 409
    resp = client.patch(
        _group_url(course, assignment, run, g1),
        data={"expected_revision": g1.revision, "label": "x"},
        content_type="application/json",
    )
    assert resp.status_code == 409
    resp = client.post(
        _groups_url(course, assignment, run) + "merge/",
        data={
            "group_ids": [g1.pk, g2.pk],
            "expected_revisions": {str(g1.pk): g1.revision, str(g2.pk): g2.revision},
        },
        content_type="application/json",
    )
    assert resp.status_code == 409
    resp = client.post(
        _group_url(course, assignment, run, g1, "split/"),
        data={"expected_revision": g1.revision, "submission_version_ids": [v1.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 409
    resp = client.post(
        _answers_url(course, assignment, run) + "move/",
        data={
            "submission_version_id": v1.pk,
            "target_group_id": None,
            "expected_revisions": {str(g1.pk): g1.revision},
        },
        content_type="application/json",
    )
    assert resp.status_code == 409
    resp = client.delete(
        _group_url(course, assignment, run, g1),
        data={"expected_revision": g1.revision},
        content_type="application/json",
    )
    assert resp.status_code == 409
    # Nothing was written: no audit rows, groups untouched.
    assert not AnswerGroupEdit.objects.filter(run=run).exists()
    assert AnswerGroup.objects.filter(run=run).count() == 2

    # Service layer agrees (defense in depth for non-API callers).
    with pytest.raises(ConflictError):
        services.create_manual_group(run=run, actor=instructor, submission_version_ids=[v3.pk])


@pytest.mark.django_db
def test_recompute_skips_keys_held_by_reviewed_groups(
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
    course: Course,
) -> None:
    """A retained ``machine_key`` must not collide on recompute.

    Label edits keep ``machine_key`` for lineage; if later comparable
    answers share that key, recompute must leave them ``ungrouped``
    rather than violate ``unique_machine_group_key_per_run``.
    """
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "hk1", comparison_key="math:1/2")
    v2, _ = _answer(run, course, connection, "hk2", comparison_key="math:1/2")
    v3, _ = _answer(run, course, connection, "hk3", comparison_key="math:1/2")
    v4, _ = _answer(run, course, connection, "hk4", comparison_key="math:1/2")
    group = _group(run, [v1.pk, v2.pk], machine_key="math:1/2")
    # Late-processed identical answers arrive ungrouped (v3, v4).
    services.update_group(
        run=run,
        group_id=group.pk,
        actor=instructor,
        expected_revision=group.revision,
        label="Reviewed",
    )
    services._recompute_machine_groups(run)
    assert AnswerGroup.objects.filter(run=run).count() == 1
    for vid in (v3.pk, v4.pk):
        assert (
            AnswerRecognition.objects.get(run=run, submission_version_id=vid).status
            == AnswerStatus.UNGROUPED
        )


# --- audit ---------------------------------------------------------------------


@pytest.mark.django_db
def test_edits_write_audit_rows(
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
    course: Course,
) -> None:
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "au1")
    v2, _ = _answer(run, course, connection, "au2")
    services.create_manual_group(
        run=run, actor=instructor, submission_version_ids=[v1.pk, v2.pk], label="G"
    )
    group = AnswerGroup.objects.get(run=run)
    services.update_group(
        run=run,
        group_id=group.pk,
        actor=instructor,
        expected_revision=group.revision,
        finalized=True,
    )
    edits = list(AnswerGroupEdit.objects.filter(run=run).order_by("id"))
    assert [e.action for e in edits] == [
        AnswerGroupEditAction.CREATE,
        AnswerGroupEditAction.FINALIZE,
    ]
    assert edits[0].before == {}
    assert edits[0].after[str(group.pk)]["members"] == sorted([v1.pk, v2.pk])
    assert edits[1].before[str(group.pk)]["finalized"] is False
    assert edits[1].after[str(group.pk)]["finalized"] is True


# --- authz ---------------------------------------------------------------------


@pytest.mark.django_db
def test_group_edit_endpoints_authz(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    outsider: User,
    connection: LmsConnection,
) -> None:
    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "x1")
    group = _group(run, [v1.pk], origin=GroupOrigin.MANUAL, machine_key="")
    urls = [
        (_groups_url(course, assignment, run), "post"),
        (_group_url(course, assignment, run, group), "patch"),
        (_group_url(course, assignment, run, group), "delete"),
        (_groups_url(course, assignment, run) + "merge/", "post"),
        (_group_url(course, assignment, run, group, "split/"), "post"),
        (_answers_url(course, assignment, run) + "move/", "post"),
    ]
    client.force_login(outsider)
    for url, method in urls:
        response = getattr(client, method)(url, data={}, content_type="application/json")
        assert response.status_code in (400, 403, 404), (method, url, response.status_code)
    client.logout()
    for url, method in urls:
        response = getattr(client, method)(url)
        assert response.status_code == 401, (method, url, response.status_code)


# --- concurrency ---------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_concurrent_label_edit_yields_one_conflict(
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
    course: Course,
) -> None:
    """Two editors with the same expected_revision: one wins, one 409s.

    Real PostgreSQL, independent connections — the run row lock
    serializes the edits and the loser's stale revision conflicts.
    """
    import threading

    from django.db import connection as db_connection

    run = _run(assignment, question)
    v1, _ = _answer(run, course, connection, "cc1")
    group = _group(run, [v1.pk], origin=GroupOrigin.MANUAL, machine_key="")
    revision = group.revision
    barrier = threading.Barrier(2)
    results: list[BaseException | None] = [None, None]

    def worker(index: int, label: str) -> None:
        try:
            barrier.wait(timeout=10)
            services.update_group(
                run=run,
                group_id=group.pk,
                actor=instructor,
                expected_revision=revision,
                label=label,
            )
        except BaseException as exc:  # collect for assertion
            results[index] = exc
        finally:
            db_connection.close()

    threads = [
        threading.Thread(target=worker, args=(0, "first")),
        threading.Thread(target=worker, args=(1, "second")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    from config.exceptions import ConflictError

    outcomes = [r for r in results]
    conflicts = [r for r in outcomes if isinstance(r, ConflictError)]
    successes = [r for r in outcomes if r is None]
    assert len(successes) == 1
    assert len(conflicts) == 1
    group.refresh_from_db()
    assert group.label in ("first", "second")
    assert AnswerGroupEdit.objects.filter(run=run).count() == 1
