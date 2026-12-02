"""Print the LTI 1.3 platform registration JSON for CornMark.

Emits the document a platform admin pastes when registering CornMark
as an LTI tool — Canvas Developer Keys → + Key → LTI Key → "Paste
JSON". See docs/lti-platform-setup.md step 2.

The public base URL comes from ``--base-url`` or, when omitted,
``CORNMARK_LTI_TOOL_ISSUER`` (the same override used for tool-signed
JWTs behind a proxy). Platform-assigned values (client id, deployment
id) are not in the document — collect them after saving the key.
"""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.lms import lti_config


class Command(BaseCommand):
    help = (
        "Print the LTI 1.3 tool registration JSON to paste into the "
        "platform (e.g. Canvas Developer Key → LTI Key → Paste JSON)."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--base-url",
            default="",
            help=(
                "Public https origin CornMark is reachable at "
                "(e.g. https://cornmark.example.com). Defaults to "
                "CORNMARK_LTI_TOOL_ISSUER."
            ),
        )
        parser.add_argument(
            "--platform",
            choices=["canvas"],
            default="canvas",
            help="Target platform config format (currently only 'canvas').",
        )

    def handle(self, *args: object, **options: object) -> None:
        base_url = str(options["base_url"]) or str(getattr(settings, "LTI_TOOL_ISSUER", "") or "")
        if not base_url:
            raise CommandError(
                "No public base URL: pass --base-url or set CORNMARK_LTI_TOOL_ISSUER."
            )
        try:
            origin = lti_config.normalize_base_url(base_url)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        if not getattr(settings, "LTI_TOOL_PRIVATE_KEY", ""):
            self.stderr.write(
                "Warning: CORNMARK_LTI_TOOL_PRIVATE_KEY is not set — the "
                "JWKS endpoint will 503 until a tool key is configured."
            )
        config = lti_config.canvas_config(origin)
        self.stdout.write(lti_config.dumps(config))
