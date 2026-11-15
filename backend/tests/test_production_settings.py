"""Production-mode settings checks.

Cookie/TLS flags are derived from environment variables at settings import
time, so these tests run a fresh interpreter with a scrubbed environment.
"""

import os
import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent

_PROBE = (
    "import config.settings as s; "
    "print(s.DEBUG, s.SESSION_COOKIE_SECURE, s.CSRF_COOKIE_SECURE, "
    "s.SESSION_COOKIE_HTTPONLY, s.SECURE_SSL_REDIRECT)"
)


def _run_probe(extra_env: dict[str, str], remove: tuple[str, ...] = ()) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("DJANGO_") and k not in remove}
    env.update({"DJANGO_SECRET_KEY": "test-secret", **extra_env})
    result = subprocess.run(
        [sys.executable, "-c", _PROBE],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def test_production_defaults_secure_cookies_and_redirect() -> None:
    """DEBUG off + no cookie overrides => Secure cookies, HttpOnly, SSL redirect."""
    assert _run_probe({}) == "False True True True True"


def test_debug_mode_keeps_cookies_non_secure_for_local_dev() -> None:
    assert _run_probe({"DJANGO_DEBUG": "1"}) == "True False False True False"


def test_blank_flag_values_fall_back_to_production_defaults() -> None:
    """Blank env values (as in .env.example) must not override secure defaults."""
    assert (
        _run_probe(
            {
                "DJANGO_SESSION_COOKIE_SECURE": "",
                "DJANGO_CSRF_COOKIE_SECURE": "  ",
                "DJANGO_SECURE_SSL_REDIRECT": "",
            }
        )
        == "False True True True True"
    )


def test_explicit_cookie_override_is_respected() -> None:
    """An operator may explicitly disable Secure cookies (e.g. non-TLS proxy)."""
    assert (
        _run_probe({"DJANGO_SESSION_COOKIE_SECURE": "0", "DJANGO_CSRF_COOKIE_SECURE": "0"})
        == "False False False True True"
    )
