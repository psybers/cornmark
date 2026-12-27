"""PostgreSQL schema and planner coverage for large-course lookup indexes."""

import pytest
from django.db import connection as db_connection

from apps.lms.models import Enrollment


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
        cursor.execute("SET enable_seqscan = OFF")
        cursor.execute("SET enable_indexscan = OFF")
        try:
            for index_name, queryset in querysets:
                assert index_name in queryset.explain()
        finally:
            cursor.execute("RESET enable_indexscan")
            cursor.execute("RESET enable_seqscan")
