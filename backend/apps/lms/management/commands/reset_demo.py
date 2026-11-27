"""Reset demo-owned data and reseed (requires demo mode)."""

from typing import Any

from apps.lms import demo
from apps.lms.management.commands._demo_base import DemoCommand


class Command(DemoCommand):
    help = (
        "Delete demo-owned rows (fake-provider data and fixture users), "
        "flush sessions, and reseed the deterministic offline demo dataset. "
        "Requires CORNMARK_DEMO_MODE=1."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        self._require_demo_mode()
        summary = demo.reset_demo(password=options["password"])
        self._run(summary)
