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
from pathlib import Path
from typing import Any

import httpx

from gradely_runner import archive, contract, literals, matchers, requirements
from gradely_runner.dockerapi import DockerClient, DockerError
from gradely_runner.proxy import PackageProxy, proxy_env

SANDBOX_USER = "65534:65534"
PYTEST_VERSION = "9.2.0"
LOG_TAIL_CHARS = 4000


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
    image_template: str = "gradely-runner-sandbox:py{version}"
    # Host-visible directory for per-request workspaces. Bind-mount
    # sources are resolved by the Docker *daemon* on the host, so when
    # the runner itself runs containerized this must be a path mounted
    # into the runner container at the identical host path (Compose does
    # this). Empty falls back to the system temp dir — correct only
    # when the runner runs directly on the Docker host.
    work_dir: str = ""
    package_network: str = "gradely-runner-pkg"
    package_index_url: str = "https://pypi.org/simple"
    package_allowed_hosts: tuple[str, ...] = ("pypi.org", "files.pythonhosted.org")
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
    max_run_seconds: int = 1800
    max_test_timeout_seconds: int = 600
    max_output_bytes: int = 65536
    max_archive_bytes: int = 8 * 1024 * 1024
    auth_token: str = ""
    pytest_version: str = PYTEST_VERSION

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
            for h in s("RUNNER_PACKAGE_ALLOWED_HOSTS", "pypi.org,files.pythonhosted.org").split(",")
            if h.strip()
        )
        return cls(
            docker_socket=s("RUNNER_DOCKER_SOCKET", "/var/run/docker.sock"),
            runtime=s("RUNNER_RUNTIME", "runsc"),
            allow_runc=b("RUNNER_ALLOW_RUNC"),
            image_template=s("RUNNER_IMAGE_TEMPLATE", "gradely-runner-sandbox:py{version}"),
            work_dir=s("RUNNER_WORK_DIR", ""),
            package_network=s("RUNNER_PACKAGE_NETWORK", "gradely-runner-pkg"),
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
            max_run_seconds=i("RUNNER_MAX_RUN_SECONDS", 1800),
            max_test_timeout_seconds=i("RUNNER_MAX_TEST_TIMEOUT_SECONDS", 600),
            max_output_bytes=i("RUNNER_MAX_OUTPUT_BYTES", 65536),
            max_archive_bytes=i("RUNNER_MAX_ARCHIVE_BYTES", 8 * 1024 * 1024),
            auth_token=s("RUNNER_AUTH_TOKEN", ""),
            pytest_version=s("RUNNER_PYTEST_VERSION", PYTEST_VERSION),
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

    def _run(self, request: contract.RunRequest) -> tuple[int, dict[str, Any]]:
        cfg = self.config
        image = cfg.image_template.format(version=request.python_version)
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

        workdir = Path(tempfile.mkdtemp(prefix="gradely-run-", dir=self.config.work_dir or None))
        containers: list[str] = []
        try:
            os.chmod(workdir, 0o777)
            try:
                archive.extract_archive(request.archive, workdir / "src")
            except archive.ArchiveError as exc:
                return 200, contract.error_response(request.request_id, "invalid_source", str(exc))
            try:
                req_lines = requirements.validate_requirements(request.requirements)
            except requirements.RequirementsError as exc:
                return 200, contract.error_response(
                    request.request_id, "invalid_requirements", str(exc)
                )
            (workdir / "requirements.txt").write_text(
                requirements.requirements_to_text(req_lines), encoding="utf-8"
            )
            (workdir / "pip.conf").write_text("", encoding="utf-8")
            for f in workdir.iterdir():
                if f.is_file():
                    f.chmod(0o644)
            os.chmod(workdir / "src", 0o755)
            for p in (workdir / "src").rglob("*"):
                os.chmod(p, 0o755 if p.is_dir() else 0o644)

            needs_packages = bool(req_lines) or any(t.kind == "unit_test" for t in request.tests)
            package_seconds = 0.0
            execution_seconds = 0.0
            harness_result: dict[str, Any] | None = None
            harness_error: tuple[str, str] | None = None
            if needs_packages:
                outcome = self._run_package_stage(
                    image=image,
                    workdir=workdir,
                    req_lines=req_lines,
                    has_unit=any(t.kind == "unit_test" for t in request.tests),
                    runtime=runtime,
                )
                package_seconds = outcome[1]
                if outcome[0] is not None:
                    code, message = outcome[0]
                    return 200, contract.error_response(request.request_id, code, message)
            if request.kind in ("evaluate", "prepare"):
                spec = self._sandbox_spec(request, workdir)
                (workdir / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
                os.chmod(workdir / "spec.json", 0o644)
                started = time.monotonic()
                harness_result, harness_error, _logs = self._run_exec_stage(
                    image=image, workdir=workdir, containers=containers, runtime=runtime
                )
                execution_seconds = time.monotonic() - started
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
            return 200, {
                "request_id": request.request_id,
                "status": "ok",
                "resolved_requirements": resolved,
                "tests": tests_out,
                "timing": {
                    "package_seconds": round(package_seconds, 3),
                    "execution_seconds": round(execution_seconds, 3),
                },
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

    def _base_host_config(self, *, network: str, runtime: str) -> dict[str, Any]:
        return {
            "Runtime": runtime,
            "NetworkMode": network,
            "Memory": _parse_size(self.config.memory),
            "NanoCpus": int(self.config.cpu * 1_000_000_000),
            "PidsLimit": self.config.pids,
            "ReadonlyRootfs": True,
            "SecurityOpt": ["no-new-privileges"],
            "CapDrop": ["ALL"],
            "User": SANDBOX_USER,
            "LogConfig": {"Type": "json-file", "Config": {"max-size": "1m", "max-file": "1"}},
        }

    def _run_package_stage(
        self,
        *,
        image: str,
        workdir: Path,
        req_lines: list[str],
        has_unit: bool,
        runtime: str,
    ) -> tuple[tuple[str, str] | None, float]:
        """Install requirements inside gVisor on the internal network.

        Returns ((error_code, message), elapsed) — error tuple is None on
        success. The venv lands in ``workdir/venv`` on the shared
        per-request mount.
        """
        cfg = self.config
        install_cmd = (
            "python -m venv /work/venv && "
            "/work/venv/bin/pip install --no-cache-dir -r /work/requirements.txt"
        )
        if has_unit:
            install_cmd += (
                f' && /work/venv/bin/pip install --no-cache-dir "pytest=={cfg.pytest_version}"'
            )
        cmd = ["sh", "-c", install_cmd]
        pkg_env = proxy_env(cfg.proxy_port, cfg.package_index_url, proxy_host=cfg.proxy_host)
        env = [f"{k}={v}" for k, v in pkg_env.items()]
        env += ["PATH=/usr/local/bin:/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE=1"]
        started = time.monotonic()
        containers: list[str] = []
        try:
            code, err_kind, log_tail = self._timed_container(
                image=image,
                name=f"gradely-pkg-{uuid.uuid4().hex[:12]}",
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
                timeout=cfg.package_timeout_seconds,
                containers=containers,
                runtime=runtime,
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
        # Post-install size sanity: the venv must stay within a bound so a
        # hostile build cannot fill the runner host disk unboundedly.
        venv = workdir / "venv"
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
    ) -> tuple[int | None, str | None, str]:
        """Like ``_run_container`` but with a per-stage wall-clock timeout."""
        config = {
            "Image": image,
            "Cmd": cmd,
            "Env": env,
            "User": SANDBOX_USER,
            "WorkingDir": "/tmp",
            "HostConfig": {
                **self._base_host_config(network=network, runtime=runtime),
                "Binds": binds,
                "Tmpfs": tmpfs,
            },
        }
        cid = self._docker.create_container(config, name=name)
        containers.append(cid)
        self._docker.start_container(cid)
        try:
            code = self._docker.wait_container(cid, timeout=timeout)
        except httpx.TimeoutException:
            self._docker.kill_container(cid)
            return None, "timeout", ""
        out, err = self._docker.container_logs(cid, tail=400)
        tail = (out + b"\n--- stderr ---\n" + err).decode("utf-8", errors="replace")
        return code, None, tail[-LOG_TAIL_CHARS:]

    def _run_exec_stage(
        self, *, image: str, workdir: Path, containers: list[str], runtime: str
    ) -> tuple[dict[str, Any] | None, tuple[str, str] | None, str]:
        cfg = self.config
        venv = workdir / "venv"
        binds = [
            f"{workdir / 'src'}:/work/src:ro",
            f"{workdir / 'spec.json'}:/work/spec.json:ro",
        ]
        if (venv / "bin" / "python").exists():
            binds.append(f"{venv}:/work/venv:ro")
        tmpfs = {
            "/tmp": f"rw,size={cfg.tmpfs_size}",
            "/work/jt": f"rw,size={cfg.jt_tmpfs_size}",
        }
        env = [
            "PYTHONDONTWRITEBYTECODE=1",
            "PYTHONUNBUFFERED=1",
            "PYTHONPATH=/opt/gradely",
        ]
        code, err_kind, log_tail = self._timed_container(
            image=image,
            name=f"gradely-exec-{uuid.uuid4().hex[:12]}",
            cmd=["python", "-m", "gradely_runner.harness", "/work/spec.json"],
            env=env,
            binds=binds,
            tmpfs=tmpfs,
            network="none",
            timeout=float(cfg.max_run_seconds),
            containers=containers,
            runtime=runtime,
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

    def _sandbox_spec(self, request: contract.RunRequest, workdir: Path) -> dict[str, Any]:
        """Build the sanitized spec the sandbox may see.

        Expected outputs and matcher expressions are stripped here —
        they are evaluated in this process after results return. Case
        *arguments* remain (the function must be called with them) but
        travel over stdin pipes inside the sandbox, and the spec file is
        deleted by the harness before student code executes.
        """
        venv_python = (
            "/work/venv/bin/python" if (workdir / "venv" / "bin" / "python").exists() else None
        )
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
        return {
            "src_dir": "/work/src",
            "work_dir": "/work",
            "venv_python": venv_python,
            "entrypoint": request.entrypoint,
            "max_output_bytes": self.config.max_output_bytes,
            "tests": tests,
        }

    def _evaluate(
        self, request: contract.RunRequest, harness_tests: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        by_id = {str(t.get("id")): t for t in harness_tests}
        out = []
        for spec in request.tests:
            raw = by_id.get(spec.id)
            out.append(self._evaluate_test(spec, raw))
        return out

    def _evaluate_test(self, spec: contract.TestSpec, raw: dict[str, Any] | None) -> dict[str, Any]:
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
            return self._eval_function(spec, raw, base)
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
        return {
            **base,
            "status": "passed" if passed else "failed",
            "exit_code": code,
            "stdout": str(raw.get("stdout", "")),
            "stderr": str(raw.get("stderr", "")),
            "truncated": bool(raw.get("truncated")),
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
            "BadLiteral",
            "FileNotFound",
        }
    )

    def _eval_function(
        self, spec: contract.TestSpec, raw: dict[str, Any], base: dict[str, Any]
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
            if infra:
                any_error = True
                results.append({"index": i, "status": "error", "error_code": infra})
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
                        "index": i,
                        "status": status,
                        "error_type": err_type[:80],
                        "message": str(err.get("message", ""))[:500],
                    }
                )
                continue
            outcome = self._check_function_case(expected_case, worker.get("result"))
            if outcome[0] == "error":
                any_error = True
            elif outcome[0] == "failed":
                all_pass = False
            results.append({"index": i, "status": outcome[0], **outcome[1]})
        if len(cases) < len(spec.cases):
            any_error = True
        status = "error" if any_error else ("passed" if all_pass and results else "failed")
        return {**base, "status": status, "cases": results}

    def _check_function_case(
        self, expected_case: dict[str, Any], encoded: Any
    ) -> tuple[str, dict[str, Any]]:
        """Compare one function case; returns (status, detail)."""
        expected = expected_case.get("expected") or {}
        try:
            decoded = literals.decode_result(encoded)
        except literals.LiteralError as exc:
            return "error", {"error_code": "bad_result_encoding", "message": str(exc)[:300]}
        if "matcher" in expected:
            expression = expected["matcher"]
            try:
                passed = matchers.eval_matcher(str(expression), decoded)
            except matchers.MatcherError as exc:
                return "error", {"error_code": "matcher_error", "message": str(exc)[:300]}
            except Exception as exc:  # evaluation error (e.g. TypeError)
                return "error", {
                    "error_code": "matcher_eval_error",
                    "message": f"{type(exc).__name__}: {exc}"[:300],
                }
            return ("passed" if passed else "failed"), {}
        literal_source = expected.get("literal")
        try:
            expected_value = literals.literal_eval_source(str(literal_source), where="expected")
        except literals.LiteralError as exc:
            return "error", {"error_code": "bad_expected_literal", "message": str(exc)[:300]}
        try:
            encoded_expected = literals.encode_result(expected_value)
        except literals.LiteralError as exc:
            return "error", {"error_code": "bad_expected_literal", "message": str(exc)[:300]}
        passed = literals.encoded_equal(encoded_expected, encoded)
        return ("passed" if passed else "failed"), {}
