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
- The command refuses to run while a backup is in progress: the
  backup procedure creates the ``.backup-in-progress`` sentinel inside
  ``PRIVATE_FILE_ROOT`` for the dump→archive window (operations.md §6).
  Without it, a row deletion landing between the database dump and the
  file archive could let this sweep remove a key the dumped database
  still references — the restored database would point at a missing
  file. A stale sentinel after a crashed backup blocks cleanup until
  an operator removes it; that fail-safe is intentional.
- Dry-run by default; pass ``--commit`` to delete. Object keys are
  opaque server-generated paths, safe to print.
"""

import time
from typing import Any

from django.core.management.base import BaseCommand

from apps.exams.models import ExamPacket, IdentityRead, ScanBatch, TemplateRevision
from apps.jobs.models import Job
from apps.lms.models import SubmissionFile
from apps.storage import default_store

BACKUP_SENTINEL_KEY = ".backup-in-progress"


def _referenced_object_keys() -> set[str]:
    """Every object_key/crop_object_key currently referenced by a row."""
    keys: set[str] = set()
    for qs, field in (
        (TemplateRevision.objects.all(), "object_key"),
        (ScanBatch.objects.all(), "object_key"),
        (ExamPacket.objects.all(), "object_key"),
        (IdentityRead.objects.all(), "crop_object_key"),
        (SubmissionFile.objects.all(), "object_key"),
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
        if default_store.exists(BACKUP_SENTINEL_KEY):
            self.stderr.write(
                "Backup in progress (.backup-in-progress sentinel present); "
                "cleanup refused to protect dump/archive consistency."
            )
            return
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
