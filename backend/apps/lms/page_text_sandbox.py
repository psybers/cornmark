"""Resource-limited embedded-text extraction subprocess (LA-01).

Invoked as ``python -m apps.lms.page_text_sandbox <max_pages>
<max_memory_bytes> <max_cpu_seconds>`` by
``apps.lms.page_text.extract_embedded_texts``. Same contract as
``apps.lms.pdf_sandbox``: reads PDF bytes from stdin, applies rlimits,
extracts per-page embedded text via ``apps.lms.pdf_core``, and writes
one JSON line to stdout.
"""

import contextlib
import json
import sys

try:
    import resource
except ImportError:  # pragma: no cover - non-Unix platforms
    resource = None  # type: ignore[assignment]

from apps.lms.pdf_core import PdfParseError, extract_page_texts


def _apply_limits(max_memory: int, max_cpu: int) -> None:
    if resource is None:
        return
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
        texts = extract_page_texts(data, max_pages)
    except PdfParseError as exc:
        result = {"ok": False, "error": str(exc)}
    except MemoryError:
        result = {"ok": False, "error": "PDF processing exceeded the memory limit."}
    except Exception:
        result = {"ok": False, "error": "PDF is corrupt or unreadable."}
    else:
        result = {"ok": True, "texts": texts}
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
