"""Resource-limited OCR subprocess (P03-05, ADR 0019/0020 pattern).

Invoked as ``python -m apps.exams.ocr_sandbox <max_memory_bytes>
<max_cpu_seconds>`` by ``apps.exams.ocr``. Reads a JSON request from
stdin, applies ``RLIMIT_AS``/``RLIMIT_DATA``/``RLIMIT_CPU`` (the same
dual enforcement as ``apps.exams.render_sandbox`` — the parent polls
RSS and enforces the wall-clock timeout), runs RapidOCR via
``apps.exams.ocr_core``, and writes one JSON line to stdout.

Runs in a fresh interpreter with no Django setup; RapidOCR/onnxruntime
are imported lazily inside the core so the limits precede model
mapping. Celery prefork workers are daemonic, so ``subprocess`` is
used rather than ``multiprocessing``.
"""

import contextlib
import json
import sys

try:
    import resource
except ImportError:  # pragma: no cover - non-Unix platforms
    resource = None  # type: ignore[assignment]

from apps.exams.ocr_core import OcrCoreError, run_request


def _apply_limits(max_memory: int, max_cpu: int) -> None:
    if resource is None:
        return
    # Set after interpreter/PIL import but before the lazy RapidOCR
    # import inside ocr_core, so model mapping is bounded too.
    # RLIMIT_AS/RLIMIT_DATA are enforced on Linux but rejected by
    # setrlimit on macOS — the parent additionally polls RSS.
    for limit in (resource.RLIMIT_AS, resource.RLIMIT_DATA):
        with contextlib.suppress(ValueError, OSError):
            resource.setrlimit(limit, (max_memory, max_memory))
    resource.setrlimit(resource.RLIMIT_CPU, (max_cpu, max_cpu))


def main() -> int:
    max_memory = int(sys.argv[1])
    max_cpu = int(sys.argv[2])
    raw = sys.stdin.buffer.read()
    _apply_limits(max_memory, max_cpu)
    try:
        request = json.loads(raw)
        result = {"ok": True, "result": run_request(request)}
    except OcrCoreError as exc:
        result = {"ok": False, "error": str(exc)}
    except MemoryError:
        result = {"ok": False, "error": "OCR exceeded the memory limit."}
    except Exception:
        result = {"ok": False, "error": "OCR could not be completed."}
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
