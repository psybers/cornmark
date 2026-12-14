"""Service orchestration tests with a fake Docker Engine client.

The fake records container configs (proving runtime/network/user/limit
enforcement) and returns canned harness output, so the full request →
workspace → evaluate path is exercised without Docker. Genuine
runsc-boundary verification lives in test_live.py (Linux/runsc hosts).
"""

import base64
import io
import json
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest

from cornmark_runner import contract, languages, literals, service
from cornmark_runner.languages.python import PythonRuntime


def make_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


class FakeDocker:
    """Scripted stand-in for DockerClient."""

    def __init__(
        self,
        *,
        runtimes: tuple[str, ...] = ("runsc", "runc"),
        image_exists: bool = True,
        images: set[str] | None = None,
        image_list: list[dict[str, Any]] | None = None,
        pkg_exit: int = 0,
        pkg_timeout: bool = False,
        exec_exit: int = 0,
        exec_stdout: bytes | None = None,
        pkg_log: bytes = b"",
        compile_exit: int = 0,
        compile_timeout: bool = False,
        compile_log: bytes = b"",
    ) -> None:
        self.runtimes = list(runtimes)
        self.image_exists_flag = image_exists
        self.images = images
        self.image_list = image_list or []
        self.pkg_exit = pkg_exit
        self.pkg_timeout = pkg_timeout
        self.exec_exit = exec_exit
        self.exec_stdout: bytes = exec_stdout or b""
        self.pkg_log = pkg_log
        self.compile_exit = compile_exit
        self.compile_timeout = compile_timeout
        self.compile_log = compile_log
        self.created: list[dict[str, Any]] = []
        self.wait_timeouts: dict[str, float] = {}
        self.killed: list[str] = []
        self.removed: list[str] = []
        self.commits: list[tuple[str, str, str]] = []
        self.removed_images: list[str] = []
        self._n = 0

    def info(self) -> dict[str, Any]:
        return {"Runtimes": {name: {} for name in self.runtimes}}

    def image_exists(self, name: str) -> bool:
        if self.images is not None:
            return name in self.images
        return self.image_exists_flag

    def inspect_image(self, name: str) -> dict[str, Any]:
        return {"Id": "sha256:fakebaseimage"}

    def inspect_network(self, name: str) -> dict[str, Any]:
        return {"Containers": {}}

    def commit_container(self, container_id: str, repo: str, tag: str) -> None:
        self.commits.append((container_id, repo, tag))

    def list_images(self) -> list[dict[str, Any]]:
        return self.image_list

    def remove_image(self, name: str, *, force: bool = False) -> None:
        self.removed_images.append(name)

    def create_container(self, config: dict[str, Any], *, name: str) -> str:
        self._n += 1
        cid = f"cid{self._n}"
        self.created.append({"id": cid, "name": name, "config": config})
        return cid

    def start_container(self, cid: str) -> None:
        pass

    def wait_container(self, cid: str, *, timeout: float) -> int:
        self.wait_timeouts[cid] = timeout
        # First container created is the package stage (if any), second exec.
        idx = int(cid[3:]) - 1
        created = self.created[idx]["config"]["Cmd"]
        joined = " ".join(str(c) for c in created)
        if "pip install" in joined or "venv" in joined:
            if self.pkg_timeout:
                raise httpx.TimeoutException("timed out")
            return self.pkg_exit
        if "fake-compile" in joined:
            if self.compile_timeout:
                raise httpx.TimeoutException("timed out")
            return self.compile_exit
        return self.exec_exit

    def kill_container(self, cid: str) -> None:
        self.killed.append(cid)

    def remove_container(self, cid: str) -> None:
        self.removed.append(cid)

    def inspect_container(self, cid: str) -> dict[str, Any]:
        return {
            "Id": cid,
            "Image": "sha256:fakeimage",
            "HostConfig": {
                "Runtime": "runsc",
                "Memory": 536870912,
                "NanoCpus": 1000000000,
                "PidsLimit": 256,
                "NetworkMode": "none",
            },
            "State": {"ExitCode": 0, "StartedAt": "2026-01-01T00:00:00Z", "FinishedAt": "x"},
        }

    def container_logs(self, cid: str, *, tail: int = 2000) -> tuple[bytes, bytes]:
        idx = int(cid[3:]) - 1
        created = self.created[idx]["config"]["Cmd"]
        joined = " ".join(str(c) for c in created)
        if "pip install" in joined or "venv" in joined:
            return self.pkg_log, b""
        if "fake-compile" in joined:
            return self.compile_log, b""
        return self.exec_stdout, b""

    def close(self) -> None:
        pass


def make_service(docker: FakeDocker, **cfg_overrides: Any) -> service.RunnerService:
    defaults: dict[str, Any] = {
        "max_concurrent": 2,
        "max_run_seconds": 60,
        "package_timeout_seconds": 30,
        "max_test_timeout_seconds": 30,
    }
    defaults.update(cfg_overrides)
    cfg = service.RunnerConfig(**defaults)
    return service.RunnerService(cfg, docker=docker)  # type: ignore[arg-type]


def run_request(**overrides: Any) -> bytes:
    payload = {
        "request_id": "r1",
        "kind": "evaluate",
        "language": "python",
        "runtime_version": "3.13",
        "archive_b64": base64.b64encode(
            make_zip({"main.py": "def add(a, b):\n    return a + b\n"})
        ).decode(),
        "requirements": "",
        "tests": [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "add",
                "cases": [
                    {
                        "arguments": [{"literal": "1"}, {"literal": "2"}],
                        "expected": {"literal": "3"},
                    }
                ],
                "timeout_seconds": 10,
            }
        ],
    }
    payload.update(overrides)
    return json.dumps(payload).encode()


def harness_stdout(tests: list[dict[str, Any]] | None = None, resolved: str | None = None) -> bytes:
    doc = {
        "ok": True,
        "resolved_requirements": resolved,
        "tests": tests if tests is not None else [],
    }
    return json.dumps(doc).encode()


def fn_stdout(encoded: Any) -> bytes:
    """Harness document for one function test whose single case returned
    the given encoded worker result."""
    return harness_stdout(
        tests=[
            {
                "id": "t1",
                "kind": "function",
                "cases": [{"worker": {"ok": True, "result": encoded}}],
            }
        ]
    )


# --- fail closed ---


def test_runsc_missing_fails_closed() -> None:
    docker = FakeDocker(runtimes=("runc",))
    svc = make_service(docker)
    status, body = svc.handle("POST", "/v1/runs", body=run_request())
    assert status == 503
    assert body["error"]["code"] == "sandbox_unavailable"
    assert "gVisor" in body["error"]["message"] or "runsc" in body["error"]["message"]
    assert docker.created == []  # nothing was ever launched


def test_docker_unreachable_fails_closed() -> None:
    class DeadDocker(FakeDocker):
        def info(self) -> dict[str, Any]:
            from cornmark_runner.dockerapi import DockerError

            raise DockerError("socket gone")

    svc = make_service(DeadDocker())
    status, body = svc.handle("POST", "/v1/runs", body=run_request())
    assert status == 503
    assert body["error"]["code"] == "sandbox_unavailable"


def test_missing_image_fails_closed() -> None:
    docker = FakeDocker(image_exists=False)
    svc = make_service(docker)
    status, body = svc.handle("POST", "/v1/runs", body=run_request())
    assert status == 503
    assert body["error"]["code"] == "image_unavailable"


def test_health_reports_runtime() -> None:
    svc = make_service(FakeDocker(runtimes=("runc",)))
    status, body = svc.handle("GET", "/healthz")
    assert status == 200
    assert body["runtime_available"] is False
    assert body["status"] == "degraded"
    assert body["sandbox_runtime"] is None


# --- dev-only RUNNER_ALLOW_RUNC fallback ---


def test_allow_runc_uses_runc_when_runsc_missing() -> None:
    encoded = literals.encode_result(3)
    docker = FakeDocker(runtimes=("runc",), exec_stdout=fn_stdout(encoded))
    svc = make_service(docker, allow_runc=True)
    status, body = svc.handle("POST", "/v1/runs", body=run_request())
    assert status == 200
    assert body["tests"][0]["status"] == "passed"
    exec_cfg = _find_container(docker, "cornmark_runner.harness")
    assert exec_cfg is not None
    host = exec_cfg["config"]["HostConfig"]
    assert host["Runtime"] == "runc"
    # Only the runtime changes — the rest of the sandbox posture is identical.
    assert host["NetworkMode"] == "none"
    assert host["ReadonlyRootfs"] is True
    assert host["User"] == "65534:65534"
    assert host["CapDrop"] == ["ALL"]
    assert "no-new-privileges" in host["SecurityOpt"]


def test_allow_runc_prefers_runsc_when_present() -> None:
    encoded = literals.encode_result(3)
    docker = FakeDocker(runtimes=("runsc", "runc"), exec_stdout=fn_stdout(encoded))
    svc = make_service(docker, allow_runc=True)
    status, _body = svc.handle("POST", "/v1/runs", body=run_request())
    assert status == 200
    exec_cfg = _find_container(docker, "cornmark_runner.harness")
    assert exec_cfg is not None
    assert exec_cfg["config"]["HostConfig"]["Runtime"] == "runsc"


def test_allow_runc_still_fails_closed_without_either() -> None:
    docker = FakeDocker(runtimes=("kata",))
    svc = make_service(docker, allow_runc=True)
    status, body = svc.handle("POST", "/v1/runs", body=run_request())
    assert status == 503
    assert body["error"]["code"] == "sandbox_unavailable"
    assert docker.created == []


def test_allow_runc_health_reports_effective_runtime() -> None:
    svc = make_service(FakeDocker(runtimes=("runc",)), allow_runc=True)
    status, body = svc.handle("GET", "/healthz")
    assert status == 200
    assert body["status"] == "ok"
    assert body["runtime"] == "runsc"  # configured preference, unchanged
    assert body["sandbox_runtime"] == "runc"  # what containers would use
    assert body["runtime_available"] is True


def test_allow_runc_config_parsing() -> None:
    assert service.RunnerConfig.from_env({"RUNNER_ALLOW_RUNC": "1"}).allow_runc is True
    assert service.RunnerConfig.from_env({"RUNNER_ALLOW_RUNC": "true"}).allow_runc is True
    assert service.RunnerConfig.from_env({"RUNNER_ALLOW_RUNC": "0"}).allow_runc is False
    assert service.RunnerConfig.from_env({}).allow_runc is False


# --- contract-level rejections ---


def test_invalid_archive_rejected() -> None:
    docker = FakeDocker()
    svc = make_service(docker)
    payload = json.loads(run_request())
    payload["archive_b64"] = base64.b64encode(b"not a zip").decode()
    status, body = svc.handle("POST", "/v1/runs", body=json.dumps(payload).encode())
    assert status == 200
    assert body["error"]["code"] == "invalid_source"


def test_invalid_requirements_rejected() -> None:
    docker = FakeDocker()
    svc = make_service(docker)
    status, body = svc.handle("POST", "/v1/runs", body=run_request(requirements="-e git+https://x"))
    assert status == 200
    assert body["error"]["code"] == "invalid_requirements"


def test_bad_contract_400() -> None:
    svc = make_service(FakeDocker())
    status, _body = svc.handle("POST", "/v1/runs", body=b'{"bogus": 1}')
    assert status == 400


def test_auth_token_enforced() -> None:
    svc = make_service(FakeDocker(), auth_token="s3cret")
    status, _ = svc.handle("POST", "/v1/runs", body=run_request())
    assert status == 401
    status, _body = svc.handle(
        "POST", "/v1/runs", body=run_request(), authorization="Bearer s3cret"
    )
    # Reaches execution path (fails later on fake harness output, but not 401).
    assert status != 401


# --- sandbox container configuration ---


def _find_container(docker: FakeDocker, marker: str) -> dict[str, Any] | None:
    for c in docker.created:
        if marker in " ".join(str(x) for x in c["config"]["Cmd"]):
            return c
    return None


def test_exec_container_is_sandboxed() -> None:
    encoded = literals.encode_result(3)
    stdout = harness_stdout(
        tests=[
            {
                "id": "t1",
                "kind": "function",
                "cases": [{"worker": {"ok": True, "result": encoded}}],
            }
        ]
    )
    docker = FakeDocker(exec_stdout=stdout)
    svc = make_service(docker)
    status, _body = svc.handle("POST", "/v1/runs", body=run_request())
    assert status == 200
    exec_cfg = _find_container(docker, "cornmark_runner.harness")
    assert exec_cfg is not None
    host = exec_cfg["config"]["HostConfig"]
    assert host["Runtime"] == "runsc"
    assert host["NetworkMode"] == "none"
    assert host["ReadonlyRootfs"] is True
    assert host["User"] == "65534:65534"
    assert host["CapDrop"] == ["ALL"]
    assert host["PidsLimit"] == 256
    assert "no-new-privileges" in host["SecurityOpt"]
    # Source mounted read-only; scratch is tmpfs.
    binds = host["Binds"]
    assert any(b.endswith(":/work/src:ro") for b in binds)
    assert "/work/jt" in host["Tmpfs"]
    assert "/tmp" in host["Tmpfs"]
    # /tmp stays noexec (Docker tmpfs default); only the package-install
    # stage needs exec there for pip build backends. /work/jt must be
    # exec: compiled-language harnesses link and run test binaries from it.
    assert "exec" not in host["Tmpfs"]["/tmp"]
    assert "exec" in host["Tmpfs"]["/work/jt"]


def test_function_literal_case_passes() -> None:
    encoded = literals.encode_result(3)
    stdout = harness_stdout(
        tests=[
            {
                "id": "t1",
                "kind": "function",
                "cases": [{"worker": {"ok": True, "result": encoded}}],
            }
        ]
    )
    docker = FakeDocker(exec_stdout=stdout)
    svc = make_service(docker)
    status, body = svc.handle("POST", "/v1/runs", body=run_request())
    assert status == 200
    assert body["status"] == "ok"
    assert body["tests"][0]["status"] == "passed"


def test_function_literal_case_fails() -> None:
    encoded = literals.encode_result(4)  # wrong answer
    stdout = fn_stdout(encoded)
    docker = FakeDocker(exec_stdout=stdout)
    svc = make_service(docker)
    _, body = svc.handle("POST", "/v1/runs", body=run_request())
    assert body["tests"][0]["status"] == "failed"
    assert body["tests"][0]["cases"][0]["status"] == "failed"


def test_function_matcher_case() -> None:
    encoded = literals.encode_result("12345")
    payload = json.loads(run_request())
    payload["tests"][0]["cases"] = [
        {"arguments": [], "expected": {"matcher": r"re.fullmatch(r'[0-9]+', $result)"}}
    ]
    stdout = fn_stdout(encoded)
    docker = FakeDocker(exec_stdout=stdout)
    svc = make_service(docker)
    _, body = svc.handle("POST", "/v1/runs", body=json.dumps(payload).encode())
    assert body["tests"][0]["status"] == "passed"


def test_function_matcher_never_reaches_spec() -> None:
    """The sanitized spec written for the sandbox must not contain the
    expected/matcher material."""
    encoded = literals.encode_result(3)
    stdout = fn_stdout(encoded)
    docker = FakeDocker(exec_stdout=stdout)
    svc = make_service(docker)
    captured = {}

    orig = service.RunnerService._sandbox_spec

    def spy(
        self: service.RunnerService,
        request: contract.RunRequest,
        workdir: Path,
        lang: Any,
        **kwargs: Any,
    ) -> dict[str, Any]:
        spec = orig(self, request, workdir, lang, **kwargs)
        captured["spec"] = spec
        return spec

    svc._sandbox_spec = spy.__get__(svc, service.RunnerService)  # type: ignore[method-assign]
    svc.handle("POST", "/v1/runs", body=run_request())
    case = captured["spec"]["tests"][0]["cases"][0]
    assert "expected" not in case
    assert set(case.keys()) == {"arguments"}


def _function_stream_payload(stdout_text: str, stderr_text: str = "") -> bytes:
    """RunRequest whose single function case asserts exact streams."""
    payload = json.loads(run_request())
    payload["tests"][0]["cases"][0]["expected_stdout"] = stdout_text
    payload["tests"][0]["cases"][0]["expected_stderr"] = stderr_text
    return json.dumps(payload).encode()


def _function_stream_stdout(student_stdout: str) -> bytes:
    """Harness doc: worker returned the literal 3 and printed
    ``student_stdout`` (marker line interleaved as in production)."""
    encoded = literals.encode_result(3)
    marker = "__CORNMARK_RESULT__ " + json.dumps({"ok": True, "result": encoded})
    return harness_stdout(
        tests=[
            {
                "id": "t1",
                "kind": "function",
                "cases": [
                    {
                        "worker": {"ok": True, "result": encoded},
                        "stdout": student_stdout + marker + "\n",
                        "stderr": "",
                    }
                ],
            }
        ]
    )


def test_function_stream_assertions_pass_with_trailing_newline() -> None:
    """Marker stripping must preserve the student's trailing newline so
    ``expected_stdout`` compares like CLI's raw stream comparison."""
    docker = FakeDocker(exec_stdout=_function_stream_stdout("hello\n"))
    svc = make_service(docker)
    _, body = svc.handle("POST", "/v1/runs", body=_function_stream_payload("hello\n", ""))
    case = body["tests"][0]["cases"][0]
    assert body["tests"][0]["status"] == "passed"
    assert case["status"] == "passed"
    assert case["stdout"] == "hello\n"
    assert case["expected_stdout"] == "hello\n"


def test_function_stream_assertion_mismatch_fails() -> None:
    docker = FakeDocker(exec_stdout=_function_stream_stdout("hello\n"))
    svc = make_service(docker)
    _, body = svc.handle("POST", "/v1/runs", body=_function_stream_payload("goodbye\n", ""))
    case = body["tests"][0]["cases"][0]
    assert body["tests"][0]["status"] == "failed"
    assert case["status"] == "failed"
    assert case["mismatched"] == ["stdout"]


def test_cli_case_evaluation() -> None:
    stdout = harness_stdout(
        tests=[
            {
                "id": "c1",
                "kind": "cli",
                "entrypoint": "main.py",
                "cases": [
                    {
                        "exit_code": 0,
                        "stdout": "hello\n",
                        "stderr": "",
                        "timed_out": False,
                    }
                ],
            }
        ]
    )
    payload = json.loads(
        run_request(
            tests=[
                {
                    "id": "c1",
                    "kind": "cli",
                    "cases": [
                        {
                            "args": [],
                            "stdin": "",
                            "expected_stdout": "hello\n",
                            "expected_stderr": "",
                            "expected_exit_code": 0,
                        }
                    ],
                    "timeout_seconds": 10,
                }
            ]
        )
    )
    docker = FakeDocker(exec_stdout=stdout)
    svc = make_service(docker)
    _, body = svc.handle("POST", "/v1/runs", body=json.dumps(payload).encode())
    assert body["tests"][0]["status"] == "passed"


def test_unit_test_evaluation() -> None:
    stdout = harness_stdout(
        tests=[{"id": "u1", "kind": "unit_test", "exit_code": 0, "stdout": "", "stderr": ""}]
    )
    payload = json.loads(
        run_request(
            tests=[
                {
                    "id": "u1",
                    "kind": "unit_test",
                    "source": "def test_x(): pass",
                    "timeout_seconds": 10,
                }
            ]
        )
    )
    docker = FakeDocker(exec_stdout=stdout)
    svc = make_service(docker)
    _, body = svc.handle("POST", "/v1/runs", body=json.dumps(payload).encode())
    assert body["tests"][0]["status"] == "passed"
    assert body["tests"][0]["cases"] == []


def test_unit_test_evaluation_cases() -> None:
    """Harness ``-rA`` case outcomes pass through normalized; unknown
    statuses degrade to ``error`` rather than leaking raw tokens."""
    stdout = harness_stdout(
        tests=[
            {
                "id": "u1",
                "kind": "unit_test",
                "exit_code": 1,
                "stdout": "",
                "stderr": "",
                "cases": [
                    {"name": "test_ok", "status": "passed"},
                    {"name": "test_bad", "status": "failed"},
                    {"name": "test_skip", "status": "skipped"},
                    {"name": "test_weird", "status": "bogus"},
                    "not-a-dict",
                ],
            }
        ]
    )
    payload = json.loads(
        run_request(
            tests=[
                {
                    "id": "u1",
                    "kind": "unit_test",
                    "source": "def test_x(): pass",
                    "timeout_seconds": 10,
                }
            ]
        )
    )
    docker = FakeDocker(exec_stdout=stdout)
    svc = make_service(docker)
    _, body = svc.handle("POST", "/v1/runs", body=json.dumps(payload).encode())
    test = body["tests"][0]
    assert test["status"] == "failed"
    assert test["cases"] == [
        {"name": "test_ok", "status": "passed"},
        {"name": "test_bad", "status": "failed"},
        {"name": "test_skip", "status": "skipped"},
        {"name": "test_weird", "status": "error"},
    ]


def test_worker_error_classification() -> None:
    stdout = harness_stdout(
        tests=[
            {
                "id": "t1",
                "kind": "function",
                "cases": [
                    {"worker": {"ok": False, "error": {"type": "ValueError", "message": "boom"}}}
                ],
            }
        ]
    )
    docker = FakeDocker(exec_stdout=stdout)
    svc = make_service(docker)
    _, body = svc.handle("POST", "/v1/runs", body=run_request())
    # Student-code exception → failed, not infra error.
    assert body["tests"][0]["status"] == "failed"
    assert body["tests"][0]["cases"][0]["error_type"] == "ValueError"


def test_missing_function_is_error() -> None:
    stdout = harness_stdout(
        tests=[
            {
                "id": "t1",
                "kind": "function",
                "error": "function_not_found",
                "cases": [],
            }
        ]
    )
    docker = FakeDocker(exec_stdout=stdout)
    svc = make_service(docker)
    _, body = svc.handle("POST", "/v1/runs", body=run_request())
    assert body["tests"][0]["status"] == "error"
    assert body["tests"][0]["error_code"] == "function_not_found"


# --- package stage ---


def _pkg_payload(requirements: str = "requests==2.31.0\n") -> bytes:
    return run_request(requirements=requirements)


def test_package_stage_uses_internal_network_and_proxy() -> None:
    encoded = literals.encode_result(3)
    stdout = fn_stdout(encoded)
    docker = FakeDocker(exec_stdout=stdout)
    svc = make_service(docker)
    svc.handle("POST", "/v1/runs", body=_pkg_payload())
    pkg = _find_container(docker, "pip install")
    assert pkg is not None
    host = pkg["config"]["HostConfig"]
    assert host["Runtime"] == "runsc"
    assert host["NetworkMode"] == "cornmark-runner-pkg"
    # Package scratch must be executable: pip build isolation dlopen()s
    # build backends (e.g. Cython) from TMPDIR, and Docker tmpfs defaults
    # to noexec (enforced by runc). It also gets the larger
    # package_tmpfs_size bound — pip stages all downloads under TMPDIR.
    assert "exec" in host["Tmpfs"]["/tmp"]
    assert "size=1g" in host["Tmpfs"]["/tmp"]
    env = dict(e.split("=", 1) for e in pkg["config"]["Env"])
    assert env["PIP_INDEX_URL"] == "https://pypi.org/simple"
    assert "runner:8899" in env["HTTPS_PROXY"]
    assert env["NO_PROXY"] == ""


def test_package_proxy_host_resolves_to_package_network_ip() -> None:
    """runsc cannot use Docker embedded DNS, so the proxy hop uses the
    endpoint IP discovered through the Engine API."""

    class ProxyDocker(FakeDocker):
        def inspect_network(self, name: str) -> dict[str, Any]:
            return {"Containers": {"proxycid": {"Name": "cornmark-runner-proxy-1"}}}

        def inspect_container(self, container_id: str) -> dict[str, Any]:
            if container_id == "proxycid":
                return {
                    "Name": "/cornmark-runner-proxy-1",
                    "NetworkSettings": {
                        "Networks": {
                            "cornmark-runner-pkg": {
                                "Aliases": ["cornmark-runner-proxy-1", "runner-proxy"],
                                "DNSNames": ["cornmark-runner-proxy-1", "runner-proxy"],
                                "IPAddress": "172.20.0.2",
                            }
                        }
                    },
                }
            return super().inspect_container(container_id)

    encoded = literals.encode_result(3)
    docker = ProxyDocker(exec_stdout=fn_stdout(encoded))
    svc = make_service(docker, proxy_host="runner-proxy")
    svc.handle("POST", "/v1/runs", body=_pkg_payload())
    pkg = _find_container(docker, "pip install")
    assert pkg is not None
    env = dict(e.split("=", 1) for e in pkg["config"]["Env"])
    assert "172.20.0.2:8899" in env["HTTPS_PROXY"]
    assert "runner-proxy" not in env["HTTPS_PROXY"]


def test_package_failure_is_dependency_resolution() -> None:
    docker = FakeDocker(pkg_exit=1, pkg_log=b"ERROR: No matching distribution")
    svc = make_service(docker)
    status, body = svc.handle("POST", "/v1/runs", body=_pkg_payload())
    assert status == 200
    assert body["error"]["code"] == "dependency_resolution"
    # Exec stage must not have run.
    assert _find_container(docker, "cornmark_runner.harness") is None


def test_prepare_returns_frozen_versions() -> None:
    freeze = "requests==2.31.0\ncertifi==2024.1.1\n"
    stdout = harness_stdout(tests=[], resolved=freeze)
    docker = FakeDocker(exec_stdout=stdout)
    svc = make_service(docker)
    status, body = svc.handle(
        "POST", "/v1/runs", body=run_request(kind="prepare", tests=[], requirements="requests\n")
    )
    assert status == 200
    assert body["status"] == "ok"
    assert body["resolved_requirements"] == freeze


def test_exec_timeout_is_error() -> None:
    docker = FakeDocker(exec_exit=137)
    svc = make_service(docker)
    # wait_container returning nonzero exit → infrastructure; timeout path
    # exercised via httpx.TimeoutException in dockerapi-level tests.
    _, body = svc.handle("POST", "/v1/runs", body=run_request())
    assert body["error"]["code"] == "infrastructure"


def test_busy_when_at_capacity() -> None:
    docker = FakeDocker(exec_stdout=harness_stdout(tests=[]))
    svc = make_service(docker, max_concurrent=1)
    # Hold the semaphore artificially.
    svc._semaphore.acquire()
    status, body = svc.handle("POST", "/v1/runs", body=run_request())
    assert status == 503
    assert body["error"]["code"] == "busy"
    svc._semaphore.release()


# --- prebuilt environment images (ADR 0044) ---


def env_request(**overrides: Any) -> bytes:
    payload = {
        "request_id": "env1",
        "language": "python",
        "runtime_version": "3.13",
        "requirements": "requests\n",
    }
    payload.update(overrides)
    return json.dumps(payload).encode()


def unit_run_request(**overrides: Any) -> bytes:
    payload = json.loads(run_request())
    payload["tests"] = [
        {
            "id": "t1",
            "kind": "unit_test",
            "source": "def test_add():\n    assert add(1, 2) == 3\n",
            "timeout_seconds": 10,
        }
    ]
    payload.update(overrides)
    return json.dumps(payload).encode()


def _base_image(svc: service.RunnerService) -> str:
    return svc.config.image_template.format(version="3.13")


def test_env_build_commits_derived_image() -> None:
    # The images set contains the base image but not the env tag.
    docker = FakeDocker(images={"cornmark-runner-sandbox:py3.13"})
    svc = make_service(docker)
    expected_tag = languages.get_language("python").environment_image_tag(
        svc.config, "3.13", ["requests"], "sha256:fakebaseimage"
    )
    status, body = svc.handle("POST", "/v1/environments", body=env_request())
    assert status == 200
    assert body["status"] == "ok"
    assert body["image"] == expected_tag
    assert body["cached"] is False
    # Exactly one container: the isolated install, run as root with a
    # writable rootfs on the package network.
    assert len(docker.created) == 1
    cfg = docker.created[0]["config"]
    assert cfg["User"] == "0:0"
    assert cfg["HostConfig"]["ReadonlyRootfs"] is False
    assert cfg["HostConfig"]["NetworkMode"] == svc.config.package_network
    assert cfg["HostConfig"]["Runtime"] == "runsc"
    cmd = " ".join(str(c) for c in cfg["Cmd"])
    assert "pip install" in cmd and f"pytest=={svc.config.pytest_version}" in cmd
    # The resulting layer is committed under repo/tag.
    repo, _, tag_name = expected_tag.rpartition(":")
    assert docker.commits == [(docker.created[0]["id"], repo, tag_name)]


def test_env_build_cache_hit_skips_install() -> None:
    docker = FakeDocker()
    svc = make_service(docker)
    tag = languages.get_language("python").environment_image_tag(
        svc.config, "3.13", ["requests"], "sha256:fakebaseimage"
    )
    docker.images = {tag, _base_image(svc)}
    status, body = svc.handle("POST", "/v1/environments", body=env_request())
    assert status == 200
    assert body["status"] == "ok"
    assert body["cached"] is True
    assert docker.created == []
    assert docker.commits == []


def test_env_build_pip_failure_is_dependency_resolution() -> None:
    docker = FakeDocker(images={"cornmark-runner-sandbox:py3.13"}, pkg_exit=1, pkg_log=b"boom")
    svc = make_service(docker)
    status, body = svc.handle("POST", "/v1/environments", body=env_request())
    assert status == 200
    assert body["error"]["code"] == "dependency_resolution"
    assert docker.commits == []


def test_env_build_rejects_policy_violating_requirements() -> None:
    svc = make_service(FakeDocker())
    status, body = svc.handle(
        "POST", "/v1/environments", body=env_request(requirements="-e git+https://x")
    )
    assert status == 200
    assert body["error"]["code"] == "invalid_requirements"


def test_env_build_missing_base_image_fails_closed() -> None:
    docker = FakeDocker(images=set())
    svc = make_service(docker)
    status, body = svc.handle("POST", "/v1/environments", body=env_request())
    assert status == 503
    assert body["error"]["code"] == "image_unavailable"


def _image_doc(ref: str, created: str) -> dict[str, Any]:
    return {"RepoTags": [ref], "Created": created}


def test_env_prune_keeps_listed_and_young_images() -> None:
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    old = (now - timedelta(hours=2)).isoformat().replace("+00:00", "Z")
    young = now.isoformat().replace("+00:00", "Z")
    docker = FakeDocker(
        image_list=[
            _image_doc("cornmark-runner-env:py3.13-keep", old),
            _image_doc("cornmark-runner-env:py3.13-drop", old),
            _image_doc("cornmark-runner-env:py3.13-new", young),
            _image_doc("other/image:latest", old),
        ]
    )
    svc = make_service(docker)
    status, body = svc.handle(
        "POST",
        "/v1/environments/prune",
        body=json.dumps({"keep": ["cornmark-runner-env:py3.13-keep"]}).encode(),
    )
    assert status == 200
    assert body["status"] == "ok"
    assert sorted(body["removed"]) == ["cornmark-runner-env:py3.13-drop"]
    assert docker.removed_images == ["cornmark-runner-env:py3.13-drop"]


def test_run_with_env_image_skips_package_stage() -> None:
    encoded = literals.encode_result(True)
    stdout = harness_stdout(
        tests=[
            {
                "id": "t1",
                "kind": "unit_test",
                "cases": [{"worker": {"ok": True, "result": encoded}}],
            }
        ]
    )
    docker = FakeDocker(exec_stdout=stdout)
    svc = make_service(docker)
    env_image = "cornmark-runner-env:py3.13-deadbeef"
    status, _body = svc.handle(
        "POST",
        "/v1/runs",
        body=unit_run_request(requirements="", environment_image=env_image),
    )
    assert status == 200
    # No package-stage container: only the exec stage ran.
    assert all(
        "pip install" not in " ".join(str(c) for c in c_["config"]["Cmd"]) for c_ in docker.created
    )
    exec_cfg = _find_container(docker, "cornmark_runner.harness")
    assert exec_cfg is not None
    assert exec_cfg["config"]["Image"] == env_image


def test_run_with_env_image_installs_only_student_reqs() -> None:
    encoded = literals.encode_result(True)
    stdout = harness_stdout(
        tests=[
            {
                "id": "t1",
                "kind": "unit_test",
                "cases": [{"worker": {"ok": True, "result": encoded}}],
            }
        ]
    )
    docker = FakeDocker(exec_stdout=stdout)
    svc = make_service(docker)
    env_image = "cornmark-runner-env:py3.13-deadbeef"
    status, _body = svc.handle(
        "POST",
        "/v1/runs",
        body=unit_run_request(requirements="six\n", environment_image=env_image),
    )
    assert status == 200
    pkg_cfg = _find_container(docker, "pip install")
    assert pkg_cfg is not None
    cmd = " ".join(str(c) for c in pkg_cfg["config"]["Cmd"])
    # Student additions install into a system-site-packages venv; the
    # env image's pytest pin is not reinstalled.
    assert "--system-site-packages" in cmd
    assert "pytest==" not in cmd
    assert pkg_cfg["config"]["Image"] == env_image


def test_env_build_and_prune_bounded_by_env_semaphore() -> None:
    docker = FakeDocker(images={"cornmark-runner-sandbox:py3.13"})
    svc = make_service(docker)
    svc._env_semaphore.acquire()
    try:
        status, body = svc.handle("POST", "/v1/environments", body=env_request())
        assert status == 503
        assert body["error"]["code"] == "busy"
        status, body = svc.handle("POST", "/v1/environments/prune", body=b'{"keep": []}')
        assert status == 503
        assert body["error"]["code"] == "busy"
    finally:
        svc._env_semaphore.release()
    # Released: both endpoints work again.
    status, body = svc.handle("POST", "/v1/environments/prune", body=b'{"keep": []}')
    assert status == 200


def test_env_build_timeout_is_retryable_503() -> None:
    docker = FakeDocker(images={"cornmark-runner-sandbox:py3.13"}, pkg_timeout=True)
    svc = make_service(docker)
    status, body = svc.handle("POST", "/v1/environments", body=env_request())
    # 503 (not a 200 contract error) so the app records a retryable
    # item failure and the sweep rebuilds — a slow install must not
    # mark the version deterministically failed.
    assert status == 503
    assert body["error"]["code"] == "build_timeout"
    assert docker.commits == []


def test_env_build_fails_closed_without_base_image_id() -> None:
    docker = FakeDocker(images={"cornmark-runner-sandbox:py3.13"})
    docker.inspect_image = lambda name: {}  # type: ignore[method-assign]
    svc = make_service(docker)
    status, body = svc.handle("POST", "/v1/environments", body=env_request())
    assert status == 503
    assert body["error"]["code"] == "infrastructure"
    assert docker.created == []


def test_run_rejects_foreign_environment_image() -> None:
    docker = FakeDocker(exec_stdout=harness_stdout(tests=[]))
    svc = make_service(docker)
    status, body = svc.handle(
        "POST",
        "/v1/runs",
        body=unit_run_request(requirements="", environment_image="malicious/image:latest"),
    )
    assert status == 200
    assert body["error"]["code"] == "invalid_environment_image"
    assert docker.created == []


# --- Haskell env-image test-runner pins (ADR 0092) ---


def haskell_run_request(**overrides: Any) -> bytes:
    payload = json.loads(run_request())
    payload.update(
        {
            "language": "haskell",
            "runtime_version": "9.12.4",
            "archive_b64": base64.b64encode(
                make_zip({"Main.hs": ("module Main where\nmain :: IO ()\nmain = return ()\n")})
            ).decode(),
            "requirements": "",
        }
    )
    payload.update(overrides)
    return json.dumps(payload).encode()


def test_haskell_env_image_unit_run_installs_hunit_pin() -> None:
    """Haskell's merged Cabal environment cannot layer onto the env image,
    so the package stage must still install the HUnit pin per attempt."""
    docker = FakeDocker(
        exec_stdout=harness_stdout(
            tests=[{"id": "t1", "kind": "unit_test", "exit_code": 0, "cases": []}]
        )
    )
    svc = make_service(docker)
    env_image = "cornmark-runner-env:haskell9.12.4-deadbeef"
    status, _body = svc.handle(
        "POST",
        "/v1/runs",
        body=haskell_run_request(
            environment_image=env_image,
            tests=[
                {
                    "id": "t1",
                    "kind": "unit_test",
                    "source": "module T where\ncornmarkTests = undefined\n",
                    "timeout_seconds": 10,
                }
            ],
        ),
    )
    assert status == 200
    pkg_cfg = _find_container(docker, "install -j2 --lib --package-env")
    assert pkg_cfg is not None
    cmd = " ".join(str(c) for c in pkg_cfg["config"]["Cmd"])
    assert "HUnit-1.6.2.0" in cmd
    assert "aeson-2.2.5.1" not in cmd
    assert pkg_cfg["config"]["Image"] == env_image
    assert pkg_cfg["config"]["HostConfig"]["Memory"] == 2 * 1024**3
    assert docker.wait_timeouts[pkg_cfg["id"]] == 1800


def test_haskell_env_image_function_run_installs_aeson_pin() -> None:
    """Function tests need the aeson worker pin even with no unit tests —
    the old unit-only gate dropped it entirely."""
    docker = FakeDocker(exec_stdout=harness_stdout(tests=[]))
    svc = make_service(docker)
    status, _body = svc.handle(
        "POST",
        "/v1/runs",
        body=haskell_run_request(
            environment_image="cornmark-runner-env:haskell9.12.4-deadbeef",
            tests=[
                {
                    "id": "t1",
                    "kind": "function",
                    "target_function": "add",
                    "cases": [
                        {
                            "arguments": [{"literal": "1"}, {"literal": "2"}],
                            "expected": {"literal": "3"},
                        }
                    ],
                    "timeout_seconds": 10,
                }
            ],
        ),
    )
    assert status == 200
    pkg_cfg = _find_container(docker, "install -j2 --lib --package-env")
    assert pkg_cfg is not None
    cmd = " ".join(str(c) for c in pkg_cfg["config"]["Cmd"])
    assert "aeson-2.2.5.1" in cmd
    assert "HUnit-1.6.2.0" not in cmd


def test_haskell_env_image_cli_only_run_skips_package_stage() -> None:
    """CLI-only runs on an env image need no per-run Cabal install."""
    docker = FakeDocker(exec_stdout=harness_stdout(tests=[]))
    svc = make_service(docker)
    status, _body = svc.handle(
        "POST",
        "/v1/runs",
        body=haskell_run_request(
            environment_image="cornmark-runner-env:haskell9.12.4-deadbeef",
            tests=[
                {
                    "id": "t1",
                    "kind": "cli",
                    "cases": [{"args": [], "stdin": ""}],
                    "timeout_seconds": 10,
                }
            ],
        ),
    )
    assert status == 200
    assert _find_container(docker, "install -j2 --lib --package-env") is None


# --- compilation stage (per-language compile_argv) ---


class _CompilePythonRuntime(PythonRuntime):
    """Python-shaped runtime that declares a compilation stage."""

    name = "compilepy"

    def compile_argv(self, *, src_dir: str, build_dir: str) -> list[str]:
        return ["fake-compile", src_dir, "-o", build_dir]


@pytest.fixture(scope="module", autouse=True)
def _compilepy_runtime_registration() -> Any:
    """Keep the synthetic compile-language registration scoped to this module.

    pytest-xdist workers import every test module during collection; an
    import-time global registration leaks into unrelated tests that enumerate
    runner languages on the same worker. Fixture teardown removes it after
    this module's compile-stage tests finish.
    """
    runtime = _CompilePythonRuntime()
    languages.register(runtime)
    yield
    registry = languages._REGISTRY
    if registry.get("compilepy") is runtime:
        registry.pop("compilepy")


def test_compile_stage_runs_before_exec_and_exposes_build_dir() -> None:
    docker = FakeDocker(exec_stdout=harness_stdout(tests=[]))
    svc = make_service(docker)
    status, body = svc.handle("POST", "/v1/runs", body=run_request(language="compilepy"))
    assert status == 200, body
    assert body["status"] == "ok"
    compile_cfg = _find_container(docker, "fake-compile")
    exec_cfg = _find_container(docker, "cornmark_runner.harness")
    assert compile_cfg is not None and exec_cfg is not None
    # Compile ran first, then the test-execution stage.
    assert docker.created.index(compile_cfg) < docker.created.index(exec_cfg)
    compile_host = compile_cfg["config"]["HostConfig"]
    assert compile_host["NetworkMode"] == "none"
    assert compile_host["Runtime"] == "runsc"
    binds = compile_host["Binds"]
    assert any(b.endswith(":/work/src:ro") for b in binds)
    # The build dir is writable for the compiler…
    assert any(b.endswith(":/work/build") for b in binds)
    # …and mounted read-only into the execution stage for the artifacts.
    exec_binds = exec_cfg["config"]["HostConfig"]["Binds"]
    assert any(b.endswith(":/work/build:ro") for b in exec_binds)


def test_compile_failure_returns_compile_error_and_skips_exec(tmp_path: Path) -> None:
    docker = FakeDocker(
        compile_exit=1,
        compile_log=b"compiler says no\n",
        exec_stdout=harness_stdout(tests=[]),
    )
    svc = make_service(docker, work_dir=str(tmp_path))
    status, body = svc.handle("POST", "/v1/runs", body=run_request(language="compilepy"))
    assert status == 200
    assert body["status"] == "error"
    assert body["error"]["code"] == "compile_error"
    assert "compilation failed (exit 1)" in body["error"]["message"]
    assert "compiler says no" in body["error"]["message"]
    # The execution stage never ran — compilation gates the run.
    assert _find_container(docker, "cornmark_runner.harness") is None
    # The compile container is still recorded for the staff debug view.
    record_dir = tmp_path / "debug" / "r1"
    record = json.loads((record_dir / "record.json").read_text())
    stages = [c["stage"] for c in record["containers"]]
    assert stages == ["compile"]


def test_compile_timeout_is_compile_error() -> None:
    docker = FakeDocker(compile_timeout=True)
    svc = make_service(docker, compile_timeout_seconds=5)
    status, body = svc.handle("POST", "/v1/runs", body=run_request(language="compilepy"))
    assert status == 200
    assert body["error"]["code"] == "compile_error"
    assert "timed out" in body["error"]["message"]


def test_python_runs_have_no_compile_stage() -> None:
    """CPython declares no compilation step: the pipeline is unchanged —
    no compile container, no /work/build bind, no spec build_dir."""
    docker = FakeDocker(exec_stdout=harness_stdout(tests=[]))
    svc = make_service(docker)
    status, _body = svc.handle("POST", "/v1/runs", body=run_request())
    assert status == 200
    assert _find_container(docker, "fake-compile") is None
    exec_cfg = _find_container(docker, "cornmark_runner.harness")
    assert exec_cfg is not None
    assert not any(b.endswith(":/work/build:ro") for b in exec_cfg["config"]["HostConfig"]["Binds"])


def test_compile_stage_runs_after_package_install() -> None:
    """Package install precedes compilation so the compile stage sees the
    run environment bind; compilation precedes test execution."""
    docker = FakeDocker(exec_stdout=harness_stdout(tests=[]))
    svc = make_service(docker)
    status, body = svc.handle(
        "POST",
        "/v1/runs",
        body=run_request(language="compilepy", requirements="requests==2.0"),
    )
    assert status == 200, body
    pkg_cfg = _find_container(docker, "venv")
    compile_cfg = _find_container(docker, "fake-compile")
    exec_cfg = _find_container(docker, "cornmark_runner.harness")
    assert pkg_cfg is not None and compile_cfg is not None and exec_cfg is not None
    order = [docker.created.index(c) for c in (pkg_cfg, compile_cfg, exec_cfg)]
    assert order == sorted(order)


def test_prepare_requests_skip_compile_stage() -> None:
    """``prepare`` builds environments, not evaluations — no compile."""
    docker = FakeDocker(exec_stdout=harness_stdout(tests=[]))
    svc = make_service(docker)
    payload = json.loads(run_request(kind="prepare", language="compilepy"))
    payload.pop("tests")
    status, body = svc.handle("POST", "/v1/runs", body=json.dumps(payload).encode())
    assert status == 200, body
    assert body["status"] == "ok"
    assert _find_container(docker, "fake-compile") is None


# --- Prolog evaluation (ADR 0094) ---


def prolog_run_request(**overrides: Any) -> bytes:
    payload = {
        "request_id": "r1",
        "kind": "evaluate",
        "language": "prolog",
        "runtime_version": "9",
        "archive_b64": base64.b64encode(
            make_zip({"main.pl": "add(X, Y, Z) :- Z is X + Y.\n"})
        ).decode(),
        "requirements": "",
        "tests": [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "add/3",
                "cases": [
                    {
                        "arguments": [{"literal": "1"}, {"literal": "2"}],
                        "expected": {"literal": "3"},
                    }
                ],
                "timeout_seconds": 10,
            }
        ],
    }
    payload.update(overrides)
    return json.dumps(payload).encode()


def test_prolog_exec_stage_uses_harness_and_image() -> None:
    docker = FakeDocker(exec_stdout=harness_stdout(tests=[]))
    svc = make_service(docker)
    status, body = svc.handle("POST", "/v1/runs", body=prolog_run_request())
    assert status == 200, body
    assert body["status"] == "ok"
    exec_cfg = _find_container(docker, "prolog_harness.py")
    assert exec_cfg is not None
    # No compile stage for Prolog.
    assert _find_container(docker, "fake-compile") is None
    assert not any(b.endswith(":/work/build:ro") for b in exec_cfg["config"]["HostConfig"]["Binds"])
    assert "prolog9" in exec_cfg["config"]["Image"]


def test_prolog_function_literal_canonical_equality() -> None:
    """Expected term source and worker term text compare canonically:
    ``f(1,[a,b])`` == ``f(1, [a, b])`` despite different spacing."""
    encoded = literals.encode_result("f(1, [a, b])")
    payload = json.loads(prolog_run_request())
    payload["tests"][0]["target_function"] = "echo/2"
    payload["tests"][0]["cases"] = [
        {
            "arguments": [{"literal": "x"}],
            "expected": {"literal": "f(1,[a,b])"},
        }
    ]
    stdout = harness_stdout(
        tests=[
            {
                "id": "t1",
                "kind": "function",
                "cases": [{"worker": {"ok": True, "result": encoded}}],
            }
        ]
    )
    docker = FakeDocker(exec_stdout=stdout)
    svc = make_service(docker)
    _, body = svc.handle("POST", "/v1/runs", body=json.dumps(payload).encode())
    assert body["tests"][0]["status"] == "passed"
    assert body["tests"][0]["cases"][0]["status"] == "passed"


def test_prolog_function_literal_mismatch_fails() -> None:
    encoded = literals.encode_result("4")
    docker = FakeDocker(exec_stdout=fn_stdout(encoded))
    svc = make_service(docker)
    _, body = svc.handle("POST", "/v1/runs", body=prolog_run_request())
    assert body["tests"][0]["status"] == "failed"
    assert body["tests"][0]["cases"][0]["status"] == "failed"


def test_prolog_function_matcher_sees_term_text() -> None:
    """Matchers bind ``$result`` to the canonical term text string."""
    encoded = literals.encode_result("f(a, [1, 2])")
    payload = json.loads(prolog_run_request())
    payload["tests"][0]["cases"] = [
        {
            "arguments": [{"literal": "x"}],
            "expected": {"matcher": "$result.startswith('f(') and 'a' in $result"},
        }
    ]
    stdout = harness_stdout(
        tests=[
            {
                "id": "t1",
                "kind": "function",
                "cases": [{"worker": {"ok": True, "result": encoded}}],
            }
        ]
    )
    docker = FakeDocker(exec_stdout=stdout)
    svc = make_service(docker)
    _, body = svc.handle("POST", "/v1/runs", body=json.dumps(payload).encode())
    assert body["tests"][0]["status"] == "passed"


def test_prolog_bad_result_term_is_error() -> None:
    """A worker result that is not a parseable Prolog term is an
    infrastructure error, not a wrong answer."""
    encoded = literals.encode_result("not a prolog term at all!!!")
    docker = FakeDocker(exec_stdout=fn_stdout(encoded))
    svc = make_service(docker)
    _, body = svc.handle("POST", "/v1/runs", body=prolog_run_request())
    case = body["tests"][0]["cases"][0]
    assert case["status"] == "error"
    assert case["error_code"] == "bad_result_encoding"


# --- Swift evaluation (ADR 0107) ---


def swift_run_request(**overrides: Any) -> bytes:
    payload = json.loads(run_request())
    payload.update(
        {
            "language": "swift",
            "runtime_version": "6.4",
            "archive_b64": base64.b64encode(
                make_zip({"calc.swift": ("func add(_ a: Int, _ b: Int) -> Int { a + b }\n")})
            ).decode(),
            "requirements": "",
        }
    )
    payload.update(overrides)
    return json.dumps(payload).encode()


def test_swift_compile_and_exec_stages() -> None:
    """Swift runs a whole-module ``swiftc -typecheck`` compile stage
    before the harness execution stage (unlike Prolog, which has none)."""
    docker = FakeDocker(exec_stdout=harness_stdout(tests=[]))
    svc = make_service(docker)
    status, body = svc.handle("POST", "/v1/runs", body=swift_run_request())
    assert status == 200, body
    assert body["status"] == "ok"
    compile_cfg = _find_container(docker, "swiftc")
    exec_cfg = _find_container(docker, "swift_harness.py")
    assert compile_cfg is not None and exec_cfg is not None
    assert docker.created.index(compile_cfg) < docker.created.index(exec_cfg)
    assert "swift6.4" in compile_cfg["config"]["Image"]
    assert "swift6.4" in exec_cfg["config"]["Image"]


def test_swift_function_literal_equality() -> None:
    """Tagged worker results decode to plain values and compare against
    the case's Python-literal expected value."""
    encoded = literals.encode_result(3)
    docker = FakeDocker(exec_stdout=fn_stdout(encoded))
    svc = make_service(docker)
    _, body = svc.handle("POST", "/v1/runs", body=swift_run_request())
    assert body["tests"][0]["status"] == "passed"
    assert body["tests"][0]["cases"][0]["status"] == "passed"
