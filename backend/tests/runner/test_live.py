"""Live gVisor-boundary verification (requires a Linux host with runsc).

These tests exercise the *real* isolation boundary: the runner service
creating ``--runtime=runsc`` containers via the Docker Engine API. They
cannot run on macOS (runsc is Linux-only) or on a Docker host without
the gVisor runtime registered, so they skip with an explicit reason
rather than simulate. Run them on the Linux deployment host:

    RUNNER_LIVE=1 pytest tests/runner/test_live.py

Prerequisites: docker with runsc installed, the sandbox image built
(``docker build -f backend/sandbox.python.Dockerfile -t gradely-runner-sandbox:py3.13 backend``),
the internal package network created by Compose, and the allowlisting
package proxy reachable at the configured proxy host on that network.
"""

import base64
import io
import json
import os
import shutil
import subprocess
import zipfile

import pytest

from gradely_runner import service


def _have_docker() -> bool:
    return shutil.which("docker") is not None


pytestmark = [
    pytest.mark.skipif(not _have_docker(), reason="docker CLI not available"),
    pytest.mark.skipif(
        os.environ.get("RUNNER_LIVE") != "1",
        reason="live gVisor verification requires RUNNER_LIVE=1 on a Linux runsc host",
    ),
]


IMAGE = "gradely-runner-sandbox:py3.13"


def _zip(files: dict[str, str]) -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return base64.b64encode(buf.getvalue()).decode()


def _service() -> service.RunnerService:
    cfg = service.RunnerConfig(image_template=IMAGE)
    return service.RunnerService(cfg)


def test_runsc_runtime_registered() -> None:
    out = subprocess.run(
        ["docker", "info", "--format", "{{json .Runtimes}}"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert out.returncode == 0, out.stderr
    runtimes = json.loads(out.stdout)
    assert "runsc" in runtimes, "gVisor runtime is not registered with Docker"


def test_sandbox_image_present() -> None:
    out = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, timeout=30)
    assert out.returncode == 0, f"sandbox image {IMAGE} is not built"


def test_end_to_end_evaluate_under_runsc() -> None:
    """A real submission executes inside a gVisor container."""
    svc = _service()
    payload = {
        "request_id": "live-1",
        "kind": "evaluate",
        "language": "python",
        "runtime_version": "3.13",
        "archive_b64": _zip({"main.py": "def add(a, b):\n    return a + b\n"}),
        "requirements": "",
        "tests": [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "add",
                "cases": [
                    {
                        "arguments": [{"literal": "2"}, {"literal": "3"}],
                        "expected": {"literal": "5"},
                    }
                ],
                "timeout_seconds": 30,
            }
        ],
    }
    status, response = svc.handle("POST", "/v1/runs", body=json.dumps(payload).encode())
    assert status == 200
    assert response["status"] == "ok", response
    assert response["tests"][0]["status"] == "passed", response


def test_unit_test_under_runsc() -> None:
    """Regression: unit tests write generated pytest files into the
    ``/work/jt`` tmpfs, which inherits the image mountpoint's mode —
    the unprivileged sandbox user must be able to write there."""
    svc = _service()
    payload = {
        "request_id": "live-unit-1",
        "kind": "evaluate",
        "language": "python",
        "runtime_version": "3.13",
        "archive_b64": _zip({"sol.py": "def add(a, b):\n    return a + b\n"}),
        "requirements": "",
        "tests": [
            {
                "id": "u1",
                "kind": "unit_test",
                "source": "from sol import add\n\ndef test_add():\n    assert add(2, 3) == 5\n",
                "timeout_seconds": 30,
            }
        ],
    }
    status, response = svc.handle("POST", "/v1/runs", body=json.dumps(payload).encode())
    assert status == 200
    assert response["status"] == "ok", response
    assert response["tests"][0]["status"] == "passed", response


def test_network_isolated_inside_runsc() -> None:
    """Student code cannot reach the network from the execution container."""
    svc = _service()
    payload = {
        "request_id": "live-2",
        "kind": "evaluate",
        "language": "python",
        "runtime_version": "3.13",
        "archive_b64": _zip(
            {
                "net.py": (
                    "import socket\n"
                    "def check():\n"
                    "    s = socket.socket()\n"
                    "    s.settimeout(3)\n"
                    "    try:\n"
                    "        s.connect(('1.1.1.1', 443))\n"
                    "        return 'connected'\n"
                    "    except OSError:\n"
                    "        return 'blocked'\n"
                )
            }
        ),
        "requirements": "",
        "tests": [
            {
                "id": "n1",
                "kind": "function",
                "target_function": "check",
                "cases": [{"arguments": [], "expected": {"literal": "'blocked'"}}],
                "timeout_seconds": 30,
            }
        ],
    }
    status, response = svc.handle("POST", "/v1/runs", body=json.dumps(payload).encode())
    assert status == 200
    assert response["tests"][0]["status"] == "passed", response


def test_wall_clock_kill_under_runsc() -> None:
    """A sleeping submission is killed at the wall-clock limit."""
    svc = _service()
    payload = {
        "request_id": "live-3",
        "kind": "evaluate",
        "language": "python",
        "runtime_version": "3.13",
        "archive_b64": _zip(
            {"slow.py": "import time\ndef f():\n    time.sleep(120)\n    return 1\n"}
        ),
        "requirements": "",
        "tests": [
            {
                "id": "s1",
                "kind": "function",
                "target_function": "f",
                "cases": [{"arguments": [], "expected": {"literal": "1"}}],
                "timeout_seconds": 5,
            }
        ],
    }
    status, response = svc.handle("POST", "/v1/runs", body=json.dumps(payload).encode())
    assert status == 200
    # Either the per-case timeout fires (error/timeout) or the whole
    # execution exceeds max_run_seconds — both are bounded kills, never
    # a hang. A passed result here would mean the kill failed.
    assert response["tests"][0]["status"] != "passed", response
