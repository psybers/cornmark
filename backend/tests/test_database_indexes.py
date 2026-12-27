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
    assert "USING gin" in indexes["student_name_trgm"]
    assert "gin_trgm_ops" in indexes["student_name_trgm"]
    assert "USING gin" in indexes["enrollment_anon_trgm"]
    assert "gin_trgm_ops" in indexes["enrollment_anon_trgm"]
    assert "course_id, state" in indexes["enrollment_course_state"]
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
        try:
            for index_name, queryset in querysets:
                assert index_name in queryset.explain()
        finally:
            cursor.execute("RESET enable_seqscan")
