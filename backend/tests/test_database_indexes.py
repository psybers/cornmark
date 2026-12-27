"""PostgreSQL schema and planner coverage for large-course lookup indexes."""

import pytest
from django.db import connection as db_connection

from apps.courses.models import Course
from apps.lms.models import Enrollment, Student


@pytest.mark.django_db
def test_submission_search_and_filter_indexes_are_installed() -> None:
    with db_connection.cursor() as cursor:
        cursor.execute("SELECT extname FROM pg_extension WHERE extname = 'pg_trgm'")
        assert cursor.fetchone() is not None
        cursor.execute(
            """
            SELECT indexname, indexdef
            FROM pg_indexes
            WHERE schemaname = 'public' AND indexname = ANY(%s)
            """,
            [
                [
                    "student_name_trgm",
                    "enrollment_anon_trgm",
                    "enrollment_course_state",
                    "quiz_attempt_state_enroll",
                ]
            ],
        )
        indexes = dict(cursor.fetchall())

    assert set(indexes) == {
        "student_name_trgm",
        "enrollment_anon_trgm",
        "enrollment_course_state",
        "quiz_attempt_state_enroll",
    }
    student_name_index = indexes["student_name_trgm"].lower()
    enrollment_anon_index = indexes["enrollment_anon_trgm"].lower()
    assert "using gin" in student_name_index
    assert "gin_trgm_ops" in student_name_index
    assert "upper" in student_name_index
    assert "name" in student_name_index
    assert "using gin" in enrollment_anon_index
    assert "gin_trgm_ops" in enrollment_anon_index
    assert "upper" in enrollment_anon_index
    assert "anon_id" in enrollment_anon_index
    assert "using btree" in indexes["enrollment_course_state"].lower()
    assert "course_id, state" in indexes["enrollment_course_state"]
    assert "using btree" in indexes["quiz_attempt_state_enroll"].lower()
    assert "quiz_id, state, enrollment_id" in indexes["quiz_attempt_state_enroll"]


@pytest.mark.django_db
def test_visible_name_icontains_plans_can_use_trigram_indexes() -> None:
    """EXPLAIN must show the trigram indexes once realistic statistics exist.

    On empty or never-analyzed tables the planner's choice between the
    trigram GIN indexes and scanning all rows through a btree index is a
    coin-flip cost tie that autovacuum timing can flip either way, so the
    test seeds rows — none matching the search patterns — and runs ANALYZE
    for stable statistics. Sequential scans are then disabled per the
    original intent, and plain index scans as well: a btree scan-the-
    whole-index-and-filter plan can always substitute for a sequential
    scan at small cost, so cost comparison alone can never prove the
    trigram index is usable. With only bitmap scans left, the trigram
    GIN index is the sole index that can evaluate the icontains pattern
    as an index condition, and the planner demonstrably selects it.
    """
    course = Course.objects.create(name="Index planner fixture")
    students = Student.objects.bulk_create(
        Student(provider_user_id=f"planner-{i:04d}", name=f"Planner Person {i:04d}")
        for i in range(5000)
    )
    Enrollment.objects.bulk_create(
        Enrollment(course=course, student=student, anon_id=f"ANON {i:04d}")
        for i, student in enumerate(students)
    )
    querysets = [
        (
            "student_name_trgm",
            Enrollment.objects.filter(student__name__icontains="needle").order_by(),
        ),
        (
            "enrollment_anon_trgm",
            Enrollment.objects.filter(anon_id__icontains="zz99").order_by(),
        ),
    ]
    with db_connection.cursor() as cursor:
        cursor.execute("ANALYZE lms_student")
        cursor.execute("ANALYZE lms_enrollment")
        cursor.execute("SET enable_seqscan = OFF")
        cursor.execute("SET enable_indexscan = OFF")
        try:
            for index_name, queryset in querysets:
                assert index_name in queryset.explain()
        finally:
            cursor.execute("RESET enable_indexscan")
            cursor.execute("RESET enable_seqscan")
