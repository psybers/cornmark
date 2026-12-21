"""Quiz duplication tests: copied authoring setup, authz, and clean targets."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.quizzes import images, services
from apps.quizzes.models import Quiz, QuizAttempt, QuizImage, QuizQuestion
from apps.storage import default_store

BASE = "/api/v1/courses/{course}/quizzes"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-quiz-dup-source",
        name="Quiz 1",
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


def _url(course: Course) -> str:
    return BASE.format(course=course.pk) + "/duplicate/"


def _image_url(course: Course, quiz: Quiz, image: QuizImage) -> str:
    return f"/api/v1/courses/{course.pk}/quizzes/{quiz.pk}/images/{image.pk}/"


def _target(course: Course, suffix: str = "copy") -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id=f"ext-quiz-dup-{suffix}",
        name=f"Copied quiz {suffix}",
        points_possible=Decimal("10"),
    )


def test_duplicate_quiz_copies_settings_questions_and_images(
    course: Course, assignment: Assignment, instructor: User
) -> None:
    open_at = timezone.now() + timedelta(days=1)
    due_at = open_at + timedelta(days=5)
    source = services.create_quiz(
        course=course,
        assignment=assignment,
        open_at=open_at,
        due_at=due_at,
        time_limit_minutes=20,
        paginate_by_group=True,
        shuffle_questions=True,
    )
    image = images.upload_quiz_image(
        quiz=source,
        data=PNG_BYTES,
        filename="diagram.png",
        content_type="image/png",
        user=instructor,
    )
    old_url = _image_url(course, source, image)
    source.description = f"Read this first: ![diagram]({old_url})"
    source.save(update_fields=["description"])

    group = services.create_question(quiz=source, title="Section A")
    mc = services.create_question(
        quiz=source,
        parent_id=group.pk,
        title="Choose one",
        body=f"Diagram: ![diagram]({old_url})",
        points="6",
        question_type=QuizQuestion.Type.MULTIPLE_CHOICE,
        selection_mode=QuizQuestion.SelectionMode.SINGLE,
        randomize_options=True,
        options=[{"text": "A", "is_correct": True}, {"text": "B"}],
    )
    matching = services.create_question(
        quiz=source,
        title="Match terms",
        points="4",
        question_type=QuizQuestion.Type.MATCHING,
        match_items=[
            {"left": "Mitochondria", "right": "Powerhouse"},
            {"left": "Nucleus", "right": "Control center"},
        ],
    )
    services.publish_quiz(quiz=source)

    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://dup.fake.invalid",
    )
    enrollment = Enrollment.objects.create(
        course=course,
        student=Student.objects.create(
            connection=connection, provider_user_id="00000001", name="Alex Doe"
        ),
    )
    QuizAttempt.objects.create(quiz=source, enrollment=enrollment)

    target_course = Course.objects.create(name="Bio 102")
    target = _target(target_course)
    copied = services.duplicate_quiz(
        source=source, course=target_course, assignment=target, actor=instructor
    )

    assert copied.state == Quiz.State.DRAFT
    assert copied.revision == 0
    assert copied.open_at == open_at
    assert copied.due_at == due_at
    assert copied.time_limit_minutes == 20
    assert copied.paginate_by_group is True
    assert copied.shuffle_questions is True
    assert copied.attempts.count() == 0

    copied_images = list(copied.images.all())
    assert len(copied_images) == 1
    copied_image = copied_images[0]
    assert copied_image.pk != image.pk
    assert copied_image.object_key.startswith(f"quiz-images/{target_course.pk}/{copied.pk}/")
    assert default_store.open(copied_image.object_key).read() == PNG_BYTES
    new_url = _image_url(target_course, copied, copied_image)
    assert copied.description == f"Read this first: ![diagram]({new_url})"
    assert old_url not in copied.description

    copied_group = QuizQuestion.objects.get(quiz=copied, title="Section A")
    copied_mc = QuizQuestion.objects.get(quiz=copied, title="Choose one")
    copied_matching = QuizQuestion.objects.get(quiz=copied, title="Match terms")
    assert copied_mc.parent_id == copied_group.pk
    assert copied_group.position == group.position
    assert copied_mc.position == mc.position
    assert copied_matching.position == matching.position
    assert copied_mc.body == f"Diagram: ![diagram]({new_url})"
    assert copied_mc.question_type == mc.question_type
    assert copied_mc.selection_mode == mc.selection_mode
    assert copied_mc.randomize_options is True
    assert copied_mc.points == mc.points
    assert copied_matching.points == matching.points

    source_options = list(mc.options.order_by("position"))
    copied_options = list(copied_mc.options.order_by("position"))
    assert [(o.text, o.is_correct) for o in copied_options] == [
        (o.text, o.is_correct) for o in source_options
    ]
    assert [o.public_id for o in copied_options] != [o.public_id for o in source_options]
    assert [(m.left, m.right) for m in copied_matching.match_items.order_by("position")] == [
        (m.left, m.right) for m in matching.match_items.order_by("position")
    ]


def test_duplicate_quiz_api_ta_target_can_copy_from_instructor_course(
    client: Client,
    course: Course,
    ta: User,
    members: None,
) -> None:
    """A TA in the target course can copy from a course they instruct."""
    source_course = Course.objects.create(name="TA-led source")
    CourseMember.objects.create(course=source_course, user=ta, role=CourseMember.Role.INSTRUCTOR)
    source_assignment = Assignment.objects.create(
        course=source_course,
        external_assignment_id="ext-ta-source-quiz",
        name="Source quiz",
        points_possible=Decimal("10"),
    )
    source = services.create_quiz(course=source_course, assignment=source_assignment)
    hidden_course = Course.objects.create(name="Hidden source")
    hidden_assignment = Assignment.objects.create(
        course=hidden_course,
        external_assignment_id="ext-hidden-ta-source-quiz",
        name="Hidden source quiz",
        points_possible=Decimal("10"),
    )
    hidden_source = services.create_quiz(course=hidden_course, assignment=hidden_assignment)
    services.create_question(
        quiz=source,
        title="Question",
        points="10",
        question_type=QuizQuestion.Type.ESSAY,
    )
    target = _target(course)

    client.force_login(ta)
    resp = client.post(
        _url(course),
        {"source_quiz_id": hidden_source.pk, "assignment_id": target.pk},
        content_type="application/json",
    )
    assert resp.status_code == 404

    resp = client.post(
        _url(course),
        {"source_quiz_id": source.pk, "assignment_id": target.pk},
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    assert resp.json()["assignment_id"] == target.pk
    assert resp.json()["state"] == "draft"
    copied = Quiz.objects.get(pk=resp.json()["id"])
    assert copied.questions.count() == 1


def test_duplicate_quiz_api_rejects_ta_only_source(
    client: Client,
    course: Course,
    assignment: Assignment,
    ta: User,
    members: None,
) -> None:
    source = services.create_quiz(course=course, assignment=assignment)
    target = _target(course)

    client.force_login(ta)
    resp = client.post(
        _url(course),
        {"source_quiz_id": source.pk, "assignment_id": target.pk},
        content_type="application/json",
    )
    assert resp.status_code == 403


def test_duplicate_quiz_api_requires_membership_and_clean_target(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    outsider: User,
    members: None,
) -> None:
    source = services.create_quiz(course=course, assignment=assignment)
    target_course = Course.objects.create(name="Target")
    CourseMember.objects.create(
        course=target_course, user=instructor, role=CourseMember.Role.INSTRUCTOR
    )
    target = _target(target_course)

    hidden_course = Course.objects.create(name="Hidden")
    hidden_assignment = Assignment.objects.create(
        course=hidden_course,
        external_assignment_id="ext-hidden-quiz",
        name="Hidden quiz",
        points_possible=Decimal("10"),
    )
    hidden_source = services.create_quiz(course=hidden_course, assignment=hidden_assignment)

    client.force_login(outsider)
    resp = client.post(
        _url(target_course),
        {"source_quiz_id": source.pk, "assignment_id": target.pk},
        content_type="application/json",
    )
    assert resp.status_code == 404

    client.force_login(instructor)
    resp = client.post(
        _url(target_course),
        {"source_quiz_id": hidden_source.pk, "assignment_id": target.pk},
        content_type="application/json",
    )
    assert resp.status_code == 404

    resp = client.post(
        _url(target_course),
        {"source_quiz_id": source.pk, "assignment_id": target.pk},
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content

    second_target = _target(target_course, "second")
    Quiz.objects.create(course=target_course, assignment=second_target)
    resp = client.post(
        _url(target_course),
        {"source_quiz_id": source.pk, "assignment_id": second_target.pk},
        content_type="application/json",
    )
    assert resp.status_code == 409
