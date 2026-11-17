"""Resource-limited PDF parsing subprocess (P02-06).

Invoked as ``python -m apps.lms.pdf_sandbox <max_pages>
<max_memory_bytes> <max_cpu_seconds>`` by
``apps.lms.pdf.validate_pdf_bytes``. Reads PDF bytes from stdin,
applies ``RLIMIT_AS``/``RLIMIT_CPU``, parses with pypdf via
``apps.lms.pdf_core``, and writes one JSON line to stdout.

Runs in a fresh interpreter with no Django setup so startup stays
cheap and the parent's address space is never touched; Celery
prefork workers are daemonic and cannot use ``multiprocessing``
children, but ``subprocess`` is unaffected.
"""

import contextlib
import json
import sys

try:
    import resource
except ImportError:  # pragma: no cover - non-Unix platforms
    resource = None  # type: ignore[assignment]

from apps.lms.pdf_core import PdfParseError, parse_pdf_page_count


def _apply_limits(max_memory: int, max_cpu: int) -> None:
    if resource is None:
        return
    # Set after interpreter/pypdf import so the baseline address space
    # is already mapped; the limits bound parse-time growth. RLIMIT_CPU
    # is enforced on Linux and macOS and also bounds an orphaned child
    # if the parent dies before its wall-clock timeout fires.
    # RLIMIT_AS/RLIMIT_DATA are enforced on Linux but rejected by
    # setrlimit on macOS — the parent additionally polls the child's
    # RSS, so the memory bound holds on both platforms.
    for limit in (resource.RLIMIT_AS, resource.RLIMIT_DATA):
        with contextlib.suppress(ValueError, OSError):
            resource.setrlimit(limit, (max_memory, max_memory))
    resource.setrlimit(resource.RLIMIT_CPU, (max_cpu, max_cpu))


def main() -> int:
    max_pages = int(sys.argv[1])
    max_memory = int(sys.argv[2])
    max_cpu = int(sys.argv[3])
    data = sys.stdin.buffer.read()
    _apply_limits(max_memory, max_cpu)
    try:
        page_count = parse_pdf_page_count(data, max_pages)
    except PdfParseError as exc:
        result = {"ok": False, "error": str(exc)}
    except MemoryError:
        result = {"ok": False, "error": "PDF processing exceeded the memory limit."}
    except Exception:
        result = {"ok": False, "error": "PDF is corrupt or unreadable."}
    else:
        result = {"ok": True, "page_count": page_count}
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
