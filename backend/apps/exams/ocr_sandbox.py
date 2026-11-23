"""Resource-limited OCR subprocess (P03-05, ADR 0019/0020 pattern).

Invoked as ``python -m apps.exams.ocr_sandbox <max_memory_bytes>
<max_cpu_seconds>`` by ``apps.exams.ocr``. Reads a JSON request from
stdin, applies ``RLIMIT_CPU`` (the parent enforces the wall-clock
timeout and polls RSS against the memory bound), runs RapidOCR via
``apps.exams.ocr_core``, and writes one JSON line to stdout.

``RLIMIT_AS``/``RLIMIT_DATA`` are deliberately not applied: onnxruntime
reserves far more virtual address space than the resident bound (it
hangs or segfaults under a 1.5 GiB address-space limit on Linux), and
the parent's RSS poll already bounds real memory use.

Runs in a fresh interpreter with no Django setup; RapidOCR/onnxruntime
are imported lazily inside the core so the limits precede model
mapping. Celery prefork workers are daemonic, so ``subprocess`` is
used rather than ``multiprocessing``.
"""

import json
import sys

try:
    import resource
except ImportError:  # pragma: no cover - non-Unix platforms
    resource = None  # type: ignore[assignment]

from apps.exams.ocr_core import OcrCoreError, run_request


def _apply_limits(max_cpu: int) -> None:
    if resource is None:
        return
    # Only the CPU limit is safe for onnxruntime/cv2: RLIMIT_AS and
    # RLIMIT_DATA break its allocator on Linux (see module docstring).
    # Memory is bounded by the parent's RSS poll instead.
    resource.setrlimit(resource.RLIMIT_CPU, (max_cpu, max_cpu))


def main() -> int:
    max_cpu = int(sys.argv[2])
    raw = sys.stdin.buffer.read()
    _apply_limits(max_cpu)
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
