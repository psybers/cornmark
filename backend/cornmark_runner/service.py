"""Runner service orchestration (P16-01, ADR 0039).

``RunnerService`` implements the narrow execution contract: validate →
prepare workspace → optional gVisor package-install container →
gVisor no-network execution container → evaluate outcomes in this
trusted process.

Isolation posture (fail closed, never degraded):

- every container runs with the gVisor ``runsc`` runtime; if it is not
  reported by ``docker info`` the request is refused with
  ``sandbox_unavailable`` — there is no runc fallback in normal
  operation. A dev-only opt-in (``RUNNER_ALLOW_RUNC``, never set
  outside local development) may fall back to plain ``runc`` when
  ``runsc`` is absent; it changes nothing but the container runtime;
- execution containers get ``--network none``, an unprivileged user,
  read-only root filesystem, tmpfs-backed scratch, and
  CPU/memory/PID/tmpfs bounds; the wall-clock limit is enforced by the
  Engine ``wait`` timeout plus ``kill`` (the whole container, including
  all descendants, dies with it);
- package-install containers join only the internal package network —
  no external route exists; the sole egress is the allowlisting proxy
  inside this service, restricted to the operator-approved index hosts;
- expected outputs and matcher expressions never enter the sandbox;
  the sanitized spec is deleted by the harness before student code runs.
"""

import ipaddress
import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from cornmark_runner import (
    archive,
    contract,
    debug,
    languages,
    literals,
    matchers,
    prologterm,
)
from cornmark_runner.dockerapi import DockerClient, DockerError
from cornmark_runner.languages.base import LanguageRuntime
from cornmark_runner.proxy import PackageProxy, proxy_env

SANDBOX_USER = "65534:65534"
PYTEST_VERSION = "9.2.0"
LOG_TAIL_CHARS = 4000
# Per-field bounds for the detail payloads persisted on TestRun.details
# (staff-facing; student serialization filters by reveal fields). The
# sandbox debug record keeps fuller log tails for staff inspection.
DETAIL_STREAM_CHARS = 8000
DETAIL_VALUE_CHARS = 2000
DETAIL_ARG_CHARS = 500
# Worker stdout interleaves student prints with the result-marker
# protocol line; the marker is harness plumbing, never program output.
_WORKER_MARKER_PREFIX = "__CORNMARK_RESULT__"


def _detail_tail(value: Any, limit: int = DETAIL_STREAM_CHARS) -> str:
    """Bounded tail of an observed stream (keeps the most recent output)."""
    text = str(value or "")
    return text if len(text) <= limit else "…" + text[-limit:]


def _detail_head(value: Any, limit: int = DETAIL_VALUE_CHARS) -> str:
    """Bounded head of an author/student-supplied value."""
    text = str(value or "")
    return text if len(text) <= limit else text[:limit] + "…"


def _clean_worker_stream(value: Any) -> str:
    """Worker stdout/stderr minus result-marker protocol lines.

    ``splitlines(keepends=True)`` preserves every other byte exactly —
    trailing newlines and ``\\r\\n`` endings survive, so the cleaned text
    still compares equal to an author's literal ``expected_stdout``.
    """
    return "".join(
        line
        for line in str(value or "").splitlines(keepends=True)
        if not line.startswith(_WORKER_MARKER_PREFIX)
    )


def _bounded_arguments(items: Any) -> list[str]:
    """Literal-source argument strings, each clipped for detail storage."""
    out: list[str] = []
    for item in items or []:
        source = item.get("literal", "") if isinstance(item, dict) else str(item)
        out.append(_detail_head(source, DETAIL_ARG_CHARS))
    return out


@dataclass(frozen=True)
class RunnerConfig:
    """Operator configuration, sourced from environment variables."""

    docker_socket: str = "/var/run/docker.sock"
    runtime: str = "runsc"
    # DEV-ONLY escape hatch: when truthy, the runner falls back to the
    # default ``runc`` container runtime if ``runtime`` is not registered
    # with Docker (e.g. macOS local development has no runsc). This
    # weakens the gVisor boundary — never set it outside local
    # development. See docs/operations.md §11 and ADR 0039.
    allow_runc: bool = False
    image_template: str = "cornmark-runner-sandbox:py{version}"
    # Per-language sandbox image naming: JavaRuntime formats its own
    # template (``java{version}``) since the Python-shaped default
    # cannot express it.
    java_image_template: str = "cornmark-runner-sandbox:java{version}"
    # Kotlin submissions format their own template (``kotlin{version}``)
    # since the Python-shaped default cannot express it (ADR 0104).
    kotlin_image_template: str = "cornmark-runner-sandbox:kotlin{version}"
    # C submissions format their own template (``c{version}``) since the
    # Python-shaped default cannot express it (ADR 0061).
    c_image_template: str = "cornmark-runner-sandbox:c{version}"
    # C++ shares the C sandbox image (g++ + baked GoogleTest), so the
    # default template is the same ``c{version}`` tag (ADR 0062).
    cpp_image_template: str = "cornmark-runner-sandbox:c{version}"
    # JavaScript formats its own template (``js{version}``) since the
    # Python-shaped default cannot express it (ADR 0094).
    javascript_image_template: str = "cornmark-runner-sandbox:js{version}"
    # TypeScript formats its own template (``ts{version}``) — same Node
    # major pin as JavaScript plus a baked tsc (ADR 0090).
    typescript_image_template: str = "cornmark-runner-sandbox:ts{version}"
    # Haskell formats its own template (``haskell{version}``) since the
    # Python-shaped default cannot express it (ADR 0092).
    haskell_image_template: str = "cornmark-runner-sandbox:haskell{version}"
    # Racket submissions format their own template (``racket{version}``)
    # since the Python-shaped default cannot express it (ADR 0093).
    racket_image_template: str = "cornmark-runner-sandbox:racket{version}"
    # Prolog formats its own template (``prolog{version}``) since the
    # Python-shaped default cannot express it (ADR 0094).
    prolog_image_template: str = "cornmark-runner-sandbox:prolog{version}"
    # Go formats its own template (``go{version}``) since the
    # Python-shaped default cannot express it.
    go_image_template: str = "cornmark-runner-sandbox:go{version}"
    # Swift formats its own template (``swift{version}``) since the
    # Python-shaped default cannot express it (ADR 0107).
    swift_image_template: str = "cornmark-runner-sandbox:swift{version}"
    # Rust formats its own template (``rust{version}``) since the
    # Python-shaped default cannot express it (ADR 0108).
    rust_image_template: str = "cornmark-runner-sandbox:rust{version}"
    # rustc/linking dwarf the other toolchains; the Rust runtime asks
    # for this bound on its sandbox stages instead of RUNNER_MEMORY
    # (ADR 0108). Docker size string.
    rust_memory: str = "4g"
    # Cold Hackage resolution compiles dozens of GHC packages. Keep that
    # language-specific cost out of the global memory/package bounds so
    # smaller languages retain tighter limits (ADR 0092).
    haskell_memory: str = "2g"
    # Host-visible directory for per-request workspaces. Bind-mount
    # sources are resolved by the Docker *daemon* on the host, so when
    # the runner itself runs containerized this must be a path mounted
    # into the runner container at the identical host path (Compose does
    # this). Empty falls back to the system temp dir — correct only
    # when the runner runs directly on the Docker host.
    work_dir: str = ""
    package_network: str = "cornmark-runner-pkg"
    package_index_url: str = "https://pypi.org/simple"
    package_allowed_hosts: tuple[str, ...] = (
        "pypi.org",
        "files.pythonhosted.org",
        "repo.maven.apache.org",
        "repo1.maven.org",
        "registry.npmjs.org",
        "hackage.haskell.org",
        "pkgs.racket-lang.org",
        "download.racket-lang.org",
        "mirror.racket-lang.org",
        "github.com",
        "proxy.golang.org",
        "sum.golang.org",
        "index.crates.io",
        "static.crates.io",
    )
    proxy_host: str = "runner"
    proxy_port: int = 8899
    max_concurrent: int = 2
    cpu: float = 1.0
    memory: str = "512m"
    pids: int = 256
    tmpfs_size: str = "256m"
    jt_tmpfs_size: str = "64m"
    # Package-install scratch is larger than execution scratch: pip
    # stages every downloaded wheel and pip-build-env overlay under
    # TMPDIR before installing, and dependency trees (e.g. scientific
    # stacks) routinely exceed the execution-stage bound.
    package_tmpfs_size: str = "1g"
    package_timeout_seconds: int = 600
    haskell_package_timeout_seconds: int = 1800
    # Prebuilt per-version environment images (ADR 0044): derived images
    # are tagged ``<env_image_prefix>:py<ver>-<reqhash>``; builds reuse
    # the isolated package stage then ``docker commit`` the layer.
    env_image_prefix: str = "cornmark-runner-env"
    env_build_timeout_seconds: int = 1800
    # Env builds are the heaviest runner operation; they get their own
    # small semaphore (independent of RUNNER_MAX_CONCURRENT runs) so a
    # burst of publishes cannot exhaust the host. Excess builds get
    # 503 busy — retryable, the app's lazy trigger re-enqueues.
    env_max_concurrent: int = 1
    # Env images younger than this are never pruned: closes the race
    # where a build commits its image just before the app records the
    # tag on the ProjectVersion.
    env_prune_grace_seconds: int = 3600
    max_run_seconds: int = 1800
    # Wall-clock bound for the optional per-language compilation stage
    # (languages whose LanguageRuntime.compile_argv returns argv; CPython
    # has none). Compile failures refund the attempt — see contract code
    # ``compile_error``.
    compile_timeout_seconds: int = 300
    # Post-compile bound on /work/build artifacts — mirrors the run
    # environment size sanity so a hostile submission cannot fill the
    # runner host disk through compiler output.
    compile_output_max_bytes: int = 2 * 1024 * 1024 * 1024
    max_test_timeout_seconds: int = 600
    max_output_bytes: int = 65536
    max_archive_bytes: int = 8 * 1024 * 1024
    auth_token: str = ""
    pytest_version: str = PYTEST_VERSION
    # Staff-only sandbox debug records (GET /v1/runs/{id}/debug). Records
    # live under <work_dir>/debug/<request_id>/ and may contain student
    # code output; retention is bounded by age and count, pruned on write.
    # Non-positive values disable that bound.
    debug_retention_seconds: int = 24 * 3600
    debug_max_records: int = 200

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "RunnerConfig":
        e = os.environ if env is None else env

        def s(name: str, default: str) -> str:
            v = e.get(name, "").strip()
            return v or default

        def i(name: str, default: int) -> int:
            try:
                return int(s(name, str(default)))
            except ValueError:
                return default

        def f(name: str, default: float) -> float:
            try:
                return float(s(name, str(default)))
            except ValueError:
                return default

        def b(name: str) -> bool:
            return s(name, "").lower() in {"1", "true", "yes", "on"}

        hosts = tuple(
            h.strip()
            for h in s(
                "RUNNER_PACKAGE_ALLOWED_HOSTS",
                "pypi.org,files.pythonhosted.org,repo.maven.apache.org,repo1.maven.org,"
                "registry.npmjs.org,hackage.haskell.org,pkgs.racket-lang.org,"
                "download.racket-lang.org,mirror.racket-lang.org,github.com,"
                "proxy.golang.org,sum.golang.org,index.crates.io,static.crates.io",
            ).split(",")
            if h.strip()
        )
        return cls(
            docker_socket=s("RUNNER_DOCKER_SOCKET", "/var/run/docker.sock"),
            runtime=s("RUNNER_RUNTIME", "runsc"),
            allow_runc=b("RUNNER_ALLOW_RUNC"),
            image_template=s("RUNNER_IMAGE_TEMPLATE", "cornmark-runner-sandbox:py{version}"),
            java_image_template=s(
                "RUNNER_JAVA_IMAGE_TEMPLATE",
                "cornmark-runner-sandbox:java{version}",
            ),
            kotlin_image_template=s(
                "RUNNER_KOTLIN_IMAGE_TEMPLATE",
                "cornmark-runner-sandbox:kotlin{version}",
            ),
            c_image_template=s(
                "RUNNER_C_IMAGE_TEMPLATE",
                "cornmark-runner-sandbox:c{version}",
            ),
            cpp_image_template=s(
                "RUNNER_CPP_IMAGE_TEMPLATE",
                "cornmark-runner-sandbox:c{version}",
            ),
            javascript_image_template=s(
                "RUNNER_JAVASCRIPT_IMAGE_TEMPLATE",
                "cornmark-runner-sandbox:js{version}",
            ),
            typescript_image_template=s(
                "RUNNER_TYPESCRIPT_IMAGE_TEMPLATE",
                "cornmark-runner-sandbox:ts{version}",
            ),
            haskell_image_template=s(
                "RUNNER_HASKELL_IMAGE_TEMPLATE",
                "cornmark-runner-sandbox:haskell{version}",
            ),
            racket_image_template=s(
                "RUNNER_RACKET_IMAGE_TEMPLATE",
                "cornmark-runner-sandbox:racket{version}",
            ),
            prolog_image_template=s(
                "RUNNER_PROLOG_IMAGE_TEMPLATE",
                "cornmark-runner-sandbox:prolog{version}",
            ),
            go_image_template=s(
                "RUNNER_GO_IMAGE_TEMPLATE",
                "cornmark-runner-sandbox:go{version}",
            ),
            swift_image_template=s(
                "RUNNER_SWIFT_IMAGE_TEMPLATE",
                "cornmark-runner-sandbox:swift{version}",
            ),
            rust_image_template=s(
                "RUNNER_RUST_IMAGE_TEMPLATE",
                "cornmark-runner-sandbox:rust{version}",
            ),
            rust_memory=s("RUNNER_RUST_MEMORY", "4g"),
            haskell_memory=s("RUNNER_HASKELL_MEMORY", "2g"),
            work_dir=s("RUNNER_WORK_DIR", ""),
            package_network=s("RUNNER_PACKAGE_NETWORK", "cornmark-runner-pkg"),
            package_index_url=s("RUNNER_PACKAGE_INDEX_URL", "https://pypi.org/simple"),
            package_allowed_hosts=hosts,
            proxy_host=s("RUNNER_PROXY_HOST", "runner"),
            proxy_port=i("RUNNER_PROXY_PORT", 8899),
            max_concurrent=i("RUNNER_MAX_CONCURRENT", 2),
            cpu=f("RUNNER_CPU", 1.0),
            memory=s("RUNNER_MEMORY", "512m"),
            pids=i("RUNNER_PIDS", 256),
            tmpfs_size=s("RUNNER_TMPFS_SIZE", "256m"),
            jt_tmpfs_size=s("RUNNER_JT_TMPFS_SIZE", "64m"),
            package_tmpfs_size=s("RUNNER_PACKAGE_TMPFS_SIZE", "1g"),
            package_timeout_seconds=i("RUNNER_PACKAGE_TIMEOUT_SECONDS", 600),
            haskell_package_timeout_seconds=i("RUNNER_HASKELL_PACKAGE_TIMEOUT_SECONDS", 1800),
            env_image_prefix=s("RUNNER_ENV_IMAGE_PREFIX", "cornmark-runner-env"),
            env_build_timeout_seconds=i("RUNNER_ENV_BUILD_TIMEOUT_SECONDS", 1800),
            env_max_concurrent=i("RUNNER_ENV_MAX_CONCURRENT", 1),
            env_prune_grace_seconds=i("RUNNER_ENV_PRUNE_GRACE_SECONDS", 3600),
            max_run_seconds=i("RUNNER_MAX_RUN_SECONDS", 1800),
            compile_timeout_seconds=i("RUNNER_COMPILE_TIMEOUT_SECONDS", 300),
            compile_output_max_bytes=i("RUNNER_COMPILE_MAX_OUTPUT_BYTES", 2 * 1024 * 1024 * 1024),
            max_test_timeout_seconds=i("RUNNER_MAX_TEST_TIMEOUT_SECONDS", 600),
            max_output_bytes=i("RUNNER_MAX_OUTPUT_BYTES", 65536),
            max_archive_bytes=i("RUNNER_MAX_ARCHIVE_BYTES", 8 * 1024 * 1024),
            auth_token=s("RUNNER_AUTH_TOKEN", ""),
            pytest_version=s("RUNNER_PYTEST_VERSION", PYTEST_VERSION),
            debug_retention_seconds=i("RUNNER_DEBUG_RETENTION_SECONDS", 24 * 3600),
            debug_max_records=i("RUNNER_DEBUG_MAX_RECORDS", 200),
        )


class RunnerBusy(Exception):
    pass


class SandboxUnavailable(Exception):
    pass


def _parse_size(value: str) -> int:
    """Docker memory/size string (``512m``, ``1g``, ``1024k``) → bytes."""
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([bkmg]?)", value.strip().lower())
    if not match:
        raise ValueError(f"bad size {value!r}")
    number = float(match.group(1))
    unit = match.group(2)
    multiplier = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3, "b": 1}[unit]
    return int(number * multiplier)


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip())
    except ValueError:
        return False
    return True


def _endpoint_names(endpoint: dict[str, Any]) -> set[str]:
    names = set(endpoint.get("Aliases") or [])
    names.update(endpoint.get("DNSNames") or [])
    return {str(name) for name in names}


class RunnerService:
    """Contract handler + sandbox orchestrator."""

    def __init__(
        self,
        config: RunnerConfig | None = None,
        *,
        docker: DockerClient | None = None,
        proxy: PackageProxy | None = None,
    ) -> None:
        self.config = config or RunnerConfig.from_env()
        self._docker = docker or DockerClient(self.config.docker_socket)
        self._owns_docker = docker is None
        self._semaphore = threading.BoundedSemaphore(max(1, self.config.max_concurrent))
        self._env_semaphore = threading.BoundedSemaphore(max(1, self.config.env_max_concurrent))
        self._proxy = proxy
        self._started = time.monotonic()

    # -- HTTP surface -------------------------------------------------

    def handle(
        self,
        method: str,
        path: str,
        *,
        body: bytes = b"",
        authorization: str = "",
    ) -> tuple[int, dict[str, Any]]:
        if self.config.auth_token:
            expected = f"Bearer {self.config.auth_token}"
            if not authorization or authorization != expected:
                return 401, contract.error_response("", "unauthorized", "invalid credentials")
        if method == "GET" and path == "/healthz":
            return 200, self._health()
        if method == "POST" and path == "/v1/runs":
            try:
                request = contract.parse_request(
                    body, max_archive_bytes=self.config.max_archive_bytes
                )
            except contract.ContractError as exc:
                rid = ""
                with suppress(Exception):
                    rid = str(json.loads(body).get("request_id", ""))[:128]
                return exc.status, contract.error_response(rid, exc.code, str(exc))
            return self._dispatch(request)
        if method == "POST" and path == "/v1/environments":
            try:
                env_request = contract.parse_environment_request(body)
            except contract.ContractError as exc:
                rid = ""
                with suppress(Exception):
                    rid = str(json.loads(body).get("request_id", ""))[:128]
                return exc.status, contract.error_response(rid, exc.code, str(exc))
            if not self._env_semaphore.acquire(blocking=False):
                return 503, contract.error_response(
                    env_request.request_id, "busy", "environment build capacity exhausted"
                )
            try:
                return self._build_environment(env_request)
            finally:
                self._env_semaphore.release()
        if method == "POST" and path == "/v1/environments/prune":
            if not self._env_semaphore.acquire(blocking=False):
                return 503, contract.error_response(
                    "", "busy", "environment build capacity exhausted"
                )
            try:
                return self._prune_environments(body)
            finally:
                self._env_semaphore.release()
        if method == "GET" and path.startswith("/v1/runs/") and path.endswith("/debug"):
            request_id = path[len("/v1/runs/") : -len("/debug")]
            record = self._debug_read(request_id)
            if record is None:
                return 404, contract.error_response(
                    request_id if contract.is_request_id(request_id) else "",
                    "not_found",
                    "no debug record for this run",
                )
            return 200, record
        return 404, contract.error_response("", "not_found", "unknown endpoint")

    def _health(self) -> dict[str, Any]:
        effective: str | None = None
        detail = ""
        try:
            runtimes = self._docker.info().get("Runtimes") or {}
            effective = self._effective_runtime(runtimes)
            if effective is None:
                detail = self._runtime_missing_detail(runtimes)
        except DockerError as exc:
            detail = str(exc)[:300]
        return {
            "status": "ok" if effective is not None else "degraded",
            "runtime": self.config.runtime,
            # The runtime containers would actually launch with —
            # differs from ``runtime`` only when the dev-only
            # RUNNER_ALLOW_RUNC fallback engaged.
            "sandbox_runtime": effective,
            "runtime_available": effective is not None,
            "runtime_detail": detail,
            "max_concurrent": self.config.max_concurrent,
            "in_flight": self.config.max_concurrent - self._semaphore._value,
            "uptime_seconds": int(time.monotonic() - self._started),
        }

    def _dispatch(self, request: contract.RunRequest) -> tuple[int, dict[str, Any]]:
        if not self._semaphore.acquire(blocking=False):
            return 503, contract.error_response(
                request.request_id, "busy", "runner at capacity; retry later"
            )
        try:
            return self._run(request)
        finally:
            self._semaphore.release()

    # -- orchestration -------------------------------------------------

    def _debug_root(self) -> Path:
        return debug.debug_root(self.config.work_dir)

    def _debug_store(self, request_id: str, record: dict[str, Any]) -> None:
        """Best-effort persist; diagnostics must never break a run."""
        with suppress(Exception):
            debug.store(
                self._debug_root(),
                request_id,
                record,
                retention_seconds=self.config.debug_retention_seconds,
                max_records=self.config.debug_max_records,
            )

    def _debug_read(self, request_id: str) -> dict[str, Any] | None:
        with suppress(Exception):
            return debug.read(self._debug_root(), request_id)
        return None

    def _run(self, request: contract.RunRequest) -> tuple[int, dict[str, Any]]:
        """Execute a run and persist a bounded staff debug record.

        The record is written on every path — success, contract-level
        errors, infrastructure failures — keyed by ``request_id`` so the
        app can surface sandbox diagnostics for one attempt. It lives
        under ``RUNNER_WORK_DIR`` (host-visible, survives restarts) and
        never affects the run's outcome.
        """
        record: dict[str, Any] = {
            "request_id": request.request_id,
            "kind": request.kind,
            "language": request.language,
            "runtime_version": request.runtime_version,
            "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "containers": [],
        }
        started = time.monotonic()
        try:
            status, payload = self._run_inner(request, record)
        except Exception:
            record["status"] = "error"
            record["error"] = {"code": "internal", "message": "runner error"}
            record["total_seconds"] = round(time.monotonic() - started, 3)
            self._debug_store(request.request_id, record)
            raise
        record["total_seconds"] = round(time.monotonic() - started, 3)
        if isinstance(payload, dict):
            record["status"] = payload.get("status") or "ok"
            error = payload.get("error")
            if isinstance(error, dict):
                record["error"] = {
                    "code": error.get("code"),
                    "message": error.get("message"),
                }
            resolved = payload.get("resolved_requirements")
            if resolved is not None:
                record["resolved_requirements"] = resolved
            timing = payload.get("timing")
            if isinstance(timing, dict):
                record["timing"] = timing
        self._debug_store(request.request_id, record)
        return status, payload

    def _run_inner(
        self, request: contract.RunRequest, record: dict[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        cfg = self.config
        # The contract already resolved ``language`` to a registered
        # runtime; re-resolve here for the execution hooks. Named ``lang``
        # to stay distinct from the container ``runtime`` below.
        lang = languages.get_language(request.language)
        # ADR 0044: a prebuilt environment image replaces the base
        # sandbox image; ``requirements`` then carries only the
        # student's additions (project packages are already installed).
        image = request.environment_image or lang.sandbox_image(cfg, request.runtime_version)
        if request.environment_image is not None and not image.startswith(
            f"{cfg.env_image_prefix}:"
        ):
            return 200, contract.error_response(
                request.request_id,
                "invalid_environment_image",
                "environment_image must be a cornmark-runner-env tag",
            )
        record["image"] = image
        try:
            runtime = self._resolve_runtime()
        except SandboxUnavailable as exc:
            return 503, contract.error_response(request.request_id, "sandbox_unavailable", str(exc))
        try:
            if not self._docker.image_exists(image):
                return 503, contract.error_response(
                    request.request_id,
                    "image_unavailable",
                    f"sandbox image {image!r} is not built on this host",
                )
        except DockerError as exc:
            return 503, contract.error_response(
                request.request_id, "infrastructure", f"docker error: {exc}"
            )
        record["runtime"] = runtime

        workdir = Path(tempfile.mkdtemp(prefix="cornmark-run-", dir=self.config.work_dir or None))
        containers: list[str] = []
        try:
            os.chmod(workdir, 0o777)
            try:
                archive.extract_archive(
                    request.archive,
                    workdir / "src",
                    is_source_member=lang.is_source_member,
                    language_label=lang.source_label,
                )
            except archive.ArchiveError as exc:
                return 200, contract.error_response(request.request_id, "invalid_source", str(exc))
            try:
                req_lines = lang.validate_requirements(request.requirements)
            except ValueError as exc:
                return 200, contract.error_response(
                    request.request_id, "invalid_requirements", str(exc)
                )
            (workdir / lang.requirements_filename()).write_text(
                lang.requirements_text(req_lines), encoding="utf-8"
            )
            (workdir / "pip.conf").write_text("", encoding="utf-8")
            for f in workdir.iterdir():
                if f.is_file():
                    f.chmod(0o644)
            os.chmod(workdir / "src", 0o755)
            for p in (workdir / "src").rglob("*"):
                os.chmod(p, 0o755 if p.is_dir() else 0o644)

            # With a prebuilt env image the mandated packages are already
            # installed; the language's test-runner pins are dropped only
            # when the runtime reports them baked into that image — pip/venv
            # and Maven can layer them on, while Haskell resolves one merged
            # Cabal environment per run and must reinstall its pins (ADR 0092).
            system_site = request.environment_image is not None
            test_kinds = {str(t.kind) for t in request.tests}
            extra_requirements = (
                []
                if system_site and lang.test_runner_in_environment_image(cfg)
                else lang.test_runner_requirements(cfg, test_kinds)
            )
            needs_packages = (
                bool(req_lines) or bool(extra_requirements) or lang.requires_package_stage(cfg)
            )
            package_seconds = 0.0
            execution_seconds = 0.0
            harness_result: dict[str, Any] | None = None
            harness_error: tuple[str, str] | None = None
            if needs_packages:
                outcome = self._run_package_stage(
                    lang=lang,
                    image=image,
                    workdir=workdir,
                    system_site=system_site,
                    extra_requirements=extra_requirements,
                    runtime=runtime,
                    record=record,
                )
                package_seconds = outcome[1]
                record["package_seconds"] = round(package_seconds, 3)
                if outcome[0] is not None:
                    code, message = outcome[0]
                    return 200, contract.error_response(request.request_id, code, message)
            try:
                compile_argv = (
                    lang.compile_argv(src_dir="/work/src", build_dir="/work/build")
                    if request.kind == "evaluate"
                    else None
                )
            except Exception as exc:
                # A language hook bug is runner infrastructure, not a
                # student failure.
                return 503, contract.error_response(
                    request.request_id,
                    "infrastructure",
                    f"compile stage configuration failed: {exc}",
                )
            compile_seconds = 0.0
            if compile_argv:
                compile_error, compile_seconds = self._run_compile_stage(
                    lang=lang,
                    image=image,
                    workdir=workdir,
                    runtime=runtime,
                    record=record,
                    containers=containers,
                    argv=compile_argv,
                )
                record["compile_seconds"] = round(compile_seconds, 3)
                if compile_error is not None:
                    return 200, contract.error_response(
                        request.request_id, "compile_error", compile_error
                    )
            if request.kind in ("evaluate", "prepare"):
                spec = self._sandbox_spec(
                    request, workdir, lang, build_dir="/work/build" if compile_argv else None
                )
                (workdir / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
                os.chmod(workdir / "spec.json", 0o644)
                started = time.monotonic()
                harness_result, harness_error, _logs = self._run_exec_stage(
                    lang=lang,
                    image=image,
                    workdir=workdir,
                    containers=containers,
                    runtime=runtime,
                    record=record,
                )
                execution_seconds = time.monotonic() - started
                record["execution_seconds"] = round(execution_seconds, 3)
                # Post-exec size sanity on the run-environment bind,
                # mirroring the post-package check: languages whose
                # harness compiles inside the exec stage (Rust cargo
                # builds write target/ under /work/home) can grow the
                # bind during execution, and the package-stage bound
                # alone does not cover that growth (ADR 0108).
                env_bind = lang.run_env_bind(workdir)
                if env_bind is not None:
                    env_dir = Path(env_bind[0])
                    if env_dir.is_dir():
                        total = sum(p.stat().st_size for p in env_dir.rglob("*") if p.is_file())
                        if total > 2 * 1024 * 1024 * 1024:
                            return 200, contract.error_response(
                                request.request_id,
                                "infrastructure",
                                "execution environment exceeds size limit",
                            )
            else:
                harness_result = {"ok": True, "tests": [], "resolved_requirements": None}

            if harness_error is not None:
                code, message = harness_error
                return 200, contract.error_response(request.request_id, code, message)
            assert harness_result is not None
            if not harness_result.get("ok"):
                return 200, contract.error_response(
                    request.request_id,
                    "infrastructure",
                    f"harness failed: {str(harness_result.get('error'))[:500]}",
                )
            resolved = harness_result.get("resolved_requirements")
            if resolved is not None:
                record["resolved_requirements"] = resolved
            if request.kind == "prepare":
                return 200, {
                    "request_id": request.request_id,
                    "status": "ok",
                    "resolved_requirements": resolved,
                    "tests": [],
                    "timing": {
                        "package_seconds": round(package_seconds, 3),
                        "execution_seconds": round(execution_seconds, 3),
                    },
                }
            tests_out = self._evaluate(request, harness_result.get("tests") or [])
            timing: dict[str, Any] = {
                "package_seconds": round(package_seconds, 3),
                "execution_seconds": round(execution_seconds, 3),
            }
            if compile_seconds:
                timing["compile_seconds"] = round(compile_seconds, 3)
            return 200, {
                "request_id": request.request_id,
                "status": "ok",
                "resolved_requirements": resolved,
                "tests": tests_out,
                "timing": timing,
            }
        except DockerError as exc:
            return 503, contract.error_response(
                request.request_id, "infrastructure", f"docker error: {exc}"
            )
        finally:
            for cid in containers:
                self._docker.kill_container(cid)
                self._docker.remove_container(cid)
            shutil.rmtree(workdir, ignore_errors=True)

    def close(self) -> None:
        if self._owns_docker:
            self._docker.close()

    # -- sandbox construction ------------------------------------------

    def _effective_runtime(self, runtimes: dict[str, Any]) -> str | None:
        """The container runtime to launch with, or None if none qualifies.

        Prefers the configured runtime (``RUNNER_RUNTIME``, default
        ``runsc``). Only when it is absent AND the dev-only
        ``RUNNER_ALLOW_RUNC`` opt-in is set does plain ``runc`` become
        eligible — runsc is never downgraded while present.
        """
        if self.config.runtime in runtimes:
            return self.config.runtime
        if self.config.allow_runc and "runc" in runtimes:
            return "runc"
        return None

    def _runtime_missing_detail(self, runtimes: dict[str, Any]) -> str:
        detail = (
            f"sandbox runtime {self.config.runtime!r} is not available (found: {sorted(runtimes)})"
        )
        if self.config.allow_runc:
            detail += "; RUNNER_ALLOW_RUNC fallback also found no 'runc' runtime"
        else:
            detail += "; refusing to execute without gVisor"
        return detail

    def _resolve_runtime(self) -> str:
        """Return the effective sandbox runtime or raise SandboxUnavailable."""
        try:
            info = self._docker.info()
        except DockerError as exc:
            raise SandboxUnavailable(f"cannot query docker: {exc}") from exc
        runtimes = info.get("Runtimes") or {}
        runtime = self._effective_runtime(runtimes)
        if runtime is None:
            raise SandboxUnavailable(self._runtime_missing_detail(runtimes))
        return runtime

    def _base_host_config(
        self,
        *,
        network: str,
        runtime: str,
        readonly_rootfs: bool = True,
        user: str = SANDBOX_USER,
    ) -> dict[str, Any]:
        return {
            "Runtime": runtime,
            "NetworkMode": network,
            "Memory": _parse_size(self.config.memory),
            "NanoCpus": int(self.config.cpu * 1_000_000_000),
            "PidsLimit": self.config.pids,
            "ReadonlyRootfs": readonly_rootfs,
            "SecurityOpt": ["no-new-privileges"],
            "CapDrop": ["ALL"],
            "User": user,
            "LogConfig": {"Type": "json-file", "Config": {"max-size": "1m", "max-file": "1"}},
        }

    # -- prebuilt environment images (ADR 0044) -------------------------

    def _env_image_ref(self, tag: str) -> tuple[str, str]:
        """Split a ``repo:tag`` env image reference for ``docker commit``."""
        repo, _, tag_name = tag.rpartition(":")
        return repo, tag_name

    def _build_environment(
        self, request: contract.EnvironmentRequest
    ) -> tuple[int, dict[str, Any]]:
        """Build (or reuse) one prebuilt environment image.

        The install runs inside the same gVisor + internal package
        network + proxy isolation as per-attempt package stages; the
        only differences are a writable rootfs, root user (pip must
        write system site-packages), and a ``docker commit`` of the
        resulting layer — see ADR 0044 for the accepted tradeoff.
        """
        cfg = self.config
        lang = languages.get_language(request.language)
        try:
            req_lines = lang.validate_requirements(request.requirements)
        except ValueError as exc:
            return 200, contract.error_response(
                request.request_id, "invalid_requirements", str(exc)
            )
        base_image = lang.sandbox_image(cfg, request.runtime_version)
        try:
            runtime = self._resolve_runtime()
            if not self._docker.image_exists(base_image):
                return 503, contract.error_response(
                    request.request_id,
                    "image_unavailable",
                    f"sandbox image {base_image!r} is not built on this host",
                )
            # The env image captures the *entire* base filesystem —
            # including the baked-in harness — so the base image's
            # content ID is part of the tag. A sandbox-image rebuild
            # (harness fix, Python bump) yields new tags and forces
            # env rebuilds instead of silently keeping a stale harness.
            # Fail closed: without a content ID the tag would degrade
            # to the mutable base name and reintroduce that bug.
            base_id = str(self._docker.inspect_image(base_image).get("Id") or "")
            if not base_id:
                return 503, contract.error_response(
                    request.request_id,
                    "infrastructure",
                    f"could not inspect base image {base_image!r}",
                )
        except SandboxUnavailable as exc:
            return 503, contract.error_response(request.request_id, "sandbox_unavailable", str(exc))
        except DockerError as exc:
            return 503, contract.error_response(
                request.request_id, "infrastructure", f"docker error: {exc}"
            )
        # The language runtime decides which extra pins (e.g. the pytest
        # pin for Python) join the requirement lines inside the content
        # hash, and supplies the install/freeze script itself.
        tag = lang.environment_image_tag(cfg, request.runtime_version, req_lines, base_id)
        try:
            if self._docker.image_exists(tag):
                return 200, {
                    "request_id": request.request_id,
                    "status": "ok",
                    "image": tag,
                    "cached": True,
                    "resolved_requirements": None,
                }
        except DockerError as exc:
            return 503, contract.error_response(
                request.request_id, "infrastructure", f"docker error: {exc}"
            )

        workdir = Path(tempfile.mkdtemp(prefix="cornmark-env-", dir=cfg.work_dir or None))
        containers: list[str] = []
        started = time.monotonic()
        try:
            os.chmod(workdir, 0o777)
            (workdir / lang.requirements_filename()).write_text(
                lang.requirements_text(req_lines), encoding="utf-8"
            )
            # proxy_env points PIP_CONFIG_FILE here; pip fails on a
            # missing config file, so keep the empty placeholder the
            # run path writes.
            (workdir / "pip.conf").write_text("", encoding="utf-8")
            for f in workdir.iterdir():
                if f.is_file():
                    f.chmod(0o644)
            pkg_env = proxy_env(
                cfg.proxy_port, cfg.package_index_url, proxy_host=self._package_proxy_host()
            )
            env = [f"{k}={v}" for k, v in pkg_env.items()]
            env += ["PATH=/usr/local/bin:/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE=1"]
            try:
                code, err_kind, log_tail = self._timed_container(
                    image=base_image,
                    name=f"cornmark-envbuild-{uuid.uuid4().hex[:12]}",
                    cmd=["sh", "-c", lang.environment_build_script(cfg, req_lines)],
                    env=env,
                    binds=[f"{workdir}:/work"],
                    tmpfs={"/tmp": f"rw,exec,size={cfg.package_tmpfs_size}"},
                    network=cfg.package_network,
                    timeout=float(cfg.env_build_timeout_seconds),
                    containers=containers,
                    runtime=runtime,
                    user="0:0",
                    readonly_rootfs=False,
                    memory=lang.sandbox_memory(cfg),
                )
            except DockerError as exc:
                return 503, contract.error_response(
                    request.request_id, "infrastructure", f"docker error: {exc}"
                )
            elapsed = time.monotonic() - started
            if err_kind == "timeout":
                # Transient, not deterministic: 503 so the app's env
                # build item fails retryable and the periodic sweep
                # rebuilds — a slow PyPI day must not brick the version.
                return 503, contract.error_response(
                    request.request_id,
                    "build_timeout",
                    "environment build exceeded the time limit",
                )
            if code != 0:
                detail = log_tail[-1500:] if log_tail else "no output"
                return 200, contract.error_response(
                    request.request_id,
                    "dependency_resolution",
                    f"environment build failed (exit {code}): {detail}",
                )
            freeze_path = workdir / lang.freeze_filename()
            resolved = (
                freeze_path.read_text(encoding="utf-8", errors="replace")[:262144]
                if freeze_path.is_file()
                else ""
            )
            cid = containers[-1] if containers else ""
            repo, tag_name = self._env_image_ref(tag)
            try:
                self._docker.commit_container(cid, repo, tag_name)
            except DockerError as exc:
                return 503, contract.error_response(
                    request.request_id, "infrastructure", f"docker commit failed: {exc}"
                )
            return 200, {
                "request_id": request.request_id,
                "status": "ok",
                "image": tag,
                "cached": False,
                "resolved_requirements": resolved,
                "timing": {"build_seconds": round(elapsed, 3)},
            }
        finally:
            for cid in containers:
                self._docker.kill_container(cid)
                self._docker.remove_container(cid)
            shutil.rmtree(workdir, ignore_errors=True)

    def _prune_environments(self, body: bytes) -> tuple[int, dict[str, Any]]:
        """Delete env images not in the caller-supplied keep set (ADR 0044)."""
        try:
            payload = json.loads(body) if body else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            return 400, contract.error_response("", "invalid_request", "body is not valid JSON")
        keep_raw = payload.get("keep", []) if isinstance(payload, dict) else []
        if not isinstance(keep_raw, list) or not all(isinstance(k, str) for k in keep_raw):
            return 400, contract.error_response(
                "", "invalid_request", "'keep' must be a string list"
            )
        keep = set(keep_raw)
        prefix = f"{self.config.env_image_prefix}:"
        removed: list[str] = []
        try:
            for image in self._docker.list_images():
                for ref in image.get("RepoTags") or []:
                    if not isinstance(ref, str) or not ref.startswith(prefix):
                        continue
                    if ref in keep:
                        continue
                    if self._image_younger_than_grace(image):
                        continue
                    try:
                        self._docker.remove_image(ref)
                        removed.append(ref)
                    except DockerError:
                        continue
        except DockerError as exc:
            return 503, contract.error_response("", "infrastructure", f"docker error: {exc}")
        return 200, {"status": "ok", "removed": removed}

    def _package_proxy_host(self) -> str:
        """Resolve the package proxy to an address usable from runsc.

        gVisor cannot reach Docker's embedded DNS server (``127.0.0.11``)
        on user-defined networks, so install containers must not rely on
        service names/aliases for the proxy hop. When the configured
        ``proxy_host`` is not already an IP literal, look up the matching
        endpoint on ``package_network`` through the Engine API and use its
        IPv4 address. If Docker cannot answer (older fakes, unusual
        deployments), keep the configured host — runc/dev environments
        still resolve it through Docker DNS.
        """
        host = self.config.proxy_host.strip()
        if not host or _is_ip_literal(host):
            return host
        try:
            network = self._docker.inspect_network(self.config.package_network)
        except (DockerError, AttributeError):
            return host
        containers = network.get("Containers") or {}
        if not isinstance(containers, dict):
            return host
        for container_id, endpoint_info in containers.items():
            try:
                doc = self._docker.inspect_container(str(container_id))
            except (DockerError, AttributeError):
                continue
            networks = (doc.get("NetworkSettings") or {}).get("Networks") or {}
            endpoint = networks.get(self.config.package_network) or {}
            if not isinstance(endpoint, dict):
                continue
            names = _endpoint_names(endpoint)
            endpoint_name = (
                str(endpoint_info.get("Name") or "") if isinstance(endpoint_info, dict) else ""
            )
            container_name = str(doc.get("Name") or "").lstrip("/")
            if host not in names and endpoint_name != host and container_name != host:
                continue
            ip = str(endpoint.get("IPAddress") or "").strip()
            if ip:
                return ip
        return host

    def _image_younger_than_grace(self, image: dict[str, Any]) -> bool:
        """True when the image's ``Created`` is inside the prune grace window.

        Unparseable/missing timestamps are treated as old (prunable) —
        the keep-list remains the primary protection.
        """
        created = image.get("Created")
        if not isinstance(created, str):
            return False
        try:
            # Docker emits RFC3339 with up to nanosecond fractions.
            text = created.strip()
            if text.endswith("Z"):
                text = text[:-1] + "+00:00"
            if "." in text:
                head, _, frac_tz = text.partition(".")
                split = next((i for i, ch in enumerate(frac_tz) if not ch.isdigit()), len(frac_tz))
                frac = frac_tz[:split][:6]
                text = f"{head}.{frac}{frac_tz[split:]}"
            when = datetime.fromisoformat(text)
        except ValueError:
            return False
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        age = (datetime.now(UTC) - when).total_seconds()
        return age < self.config.env_prune_grace_seconds

    def _run_package_stage(
        self,
        *,
        lang: LanguageRuntime,
        image: str,
        workdir: Path,
        system_site: bool,
        extra_requirements: list[str],
        runtime: str,
        record: dict[str, Any],
    ) -> tuple[tuple[str, str] | None, float]:
        """Install requirements inside gVisor on the internal network.

        Returns ((error_code, message), elapsed) — error tuple is None on
        success. The language runtime owns the install script (venv,
        manifest install, test-runner pins); ``system_site`` (ADR 0044
        env images) layers student additions on the image's preinstalled
        project packages so the harness sees both.
        """
        cfg = self.config
        cmd = [
            "sh",
            "-c",
            lang.package_install_script(
                cfg, system_site=system_site, extra_requirements=extra_requirements
            ),
        ]
        pkg_env = proxy_env(
            cfg.proxy_port, cfg.package_index_url, proxy_host=self._package_proxy_host()
        )
        env = [f"{k}={v}" for k, v in pkg_env.items()]
        env += ["PATH=/usr/local/bin:/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE=1"]
        started = time.monotonic()
        containers: list[str] = []
        try:
            code, err_kind, log_tail = self._timed_container(
                image=image,
                name=f"cornmark-pkg-{uuid.uuid4().hex[:12]}",
                cmd=cmd,
                env=env,
                binds=[f"{workdir}:/work"],
                # The install stage MUST execute files it creates: pip
                # build isolation installs build backends (e.g. Cython)
                # into TMPDIR and dlopen()s their extension modules.
                # Docker tmpfs mounts default to `noexec` — enforced by
                # runc — which fails those imports with "failed to map
                # segment from shared object". The /work bind is already
                # writable+executable, so `exec` here grants no new
                # capability to build code. The exec stage keeps the
                # default noexec tmpfs.
                tmpfs={"/tmp": f"rw,exec,size={cfg.package_tmpfs_size}"},
                network=cfg.package_network,
                timeout=lang.package_timeout_seconds(cfg),
                containers=containers,
                runtime=runtime,
                debug_stage="package",
                debug_containers=record["containers"],
                memory=lang.sandbox_memory(cfg),
            )
        finally:
            for cid in containers:
                self._docker.kill_container(cid)
                self._docker.remove_container(cid)
        elapsed = time.monotonic() - started
        if err_kind == "timeout":
            return (
                "dependency_resolution",
                "package installation exceeded the time limit",
            ), elapsed
        if code != 0:
            detail = log_tail[-1500:] if log_tail else "no output"
            return (
                "dependency_resolution",
                f"package installation failed (exit {code}): {detail}",
            ), elapsed
        # Post-install size sanity: the run environment must stay within
        # a bound so a hostile build cannot fill the runner host disk
        # unboundedly. The language runtime reports where it lives.
        env_bind = lang.run_env_bind(workdir)
        if env_bind is not None:
            venv = Path(env_bind[0])
            if venv.is_dir():
                total = sum(p.stat().st_size for p in venv.rglob("*") if p.is_file())
                if total > 2 * 1024 * 1024 * 1024:
                    return (
                        "dependency_resolution",
                        "installed environment exceeds size limit",
                    ), elapsed
        return None, elapsed

    def _timed_container(
        self,
        *,
        image: str,
        name: str,
        cmd: list[str],
        env: list[str],
        binds: list[str],
        tmpfs: dict[str, str],
        network: str,
        timeout: float,
        containers: list[str],
        runtime: str,
        debug_stage: str | None = None,
        debug_containers: list[dict[str, Any]] | None = None,
        user: str = SANDBOX_USER,
        readonly_rootfs: bool = True,
        memory: str | None = None,
    ) -> tuple[int | None, str | None, str]:
        """Like ``_run_container`` but with a per-stage wall-clock timeout."""
        config = {
            "Image": image,
            "Cmd": cmd,
            "Env": env,
            "User": user,
            "WorkingDir": "/tmp",
            "HostConfig": {
                **self._base_host_config(
                    network=network,
                    runtime=runtime,
                    readonly_rootfs=readonly_rootfs,
                    user=user,
                ),
                "Memory": _parse_size(memory or self.config.memory),
                "Binds": binds,
                "Tmpfs": tmpfs,
            },
        }
        cid = self._docker.create_container(config, name=name)
        containers.append(cid)
        started = time.monotonic()
        self._docker.start_container(cid)
        timed_out = False
        try:
            code = self._docker.wait_container(cid, timeout=timeout)
        except httpx.TimeoutException:
            code = None
            timed_out = True
            self._docker.kill_container(cid)
        if timed_out:
            # Logs may still be unreadable on a wedged daemon; a debug
            # capture failure must not mask the timeout outcome.
            try:
                out, err = self._docker.container_logs(cid, tail=2000)
            except DockerError:
                out, err = b"", b""
        else:
            out, err = self._docker.container_logs(cid, tail=2000)
        if debug_containers is not None and debug_stage is not None:
            debug_containers.append(
                {
                    "stage": debug_stage,
                    "name": name,
                    "image": image,
                    "exit_code": code,
                    "timed_out": timed_out,
                    "duration_seconds": round(time.monotonic() - started, 3),
                    "stdout": out.decode("utf-8", errors="replace")[-debug.LOG_TAIL_CHARS :],
                    "stderr": err.decode("utf-8", errors="replace")[-debug.LOG_TAIL_CHARS :],
                    "inspect": self._inspect_subset(cid),
                }
            )
        tail = (out + b"\n--- stderr ---\n" + err).decode("utf-8", errors="replace")
        if timed_out:
            return None, "timeout", tail[-LOG_TAIL_CHARS:]
        return code, None, tail[-LOG_TAIL_CHARS:]

    def _inspect_subset(self, container_id: str) -> dict[str, Any] | None:
        """Bounded ``docker inspect`` fields for the debug record."""
        try:
            info = self._docker.inspect_container(container_id)
        except (DockerError, AttributeError):
            # AttributeError: fakes/older clients without inspect support.
            return None
        if not isinstance(info, dict):
            return None
        host = info.get("HostConfig") or {}
        state = info.get("State") or {}
        if not isinstance(host, dict) or not isinstance(state, dict):
            return None
        return {
            "image": info.get("Image"),
            "runtime": host.get("Runtime"),
            "memory": host.get("Memory"),
            "nano_cpus": host.get("NanoCpus"),
            "pids_limit": host.get("PidsLimit"),
            "network_mode": host.get("NetworkMode"),
            "exit_code": state.get("ExitCode"),
            "started_at": state.get("StartedAt"),
            "finished_at": state.get("FinishedAt"),
        }

    def _run_compile_stage(
        self,
        *,
        lang: LanguageRuntime,
        image: str,
        workdir: Path,
        runtime: str,
        record: dict[str, Any],
        containers: list[str],
        argv: list[str],
    ) -> tuple[str | None, float]:
        """Run the language's compilation stage once per evaluate run.

        Returns ``(None, elapsed)`` on success (exit 0); otherwise
        ``(message, elapsed)`` where message is the bounded
        human-readable failure for the ``compile_error`` contract
        response — the caller refunds the attempt and surfaces the
        compiler output to staff and the learner.
        """
        started = time.monotonic()
        cfg = self.config
        build_host = workdir / "build"
        build_host.mkdir(exist_ok=True)
        os.chmod(build_host, 0o777)
        binds = [
            f"{workdir / 'src'}:/work/src:ro",
            f"{build_host}:/work/build",
        ]
        env_bind = lang.run_env_bind(workdir)
        if env_bind is not None:
            binds.append(f"{env_bind[0]}:{env_bind[1]}")
        code, err_kind, log_tail = self._timed_container(
            image=image,
            name=f"cornmark-compile-{uuid.uuid4().hex[:12]}",
            cmd=argv,
            env=list(lang.exec_env()),
            binds=binds,
            tmpfs={"/tmp": f"rw,exec,size={cfg.tmpfs_size}"},
            network="none",
            timeout=float(cfg.compile_timeout_seconds),
            containers=containers,
            runtime=runtime,
            debug_stage="compile",
            debug_containers=record["containers"],
            memory=lang.sandbox_memory(cfg),
        )
        elapsed = time.monotonic() - started
        detail = log_tail[-1500:].strip()
        suffix = f": {detail}" if detail else ""
        if err_kind == "timeout":
            return f"compilation timed out{suffix}", elapsed
        if code != 0:
            return f"compilation failed (exit {code}){suffix}", elapsed
        # Post-compile size sanity, mirroring the run-environment bound:
        # compiler output must not fill the runner host disk.
        total = sum(f.stat().st_size for f in build_host.rglob("*") if f.is_file())
        if total > cfg.compile_output_max_bytes:
            return "compilation output exceeds size limit", elapsed
        return None, elapsed

    def _run_exec_stage(
        self,
        *,
        lang: LanguageRuntime,
        image: str,
        workdir: Path,
        containers: list[str],
        runtime: str,
        record: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, tuple[str, str] | None, str]:
        cfg = self.config
        binds = [
            f"{workdir / 'src'}:/work/src:ro",
            f"{workdir / 'spec.json'}:/work/spec.json:ro",
        ]
        build_dir = workdir / "build"
        if build_dir.is_dir():
            # Compilation artifacts the language's harness/tests consume;
            # read-only like the source tree.
            binds.append(f"{build_dir}:/work/build:ro")
        env_bind = lang.run_env_bind(workdir)
        if env_bind is not None:
            binds.append(f"{env_bind[0]}:{env_bind[1]}")
        tmpfs = {
            "/tmp": f"rw,size={cfg.tmpfs_size}",
            # Compiled-language harnesses (C/C++/Haskell) link test
            # binaries under /work/jt and exec them in this stage;
            # Docker tmpfs defaults to noexec, which makes every
            # compiled binary fail with EACCES. Student code can
            # already execute arbitrary native code, so exec here
            # grants no new capability — same reasoning as the
            # package stage's exec /tmp.
            "/work/jt": f"rw,exec,size={cfg.jt_tmpfs_size}",
        }
        env = list(lang.exec_env())
        code, err_kind, log_tail = self._timed_container(
            image=image,
            name=f"cornmark-exec-{uuid.uuid4().hex[:12]}",
            cmd=lang.exec_argv(),
            env=env,
            binds=binds,
            tmpfs=tmpfs,
            network="none",
            timeout=float(cfg.max_run_seconds),
            containers=containers,
            runtime=runtime,
            debug_stage="exec",
            debug_containers=record["containers"],
            memory=lang.sandbox_memory(cfg),
        )
        if err_kind == "timeout":
            return None, ("execution_timeout", "execution exceeded the wall-clock limit"), log_tail
        if code != 0:
            return (
                None,
                (
                    "infrastructure",
                    f"execution container failed (exit {code}): {log_tail[-800:]}",
                ),
                log_tail,
            )
        out, _err = self._docker.container_logs(containers[-1], tail=2000)
        stdout = out.decode("utf-8", errors="replace").strip()
        # Harness writes exactly one JSON document to stdout.
        for line in reversed(stdout.splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    return json.loads(line), None, log_tail
                except json.JSONDecodeError:
                    continue
        return None, ("infrastructure", "harness produced no result document"), log_tail

    # -- spec + evaluation ----------------------------------------------

    def _sandbox_spec(
        self,
        request: contract.RunRequest,
        workdir: Path,
        lang: LanguageRuntime,
        *,
        build_dir: str | None = None,
    ) -> dict[str, Any]:
        """Build the sanitized spec the sandbox may see.

        Expected outputs and matcher expressions are stripped here —
        they are evaluated in this process after results return. Case
        *arguments* remain (the function must be called with them) but
        travel over stdin pipes inside the sandbox, and the spec file is
        deleted by the harness before student code executes.
        """
        interpreter = lang.run_env_interpreter(workdir)
        tests = []
        for t in request.tests:
            timeout = min(t.timeout_seconds, self.config.max_test_timeout_seconds)
            entry: dict[str, Any] = {
                "id": t.id,
                "kind": t.kind,
                "timeout_seconds": timeout,
            }
            if t.kind == "unit_test":
                entry["source"] = t.source
            elif t.kind == "cli":
                entry["cases"] = [
                    {"args": c.get("args") or [], "stdin": c.get("stdin") or ""}
                    for c in t.cases
                    if isinstance(c, dict)
                ]
            elif t.kind == "function":
                entry["target_function"] = t.target_function
                entry["cases"] = [
                    {
                        "arguments": [
                            item.get("literal", "") if isinstance(item, dict) else ""
                            for item in (c.get("arguments") or [])
                        ]
                    }
                    for c in t.cases
                    if isinstance(c, dict)
                ]
            tests.append(entry)
        spec: dict[str, Any] = {
            "src_dir": "/work/src",
            "work_dir": "/work",
            "language": lang.name,
            "interpreter": interpreter,
            "entrypoint": request.entrypoint,
            "max_output_bytes": self.config.max_output_bytes,
            "tests": tests,
        }
        if build_dir is not None:
            # Compilation artifacts mounted read-only at this path; the
            # language's harness knows its own layout beneath it.
            spec["build_dir"] = build_dir
        return spec

    def _evaluate(
        self, request: contract.RunRequest, harness_tests: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        by_id = {str(t.get("id")): t for t in harness_tests}
        out = []
        for spec in request.tests:
            raw = by_id.get(spec.id)
            out.append(self._evaluate_test(spec, raw, request.language))
        return out

    def _evaluate_test(
        self, spec: contract.TestSpec, raw: dict[str, Any] | None, language: str
    ) -> dict[str, Any]:
        if raw is None:
            return {"id": spec.id, "status": "error", "error_code": "missing_result"}
        base: dict[str, Any] = {"id": spec.id, "kind": spec.kind}
        if raw.get("error"):
            base.update({"status": "error", "error_code": str(raw["error"])[:80]})
            return base
        if spec.kind == "unit_test":
            return self._eval_unit(spec, raw, base)
        if spec.kind == "cli":
            return self._eval_cli(spec, raw, base)
        if spec.kind == "function":
            return self._eval_function(spec, raw, base, language)
        return {**base, "status": "error", "error_code": "unknown_kind"}

    @staticmethod
    def _infra_error(raw: dict[str, Any]) -> str | None:
        """Return an error code when the subprocess could not run cleanly."""
        if raw.get("spawn_error"):
            return "spawn_error"
        if raw.get("output_exceeded"):
            return "output_limit"
        if raw.get("timed_out"):
            return "timeout"
        return None

    def _eval_unit(
        self, spec: contract.TestSpec, raw: dict[str, Any], base: dict[str, Any]
    ) -> dict[str, Any]:
        infra = self._infra_error(raw)
        if infra:
            return {
                **base,
                "status": "error",
                "error_code": infra,
                "stderr": str(raw.get("stderr", ""))[-1000:],
            }
        code = raw.get("exit_code")
        passed = code == 0
        cases = []
        for case in raw.get("cases") or []:
            if not isinstance(case, dict):
                continue
            status = str(case.get("status") or "")
            cases.append(
                {
                    "name": _detail_head(str(case.get("name") or ""), DETAIL_VALUE_CHARS),
                    "status": status
                    if status in ("passed", "failed", "error", "skipped")
                    else "error",
                }
            )
            if len(cases) >= 1000:
                break
        return {
            **base,
            "status": "passed" if passed else "failed",
            "exit_code": code,
            "stdout": str(raw.get("stdout", "")),
            "stderr": str(raw.get("stderr", "")),
            "truncated": bool(raw.get("truncated")),
            "cases": cases,
        }

    def _eval_cli(
        self, spec: contract.TestSpec, raw: dict[str, Any], base: dict[str, Any]
    ) -> dict[str, Any]:
        cases = raw.get("cases") or []
        results = []
        any_error = False
        all_pass = True
        for i, (expected, observed) in enumerate(zip(spec.cases, cases, strict=False)):
            infra = self._infra_error(observed)
            if infra:
                any_error = True
                results.append({"index": i, "status": "error", "error_code": infra})
                continue
            mismatches = []
            if observed.get("exit_code") != expected.get("expected_exit_code", 0):
                mismatches.append("exit_code")
            if observed.get("stdout") != expected.get("expected_stdout", ""):
                mismatches.append("stdout")
            if observed.get("stderr") != expected.get("expected_stderr", ""):
                mismatches.append("stderr")
            passed = not mismatches
            all_pass = all_pass and passed
            entry = {
                "index": i,
                "status": "passed" if passed else "failed",
                "exit_code": observed.get("exit_code"),
                # Full-fidelity detail for staff; student serialization
                # filters each field by the test's reveal flags (ADR 0046).
                "arguments": [
                    _detail_head(a, DETAIL_ARG_CHARS)
                    for a in (expected.get("args") or [])
                    if isinstance(a, str)
                ],
                "stdin": _detail_head(expected.get("stdin") or ""),
                "stdout": _detail_tail(observed.get("stdout")),
                "stderr": _detail_tail(observed.get("stderr")),
                "expected_stdout": _detail_head(expected.get("expected_stdout") or ""),
                "expected_stderr": _detail_head(expected.get("expected_stderr") or ""),
                "expected_exit_code": expected.get("expected_exit_code", 0),
            }
            if mismatches:
                entry["mismatched"] = mismatches
            results.append(entry)
        if len(cases) < len(spec.cases):
            any_error = True
        status = "error" if any_error else ("passed" if all_pass and results else "failed")
        return {**base, "status": status, "cases": results}

    # Worker error types that indicate broken authoring/config rather
    # than the student's code misbehaving.
    _CONFIG_ERROR_TYPES = frozenset(
        {
            "ProtocolError",
            "SpecTooLarge",
            "BadSpec",
            "MissingFunction",
            "AmbiguousFunction",
            "BadLiteral",
            "FileNotFound",
            # Prolog driver: malformed ``name/arity`` target_function or
            # case arity mismatch — authoring errors, not student bugs.
            "ArityMismatch",
        }
    )

    def _eval_function(
        self,
        spec: contract.TestSpec,
        raw: dict[str, Any],
        base: dict[str, Any],
        language: str,
    ) -> dict[str, Any]:
        if raw.get("error"):
            return {**base, "status": "error", "error_code": str(raw["error"])[:80]}
        cases = raw.get("cases") or []
        results = []
        any_error = False
        all_pass = True
        for i, (expected_case, observed) in enumerate(zip(spec.cases, cases, strict=False)):
            infra = self._infra_error(observed)
            worker = observed.get("worker") or {}
            # Full-fidelity detail for staff; student serialization
            # filters each field by the test's reveal flags (ADR 0046).
            clean_stdout = _clean_worker_stream(observed.get("stdout"))
            clean_stderr = _clean_worker_stream(observed.get("stderr"))
            entry: dict[str, Any] = {
                "index": i,
                "arguments": _bounded_arguments(expected_case.get("arguments")),
                "expected": expected_case.get("expected"),
                "stdout": _detail_tail(clean_stdout),
                "stderr": _detail_tail(clean_stderr),
            }
            if "expected_stdout" in expected_case:
                entry["expected_stdout"] = _detail_head(expected_case.get("expected_stdout") or "")
            if "expected_stderr" in expected_case:
                entry["expected_stderr"] = _detail_head(expected_case.get("expected_stderr") or "")
            if infra:
                any_error = True
                results.append({**entry, "status": "error", "error_code": infra})
                continue
            if not worker.get("ok"):
                err = worker.get("error") or {}
                err_type = str(err.get("type", "WorkerError"))
                status = "error" if err_type in self._CONFIG_ERROR_TYPES else "failed"
                if status == "error":
                    any_error = True
                else:
                    all_pass = False
                results.append(
                    {
                        **entry,
                        "status": status,
                        "error_type": err_type[:80],
                        "message": str(err.get("message", ""))[:500],
                    }
                )
                continue
            outcome_status, detail = self._check_function_case(
                expected_case, worker.get("result"), language
            )
            mismatched = list(detail.pop("mismatched", None) or [])
            if outcome_status in ("passed", "failed"):
                # Optional stream assertions: exact match against the
                # marker-stripped observed streams (ADR 0046).
                if "expected_stdout" in expected_case and clean_stdout != str(
                    expected_case.get("expected_stdout") or ""
                ):
                    mismatched.append("stdout")
                if "expected_stderr" in expected_case and clean_stderr != str(
                    expected_case.get("expected_stderr") or ""
                ):
                    mismatched.append("stderr")
                if mismatched and outcome_status == "passed":
                    outcome_status = "failed"
            if outcome_status == "failed":
                all_pass = False
            elif outcome_status != "passed":
                any_error = True
            if mismatched:
                detail["mismatched"] = mismatched
            results.append({**entry, "status": outcome_status, **detail})
        if len(cases) < len(spec.cases):
            any_error = True
        status = "error" if any_error else ("passed" if all_pass and results else "failed")
        return {**base, "status": status, "cases": results}

    def _check_function_case(
        self, expected_case: dict[str, Any], encoded: Any, language: str = ""
    ) -> tuple[str, dict[str, Any]]:
        """Compare one function case; returns (status, detail).

        ``detail`` carries the bounded observed ``actual`` return value
        for staff/student-reveal serialization, plus ``mismatched``
        naming which expectations failed (``result`` for the return
        check; stream mismatches are added by ``_eval_function``).
        """
        if language == "prolog":
            # Prolog results are canonical term text in the shared
            # ``str`` tag; expected literals are raw Prolog term source
            # canonicalized by the same prologterm parser (ADR 0094).
            try:
                term_text = literals.decode_result(encoded)
            except literals.LiteralError as exc:
                return "error", {
                    "error_code": "bad_result_encoding",
                    "message": str(exc)[:300],
                }
            if not isinstance(term_text, str):
                return "error", {
                    "error_code": "bad_result_encoding",
                    "message": "prolog result is not a string",
                }
            return self._check_prolog_case(expected_case, term_text)
        expected = expected_case.get("expected") or {}
        try:
            decoded = literals.decode_result(encoded)
        except literals.LiteralError as exc:
            return "error", {"error_code": "bad_result_encoding", "message": str(exc)[:300]}
        actual = _detail_head(repr(decoded), DETAIL_VALUE_CHARS)
        if "matcher" in expected:
            expression = expected["matcher"]
            try:
                passed = matchers.eval_matcher(str(expression), decoded)
            except matchers.MatcherError as exc:
                return "error", {
                    "actual": actual,
                    "error_code": "matcher_error",
                    "message": str(exc)[:300],
                }
            except Exception as exc:  # evaluation error (e.g. TypeError)
                return "error", {
                    "actual": actual,
                    "error_code": "matcher_eval_error",
                    "message": f"{type(exc).__name__}: {exc}"[:300],
                }
            detail: dict[str, Any] = {"actual": actual}
            if not passed:
                detail["mismatched"] = ["result"]
            return ("passed" if passed else "failed"), detail
        literal_source = expected.get("literal")
        try:
            expected_value = literals.literal_eval_source(str(literal_source), where="expected")
        except literals.LiteralError as exc:
            return "error", {
                "actual": actual,
                "error_code": "bad_expected_literal",
                "message": str(exc)[:300],
            }
        try:
            encoded_expected = literals.encode_result(expected_value)
        except literals.LiteralError as exc:
            return "error", {
                "actual": actual,
                "error_code": "bad_expected_literal",
                "message": str(exc)[:300],
            }
        try:
            # Re-encode the decoded result: dict/set member order inside the
            # worker's tagged JSON is implementation-defined (JS sorts
            # differently than literals.encode_result), so only the
            # canonical re-encoding is comparable.
            encoded_actual = literals.encode_result(decoded)
        except literals.LiteralError as exc:
            return "error", {
                "actual": actual,
                "error_code": "bad_result_encoding",
                "message": str(exc)[:300],
            }
        passed = literals.encoded_equal(encoded_expected, encoded_actual)
        detail = {"actual": actual}
        if not passed:
            detail["mismatched"] = ["result"]
        return ("passed" if passed else "failed"), detail

    def _check_prolog_case(
        self, expected_case: dict[str, Any], term_text: str
    ) -> tuple[str, dict[str, Any]]:
        """Compare one Prolog function case (ADR 0094).

        ``term_text`` is the worker's canonical Prolog term rendering;
        the expected side is the author's raw term source. Both are
        canonicalized by :mod:`cornmark_runner.prologterm` so equality
        is canonical-term equality. Matcher expressions see ``$result``
        bound to the canonical term text (a Python ``str``).
        """
        try:
            observed = prologterm.canonicalize(term_text)
        except prologterm.PrologTermError as exc:
            return "error", {
                "error_code": "bad_result_encoding",
                "message": str(exc)[:300],
            }
        actual = _detail_head(observed, DETAIL_VALUE_CHARS)
        expected = expected_case.get("expected") or {}
        if "matcher" in expected:
            expression = expected["matcher"]
            try:
                passed = matchers.eval_matcher(str(expression), observed)
            except matchers.MatcherError as exc:
                return "error", {
                    "actual": actual,
                    "error_code": "matcher_error",
                    "message": str(exc)[:300],
                }
            except Exception as exc:  # evaluation error (e.g. TypeError)
                return "error", {
                    "actual": actual,
                    "error_code": "matcher_eval_error",
                    "message": f"{type(exc).__name__}: {exc}"[:300],
                }
            detail: dict[str, Any] = {"actual": actual}
            if not passed:
                detail["mismatched"] = ["result"]
            return ("passed" if passed else "failed"), detail
        literal_source = expected.get("literal")
        if not isinstance(literal_source, str):
            return "error", {
                "actual": actual,
                "error_code": "bad_expected_literal",
                "message": "expected literal is not a string",
            }
        try:
            expected_canonical = prologterm.canonicalize(literal_source)
        except prologterm.PrologTermError as exc:
            return "error", {
                "actual": actual,
                "error_code": "bad_expected_literal",
                "message": str(exc)[:300],
            }
        detail = {"actual": actual}
        if expected_canonical != observed:
            detail["mismatched"] = ["result"]
            return "failed", detail
        return "passed", detail
