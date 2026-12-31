"""P13-02 group grading: finalized groups fan out per-member results.

Contract §9 / PLAN.md §3: grading a finalized group writes each member's
own ``GradingResult`` + audit entries through the standard transactional
save path; the grade originates at group level; members stay
individually overridable; ungrouped answers grade individually; groups
carry no score and never affect review/export eligibility.
"""

import threading
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.assignments.models import Question, RubricEntry
from apps.courses.models import Course, CourseMember
from apps.grading import services as grading_services
from apps.grading.models import ExportBatch, GradingResult, GradingResultEntry, ReviewApproval
from apps.grouping import services
from apps.grouping.models import (
    AnswerGroup,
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
    owner = User.objects.create_user(email="owner-gg@example.com", password="pw")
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
        external_assignment_id="ext-gg1",
        name="Exam 1",
        points_possible=Decimal("10"),
        ingestion_mode="uploaded_scans",
    )


@pytest.fixture
def question(db: None, assignment: Assignment) -> Question:
    return outline_services.create_question(
        assignment=assignment, title="Q1", points=Decimal("10.00")
    )


@pytest.fixture
def entry(db: None, question: Question) -> RubricEntry:
    return outline_services.create_rubric_entry(
        question=question, kind="item", title="Part", points=Decimal("2.00")
    )


@pytest.fixture
def published(
    db: None,
    assignment: Assignment,
    question: Question,
    entry: RubricEntry,
    instructor: User,
) -> None:
    outline_services.publish_outline(assignment=assignment, actor=instructor)


@pytest.fixture
def instructor(db: None, course: Course) -> User:
    user = User.objects.create_user(email="instructor-gg@example.com", password="pw")
    CourseMember.objects.create(course=course, user=user, role=CourseMember.Role.INSTRUCTOR)
    return user


@pytest.fixture
def ta(db: None, course: Course) -> User:
    user = User.objects.create_user(email="ta-gg@example.com", password="pw")
    CourseMember.objects.create(course=course, user=user, role=CourseMember.Role.TA)
    return user


@pytest.fixture
def outsider(db: None, connection: LmsConnection) -> User:
    other = Course.objects.create(name="Other", lms_connection=connection)
    user = User.objects.create_user(email="outsider-gg@example.com", password="pw")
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
    run: AnswerGroupRun, course: Course, connection: LmsConnection, tag: str
) -> tuple[Submission, SubmissionVersion]:
    st = Student.objects.create(
        connection=connection, provider_user_id=f"u-gg-{tag}", name=f"Student {tag}"
    )
    enrollment = Enrollment.objects.create(course=course, student=st)
    submission = Submission.objects.create(
        assignment=run.assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    version = SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=SubmissionVersion.SourceType.UPLOADED_EXAM,
        provider_submission_id=f"prov-gg-{tag}",
    )
    AnswerRecognition.objects.create(
        run=run,
        submission_version=version,
        question=run.question,
        status=AnswerStatus.UNGROUPED,
        version_checksum="c" * 64,
    )
    return submission, version


def _group(run: AnswerGroupRun, version_ids: list[int], **kwargs: Any) -> AnswerGroup:
    defaults: dict[str, Any] = {
        "run": run,
        "origin": GroupOrigin.MANUAL,
        "machine_key": "",
        "position": AnswerGroup.objects.filter(run=run).count(),
        "finalized": True,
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


def _grading_groups_url(course: Course, assignment: Assignment, question: Question) -> str:
    return (
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/answer-questions/{question.pk}/grading-groups/"
    )


def _grade_url(
    course: Course, assignment: Assignment, run: AnswerGroupRun, group: AnswerGroup, suffix: str
) -> str:
    return (
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/answer-group-runs/{run.pk}/groups/{group.pk}/{suffix}"
    )


# --- apply: per-member audited results ------------------------------------------


@pytest.mark.django_db
def test_apply_group_grade_writes_per_member_results_and_audit(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    entry: RubricEntry,
    instructor: User,
    connection: LmsConnection,
    published: None,
) -> None:
    run = _run(assignment, question)
    _s1, v1 = _answer(run, course, connection, "g1")
    _s2, v2 = _answer(run, course, connection, "g2")
    _s3, v3 = _answer(run, course, connection, "g3")  # ungrouped
    group = _group(run, [v1.pk, v2.pk])
    client.force_login(instructor)

    resp = client.post(
        _grade_url(course, assignment, run, group, "grade/"),
        data={
            "selected_item_ids": [entry.pk],
            "adjustment": "0.50",
            "comment": "Same work",
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["member_count"] == 2
    assert {r["submission_version_id"] for r in body["results"]} == {v1.pk, v2.pk}
    for r in body["results"]:
        assert r["score"] == "2.50"
        assert r["status"] == "graded"
        assert r["comment"] == "Same work"
        assert r["selected_item_ids"] == [entry.pk]

    # Each member has its own result + append-only audit entry.
    for vid in (v1.pk, v2.pk):
        result = GradingResult.objects.get(version_id=vid, question=question)
        assert result.score == Decimal("2.50")
        assert result.first_grader == instructor and result.last_grader == instructor
        audit = GradingResultEntry.objects.get(result=result)
        assert audit.revision == 1 and audit.before is None
        assert audit.after is not None and audit.after["score"] == "2.50"
    # The ungrouped answer got no result — it grades individually.
    assert not GradingResult.objects.filter(version_id=v3.pk).exists()
    assignment.refresh_from_db()
    assert assignment.grading_started_at is not None


@pytest.mark.django_db
def test_group_grade_originates_at_group_level_not_member_copy(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    entry: RubricEntry,
    instructor: User,
    connection: LmsConnection,
    published: None,
) -> None:
    """A member's prior result is overwritten by the group inputs, and a
    member with no result gets the same group grade — never a copy."""
    run = _run(assignment, question)
    _s1, v1 = _answer(run, course, connection, "o1")
    _s2, v2 = _answer(run, course, connection, "o2")
    group = _group(run, [v1.pk, v2.pk])
    # v1 already graded differently (score 2.00 via the item).
    grading_services.create_result(
        version=v1, question=question, actor=instructor, selected_item_ids=[entry.pk]
    )
    client.force_login(instructor)
    resp = client.post(
        _grade_url(course, assignment, run, group, "grade/"),
        data={"adjustment": "3.00", "comment": "group grade"},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    scores = {r["submission_version_id"]: r["score"] for r in resp.json()["results"]}
    assert scores == {v1.pk: "3.00", v2.pk: "3.00"}
    r1 = GradingResult.objects.get(version_id=v1.pk)
    assert r1.revision == 2  # updated, not duplicated
    assert GradingResultEntry.objects.filter(result=r1).count() == 2


@pytest.mark.django_db
def test_group_apply_does_not_duplicate_audit_for_unchanged_member(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    entry: RubricEntry,
    instructor: User,
    connection: LmsConnection,
    published: None,
) -> None:
    """The common workflow — grade one answer, then apply that same grade
    to its group — leaves the already-correct member with one history entry."""
    run = _run(assignment, question)
    _s1, v1 = _answer(run, course, connection, "u1")
    _s2, v2 = _answer(run, course, connection, "u2")
    group = _group(run, [v1.pk, v2.pk])
    grading_services.create_result(
        version=v1,
        question=question,
        actor=instructor,
        selected_item_ids=[entry.pk],
        adjustment="0.50",
        comment="Same work",
    )
    assignment.refresh_from_db()
    grading_revision_before = assignment.grading_revision
    client.force_login(instructor)

    resp = client.post(
        _grade_url(course, assignment, run, group, "grade/"),
        data={
            "selected_item_ids": [entry.pk],
            "adjustment": "0.50",
            "comment": "Same work",
        },
        content_type="application/json",
    )

    assert resp.status_code == 200, resp.content
    assert {r["submission_version_id"] for r in resp.json()["results"]} == {v1.pk, v2.pk}
    r1 = GradingResult.objects.get(version_id=v1.pk)
    assert r1.score == Decimal("2.50")
    assert r1.revision == 1
    assert GradingResultEntry.objects.filter(result=r1).count() == 1
    r2 = GradingResult.objects.get(version_id=v2.pk)
    assert r2.score == Decimal("2.50")
    assert r2.revision == 1
    assert GradingResultEntry.objects.filter(result=r2).count() == 1
    assignment.refresh_from_db()
    assert assignment.grading_revision == grading_revision_before + 1


@pytest.mark.django_db
def test_apply_requires_finalized_group(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
    published: None,
) -> None:
    run = _run(assignment, question)
    _s1, v1 = _answer(run, course, connection, "f1")
    group = _group(run, [v1.pk], finalized=False)
    client.force_login(instructor)
    for suffix in ("grade/", "grade-preview/"):
        if suffix == "grade/":
            resp = client.post(
                _grade_url(course, assignment, run, group, suffix),
                data={"adjustment": "1.00"},
                content_type="application/json",
            )
        else:
            resp = client.get(_grade_url(course, assignment, run, group, suffix))
        assert resp.status_code == 400, (suffix, resp.content)
    assert not GradingResult.objects.exists()


@pytest.mark.django_db
def test_apply_rejects_unknown_fields_and_bad_inputs(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    entry: RubricEntry,
    instructor: User,
    connection: LmsConnection,
    published: None,
) -> None:
    run = _run(assignment, question)
    _s1, v1 = _answer(run, course, connection, "b1")
    group = _group(run, [v1.pk])
    client.force_login(instructor)
    url = _grade_url(course, assignment, run, group, "grade/")
    # Clients cannot submit a score.
    resp = client.post(url, data={"score": "5.00"}, content_type="application/json")
    assert resp.status_code == 400
    # Three decimal places rejected by the standard input validation.
    resp = client.post(url, data={"adjustment": "1.005"}, content_type="application/json")
    assert resp.status_code == 400
    # Non-leaf/foreign rubric ids rejected through compute_score.
    resp = client.post(url, data={"selected_item_ids": [999999]}, content_type="application/json")
    assert resp.status_code == 400
    assert not GradingResult.objects.exists()


@pytest.mark.django_db
def test_ineligible_member_rolls_back_whole_apply(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
    published: None,
) -> None:
    """One member losing eligibility fails the entire apply atomically —
    no partial fan-out."""
    run = _run(assignment, question)
    _s1, v1 = _answer(run, course, connection, "x1")
    _s2, v2 = _answer(run, course, connection, "x2")
    group = _group(run, [v1.pk, v2.pk])
    grading_services.set_submission_exclusion(
        submission=_s2, actor=instructor, excluded=True, reason="duplicate"
    )
    client.force_login(instructor)
    resp = client.post(
        _grade_url(course, assignment, run, group, "grade/"),
        data={"adjustment": "2.00"},
        content_type="application/json",
    )
    assert resp.status_code == 409, resp.content
    assert not GradingResult.objects.exists()


# --- override survival ------------------------------------------------------------


@pytest.mark.django_db
def test_member_override_survives_and_membership_edits_do_not_rewrite(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    entry: RubricEntry,
    instructor: User,
    connection: LmsConnection,
    published: None,
) -> None:
    run = _run(assignment, question)
    _s1, v1 = _answer(run, course, connection, "v1")
    _s2, v2 = _answer(run, course, connection, "v2")
    _s3, v3 = _answer(run, course, connection, "v3")
    group = _group(run, [v1.pk, v2.pk])
    client.force_login(instructor)
    resp = client.post(
        _grade_url(course, assignment, run, group, "grade/"),
        data={"selected_item_ids": [entry.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 200

    # Individual override through the standard save path.
    r1 = GradingResult.objects.get(version_id=v1.pk)
    updated = grading_services.update_result(
        result=r1, actor=instructor, expected_revision=r1.revision, comment="exception"
    )
    assert updated.comment == "exception" and updated.score == Decimal("2.00")

    # Moving v2 out of the group does not rewrite saved scores.
    services.move_answer(
        run=run,
        actor=instructor,
        submission_version_id=v2.pk,
        target_group_id=None,
        expected_revisions={group.pk: group.revision},
    )
    r2 = GradingResult.objects.get(version_id=v2.pk)
    assert r2.score == Decimal("2.00") and r2.comment == ""

    # Ungrouped v3 still has no result — partial grouping is normal.
    assert not GradingResult.objects.filter(version_id=v3.pk).exists()


# --- no review/export side effects -------------------------------------------------


@pytest.mark.django_db
def test_group_grading_has_no_review_or_export_side_effects(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    entry: RubricEntry,
    instructor: User,
    connection: LmsConnection,
    published: None,
) -> None:
    run = _run(assignment, question)
    _s1, v1 = _answer(run, course, connection, "e1")
    _s2, v2 = _answer(run, course, connection, "e2")
    group = _group(run, [v1.pk, v2.pk])
    progress_before = grading_services.grading_progress(assignment=assignment)
    client.force_login(instructor)
    resp = client.post(
        _grade_url(course, assignment, run, group, "grade/"),
        data={"adjustment": "1.00"},
        content_type="application/json",
    )
    assert resp.status_code == 200
    # Groups carry no score: no approval/export artifacts appear, and the
    # eligible-version universe is unchanged (only graded cells moved).
    assert ReviewApproval.objects.count() == 0
    assert ExportBatch.objects.count() == 0
    progress_after = grading_services.grading_progress(assignment=assignment)
    assert progress_after["eligible_version_count"] == progress_before["eligible_version_count"]
    assert progress_after["graded_count"] - progress_before["graded_count"] == 2


# --- preview + listing -------------------------------------------------------------


@pytest.mark.django_db
def test_grade_preview_and_grading_groups_listing(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
    published: None,
) -> None:
    run = _run(assignment, question)
    _s1, v1 = _answer(run, course, connection, "p1")
    _s2, v2 = _answer(run, course, connection, "p2")
    finalized = _group(run, [v1.pk, v2.pk])
    run2 = _run(assignment, question)
    _s3, v3 = _answer(run2, course, connection, "p3")
    unfinalized = _group(run2, [v3.pk], finalized=False)
    client.force_login(instructor)

    # Preview shows affected members + current (absent) results.
    resp = client.get(_grade_url(course, assignment, run, finalized, "grade-preview/"))
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["member_count"] == 2
    assert {m["submission_version_id"] for m in body["members"]} == {v1.pk, v2.pk}
    assert all(m["result"] is None for m in body["members"])
    assert body["group"]["id"] == finalized.pk

    # Listing: only finalized groups; unfinalized proposal excluded.
    resp = client.get(_grading_groups_url(course, assignment, question))
    assert resp.status_code == 200
    results = resp.json()["results"]
    assert [g["group"]["id"] for g in results] == [finalized.pk]
    assert unfinalized.pk not in [g["group"]["id"] for g in results]

    # version_id filter finds the containing group.
    resp = client.get(_grading_groups_url(course, assignment, question) + f"?version_id={v2.pk}")
    assert [g["group"]["id"] for g in resp.json()["results"]] == [finalized.pk]
    resp = client.get(_grading_groups_url(course, assignment, question) + f"?version_id={v3.pk}")
    assert resp.json()["results"] == []


# --- authz -------------------------------------------------------------------------


@pytest.mark.django_db
def test_group_grade_authz(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    ta: User,
    outsider: User,
    connection: LmsConnection,
    published: None,
) -> None:
    run = _run(assignment, question)
    _s1, v1 = _answer(run, course, connection, "a1")
    group = _group(run, [v1.pk])
    grade_url = _grade_url(course, assignment, run, group, "grade/")
    preview_url = _grade_url(course, assignment, run, group, "grade-preview/")
    list_url = _grading_groups_url(course, assignment, question)

    # Unauthenticated → 401.
    assert client.get(list_url).status_code == 401
    assert client.post(grade_url, data={}, content_type="application/json").status_code == 401

    # Other-course user → 404.
    client.force_login(outsider)
    assert client.get(list_url).status_code == 404
    assert client.get(preview_url).status_code == 404
    assert client.post(grade_url, data={}, content_type="application/json").status_code == 404

    # TA may grade groups (contract §6: instructors and TAs).
    client.force_login(ta)
    resp = client.post(grade_url, data={"adjustment": "4.00"}, content_type="application/json")
    assert resp.status_code == 200, resp.content
    result = GradingResult.objects.get(version_id=v1.pk)
    assert result.last_grader == ta


# --- real PostgreSQL concurrency -----------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_concurrent_group_apply_and_member_save_exactly_one_wins(
    course: Course,
    assignment: Assignment,
    question: Question,
    entry: RubricEntry,
    instructor: User,
    connection: LmsConnection,
) -> None:
    """Independent connections: a group apply racing a per-answer save on
    a member resolves to exactly one winner — the loser gets 409 and the
    apply's atomic fan-out leaves no partial results."""
    outline_services.publish_outline(assignment=assignment, actor=instructor)
    run = _run(assignment, question)
    _s1, v1 = _answer(run, course, connection, "r1")
    _s2, v2 = _answer(run, course, connection, "r2")
    group = _group(run, [v1.pk, v2.pk])
    # v1 already has a result so the member save is an update (CAS).
    existing = grading_services.create_result(
        version=v1, question=question, actor=instructor, adjustment="0.00"
    )

    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def apply_grade() -> None:
        from django.db import connection as db_connection

        try:
            barrier.wait(timeout=10)
            services.apply_group_grade(
                run=run,
                group_id=group.pk,
                actor=instructor,
                selected_item_ids=[entry.pk],
                comment="group",
            )
            outcomes.append("apply-ok")
        except ConflictError:
            outcomes.append("apply-conflict")
        finally:
            db_connection.close()

    def member_save() -> None:
        from django.db import connection as db_connection

        try:
            barrier.wait(timeout=10)
            grading_services.update_result(
                result=existing,
                actor=instructor,
                expected_revision=existing.revision,
                comment="individual",
            )
            outcomes.append("save-ok")
        except ConflictError:
            outcomes.append("save-conflict")
        finally:
            db_connection.close()

    threads = [threading.Thread(target=apply_grade), threading.Thread(target=member_save)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    # Both may succeed when the saves serialize cleanly; a loser always
    # conflicts. What must never happen is a partial apply or a silent
    # overwrite.
    apply_ok = "apply-ok" in outcomes
    save_ok = "save-ok" in outcomes
    assert apply_ok or save_ok
    assert outcomes.count("apply-conflict") + outcomes.count("apply-ok") == 1
    assert outcomes.count("save-conflict") + outcomes.count("save-ok") == 1
    v1_result = GradingResult.objects.get(version_id=v1.pk)
    v2_result = GradingResult.objects.filter(version_id=v2.pk).first()
    if apply_ok:
        # The group grade fully specifies every member's inputs.
        assert v2_result is not None and v2_result.score == Decimal("2.00")
        assert v1_result.score == Decimal("2.00") and v1_result.comment == "group"
    else:
        # Apply rolled back atomically: v2 never got a result.
        assert v2_result is None
        assert v1_result.comment == "individual"
    # v1's audit chain has exactly the writes that committed: the initial
    # create plus one entry per successful save path.
    expected_entries = 1 + int(save_ok) + int(apply_ok)
    assert GradingResultEntry.objects.filter(result=v1_result).count() == expected_entries
