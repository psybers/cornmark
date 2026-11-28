"""Celery tasks for the projects app."""

import logging

from celery import shared_task

from apps.courses.models import Course
from apps.projects import envbuild, test_rerun
from apps.projects.models import CodeProject

logger = logging.getLogger(__name__)


@shared_task(name="projects.sweep_env_builds")  # type: ignore[untyped-decorator]
def sweep_env_builds() -> int:
    """Re-enqueue env builds for live versions still lacking an image.

    Recovery path for env-build items that failed on transport errors
    (runner 503 ``busy``/``build_timeout``/unreachable) or whose job
    was lost — publish/lazy triggers only cover new traffic, so a
    course with deferred regrades but no new submissions would
    otherwise wait forever. Deterministic ``failed`` records and built
    versions are skipped by ``_needs_build``; item keys deduplicate
    against in-flight builds.
    """
    course_ids = CodeProject.objects.values_list("course_id", flat=True).distinct()
    enqueued = 0
    for course in Course.objects.filter(pk__in=course_ids).order_by("pk"):
        try:
            for version in envbuild._live_versions_needing_build(course):
                if envbuild.enqueue_env_build(version) is not None:
                    enqueued += 1
        except Exception:
            logger.exception("sweep_env_builds failed for course %s", course.pk)
    try:
        # P19-03: attach items for test-dispute re-runs deferred on an
        # env build whose funnel delivery was lost or raised.
        test_rerun.sweep_pending()
    except Exception:
        logger.exception("sweep_env_builds test re-run sweep failed")
    if enqueued:
        logger.info("sweep_env_builds enqueued builds for %s version(s)", enqueued)
    return enqueued
