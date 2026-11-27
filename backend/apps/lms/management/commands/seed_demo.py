"""Idempotently seed the offline demo dataset (requires demo mode)."""

from typing import Any

from apps.lms import demo
from apps.lms.management.commands._demo_base import DemoCommand


class Command(DemoCommand):
    help = (
        "Seed the deterministic offline demo dataset (fixture users, fake "
        "LMS connection, courses, roster, submissions, private PDFs, and "
        "an uploaded-exam template/batches/packets). "
        "Idempotent; requires CORNMARK_DEMO_MODE=1."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        self._require_demo_mode()
        summary = demo.seed_demo(password=options["password"])
        self._run(summary)
