"""Orphan private-file cleanup command (apps/core)."""

import fcntl
import os
import time
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.courses.models import Course
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student, SubmissionFile
from apps.projects.models import CodeAttempt, CodeProject, ProjectVersion, TestRun
from apps.storage import default_store


@pytest.fixture
def private_root(tmp_path: Path) -> Iterator[Path]:
    """Seeded demo files under an isolated PRIVATE_FILE_ROOT."""
    root = tmp_path / "private"
    with override_settings(DEMO_MODE=True, DEBUG=True, PRIVATE_FILE_ROOT=root):
        call_command("seed_demo")
        yield root


def _put(key: str, data: bytes = b"x") -> None:
    default_store.put(key, data)


def _age(key: str, seconds: float) -> None:
    path = Path(settings.PRIVATE_FILE_ROOT) / key
    os.utime(path, (time.time() - seconds, time.time() - seconds))


@pytest.mark.django_db
def test_cleanup_deletes_only_old_unreferenced_files(private_root: Path) -> None:
    row = SubmissionFile.objects.exclude(object_key__isnull=True).exclude(object_key="").first()
    assert row is not None and row.object_key
    referenced_key = row.object_key
    assert default_store.exists(referenced_key)

    _put("oldorphans/old.pdf")
    _put("orphans/recent.pdf")
    _age("oldorphans/old.pdf", 2 * 3600)
    # A stale in-flight temp file is never a valid object key.
    (private_root / "imports" / ".stale.abc123.tmp").parent.mkdir(parents=True, exist_ok=True)
    (private_root / "imports" / ".stale.abc123.tmp").write_bytes(b"tmp")

    # Dry run: nothing deleted.
    call_command("cleanup_private_files", min_age_hours=1)
    assert default_store.exists("oldorphans/old.pdf")

    call_command("cleanup_private_files", min_age_hours=1, commit=True)

    assert not default_store.exists("oldorphans/old.pdf")
    # Recent unreferenced file kept — may belong to an in-flight job.
    assert default_store.exists("orphans/recent.pdf")
    # Referenced file kept regardless of age.
    _age(referenced_key, 30 * 24 * 3600)
    call_command("cleanup_private_files", min_age_hours=1, commit=True)
    assert default_store.exists(referenced_key)
    # Temp write file untouched (never iterated).
    assert (private_root / "imports" / ".stale.abc123.tmp").exists()
    # Emptied orphan directory pruned; the dir holding the surviving
    # recent file correctly remains.
    assert not (private_root / "oldorphans").exists()
    assert (private_root / "orphans").exists()


def _backup_lock_free() -> bool:
    """True if no flock holder exists on the store's backup lockfile."""
    fd = os.open(Path(settings.PRIVATE_FILE_ROOT) / ".backup.lock", os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(fd)
    return True


@pytest.mark.django_db
def test_cleanup_defers_while_backup_holds_lock(private_root: Path) -> None:
    _put("oldorphans/old.pdf")
    _age("oldorphans/old.pdf", 2 * 3600)

    # Backup holds the shared flock for its dump→archive window.
    with default_store.backup_lock():
        assert not _backup_lock_free()
        call_command("cleanup_private_files", min_age_hours=1, commit=True)
        # Contended lock → sweep deferred, nothing deleted.
        assert default_store.exists("oldorphans/old.pdf")

    # Lock released → the next sweep proceeds normally.
    call_command("cleanup_private_files", min_age_hours=1, commit=True)
    assert not default_store.exists("oldorphans/old.pdf")


@pytest.mark.django_db
def test_cleanup_protects_code_project_files(private_root: Path) -> None:
    """M5 records: submission archives and offloaded run payloads are
    retained academic data — the sweep must never treat them as orphans
    (P18-02 regression: they were missing from the referenced-key set)."""
    course = Course.objects.create(name="Bio 101")
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://course.fake.invalid",
    )
    student = Student.objects.create(connection=connection, provider_user_id="s1", name="Learner")
    enrollment = Enrollment.objects.create(course=course, student=student)
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-p1",
        name="Project 1",
        points_possible=Decimal("20"),
    )
    project = CodeProject.objects.create(course=course, assignment=assignment)
    version = ProjectVersion.objects.create(
        project=project,
        version=1,
        snapshot={},
        checksum="0" * 64,
        published_at=timezone.now(),
    )
    archive_key = "projects/1/attempts/1/source.zip"
    output_key = "projects/1/attempts/1/runs/7.json"
    attempt = CodeAttempt.objects.create(
        project=project,
        enrollment=enrollment,
        project_version=version,
        attempt_number=1,
        archive_object_key=archive_key,
        archive_checksum="a" * 64,
        state=CodeAttempt.State.COMPLETED,
    )
    TestRun.objects.create(
        attempt=attempt,
        project_version=version,
        test_ref="7",
        status=TestRun.Status.PASSED,
        output_object_key=output_key,
    )
    _put(archive_key, b"archive")
    _put(output_key, b"output")
    _put("projects/1/orphan.bin")
    _age(archive_key, 30 * 24 * 3600)
    _age(output_key, 30 * 24 * 3600)
    _age("projects/1/orphan.bin", 30 * 24 * 3600)

    call_command("cleanup_private_files", min_age_hours=1, commit=True)

    assert default_store.exists(archive_key)
    assert default_store.exists(output_key)
    assert not default_store.exists("projects/1/orphan.bin")


@pytest.mark.django_db
def test_cleanup_holds_lock_through_deletion(
    private_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A backup starting mid-sweep must wait: the lock is held while
    delete() runs, not just checked once at entry."""
    _put("oldorphans/old.pdf")
    _age("oldorphans/old.pdf", 2 * 3600)

    lock_free_during_delete: list[bool] = []
    real_delete = default_store.delete

    def spy_delete(key: str) -> None:
        lock_free_during_delete.append(_backup_lock_free())
        real_delete(key)

    monkeypatch.setattr(default_store, "delete", spy_delete)
    call_command("cleanup_private_files", min_age_hours=1, commit=True)

    assert lock_free_during_delete  # delete actually ran
    assert not any(lock_free_during_delete)  # lock held throughout
    assert _backup_lock_free()  # released after the sweep
    assert not default_store.exists("oldorphans/old.pdf")


@pytest.mark.django_db
def test_cleanup_protects_quiz_answer_files(private_root: Path) -> None:
    """M8 quiz answer files referenced by QuizResponse rows are retained
    academic data — the sweep must not treat them as orphans (P27-01)."""
    from apps.quizzes.models import Quiz, QuizAttempt, QuizQuestion, QuizResponse

    course = Course.objects.create(name="Bio 101")
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn2@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://course2.fake.invalid",
    )
    student = Student.objects.create(connection=connection, provider_user_id="s2", name="Learner")
    enrollment = Enrollment.objects.create(course=course, student=student)
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-q1",
        name="Quiz 1",
        points_possible=Decimal("10"),
    )
    quiz = Quiz.objects.create(course=course, assignment=assignment)
    question = QuizQuestion.objects.create(
        quiz=quiz,
        title="Upload",
        points=Decimal("10"),
        question_type=QuizQuestion.Type.FILE_UPLOAD,
    )
    attempt = QuizAttempt.objects.create(quiz=quiz, enrollment=enrollment)
    key = f"quiz-answer-files/{course.pk}/{quiz.pk}/{attempt.pk}/{question.pk}/ans.pdf"
    QuizResponse.objects.create(
        attempt=attempt,
        question=question,
        file_object_key=key,
        file_content_type="application/pdf",
        file_filename="ans.pdf",
        file_size=4,
    )
    _put(key, b"%PDF")
    _put("quiz-answer-files/orphan.bin")
    _age(key, 30 * 24 * 3600)
    _age("quiz-answer-files/orphan.bin", 30 * 24 * 3600)

    call_command("cleanup_private_files", min_age_hours=1, commit=True)

    assert default_store.exists(key)
    assert not default_store.exists("quiz-answer-files/orphan.bin")
