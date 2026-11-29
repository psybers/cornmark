"""P26-02 quiz image tests: upload validation, serving authz, delete."""

from decimal import Decimal
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.quizzes import images, services
from apps.quizzes.models import Quiz, QuizImage, QuizQuestion
from apps.storage import default_store

BASE = "/api/v1/courses/{course}/quizzes"

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 64
GIF_BYTES = b"GIF89a" + b"\x00" * 64
WEBP_BYTES = b"RIFF" + b"\x00" * 4 + b"WEBP" + b"\x00" * 32


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner@example.com", password="pw")


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def quiz(course: Course) -> Quiz:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-q-img",
        name="Quiz 1",
        points_possible=Decimal("10"),
    )
    return services.create_quiz(course=course, assignment=assignment)


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def members(course: Course, instructor: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)


def _images_url(course: Course, quiz: Quiz) -> str:
    return f"{BASE.format(course=course.pk)}/{quiz.pk}/images/"


def _image_url(course: Course, quiz: Quiz, image: QuizImage) -> str:
    return f"{_images_url(course, quiz)}{image.pk}/"


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _upload(client: Client, url: str, data: bytes = PNG_BYTES, ctype: str = "image/png") -> Any:
    return client.post(
        url,
        {"file": SimpleUploadedFile("pic.png", data, content_type=ctype)},
        format="multipart",
    )


def _learner(course: Course, email: str = "learner@example.com") -> User:
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email=f"conn-{email}", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://z.fake.invalid",
    )
    student = Student.objects.create(connection=connection, provider_user_id="s1", name="S1")
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email=email, password="pw")
    approved_learner_link(user=user, enrollment=enrollment)
    return user


# --- upload ---


def test_upload_and_list(course: Course, members: None, instructor: User, quiz: Quiz) -> None:
    client = _client(instructor)
    resp = _upload(client, _images_url(course, quiz))
    assert resp.status_code == 201
    doc = resp.json()
    assert doc["content_type"] == "image/png"
    assert doc["size_bytes"] == len(PNG_BYTES)
    assert doc["url"].endswith(f"/images/{doc['id']}/")
    image = QuizImage.objects.get(pk=doc["id"])
    assert image.object_key.startswith(f"quiz-images/{course.pk}/{quiz.pk}/")
    assert default_store.exists(image.object_key)

    listing = client.get(_images_url(course, quiz)).json()
    assert [i["id"] for i in listing["images"]] == [image.pk]


def test_upload_rejects_bad_type_and_content(
    course: Course, members: None, instructor: User, quiz: Quiz
) -> None:
    client = _client(instructor)
    url = _images_url(course, quiz)
    # Declared type outside the allowlist.
    assert _upload(client, url, ctype="image/bmp").status_code == 400
    # Signature mismatch: PNG bytes declared as JPEG.
    assert _upload(client, url, data=PNG_BYTES, ctype="image/jpeg").status_code == 400
    # Plain text is not an image at all.
    assert _upload(client, url, data=b"hello", ctype="image/png").status_code == 400
    # Oversize.
    big = PNG_BYTES + b"\x00" * images.MAX_QUIZ_IMAGE_BYTES
    assert _upload(client, url, data=big, ctype="image/png").status_code == 400
    assert QuizImage.objects.count() == 0


def test_upload_accepts_all_allowlisted_types(
    course: Course, members: None, instructor: User, quiz: Quiz
) -> None:
    client = _client(instructor)
    url = _images_url(course, quiz)
    for data, ctype, ext in (
        (JPEG_BYTES, "image/jpeg", "jpg"),
        (GIF_BYTES, "image/gif", "gif"),
        (WEBP_BYTES, "image/webp", "webp"),
    ):
        resp = client.post(
            url,
            {"file": SimpleUploadedFile(f"p.{ext}", data, content_type=ctype)},
            format="multipart",
        )
        assert resp.status_code == 201, resp.content
        assert resp.json()["content_type"] == ctype
    assert QuizImage.objects.count() == 3


def test_upload_requires_staff(course: Course, quiz: Quiz) -> None:
    outsider = User.objects.create_user(email="out@example.com", password="pw")
    assert _upload(_client(outsider), _images_url(course, quiz)).status_code == 404
    # Approved learners cannot upload (staff-only authoring).
    learner = _learner(course)
    assert _upload(_client(learner), _images_url(course, quiz)).status_code == 404


# --- serving ---


def _make_image(course: Course, quiz: Quiz, user: User) -> QuizImage:
    client = _client(user)
    resp = _upload(client, _images_url(course, quiz))
    assert resp.status_code == 201
    return QuizImage.objects.get(pk=resp.json()["id"])


def test_serve_staff_and_published_learner(
    course: Course, members: None, instructor: User, quiz: Quiz
) -> None:
    image = _make_image(course, quiz, instructor)
    learner = _learner(course)
    url = _image_url(course, quiz, image)

    # Draft quiz: staff yes, learner no.
    resp = _client(instructor).get(url)
    assert resp.status_code == 200
    assert resp["Content-Type"] == "image/png"
    assert resp["X-Content-Type-Options"] == "nosniff"
    assert resp.content == PNG_BYTES
    assert _client(learner).get(url).status_code == 404

    # Publish the quiz (valid 10-point tree) → learner can fetch bytes.
    services.create_question(
        quiz=quiz,
        title="Q",
        points="10",
        question_type=QuizQuestion.Type.ESSAY,
    )
    services.publish_quiz(quiz=quiz)
    resp = _client(learner).get(url)
    assert resp.status_code == 200
    assert resp.content == PNG_BYTES


def test_serve_rejects_outsider_and_missing(
    course: Course, members: None, instructor: User, quiz: Quiz
) -> None:
    image = _make_image(course, quiz, instructor)
    url = _image_url(course, quiz, image)
    outsider = User.objects.create_user(email="out2@example.com", password="pw")
    assert _client(outsider).get(url).status_code == 404
    assert _client(instructor).get(url.replace(str(image.pk), "99999")).status_code == 404


def test_image_route_is_scoped_to_its_quiz(
    course: Course, members: None, instructor: User, quiz: Quiz
) -> None:
    image = _make_image(course, quiz, instructor)
    assignment2 = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-q-img-2",
        name="Quiz 2",
        points_possible=Decimal("5"),
    )
    quiz2 = services.create_quiz(course=course, assignment=assignment2)
    client = _client(instructor)
    # quiz A's image id under quiz B's URL is a 404, not a leak.
    assert client.get(_image_url(course, quiz2, image)).status_code == 404
    assert client.delete(_image_url(course, quiz2, image)).status_code == 404
    assert QuizImage.objects.filter(pk=image.pk).exists()


def test_ta_counts_as_staff(course: Course, quiz: Quiz) -> None:
    ta = User.objects.create_user(email="ta@example.com", password="pw")
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    image = _make_image(course, quiz, ta)
    url = _image_url(course, quiz, image)
    assert _client(ta).get(url).status_code == 200
    assert _client(ta).delete(url).status_code == 204


def test_learner_loses_access_after_unpublish(
    course: Course, members: None, instructor: User, quiz: Quiz
) -> None:
    image = _make_image(course, quiz, instructor)
    learner = _learner(course)
    services.create_question(
        quiz=quiz,
        title="Q",
        points="10",
        question_type=QuizQuestion.Type.ESSAY,
    )
    services.publish_quiz(quiz=quiz)
    url = _image_url(course, quiz, image)
    assert _client(learner).get(url).status_code == 200
    services.unpublish_quiz(quiz=quiz)
    assert _client(learner).get(url).status_code == 404
    # Staff access is unaffected by publish state.
    assert _client(instructor).get(url).status_code == 200


# --- delete ---


def test_delete_unreferenced_and_blocked_when_referenced(
    course: Course, members: None, instructor: User, quiz: Quiz
) -> None:
    client = _client(instructor)
    image = _make_image(course, quiz, instructor)
    url = _image_url(course, quiz, image)

    # Reference the image in a question body → delete blocked.
    services.create_question(
        quiz=quiz,
        title="Q",
        body=f"Look: ![diagram]({url})",
        points="10",
        question_type=QuizQuestion.Type.ESSAY,
    )
    resp = client.delete(url)
    assert resp.status_code == 400
    assert QuizImage.objects.filter(pk=image.pk).exists()

    # Remove the reference → delete succeeds and bytes are gone.
    QuizQuestion.objects.filter(quiz=quiz).update(body="no image")
    resp = client.delete(url)
    assert resp.status_code == 204
    assert not QuizImage.objects.filter(pk=image.pk).exists()
    assert not default_store.exists(image.object_key)


def test_delete_blocked_by_description_and_cross_quiz_reference(
    course: Course, members: None, instructor: User, quiz: Quiz
) -> None:
    client = _client(instructor)
    image = _make_image(course, quiz, instructor)
    url = _image_url(course, quiz, image)

    # A quiz-description embed blocks delete just like a question body.
    quiz.description = f"See ![diagram]({url})"
    quiz.save(update_fields=["description"])
    assert client.delete(url).status_code == 400
    quiz.description = ""
    quiz.save(update_fields=["description"])

    # A question body in a *different* quiz embedding the absolute
    # serving URL also blocks delete.
    assignment2 = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-q-img-3",
        name="Quiz 3",
        points_possible=Decimal("5"),
    )
    quiz2 = services.create_quiz(course=course, assignment=assignment2)
    services.create_question(
        quiz=quiz2,
        title="Q2",
        body=f"![x]({url})",
        points="5",
        question_type=QuizQuestion.Type.ESSAY,
    )
    assert client.delete(url).status_code == 400
    QuizQuestion.objects.filter(quiz=quiz2).delete()
    assert client.delete(url).status_code == 204


def test_delete_requires_staff(course: Course, members: None, instructor: User, quiz: Quiz) -> None:
    image = _make_image(course, quiz, instructor)
    outsider = User.objects.create_user(email="out3@example.com", password="pw")
    assert _client(outsider).delete(_image_url(course, quiz, image)).status_code == 404
