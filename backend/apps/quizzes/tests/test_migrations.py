"""Regression tests for quiz schema/data migrations."""

from decimal import Decimal

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.accounts.models import User
from apps.courses.models import Course
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.quizzes.models import Quiz, QuizAttempt

MIGRATE_FROM = [("quizzes", "0021_quiz_allow_late_submissions_quiz_late_cutoff_at_and_more")]
MIGRATE_TO = [("quizzes", "0022_quiz_extension_extra_time")]


@pytest.mark.django_db(transaction=True)
def test_extra_time_migration_copies_existing_attempt_grant() -> None:
    """A legacy nonzero grant must copy without pending PostgreSQL FK triggers.

    Django creates deferrable foreign keys. The data-copy insert therefore
    leaves pending trigger events on ``quizzes_quizextension`` inside the
    migration transaction; PostgreSQL rejects any later ALTER TABLE on that
    table. This regression test keeps the migration ordered so all extension
    schema changes finish before the copy.
    """
    owner = User.objects.create_user(email="owner@example.com", password="pw")
    course = Course.objects.create(name="Bio 101")
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-quiz-migration",
        name="Quiz",
        points_possible=Decimal("10"),
    )
    quiz = Quiz.objects.create(course=course, assignment=assignment)
    connection_row = LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://z.fake.invalid",
    )
    student = Student.objects.create(
        connection=connection_row,
        provider_user_id="00000001",
        name="Alex Doe",
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    attempt = QuizAttempt.objects.create(quiz=quiz, enrollment=enrollment)

    executor = MigrationExecutor(connection)
    executor.migrate(MIGRATE_FROM)
    old_apps = executor.loader.project_state(MIGRATE_FROM).apps
    old_attempt = old_apps.get_model("quizzes", "QuizAttempt").objects.get(pk=attempt.pk)
    old_attempt.extra_time_minutes = 45
    old_attempt.save(update_fields=["extra_time_minutes"])

    executor = MigrationExecutor(connection)
    executor.migrate(MIGRATE_TO)

    try:
        new_apps = executor.loader.project_state(MIGRATE_TO).apps
        extension = new_apps.get_model("quizzes", "QuizExtension").objects.get(
            quiz_id=quiz.pk,
            enrollment_id=enrollment.pk,
        )
        assert extension.extra_time_minutes == 45
        assert extension.extended_due_at is None
    finally:
        # Migration regression tests share each xdist worker database with
        # later test files. Return that database to the current leaf migrations
        # after exercising the historical migration, so current models never run
        # against a rolled-back schema.
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
