"""Sweep unreferenced private files (PLAN.md Phase 10 storage cleanup).

Private files are write-once and content/record-keyed, but rows that
referenced them can disappear — e.g. ``IdentityRead`` rows are replaced
wholesale on each OCR run, orphaning the previous run's crop PNGs, and
failed jobs can leave files whose rows never committed. This command
finds files under ``PRIVATE_FILE_ROOT`` that no database row references
and removes them.

Safety rules:

- Only files older than ``--min-age-hours`` (default 24) are eligible.
  A worker writes the file *before* committing its row, so a fresh
  unreferenced file may belong to an in-flight job — the grace period
  covers that window.
- Files referenced by any row are never touched, which inherently
  protects retained submission versions, packets, crops, OCR evidence,
  templates, and imported submission PDFs.
- The whole sweep runs under the store's ``backup_lock`` — the same
  ``flock(2)`` on ``.backup.lock`` the backup procedure holds for the
  dump→archive window (operations.md §6). A contended lock defers the
  sweep, so no deletion can land inside a backup window and a backup
  waits for an in-flight sweep to finish first.
- Dry-run by default; pass ``--commit`` to delete. Object keys are
  opaque server-generated paths, safe to print.
"""

import time
from typing import Any

from django.core.management.base import BaseCommand

from apps.assessment_packages.models import AssessmentPackageArtifact
from apps.exams.models import ExamPacket, IdentityRead, ScanBatch, TemplateRevision
from apps.jobs.models import Job
from apps.lms.models import SubmissionFile
from apps.projects.models import CodeAttempt, TestRun
from apps.quizzes.models import QuizImage, QuizResponse
from apps.storage import BackupInProgressError, default_store


def _referenced_object_keys() -> set[str]:
    """Every object_key/crop_object_key currently referenced by a row."""
    keys: set[str] = set()
    for qs, field in (
        (TemplateRevision.objects.all(), "object_key"),
        (ScanBatch.objects.all(), "object_key"),
        (ExamPacket.objects.all(), "object_key"),
        (IdentityRead.objects.all(), "crop_object_key"),
        (SubmissionFile.objects.all(), "object_key"),
        # M5 code projects: immutable submission archives and offloaded
        # per-test run payloads are retained academic records — without
        # these the sweep would delete them as "orphans".
        (CodeAttempt.objects.all(), "archive_object_key"),
        (TestRun.objects.all(), "output_object_key"),
        # M8 quiz images embedded in question Markdown (ADR 0080) and
        # quiz answer files referenced by learner responses (ADR 0081).
        (QuizImage.objects.all(), "object_key"),
        (QuizResponse.objects.all(), "file_object_key"),
        # Portable assessment-package exports/staged imports while retained.
        (AssessmentPackageArtifact.objects.all(), "object_key"),
    ):
        keys.update(k for k in qs.values_list(field, flat=True) if k)
    return keys


def _active_job_count() -> int:
    return Job.objects.filter(status__in=Job.ACTIVE_STATUSES).count()


class Command(BaseCommand):
    help = "Delete private files not referenced by any database row."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--min-age-hours",
            type=float,
            default=24.0,
            help="Only delete unreferenced files older than this (default 24).",
        )
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Actually delete; without this the command is a dry run.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            with default_store.backup_lock():
                self._sweep(options)
        except BackupInProgressError:
            self.stderr.write(
                "Backup in progress (private-file backup lock held); "
                "cleanup deferred to protect dump/archive consistency."
            )

    def _sweep(self, options: dict[str, Any]) -> None:
        min_age_seconds = options["min_age_hours"] * 3600
        cutoff = time.time() - min_age_seconds
        referenced = _referenced_object_keys()

        orphans: list[str] = []
        skipped_recent = 0
        for key, mtime in default_store.iter_files():
            if key in referenced:
                continue
            if mtime >= cutoff:
                skipped_recent += 1
                continue
            orphans.append(key)

        active_jobs = _active_job_count()
        mode = "commit" if options["commit"] else "dry-run"
        self.stdout.write(
            f"cleanup_private_files ({mode}): {len(orphans)} orphaned file(s) "
            f"eligible for deletion, {skipped_recent} unreferenced file(s) "
            f"kept (younger than {options['min_age_hours']}h), "
            f"{len(referenced)} referenced key(s) protected, "
            f"{active_jobs} active job(s) running."
        )
        for key in orphans:
            self.stdout.write(f"  orphan: {key}")
        if options["commit"]:
            for key in orphans:
                default_store.delete(key)
            self.stdout.write(self.style.SUCCESS(f"Deleted {len(orphans)} file(s)."))
        else:
            self.stdout.write("Dry run — re-run with --commit to delete.")
