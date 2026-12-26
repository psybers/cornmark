"""Regression tests for the 0032 garbage page-text reset migration.

Rows are created with the current models (the schema is identical
across 0031→0032 — the migration is data-only), the executor rolls
``lms`` back to 0031 and forward again, and the data migration's effect
on each pre-existing row shape is asserted.
"""

import hashlib
from decimal import Decimal

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.accounts.models import User
from apps.courses.models import Course
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)

MIGRATE_FROM = [("lms", "0031_assignment_grading_setup_edit_policy")]
MIGRATE_TO = [("lms", "0032_reset_garbage_page_texts")]

# Synthesized glyph-name echo in the style of the real-world failure.
ECHO = " ".join(f"/{i}/{(i + 1) % 30}/{i}" for i in range(40))
# A short echo in the 20-39 character band: below the embedded-text
# thickness threshold, so before the quality gate it persisted inside a
# "none"-source entry rather than an "embedded" one.
THIN_ECHO = "/0/1/2 /3/4/5 /6/7/8 /9/10/11"
CONTROL_SOUP = "".join(chr(i % 8 + 1) for i in range(200))
REAL_TEXT = "The quick brown fox jumps over the lazy dog again and again."


def _page(text: str, source: str = "embedded", page: int = 1) -> dict[str, object]:
    return {"page": page, "text": text, "source": source}


@pytest.mark.django_db(transaction=True)
def test_garbage_page_text_rows_are_reset_for_reextraction() -> None:
    owner = User.objects.create_user(email="owner@example.com", password="pw")
    conn = LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://fake.example.com",
        status=LmsConnection.Status.ACTIVE,
    )
    course = Course.objects.create(name="Bio 101", lms_connection=conn, external_course_id="c1")
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-migration",
        name="Exam 1",
        points_possible=Decimal("10"),
    )
    student = Student.objects.create(connection=conn, provider_user_id="00000001", name="Alex Doe")
    enrollment = Enrollment.objects.create(course=course, student=student)
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    version = SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD,
        provider_submission_id="sub-migration",
    )

    def make_file(position: int, pages: list[dict[str, object]]) -> SubmissionFile:
        data = f"file-{position}".encode()
        return SubmissionFile.objects.create(
            version=version,
            position=position,
            provider_file_id=f"pf-migration-{position}",
            filename="scan.pdf",
            content_type="application/pdf",
            size_bytes=len(data),
            object_key=f"page-text/migration-{position}.pdf",
            sha256=hashlib.sha256(data).hexdigest(),
            page_count=1,
            status=SubmissionFile.Status.IMPORTED,
            page_texts=pages,
            page_text_status=SubmissionFile.PageTextStatus.COMPLETE,
        )

    garbage_embedded = make_file(0, [_page(ECHO)])
    clean = make_file(1, [_page(REAL_TEXT)])
    mixed = make_file(2, [_page(REAL_TEXT, page=1), _page(ECHO, page=2)])
    thin_garbage_none = make_file(3, [_page(THIN_ECHO, source="none")])
    control_soup = make_file(4, [_page(CONTROL_SOUP)])
    empty_complete = make_file(5, [])

    executor = MigrationExecutor(connection)
    executor.migrate(MIGRATE_FROM)
    executor = MigrationExecutor(connection)
    executor.migrate(MIGRATE_TO)

    def state(row: SubmissionFile) -> tuple[str, list[object]]:
        row.refresh_from_db()
        return row.page_text_status, row.page_texts

    try:
        # Garbage-carrying rows: reset to the never-extracted state with the
        # garbage evicted, so the next read re-extracts through the
        # quality-gated pipeline. Re-extraction is whole-file, so the mixed
        # row is reset wholesale — its clean page is re-extracted, not lost.
        for row in (garbage_embedded, mixed, thin_garbage_none, control_soup):
            status, pages = state(row)
            assert status == SubmissionFile.PageTextStatus.NONE
            assert pages == []
            row.refresh_from_db()
            assert row.page_text_dispatched_at is None

        # Clean rows are byte-for-byte untouched.
        status, pages = state(clean)
        assert status == SubmissionFile.PageTextStatus.COMPLETE
        assert pages == [_page(REAL_TEXT)]
        status, pages = state(empty_complete)
        assert status == SubmissionFile.PageTextStatus.COMPLETE
        assert pages == []
    finally:
        # Migration regression tests share each xdist worker database with
        # later test files. Return that database to the current leaf migrations
        # after exercising the historical migration, so current models never run
        # against a rolled-back schema.
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
