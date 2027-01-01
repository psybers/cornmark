"""Django settings for CornMark.

Environment variables are documented in the repository-root .env.example.
Never commit real secrets; development defaults exist only for local use.
"""

import os
from pathlib import Path
from urllib.parse import quote, urlsplit

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from kombu import Exchange, Queue  # type: ignore[attr-defined]

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if os.environ.get("DJANGO_DEBUG", "").lower() in {"1", "true", "yes"}:
        SECRET_KEY = "django-insecure-dev-only-key-do-not-use-in-production"
    else:
        raise ImproperlyConfigured(
            "DJANGO_SECRET_KEY must be set when DJANGO_DEBUG is not enabled."
        )


def _env_flag(name: str, default: bool = False) -> bool:
    """Parse a boolean environment variable.

    Unset or blank values fall back to `default`; explicit ``0``/``false``
    disable and ``1``/``true``/``yes`` enable.
    """
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes"}


def _env_int(name: str, default: int) -> int:
    """Parse an integer environment variable.

    Unset or blank values fall back to `default`.
    """
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return int(raw.strip())


def _env_str(name: str, default: str) -> str:
    """Return a string environment variable.

    Unset or blank values fall back to `default`.
    """
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip()


DEBUG = _env_flag("DJANGO_DEBUG")

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]


# Public application origin used in externally visible links (password reset
# emails). Bearer links must never depend on Host-header/proxy correctness
# outside debug mode, so production startup fails without this explicit value.
# Plain HTTP is accepted only for the localhost reference deployment; real
# deployments must use the externally visible HTTPS origin.
def _validated_app_origin(value: str) -> str:
    origin = value.rstrip("/")
    try:
        parsed = urlsplit(origin)
        # Accessing .port validates numeric/range syntax.
        _ = parsed.port
    except ValueError as exc:
        raise ImproperlyConfigured("CORNMARK_APP_ORIGIN must be a valid http(s) origin.") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or any(char.isspace() for char in parsed.netloc)
        or len(origin) > 300
    ):
        raise ImproperlyConfigured("CORNMARK_APP_ORIGIN must be a valid http(s) origin.")
    local_hosts = {"localhost", "127.0.0.1", "::1"}
    if not DEBUG and parsed.scheme != "https" and parsed.hostname.lower() not in local_hosts:
        raise ImproperlyConfigured("CORNMARK_APP_ORIGIN must use https outside local development.")
    return origin


APP_ORIGIN = _env_str("CORNMARK_APP_ORIGIN", "")
if APP_ORIGIN:
    APP_ORIGIN = _validated_app_origin(APP_ORIGIN)
elif not DEBUG:
    raise ImproperlyConfigured("CORNMARK_APP_ORIGIN must be set when DJANGO_DEBUG is not enabled.")

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "rest_framework",
    "drf_spectacular",
    "apps.accounts",
    "apps.courses",
    "apps.core",
    "apps.lms",
    "apps.jobs",
    "apps.assessment_packages",
    "apps.exams",
    "apps.assignments",
    "apps.grading",
    "apps.grouping",
    "apps.projects",
    "apps.pdfassignments",
    "apps.quizzes",
    "apps.penalties",
    "apps.notifications",
    "apps.runner",
]

MIDDLEWARE = [
    "config.middleware.RequestIDMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


def _service_url(scheme: str, user: str, password: str, host: str, port: str, path: str) -> str:
    """Build a connection URL with percent-encoded credentials.

    Compose passes DB_*/AMQP_* components so passwords may contain
    URI-reserved characters; encoding here keeps the URL valid.
    """
    credentials = f"{quote(user, safe='')}:{quote(password, safe='')}"
    return f"{scheme}://{credentials}@{host}:{port}{path}"


_database_url = os.environ.get("DATABASE_URL")
if not _database_url and os.environ.get("DB_HOST"):
    _database_url = _service_url(
        "postgres",
        os.environ.get("DB_USER", "cornmark"),
        os.environ.get("DB_PASSWORD", ""),
        os.environ["DB_HOST"],
        os.environ.get("DB_PORT", "5432"),
        f"/{quote(os.environ.get('DB_NAME', 'cornmark'), safe='')}",
    )

DATABASES = {
    "default": dj_database_url.parse(
        _database_url or "postgres://cornmark:cornmark@localhost:5432/cornmark"
    )
}
DATABASES["default"]["ATOMIC_REQUESTS"] = False

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.BCryptSHA256PasswordHasher",
    "django.contrib.auth.hashers.ScryptPasswordHasher",
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Same-origin production routing (ADR 0013): the built React app lives in
# frontend/dist (or DJANGO_FRONTEND_DIST inside the container). Vite emits
# assets under /static/ in production builds; collectstatic copies them
# into STATIC_ROOT where WhiteNoise serves them. The directory is only
# added to STATICFILES_DIRS when it exists so dev checkouts without a
# frontend build still work.
FRONTEND_DIST_DIR = Path(
    os.environ.get("DJANGO_FRONTEND_DIST", BASE_DIR.parent / "frontend" / "dist")
)
STATICFILES_DIRS = [FRONTEND_DIST_DIR] if FRONTEND_DIST_DIR.is_dir() else []

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        # Compressed (pre-gzipped) but non-manifest storage: Vite already
        # content-hashes frontend assets, and the admin must render in
        # tests/dev without requiring collectstatic first.
        "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"
    },
}

# Private storage root for PDFs/crops and other non-public files. Never
# served by the static pipeline; per-file authorization arrives with the
# file-serving endpoints in later phases.
PRIVATE_FILE_ROOT = Path(os.environ.get("DJANGO_PRIVATE_FILE_ROOT", BASE_DIR / "private-files"))

# Celery/RabbitMQ (ADR 0009/0013). Eager mode is for tests/local checks
# only; real broker behavior is verified through Compose.
_broker_url = os.environ.get("CELERY_BROKER_URL")
if not _broker_url and os.environ.get("AMQP_HOST"):
    _broker_url = _service_url(
        "amqp",
        os.environ.get("AMQP_USER", "guest"),
        os.environ.get("AMQP_PASSWORD", "guest"),
        os.environ["AMQP_HOST"],
        os.environ.get("AMQP_PORT", "5672"),
        f"/{quote(os.environ.get('AMQP_VHOST', '/'), safe='')}",
    )

CELERY_BROKER_URL = _broker_url or "amqp://guest:guest@localhost:5672//"
CELERY_TASK_ALWAYS_EAGER = _env_flag("CELERY_TASK_ALWAYS_EAGER")
CELERY_TASK_EAGER_PROPAGATES = True
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]

# Global execution policy for ordinary non-job Celery tasks (ADR 0017):
# late acks + reject-on-worker-lost give at-least-once redelivery. The
# durable job wrappers opt out and acknowledge on consumer receipt (ADR
# 0148). Deployment keeps those wrappers on worker processes separate
# from ordinary late-acked tasks: otherwise an ordinary delivery reserved
# behind a multi-hour job in the same pool could still hit RabbitMQ's
# acknowledgement timeout. Here ``sync``/``heavy``/``runner`` are job-only
# queues; ordinary account/beat/notification work uses the default
# ``celery`` queue, and standalone page-text OCR uses ``extract``. The
# explicit job routes precede the wildcard (first match wins).
CELERY_TASK_ROUTES = {
    "accounts.*": {"queue": "celery"},
    "jobs.run_job": {"queue": "sync"},
    "jobs.run_job_heavy": {"queue": "heavy"},
    "jobs.run_job_runner": {"queue": "runner"},
    "jobs.sweep_dispatch": {"queue": "celery"},
    "lms.extract_page_texts": {"queue": "extract"},
    "jobs.*": {"queue": "sync"},
}
CELERY_TASK_DEFAULT_DELIVERY_MODE = "persistent"
CELERY_TASK_QUEUES = (
    # Default queue for unrouted tasks (e.g. core.smoke); plain
    # `celery worker` consumes all declared queues.
    Queue(  # type: ignore[no-untyped-call]
        "celery",
        Exchange("celery", type="direct"),  # type: ignore[no-untyped-call]
        routing_key="celery",
    ),
    # Durable routine job-trigger queue (job wrappers only in the
    # reference deployment); consumed by the dedicated `job-worker`.
    Queue(  # type: ignore[no-untyped-call]
        "sync",
        Exchange("sync", type="direct"),  # type: ignore[no-untyped-call]
        routing_key="sync",
    ),
    # Durable CPU-bound PDF/OCR job-trigger queue (e.g. exams.ocr_match,
    # ADR 0023); consumed by the dedicated `heavy-worker` / `-Q heavy`.
    Queue(  # type: ignore[no-untyped-call]
        "heavy",
        Exchange("heavy", type="direct"),  # type: ignore[no-untyped-call]
        routing_key="heavy",
    ),
    # Standalone per-file page-text extraction remains late-acked and is
    # isolated from long job triggers; consumed by `extract-worker`.
    Queue(  # type: ignore[no-untyped-call]
        "extract",
        Exchange("extract", type="direct"),  # type: ignore[no-untyped-call]
        routing_key="extract",
    ),
    # Code-project execution dispatch (M5, ADR 0039): job kinds that call
    # the isolated runner service publish here so sandbox waits cannot
    # starve routine or heavy work; consumed by `runner-worker`.
    Queue(  # type: ignore[no-untyped-call]
        "runner",
        Exchange("runner", type="direct"),  # type: ignore[no-untyped-call]
        routing_key="runner",
    ),
)
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_BEAT_SCHEDULE = {
    "sweep-undispatched-jobs": {
        "task": "jobs.sweep_dispatch",
        "schedule": 30.0,
    },
    # Delete expired generated exports and staged import packages; rows
    # remain as job/result metadata, but answer-key-bearing bytes do not.
    "assessment-packages-cleanup-artifacts": {
        "task": "assessment_packages.cleanup_artifacts",
        "schedule": 300.0,
    },
    # ADR 0044: recover env builds lost to transport failures (503
    # busy/build_timeout, runner restarts) so deferred attempts and
    # regrades are not parked indefinitely.
    "sweep-env-builds": {
        "task": "projects.sweep_env_builds",
        "schedule": 300.0,
    },
    # Email learners when a quiz/PDF assignment/code project crosses its
    # effective open time (dedupe-keyed, so the 15-minute lookback is safe).
    "notifications-sweep-open-windows": {
        "task": "notifications.sweep_open_windows",
        "schedule": 60.0,
    },
    # Recover durable learner decision/receipt emails after broker or
    # worker failures; task messages contain outbox IDs only.
    "notifications-sweep-outbox-dispatches": {
        "task": "notifications.sweep_outbox_dispatches",
        "schedule": 30.0,
    },
    # Opt-in learner deadline reminders (ADR 0141): scan for effective
    # deadlines entering the 24-hour lead window; dedupe keys embed the
    # exact deadline so overlapping scans never double-mail.
    "notifications-sweep-deadline-reminders": {
        "task": "notifications.sweep_deadline_reminders",
        "schedule": 900.0,
    },
    # Opt-in daily/weekly learner deadline digests (ADR 0141): hourly scan;
    # digests go out at the first run at/after the configured UTC hour
    # (weekly on Monday), deduped per period.
    "notifications-send-due-digests": {
        "task": "notifications.send_due_digests",
        "schedule": 3600.0,
    },
    # Recover password-reset email dispatch intents after broker/publication
    # failure; task messages carry only PasswordResetRequest IDs.
    "accounts-sweep-password-reset-dispatches": {
        "task": "accounts.sweep_password_reset_dispatches",
        "schedule": 30.0,
    },
    # Auto-submit quiz attempts whose optional time limit has elapsed,
    # including learners who navigated away (lazy expiry covers reads).
    "quizzes-submit-expired-attempts": {
        "task": "quizzes.submit_expired_attempts",
        "schedule": 30.0,
    },
}

# Portable assessment-package import/export artifacts. Uploads and generated
# ZIPs are bounded before parsing; uncompressed content is separately capped
# to reject zip bombs. Retention is enforced by assessment_packages artifact
# cleanup plus the private-file orphan sweep.
ASSESSMENT_PACKAGE_MAX_BYTES = _env_int("ASSESSMENT_PACKAGE_MAX_BYTES", 150 * 1024 * 1024)
ASSESSMENT_PACKAGE_MAX_UNCOMPRESSED_BYTES = _env_int(
    "ASSESSMENT_PACKAGE_MAX_UNCOMPRESSED_BYTES", 300 * 1024 * 1024
)
ASSESSMENT_PACKAGE_IMPORT_RETENTION_HOURS = _env_int("ASSESSMENT_PACKAGE_IMPORT_RETENTION_HOURS", 4)
ASSESSMENT_PACKAGE_EXPORT_RETENTION_HOURS = _env_int(
    "ASSESSMENT_PACKAGE_EXPORT_RETENTION_HOURS", 24
)

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Django REST Framework: session auth + CSRF, authenticated by default.
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "config.authentication.CornMarkSessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
    "EXCEPTION_HANDLER": "config.exceptions.exception_handler",
    # Login/registration throttling: attempts per minute per IP (see
    # .env.example). Registration is the M5 public self-signup surface.
    "DEFAULT_THROTTLE_RATES": {
        "login": _env_str("DJANGO_LOGIN_THROTTLE_RATE", "10/min"),
        "registration": _env_str("DJANGO_REGISTRATION_THROTTLE_RATE", "10/min"),
        "password_change": _env_str("DJANGO_PASSWORD_CHANGE_THROTTLE_RATE", "10/min"),
        "password_reset": _env_str("DJANGO_PASSWORD_RESET_THROTTLE_RATE", "5/min"),
    },
    # Decimal points serialize as strings in JSON (PLAN.md API contract).
    "COERCE_DECIMAL_TO_STRING": True,
}

# API CSRF failures return the JSON error envelope, not Django's HTML page.
CSRF_FAILURE_VIEW = "config.views.csrf_failure"

SPECTACULAR_SETTINGS = {
    "TITLE": "CornMark API",
    "DESCRIPTION": "CornMark grading application API",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "POSTPROCESSING_HOOKS": [
        "config.api_schema.add_standard_error_responses",
    ],
}

# Cookies are Secure by default outside debug mode (PLAN.md requires secure
# session cookies in production); set the env vars only to override.
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = _env_flag("DJANGO_SESSION_COOKIE_SECURE", default=not DEBUG)
CSRF_COOKIE_SECURE = _env_flag("DJANGO_CSRF_COOKIE_SECURE", default=SESSION_COOKIE_SECURE)
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = _env_int("DJANGO_SESSION_COOKIE_AGE", 60 * 60 * 24)
# Django password-reset tokens are bearer links; keep their lifetime explicit
# and short rather than relying on Django's multi-day default.
PASSWORD_RESET_TIMEOUT = _env_int("DJANGO_PASSWORD_RESET_TIMEOUT", 60 * 60)
# Slide the expiry forward on each request so active users stay signed in.
SESSION_SAVE_EVERY_REQUEST = True

# Fernet key encrypting secrets at rest — LMS provider tokens and course
# join invite codes (ADR 0059). Generate with `uv run python -c "from
# cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
# Required for credentialed (token-based) connections and for course join
# invites; the fake provider needs none.
LMS_TOKEN_KEY = _env_str("CORNMARK_LMS_TOKEN_KEY", "")
# Comma-separated approved LMS API hosts. A connection's base_url and any
# file-download URL must resolve to one of these hosts over https.
LMS_ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("CORNMARK_LMS_ALLOWED_HOSTS", "").split(",")
    if host.strip()
]
# Cached LMS metadata older than this is flagged stale in the UI (P02-03).
LMS_SYNC_STALE_SECONDS = _env_int("CORNMARK_LMS_SYNC_STALE_SECONDS", 24 * 60 * 60)
# OAuth 2.0 providers (e.g. D2L Brightspace, ADR pending): the registered
# OAuth app's client credentials, one app per LMS instance. The redirect
# URI sent to the provider defaults to the request's absolute callback
# URL; set CORNMARK_LMS_OAUTH_REDIRECT_URI when the public API URL
# differs from what Django sees (reverse proxies).
D2L_CLIENT_ID = _env_str("CORNMARK_D2L_CLIENT_ID", "")
D2L_CLIENT_SECRET = _env_str("CORNMARK_D2L_CLIENT_SECRET", "")
# Blackboard Learn REST API integration: the registered app's Key and
# Secret (one integration per Learn instance, enabled by a site admin).
BLACKBOARD_CLIENT_ID = _env_str("CORNMARK_BLACKBOARD_CLIENT_ID", "")
BLACKBOARD_CLIENT_SECRET = _env_str("CORNMARK_BLACKBOARD_CLIENT_SECRET", "")
LMS_OAUTH_REDIRECT_URI = _env_str("CORNMARK_LMS_OAUTH_REDIRECT_URI", "")
# LTI 1.3 tool identity (ADR 0096): the tool's RSA private key (PEM) used
# to sign Deep Linking responses and OAuth2 private_key_jwt client
# assertions, plus the key id published in the JWKS endpoint. Generate
# with `openssl genrsa 2048` / `openssl rsa -pubout`. The public JWKS is
# served at /api/v1/lti/jwks.json for platform registration.
LTI_TOOL_PRIVATE_KEY = _env_str("CORNMARK_LTI_TOOL_PRIVATE_KEY", "")
LTI_TOOL_KID = _env_str("CORNMARK_LTI_TOOL_KID", "cornmark-lti-1")
# Public issuer URL of this CornMark deployment used as the `iss` claim
# in tool-signed JWTs; falls back to the request's absolute URI when unset.
LTI_TOOL_ISSUER = _env_str("CORNMARK_LTI_TOOL_ISSUER", "")
# Imported submission-PDF limits enforced by the file-import job (P02-06).
# The byte cap bounds download buffering; the page cap bounds downstream
# PDF/OCR processing. Both are configurable because scanned exam packets
# vary widely by institution.
LMS_MAX_FILE_BYTES = _env_int("CORNMARK_LMS_MAX_FILE_BYTES", 50 * 1024 * 1024)
LMS_MAX_FILE_PAGES = _env_int("CORNMARK_LMS_MAX_FILE_PAGES", 200)
# PDF parsing runs in a resource-limited subprocess (apps/lms/pdf_sandbox)
# so pathological files cannot exhaust the worker: the parent polls the
# child's RSS against LMS_PDF_MAX_MEMORY_BYTES and kills it past the
# limit, while the child applies RLIMIT_CPU plus best-effort
# RLIMIT_AS/RLIMIT_DATA (enforced on Linux; RSS polling covers macOS)
# and the parent enforces LMS_PDF_TIMEOUT_SECONDS wall-clock. The memory
# figure covers the child's whole resident set (interpreter + pypdf +
# parsed structures).
LMS_PDF_MAX_MEMORY_BYTES = _env_int("CORNMARK_LMS_PDF_MAX_MEMORY_BYTES", 1024 * 1024 * 1024)
LMS_PDF_TIMEOUT_SECONDS = _env_int("CORNMARK_LMS_PDF_TIMEOUT_SECONDS", 60)

# PDFium page rendering/crop extraction runs in a resource-limited
# subprocess (apps/exams/render_sandbox) with the same dual enforcement
# as PDF parsing: the parent polls the child's RSS against
# EXAM_RENDER_MAX_MEMORY_BYTES and kills it past the limit, while the
# child applies RLIMIT_CPU plus best-effort RLIMIT_AS/RLIMIT_DATA, and
# the parent enforces EXAM_RENDER_TIMEOUT_SECONDS wall-clock. Rendered
# output is additionally capped at 4 MP inside the sandbox
# (apps/exams/render_core).
EXAM_RENDER_MAX_MEMORY_BYTES = _env_int("CORNMARK_EXAM_RENDER_MAX_MEMORY_BYTES", 1024 * 1024 * 1024)
EXAM_RENDER_TIMEOUT_SECONDS = _env_int("CORNMARK_EXAM_RENDER_TIMEOUT_SECONDS", 60)

# OCR inference bounds (P03-05): the sandbox child applies RLIMIT_CPU
# plus best-effort address-space rlimits; the parent polls RSS and
# enforces EXAM_OCR_TIMEOUT_SECONDS wall-clock, mirroring the render
# sandbox. Sized for RapidOCR/PP-OCRv6 ONNX models (~31 MB) plus
# onnxruntime working set per packet's crop set.
EXAM_OCR_MAX_MEMORY_BYTES = _env_int("CORNMARK_EXAM_OCR_MAX_MEMORY_BYTES", 1536 * 1024 * 1024)
EXAM_OCR_TIMEOUT_SECONDS = _env_int("CORNMARK_EXAM_OCR_TIMEOUT_SECONDS", 120)

# Answer-grouping mark analysis bounds (ADR 0050): option-box detection
# on the blank template region and per-option mark measurement on
# student crops run in a resource-limited subprocess
# (apps/grouping/marks_sandbox) with the same dual enforcement as the
# render/OCR sandboxes — the parent polls RSS and enforces
# GROUPING_MARKS_TIMEOUT_SECONDS wall-clock. numpy/PIL only; no model
# inference, so the bounds are tighter than OCR's.
GROUPING_MARKS_MAX_MEMORY_BYTES = _env_int(
    "CORNMARK_GROUPING_MARKS_MAX_MEMORY_BYTES", 1024 * 1024 * 1024
)
GROUPING_MARKS_TIMEOUT_SECONDS = _env_int("CORNMARK_GROUPING_MARKS_TIMEOUT_SECONDS", 60)

# Answers within one grouping run are independent, so the heavy
# worker may process a small bounded number concurrently inside the run's
# single job delivery. Each item still spawns its own resource-limited
# render/OCR/mark subprocesses; the job runner enforces the registry's
# hard maximum of 8. Keep this aligned with host CPU and memory capacity.
GROUPING_ITEM_PARALLELISM = _env_int("CORNMARK_GROUPING_ITEM_PARALLELISM", 4)

# Code projects (M5, Phase 15+): operator-set bounds recorded into each
# published ProjectVersion's environment snapshot and enforced by the
# authoring/execution phases that follow.
CODE_PROJECT_PYTHON_VERSION = _env_str("CORNMARK_CODE_PROJECT_PYTHON_VERSION", "3.13")
# JDK feature release for Java code projects (eclipse-temurin:{ver}-jdk).
CODE_PROJECT_JAVA_VERSION = _env_str("CORNMARK_CODE_PROJECT_JAVA_VERSION", "25")
# Kotlin compiler/runtime release for Kotlin code projects
# (backend/sandbox.kotlin.Dockerfile, ADR 0104).
CODE_PROJECT_KOTLIN_VERSION = _env_str("CORNMARK_CODE_PROJECT_KOTLIN_VERSION", "2.4.21")
# GCC major version for C code projects (debian:<rel>-slim toolchain).
CODE_PROJECT_C_VERSION = _env_str("CORNMARK_CODE_PROJECT_C_VERSION", "14")
# GCC major version for C++ code projects (ADR 0062); shares the C
# sandbox image, so it should name the same GCC major.
CODE_PROJECT_CPP_VERSION = _env_str("CORNMARK_CODE_PROJECT_CPP_VERSION", "14")
# Node.js major version for JavaScript code projects (node:{ver} image, ADR 0088).
CODE_PROJECT_JAVASCRIPT_VERSION = _env_str("CORNMARK_CODE_PROJECT_JAVASCRIPT_VERSION", "22")
# Node.js major version for TypeScript code projects (node:{ver} image +
# baked tsc, ADR 0090); shares the JavaScript toolchain pin.
CODE_PROJECT_TYPESCRIPT_VERSION = _env_str("CORNMARK_CODE_PROJECT_TYPESCRIPT_VERSION", "22")
# GHC version for Haskell code projects (backend/sandbox.haskell.Dockerfile,
# ADR 0092); the runner image tag is RUNNER_HASKELL_IMAGE_TEMPLATE:haskell{version}.
CODE_PROJECT_HASKELL_VERSION = _env_str("CORNMARK_CODE_PROJECT_HASKELL_VERSION", "9.12.4")
# Racket release for Racket code projects (racket/racket:<ver>-full,
# ADR 0093); the "-full" variant is required for raco pkg/make/setup.
CODE_PROJECT_RACKET_VERSION = _env_str("CORNMARK_CODE_PROJECT_RACKET_VERSION", "9.3")
# SWI-Prolog major version for Prolog code projects (ADR 0094); Debian
# trixie ships the 9.x series via the swi-prolog package.
CODE_PROJECT_PROLOG_VERSION = _env_str("CORNMARK_CODE_PROJECT_PROLOG_VERSION", "9")
# Go major.minor toolchain version for Go code projects
# (golang:{ver}-bookworm image); the runner image tag is
# RUNNER_GO_IMAGE_TEMPLATE:go{version}.
CODE_PROJECT_GO_VERSION = _env_str("CORNMARK_CODE_PROJECT_GO_VERSION", "1.25")
# Swift toolchain version for Swift code projects (backend/sandbox.swift.Dockerfile,
# ADR 0107); the official swift:<ver>-noble image must ship this release —
# "6.4" tracks the 6.4.x patch line, "6.4.3" pins it exactly.
CODE_PROJECT_SWIFT_VERSION = _env_str("CORNMARK_CODE_PROJECT_SWIFT_VERSION", "6.4")
# Rust toolchain version for Rust code projects (backend/sandbox.rust.Dockerfile,
# ADR 0108); the official rust:<ver>-slim-bookworm image must ship this
# release — "1.85.0" pins the exact release.
CODE_PROJECT_RUST_VERSION = _env_str("CORNMARK_CODE_PROJECT_RUST_VERSION", "1.85.0")
CODE_PROJECT_DEFAULT_TEST_TIMEOUT_SECONDS = _env_int(
    "CORNMARK_CODE_PROJECT_DEFAULT_TEST_TIMEOUT_SECONDS", 60
)
CODE_PROJECT_MAX_TEST_TIMEOUT_SECONDS = _env_int(
    "CORNMARK_CODE_PROJECT_MAX_TEST_TIMEOUT_SECONDS", 600
)
CODE_PROJECT_MAX_TESTS = _env_int("CORNMARK_CODE_PROJECT_MAX_TESTS", 200)
CODE_PROJECT_MAX_CRITERIA = _env_int("CORNMARK_CODE_PROJECT_MAX_CRITERIA", 100)
CODE_PROJECT_MAX_PACKAGE_REQUIREMENTS = _env_int(
    "CORNMARK_CODE_PROJECT_MAX_PACKAGE_REQUIREMENTS", 50
)
CODE_PROJECT_MAX_TEST_CASES = _env_int("CORNMARK_CODE_PROJECT_MAX_TEST_CASES", 100)
# Whole-upload cap for student submissions (P16-02); must not exceed the
# runner's decoded-archive bound (RUNNER_MAX_ARCHIVE_BYTES, 8 MiB).
CODE_PROJECT_MAX_SUBMISSION_BYTES = _env_int(
    "CORNMARK_CODE_PROJECT_MAX_SUBMISSION_BYTES", 8 * 1024 * 1024
)

# Isolated code runner (M5, Phase 16, ADR 0039): the application reaches
# the dedicated execution service only over its narrow HTTP contract.
# The runner is a separate container/host with no shared filesystem,
# credentials, broker, or database sockets; it fails closed when gVisor
# (runsc) is unavailable. ``CODE_RUNNER_URL`` points at the service
# (Compose service name ``runner`` by default; set a remote host URL for
# the separate-host topology). ``CODE_RUNNER_TOKEN`` must match the
# runner's RUNNER_AUTH_TOKEN when the operator enables it.
CODE_RUNNER_URL = _env_str("CORNMARK_CODE_RUNNER_URL", "http://runner:8080")
CODE_RUNNER_TOKEN = _env_str("CORNMARK_CODE_RUNNER_TOKEN", "")
# HTTP timeout must exceed the runner's own worst-case wall clock
# (RUNNER_MAX_RUN_SECONDS plus the longest language-specific package
# bound — Haskell's 1800-second cold-build default) plus slack.
CODE_RUNNER_TIMEOUT_SECONDS = _env_int("CORNMARK_CODE_RUNNER_TIMEOUT_SECONDS", 3700)
# HTTP timeout for env-image builds (ADR 0044); must exceed the
# runner's RUNNER_ENV_BUILD_TIMEOUT_SECONDS plus slack.
CODE_RUNNER_ENV_BUILD_TIMEOUT_SECONDS = _env_int(
    "CORNMARK_CODE_RUNNER_ENV_BUILD_TIMEOUT_SECONDS", 1900
)

# Student self-registration (M5, ADR 0038): when set, only email
# addresses whose domain — the part after the last "@" — exactly matches
# one of these comma-separated values (case-insensitive) may submit a
# registration or join via an invite. Empty disables the restriction.
# Applies only when a registration is (re)submitted — already-approved
# learner accounts may still join additional courses via invites, and
# staff accounts are created by the superadmin regardless of domain.
REGISTRATION_ALLOWED_EMAIL_DOMAINS = [
    domain.strip().lower()
    for domain in os.environ.get("CORNMARK_REGISTRATION_ALLOWED_EMAIL_DOMAINS", "").split(",")
    if domain.strip()
]

# Email notifications (apps.notifications): env-configured SMTP for
# production; the console backend is the debug default so local
# development needs no relay. Delivery is best-effort — failures are
# logged and never fail the triggering request.
EMAIL_BACKEND = _env_str(
    "DJANGO_EMAIL_BACKEND",
    "django.core.mail.backends.console.EmailBackend"
    if DEBUG
    else "django.core.mail.backends.smtp.EmailBackend",
)
EMAIL_HOST = _env_str("DJANGO_EMAIL_HOST", "localhost")
EMAIL_PORT = _env_int("DJANGO_EMAIL_PORT", 25)
EMAIL_HOST_USER = _env_str("DJANGO_EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = _env_str("DJANGO_EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = _env_flag("DJANGO_EMAIL_USE_TLS")
# Bound each SMTP attempt so a hung relay cannot stall a request or
# worker thread (notifications send synchronously on commit).
EMAIL_TIMEOUT = _env_int("DJANGO_EMAIL_TIMEOUT", 10)
DEFAULT_FROM_EMAIL = _env_str("DJANGO_DEFAULT_FROM_EMAIL", "CornMark <noreply@cornmark.local>")

# Demo mode (PLAN.md Phase 1): enables the guarded demo seed/reset commands
# and marks the deployment as offline-only. Off by default; must never be
# enabled where live LMS writes are possible.
DEMO_MODE = _env_flag("CORNMARK_DEMO_MODE")


def _version() -> str:
    """Software version stamp surfaced by the config endpoint (ADR 0134).

    Deployments stamp the image with CORNMARK_VERSION (see DEVELOPMENT.md);
    in a source checkout fall back to `git describe` so dev/test runs still
    report something meaningful. Never raises — "dev" is the last resort.
    """
    stamped = os.environ.get("CORNMARK_VERSION", "").strip()
    if stamped:
        return stamped
    try:
        import re
        import subprocess

        result = subprocess.run(
            ["git", "describe", "--tags", "--always", "--dirty"],
            cwd=BASE_DIR.parent,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            # Drop the commit hash like scripts/version.sh — the
            # commits-since-tag count pins the commit on linear main.
            described = result.stdout.strip()
            return re.sub(r"-g[0-9a-f]+(-dirty)?$", lambda m: m.group(1) or "", described)
    except Exception:
        pass
    return "dev"


VERSION = _version()

SECURE_SSL_REDIRECT = _env_flag("DJANGO_SECURE_SSL_REDIRECT", default=not DEBUG)
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
# HSTS is safe to default on outside debug because TLS termination and the
# SSL redirect are already enforced; operators may tune or disable it
# (e.g. 0) via DJANGO_SECURE_HSTS_SECONDS for non-standard proxy setups.
SECURE_HSTS_SECONDS = _env_int(
    "DJANGO_SECURE_HSTS_SECONDS", default=0 if DEBUG else 60 * 60 * 24 * 365
)
