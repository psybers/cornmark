"""Tests for apps.core.proc child RSS monitoring."""

import subprocess
import sys
import time

from apps.core.proc import child_rss_bytes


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
