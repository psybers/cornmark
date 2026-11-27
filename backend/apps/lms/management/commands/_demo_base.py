"""Shared guard for demo management commands.

Demo seed/reset only run when the deployment explicitly enables demo mode
(``CORNMARK_DEMO_MODE=1`` → ``settings.DEMO_MODE``), is not a production
configuration (``settings.DEBUG`` off means production posture: mandatory
secret key, secure cookies, SSL redirect), *and* targets a local database.
Demo mode is off by default and must never be enabled where live LMS
writes are possible, so these commands refuse to touch any database
without all three conditions (PLAN.md Phase 1, issue #11).
"""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.lms import demo

# Hosts considered local development targets for demo seed/reset. A
# configured DATABASE_URL pointing anywhere else (staging, production,
# a remote dev host) is refused even with demo mode and debug enabled.
_LOCAL_DB_HOSTS = {"", "localhost", "127.0.0.1", "::1"}


class DemoCommand(BaseCommand):
    help = (
        "Base class for demo seed/reset commands; requires "
        "CORNMARK_DEMO_MODE=1, DEBUG, and a local database."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--password",
            default=demo.DEMO_PASSWORD,
            help="Password set on the fixture login accounts.",
        )

    def _require_demo_mode(self) -> None:
        if not settings.DEMO_MODE:
            raise CommandError(
                "Demo mode is disabled. Set CORNMARK_DEMO_MODE=1 to run demo "
                "commands; never enable it where live LMS writes are possible."
            )
        if not settings.DEBUG:
            raise CommandError(
                "Demo seed/reset refuse to run with DEBUG disabled; "
                "production databases are not demo-resettable."
            )
        db_host = settings.DATABASES["default"].get("HOST") or ""
        if db_host not in _LOCAL_DB_HOSTS:
            raise CommandError(
                "Demo seed/reset only run against a local development "
                f"database; configured host '{db_host}' is refused."
            )

    def _run(self, summary: dict[str, int]) -> None:
        for key, value in summary.items():
            self.stdout.write(f"  {key}: {value}")
        self.stdout.write(self.style.SUCCESS("Demo data ready."))
