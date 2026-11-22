"""Tests for apps.core.proc child RSS monitoring."""

import subprocess
import sys
import time
from pathlib import Path

from apps.core.proc import SandboxTimeoutError, child_rss_bytes, run_sandboxed


def test_child_rss_bytes_returns_positive_for_live_process() -> None:
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        deadline = time.monotonic() + 5
        rss = None
        while time.monotonic() < deadline:
            rss = child_rss_bytes(proc.pid)
            if rss:
                break
            time.sleep(0.05)
        assert rss is not None and rss > 0
    finally:
        proc.kill()
        proc.wait()


def test_child_rss_bytes_returns_none_for_missing_process() -> None:
    # A pid that cannot exist: child_rss_bytes must degrade to None rather
    # than raising (callers treat None as "unknown", not "over limit").
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    assert child_rss_bytes(proc.pid) is None


def test_run_sandboxed_handles_output_larger_than_pipe_buffer() -> None:
    # Regression: stdout/stderr must not be pipes the parent never drains —
    # a child writing more than the pipe buffer would deadlock on write.
    stdout, _stderr, returncode = run_sandboxed(
        [sys.executable, "-c", "print('x' * 200_000)"],
        b"",
        timeout=10,
        max_rss_bytes=1024 * 1024 * 1024,
        cwd=Path.cwd(),
    )
    assert returncode == 0
    assert stdout == b"x" * 200_000 + b"\n"


def test_run_sandboxed_times_out_and_kills_child() -> None:
    try:
        run_sandboxed(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            b"",
            timeout=0.5,
            max_rss_bytes=1024 * 1024 * 1024,
            cwd=Path.cwd(),
        )
    except SandboxTimeoutError:
        pass
    else:  # pragma: no cover
        raise AssertionError("expected SandboxTimeoutError")
