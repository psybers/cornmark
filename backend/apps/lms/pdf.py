"""Submission-PDF validation for the file-import job (P02-06).

Validates actual bytes — never provider metadata alone — before a file
is cached: byte/page limits, the ``%PDF-`` signature, encrypted and
corrupt documents, and a parseable page tree.

All pypdf work runs in a resource-limited subprocess
(``apps.lms.pdf_sandbox`` via ``apps.lms.pdf_core``) so CPU, memory,
and wall-clock bounds apply to parsing itself — PLAN.md requires
PDF processing to run under resource limits, and Celery prefork
workers are daemonic (no ``multiprocessing`` children), so a fresh
``subprocess`` interpreter is used instead. Limits come from
``settings.LMS_MAX_FILE_BYTES`` / ``LMS_MAX_FILE_PAGES`` /
``LMS_PDF_MAX_MEMORY_BYTES`` / ``LMS_PDF_TIMEOUT_SECONDS``.
"""

import json
import subprocess
import sys
import time
from pathlib import Path

from django.conf import settings

# The PDF header may be preceded by up to 1024 bytes of junk per the spec.
_PDF_HEADER_WINDOW = 1024
_PDF_SIGNATURE = b"%PDF-"
# ``python -m apps.lms.pdf_sandbox`` resolves ``apps`` from the backend
# root regardless of the worker's cwd.
_BACKEND_ROOT = Path(__file__).resolve().parents[2]
# How often the parent samples the sandbox child's RSS. Combined with the
# child's own RLIMIT_AS/RLIMIT_DATA this bounds peak memory on platforms
# (e.g. macOS) where those rlimits are not enforced.
_RSS_POLL_SECONDS = 0.2


class PdfValidationError(ValueError):
    """The downloaded bytes are not an acceptable PDF (permanent failure)."""


def validate_pdf_bytes(data: bytes) -> int:
    """Validate ``data`` as a PDF; return its page count.

    Raises ``PdfValidationError`` with a safe, student-data-free message
    for every rejection so the reason can be persisted on the file record.
    """
    if len(data) > settings.LMS_MAX_FILE_BYTES:
        raise PdfValidationError(f"PDF exceeds the {settings.LMS_MAX_FILE_BYTES}-byte limit.")
    if _PDF_SIGNATURE not in data[:_PDF_HEADER_WINDOW]:
        raise PdfValidationError("File content is not a PDF.")
    return _parse_in_sandbox(data)


def _parse_in_sandbox(data: bytes) -> int:
    """Run the pypdf parse in a subprocess under hard resource limits.

    The parent enforces the wall-clock timeout and polls the child's
    RSS so the memory bound holds even on platforms where the child's
    ``RLIMIT_AS``/``RLIMIT_DATA`` are not enforced (macOS); the child
    additionally applies ``RLIMIT_CPU`` and best-effort address-space
    rlimits itself (``apps.lms.pdf_sandbox``).
    """
    timeout = settings.LMS_PDF_TIMEOUT_SECONDS
    max_memory = settings.LMS_PDF_MAX_MEMORY_BYTES
    cmd = [
        sys.executable,
        "-m",
        "apps.lms.pdf_sandbox",
        str(settings.LMS_MAX_FILE_PAGES),
        str(max_memory),
        str(timeout),
    ]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=_BACKEND_ROOT,
    )
    try:
        try:
            assert proc.stdin is not None
            proc.stdin.write(data)
            proc.stdin.close()
        except BrokenPipeError:
            pass  # child died before reading; the exit status decides below
        deadline = time.monotonic() + timeout
        while proc.poll() is None:
            if time.monotonic() >= deadline:
                proc.kill()
                proc.wait()
                raise PdfValidationError(f"PDF processing exceeded the {timeout}-second limit.")
            rss = _child_rss_bytes(proc.pid)
            if rss is not None and rss > max_memory:
                proc.kill()
                proc.wait()
                raise PdfValidationError("PDF processing exceeded the memory limit.")
            time.sleep(_RSS_POLL_SECONDS)
        stdout = proc.stdout.read() if proc.stdout is not None else b""
        if proc.stderr is not None:
            proc.stderr.read()
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    result: object = None
    lines = [line for line in stdout.decode(errors="replace").splitlines() if line.strip()]
    if lines:
        try:
            result = json.loads(lines[-1])
        except ValueError:
            result = None
    if proc.returncode != 0 or not isinstance(result, dict):
        raise PdfValidationError("PDF is corrupt or unreadable.")
    if not result.get("ok"):
        raise PdfValidationError(str(result.get("error") or "PDF is corrupt or unreadable."))
    return int(result["page_count"])


def _child_rss_bytes(pid: int) -> int | None:
    """Return the child process's resident set size in bytes, if readable."""
    try:
        out = subprocess.check_output(["ps", "-o", "rss=", "-p", str(pid)], text=True, timeout=5)
        return int(out.strip()) * 1024
    except (subprocess.SubprocessError, ValueError):
        return None
