"""Resource-limited PDFium render subprocess (P03-02, ADR 0020).

Invoked as ``python -m apps.exams.render_sandbox <max_memory_bytes>
<max_cpu_seconds>`` by ``apps.exams.render``. Reads a JSON request
(``{op, pdf_b64, ...}``) from stdin, applies ``RLIMIT_AS``/
``RLIMIT_DATA``/``RLIMIT_CPU``, rasterizes via pypdfium2 in
``apps.exams.render_core``, and writes one JSON line to stdout.

Runs in a fresh interpreter with no Django setup; the parent polls the
child's RSS and enforces a wall-clock timeout so the memory/time bounds
hold on platforms where the child's address-space rlimits are not
enforced (macOS). Celery prefork workers are daemonic, so
``subprocess`` is used rather than ``multiprocessing``.
"""

import contextlib
import json
import os
import sys

try:
    import resource
except ImportError:  # pragma: no cover - non-Unix platforms
    resource = None  # type: ignore[assignment]

# numpy's bundled OpenBLAS maps a ~750 MB scratch arena at import time,
# which alone consumes most of the sandbox's RLIMIT_AS budget and leaves
# ink-mask allocation borderline. Render math is element-wise plus pocket
# FFT (single-threaded), so BLAS threading buys nothing here.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

from apps.exams.render_core import RenderCoreError, run_request


def _apply_limits(max_memory: int, max_cpu: int) -> None:
    if resource is None:
        return
    # Set after interpreter/pypdfium2/PIL import so the baseline address
    # space is already mapped; the limits bound render-time growth.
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
    except RenderCoreError as exc:
        result = {"ok": False, "error": str(exc)}
    except MemoryError:
        result = {"ok": False, "error": "PDF rendering exceeded the memory limit."}
    except Exception:
        result = {"ok": False, "error": "PDF could not be rendered."}
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
