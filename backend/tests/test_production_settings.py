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
    "s.SESSION_COOKIE_HTTPONLY, s.SECURE_SSL_REDIRECT, s.SECURE_HSTS_SECONDS)"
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
    assert _run_probe({}) == "False True True True True 31536000"


def test_debug_mode_keeps_cookies_non_secure_for_local_dev() -> None:
    assert _run_probe({"DJANGO_DEBUG": "1"}) == "True False False True False 0"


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
        == "False True True True True 31536000"
    )


def test_explicit_cookie_override_is_respected() -> None:
    """An operator may explicitly disable Secure cookies (e.g. non-TLS proxy)."""
    assert (
        _run_probe({"DJANGO_SESSION_COOKIE_SECURE": "0", "DJANGO_CSRF_COOKIE_SECURE": "0"})
        == "False False False True True 31536000"
    )


_URL_PROBE = (
    "import config.settings as s; "
    "print(s.DATABASES['default']['PASSWORD']); "
    "print(s.CELERY_BROKER_URL)"
)


def _run_url_probe(extra_env: dict[str, str]) -> str:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("DJANGO_")
        and not k.startswith("DB_")
        and not k.startswith("AMQP_")
        and k != "DATABASE_URL"
        and k != "CELERY_BROKER_URL"
    }
    env.update({"DJANGO_SECRET_KEY": "test-secret", **extra_env})
    result = subprocess.run(
        [sys.executable, "-c", _URL_PROBE],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    password, _, broker_url = result.stdout.strip().partition("\n")
    return f"{password}|{broker_url}"


def test_component_credentials_are_percent_encoded() -> None:
    """DB_*/AMQP_* components must produce valid URLs for reserved chars."""
    nasty = "p@ss/w#rd?x:y"
    db_password, _, broker_url = _run_url_probe(
        {
            "DB_HOST": "db",
            "DB_USER": "cornmark",
            "DB_PASSWORD": nasty,
            "DB_NAME": "cornmark",
            "AMQP_HOST": "rabbitmq",
            "AMQP_USER": "cornmark",
            "AMQP_PASSWORD": nasty,
            "AMQP_VHOST": "cornmark",
        }
    ).partition("|")
    # dj_database_url decodes the URL back into components; assert round-trip.
    assert db_password == nasty
    assert broker_url == ("amqp://cornmark:p%40ss%2Fw%23rd%3Fx%3Ay@rabbitmq:5672/cornmark")


def test_explicit_urls_win_over_components() -> None:
    _, _, broker_url = _run_url_probe(
        {
            "AMQP_HOST": "rabbitmq",
            "AMQP_PASSWORD": "ignored",
            "CELERY_BROKER_URL": "amqp://u:p@other:5672/v",
        }
    ).partition("|")
    assert broker_url == "amqp://u:p@other:5672/v"


_AGE_PROBE = "import config.settings as s; print(s.SESSION_COOKIE_AGE)"


def _run_age_probe(value: str | None) -> str:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("DJANGO_") and k != "DJANGO_SESSION_COOKIE_AGE"
    }
    env["DJANGO_SECRET_KEY"] = "test-secret"
    if value is not None:
        env["DJANGO_SESSION_COOKIE_AGE"] = value
    result = subprocess.run(
        [sys.executable, "-c", _AGE_PROBE],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def test_blank_session_cookie_age_falls_back_to_default() -> None:
    """A blank .env value must not crash settings import (P00-GATE finding)."""
    assert _run_age_probe("") == str(60 * 60 * 24)
    assert _run_age_probe("   ") == str(60 * 60 * 24)


def test_explicit_session_cookie_age_is_respected() -> None:
    assert _run_age_probe("3600") == "3600"


_RATE_PROBE = (
    "import config.settings as s; print(s.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']['login'])"
)


def _run_rate_probe(value: str | None) -> str:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("DJANGO_") and k != "DJANGO_LOGIN_THROTTLE_RATE"
    }
    env["DJANGO_SECRET_KEY"] = "test-secret"
    if value is not None:
        env["DJANGO_LOGIN_THROTTLE_RATE"] = value
    result = subprocess.run(
        [sys.executable, "-c", _RATE_PROBE],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def test_blank_login_throttle_rate_falls_back_to_default() -> None:
    """A blank .env value must not reach DRF's rate parser (P01-01 review)."""
    assert _run_rate_probe("") == "10/min"
    assert _run_rate_probe("   ") == "10/min"


def test_explicit_login_throttle_rate_is_respected() -> None:
    assert _run_rate_probe("5/min") == "5/min"
