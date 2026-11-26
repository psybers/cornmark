"""Resource-limited mark-analysis subprocess (ADR 0050).

Invoked as ``python -m apps.grouping.marks_sandbox <max_memory_bytes>
<max_cpu_seconds>`` by ``apps.grouping.marks``. Reads a JSON request
from stdin, applies ``RLIMIT_AS``/``RLIMIT_DATA``/``RLIMIT_CPU``, runs
the numpy/PIL mark pipeline in ``apps.grouping.marks_core``, and
writes one JSON line to stdout.

Runs in a fresh interpreter with no Django setup; the parent polls the
child's RSS and enforces a wall-clock timeout so the bounds hold on
platforms where the child's rlimits are not enforced (macOS).
Celery prefork workers are daemonic, so ``subprocess`` is used rather
than ``multiprocessing``.
"""

import contextlib
import json
import os
import sys

try:
    import resource
except ImportError:  # pragma: no cover - non-Unix platforms
    resource = None  # type: ignore[assignment]

# numpy's bundled OpenBLAS maps a large scratch arena at import; mark
# math is element-wise, so BLAS threading buys nothing here.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

from apps.grouping.marks_core import MarksCoreError, run_request


def _apply_limits(max_memory: int, max_cpu: int) -> None:
    if resource is None:
        return
    # Set after interpreter/PIL/numpy import so the baseline address
    # space is already mapped; the limits bound analysis-time growth.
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
    except MarksCoreError as exc:
        result = {"ok": False, "error": str(exc)}
    except MemoryError:
        result = {"ok": False, "error": "Mark analysis exceeded the memory limit."}
    except Exception:
        result = {"ok": False, "error": "Mark analysis could not be completed."}
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
