"""Process helpers for monitoring sandboxed child processes."""

import subprocess
import tempfile
import time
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


class SandboxTimeoutError(Exception):
    """The sandboxed child exceeded its wall-clock limit and was killed."""


class SandboxMemoryError(Exception):
    """The sandboxed child exceeded its RSS limit and was killed."""


def run_sandboxed(
    cmd: list[str],
    payload: bytes,
    *,
    timeout: float,
    max_rss_bytes: int,
    cwd: Path,
    poll_seconds: float = 0.2,
) -> tuple[bytes, bytes, int]:
    """Spawn ``cmd``, feed ``payload`` on stdin, return (stdout, stderr, rc).

    Child stdout/stderr are temporary files rather than pipes: the parent
    polls RSS and the wall clock without draining, so output larger than
    a pipe buffer cannot deadlock the child on write. Raises
    ``SandboxTimeoutError``/``SandboxMemoryError`` after killing the
    child when a bound is exceeded.
    """
    with tempfile.TemporaryFile() as out_file, tempfile.TemporaryFile() as err_file:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=out_file,
            stderr=err_file,
            cwd=cwd,
        )
        try:
            try:
                assert proc.stdin is not None
                proc.stdin.write(payload)
                proc.stdin.close()
            except BrokenPipeError:
                pass  # child died before reading; the exit status decides below
            deadline = time.monotonic() + timeout
            while proc.poll() is None:
                if time.monotonic() >= deadline:
                    proc.kill()
                    proc.wait()
                    raise SandboxTimeoutError(f"Processing exceeded the {timeout}-second limit.")
                rss = child_rss_bytes(proc.pid)
                if rss is not None and rss > max_rss_bytes:
                    proc.kill()
                    proc.wait()
                    raise SandboxMemoryError("Processing exceeded the memory limit.")
                time.sleep(poll_seconds)
            proc.wait()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        out_file.seek(0)
        stdout = out_file.read()
        err_file.seek(0)
        stderr = err_file.read()
    return stdout, stderr, proc.returncode
