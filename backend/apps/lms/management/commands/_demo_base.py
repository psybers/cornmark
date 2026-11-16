"""Shared guard for demo management commands.

Demo seed/reset only run when the deployment explicitly enables demo mode
(``GRADELY_DEMO_MODE=1`` → ``settings.DEMO_MODE``). Demo mode is off by
default and must never be enabled where live LMS writes are possible, so
these commands refuse to touch any database without it (PLAN.md Phase 1).
"""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.lms import demo


class DemoCommand(BaseCommand):
    help = "Base class for demo seed/reset commands; requires GRADELY_DEMO_MODE=1."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--password",
            default=demo.DEMO_PASSWORD,
            help="Password set on the fixture login accounts.",
        )

    def _require_demo_mode(self) -> None:
        if not settings.DEMO_MODE:
            raise CommandError(
                "Demo mode is disabled. Set GRADELY_DEMO_MODE=1 to run demo "
                "commands; never enable it where live LMS writes are possible."
            )

    def _run(self, summary: dict[str, int]) -> None:
        for key, value in summary.items():
            self.stdout.write(f"  {key}: {value}")
        self.stdout.write(self.style.SUCCESS("Demo data ready."))
