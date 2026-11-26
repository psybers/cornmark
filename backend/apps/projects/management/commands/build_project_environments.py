"""Backfill env-image builds for versions published before ADR 0044.

Versions published before the env-image feature have an empty
``environment`` doc, so their first post-deploy attempt would eat one
refunded ``dependency_resolution`` failure before the lazy build
completed. This command enqueues ``projects.env_build`` items for
every live version that still needs an image — the same set the
publish/lazy triggers cover — so the images exist before students
arrive. Safe to re-run: built/failed versions are skipped and job
item keys deduplicate.
"""

from typing import Any

from django.core.management.base import BaseCommand

from apps.courses.models import Course
from apps.projects import envbuild
from apps.projects.models import CodeProject


class Command(BaseCommand):
    help = "Enqueue env-image builds for all published versions lacking one (ADR 0044)."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--course-id",
            type=int,
            default=None,
            help="Restrict to one course (default: all courses).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        course_ids = CodeProject.objects.values_list("course_id", flat=True).distinct()
        courses = Course.objects.filter(pk__in=course_ids).order_by("pk")
        if options["course_id"] is not None:
            courses = courses.filter(pk=options["course_id"])
        versions = 0
        for course in courses:
            for version in envbuild._live_versions_needing_build(course):
                versions += 1
                envbuild.enqueue_env_build(version)
        self.stdout.write(
            self.style.SUCCESS(f"Enqueued env builds covering {versions} version(s).")
        )
