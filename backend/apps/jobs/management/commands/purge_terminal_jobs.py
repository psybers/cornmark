"""Purge terminal job history older than a retention window.

``Job``/``JobItem`` rows are operational records, not academic audit —
the append-only grading audit lives in ``GradingResultEntry`` and is
never touched here. Only jobs in a terminal status
(succeeded/failed/cancelled) *and* finished before the cutoff are
eligible, so active work is structurally impossible to delete.
Referencing rows (``ScanBatch.job``, ``ExportBatch.job``) are
``SET_NULL``, so history pointers are cleared rather than lost rows.

Dry-run by default; pass ``--commit`` to delete. The retention window is
a deployment-policy value (operations.md §9) — the operator chooses it.
"""

from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.jobs.models import Job, JobItem


class Command(BaseCommand):
    help = "Delete terminal Job/JobItem rows finished before --older-than-days."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--older-than-days",
            type=float,
            required=True,
            help="Only purge jobs finished more than this many days ago.",
        )
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Actually delete; without this the command is a dry run.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        cutoff = timezone.now() - timedelta(days=options["older_than_days"])
        qs = Job.objects.filter(
            status__in=Job.TERMINAL_STATUSES,
            finished_at__lt=cutoff,
        )
        job_count = qs.count()
        item_count = JobItem.objects.filter(job__in=qs).count()
        mode = "commit" if options["commit"] else "dry-run"
        self.stdout.write(
            f"purge_terminal_jobs ({mode}): {job_count} terminal job(s) and "
            f"{item_count} item(s) finished before {cutoff.isoformat()} "
            f"are eligible for deletion."
        )
        if options["commit"]:
            deleted = qs.delete()
            self.stdout.write(self.style.SUCCESS(f"Deleted {deleted[0]} row(s)."))
        else:
            self.stdout.write("Dry run — re-run with --commit to delete.")
