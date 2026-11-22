"""Process helpers for monitoring sandboxed child processes."""

import subprocess
from pathlib import Path


def child_rss_bytes(pid: int) -> int | None:
    """Return a child process's resident set size in bytes, if readable.

    Prefers ``/proc/<pid>/status`` so minimal containers without procps
    still enforce memory bounds; falls back to ``ps`` on platforms
    without ``/proc`` (e.g. macOS development).
    """
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1024
        return None
    except (OSError, ValueError, IndexError):
        pass
    try:
        out = subprocess.check_output(["ps", "-o", "rss=", "-p", str(pid)], text=True, timeout=5)
        return int(out.strip()) * 1024
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
