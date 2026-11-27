"""Sandbox debug-record tests: store/read/prune/path-safety + the
``GET /v1/runs/{request_id}/debug`` endpoint through the real service.
"""

import base64
import io
import json
import os
import time
import zipfile
from pathlib import Path
from typing import Any

from cornmark_runner import contract, debug, service


def make_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


class FakeDocker:
    """Minimal scripted Docker stand-in for debug-path tests."""

    def __init__(self, *, runtimes: tuple[str, ...] = ("runsc",)) -> None:
        self.runtimes = list(runtimes)
        self.created: list[dict[str, Any]] = []
        self._n = 0

    def info(self) -> dict[str, Any]:
        return {"Runtimes": {name: {} for name in self.runtimes}}

    def image_exists(self, name: str) -> bool:
        return True

    def create_container(self, config: dict[str, Any], *, name: str) -> str:
        self._n += 1
        cid = f"cid{self._n}"
        self.created.append({"id": cid, "name": name, "config": config})
        return cid

    def start_container(self, cid: str) -> None:
        pass

    def wait_container(self, cid: str, *, timeout: float) -> int:
        return 0

    def kill_container(self, cid: str) -> None:
        pass

    def remove_container(self, cid: str) -> None:
        pass

    def inspect_container(self, cid: str) -> dict[str, Any]:
        return {
            "Id": cid,
            "Image": "sha256:fake",
            "HostConfig": {"Runtime": "runsc", "Memory": 1, "NanoCpus": 2},
            "State": {"ExitCode": 0},
        }

    def container_logs(self, cid: str, *, tail: int = 2000) -> tuple[bytes, bytes]:
        return b"pkg-out", b"pkg-err"

    def close(self) -> None:
        pass


def _service(
    tmp_path: Path, docker: FakeDocker | None = None, **overrides: Any
) -> service.RunnerService:
    cfg = service.RunnerConfig(work_dir=str(tmp_path), **overrides)
    return service.RunnerService(cfg, docker=docker or FakeDocker())  # type: ignore[arg-type]


def _request(rid: str = "attempt-1", **overrides: Any) -> bytes:
    payload = {
        "request_id": rid,
        "kind": "evaluate",
        "language": "python",
        "runtime_version": "3.13",
        "archive_b64": base64.b64encode(make_zip({"main.py": "x = 1\n"})).decode(),
        "requirements": "",
        "tests": [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "f",
                "cases": [{"arguments": [], "expected": {"literal": "1"}}],
                "timeout_seconds": 10,
            }
        ],
    }
    payload.update(overrides)
    return json.dumps(payload).encode()


def _exec_stdout() -> bytes:
    doc = {
        "ok": True,
        "resolved_requirements": "requests==2.31.0\n",
        "tests": [{"id": "t1", "kind": "function", "cases": []}],
    }
    return json.dumps(doc).encode()


# --- contract.is_request_id ---


def test_is_request_id_accepts_contract_ids() -> None:
    assert contract.is_request_id("attempt-12")
    assert contract.is_request_id("r1")
    assert contract.is_request_id("a.b:c_d-9")


def test_is_request_id_rejects_unsafe() -> None:
    for bad in ("", "..", ".", "a/b", "a\\b", "a b", "x" * 129, "-lead?", "a\x00b"):
        assert not contract.is_request_id(bad), bad


# --- debug.store / debug.read ---


def test_store_and_read_roundtrip(tmp_path: Path) -> None:
    root = debug.debug_root(str(tmp_path))
    record = {
        "request_id": "attempt-7",
        "kind": "evaluate",
        "status": "ok",
        "containers": [{"stage": "exec", "exit_code": 0, "stdout": "hello out", "stderr": "warn"}],
    }
    debug.store(root, "attempt-7", record, retention_seconds=3600, max_records=10)
    loaded = debug.read(root, "attempt-7")
    assert loaded is not None
    assert loaded["status"] == "ok"
    container = loaded["containers"][0]
    assert container["stdout"] == "hello out"
    assert container["stderr"] == "warn"
    assert "stdout_log" not in container
    # Log files exist on disk under the record directory.
    assert (root / "attempt-7" / "exec.stdout.log").read_text() == "hello out"


def test_store_rejects_unsafe_request_id(tmp_path: Path) -> None:
    root = debug.debug_root(str(tmp_path))
    for bad in ("..", ".", "a/b", "", "x" * 129):
        debug.store(
            root,
            bad,
            {"request_id": bad, "containers": []},
            retention_seconds=3600,
            max_records=10,
        )
        assert debug.read(root, bad) is None
    # Nothing escaped the debug root.
    assert not (tmp_path / "record.json").exists()
    if root.exists():
        assert list(root.iterdir()) == []


def test_read_missing_returns_none(tmp_path: Path) -> None:
    root = debug.debug_root(str(tmp_path))
    assert debug.read(root, "nope") is None
    assert debug.read(root, "../escape") is None


def test_log_tails_bounded(tmp_path: Path) -> None:
    root = debug.debug_root(str(tmp_path))
    big = "x" * (debug.LOG_TAIL_CHARS + 5000)
    debug.store(
        root,
        "big",
        {"request_id": "big", "containers": [{"stage": "exec", "stdout": big}]},
        retention_seconds=3600,
        max_records=10,
    )
    loaded = debug.read(root, "big")
    assert loaded is not None
    assert len(loaded["containers"][0]["stdout"]) <= debug.LOG_TAIL_CHARS


def test_prune_by_age_and_count(tmp_path: Path) -> None:
    root = debug.debug_root(str(tmp_path))
    root.mkdir(parents=True)
    # Two fresh records.
    for rid in ("new1", "new2"):
        debug.store(root, rid, {"request_id": rid}, retention_seconds=3600, max_records=1)
    # max_records=1 keeps only the newest.
    survivors = [p.name for p in root.iterdir()]
    assert len(survivors) == 1
    assert survivors[0] in {"new1", "new2"}

    # Age-based expiry.
    old = root / "ancient"
    old.mkdir()
    (old / "record.json").write_text("{}")
    stale = time.time() - 10_000
    os.utime(old, (stale, stale))
    debug.store(root, "fresh", {"request_id": "fresh"}, retention_seconds=100, max_records=100)
    assert not old.exists()
    assert debug.read(root, "fresh") is not None


# --- service integration: record written + GET endpoint ---


def test_run_persists_debug_record_and_serves_it(tmp_path: Path) -> None:
    # Exec-stage logs carry a harness result document.
    docker = _ExecDocker()
    svc = _service(tmp_path, docker)
    status, body = svc.handle("POST", "/v1/runs", body=_request("attempt-42"))
    assert status == 200
    assert body["status"] == "ok"

    root = debug.debug_root(str(tmp_path))
    stored = debug.read(root, "attempt-42")
    assert stored is not None
    assert stored["kind"] == "evaluate"
    assert stored["language"] == "python"
    assert stored["runtime_version"] == "3.13"
    assert stored["status"] == "ok"
    assert stored["resolved_requirements"] == "requests==2.31.0\n"
    assert stored["runtime"] == "runsc"
    assert "total_seconds" in stored
    stages = {c["stage"] for c in stored["containers"]}
    assert stages == {"exec"}  # no requirements → package stage skipped
    exec_container = stored["containers"][0]
    assert exec_container["exit_code"] == 0
    assert exec_container["inspect"]["runtime"] == "runsc"
    assert exec_container["stdout"]  # harness log tail captured

    # GET endpoint returns the same record.
    status, payload = svc.handle("GET", "/v1/runs/attempt-42/debug")
    assert status == 200
    assert payload["request_id"] == "attempt-42"
    assert payload["containers"][0]["stage"] == "exec"


def test_debug_endpoint_404_for_unknown_and_unsafe_ids(tmp_path: Path) -> None:
    svc = _service(tmp_path)
    for path in (
        "/v1/runs/nope/debug",
        "/v1/runs/../debug",
        "/v1/runs/a%2Fb/debug",
        "/v1/runs//debug",
    ):
        status, body = svc.handle("GET", path)
        assert status == 404, path
        assert body["error"]["code"] == "not_found"


def test_debug_endpoint_requires_auth(tmp_path: Path) -> None:
    svc = _service(tmp_path, auth_token="s3cret")
    status, _ = svc.handle("GET", "/v1/runs/attempt-1/debug")
    assert status == 401
    status, _ = svc.handle("GET", "/v1/runs/attempt-1/debug", authorization="Bearer s3cret")
    assert status == 404  # authenticated but no record


def test_error_run_still_records_debug(tmp_path: Path) -> None:
    class DeadImage(FakeDocker):
        def image_exists(self, name: str) -> bool:
            return False

    svc = _service(tmp_path, DeadImage())
    status, body = svc.handle("POST", "/v1/runs", body=_request("attempt-9"))
    assert status == 503
    assert body["error"]["code"] == "image_unavailable"
    stored = debug.read(debug.debug_root(str(tmp_path)), "attempt-9")
    assert stored is not None
    assert stored["status"] == "error"
    assert stored["error"]["code"] == "image_unavailable"


class _ExecDocker(FakeDocker):
    """Fake whose exec-stage logs carry a harness result document."""

    def container_logs(self, cid: str, *, tail: int = 2000) -> tuple[bytes, bytes]:
        idx = int(cid[3:]) - 1
        cmd = " ".join(str(c) for c in self.created[idx]["config"]["Cmd"])
        if "harness" in cmd:
            return _exec_stdout() + b"\nnoise", b""
        return b"", b""
