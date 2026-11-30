"""End-to-end tests for ``cornmark_runner.racket_harness``.

These drive the real ``racket`` binary plus the bundled
``racketharness/worker.rkt``, so they are skipped wherever Racket is not
installed — CI backend jobs do not ship it; run them locally with
``racket`` and ``raco`` on PATH.
"""

import json
import shutil
from pathlib import Path

import pytest

from cornmark_runner import racket_harness

pytestmark = pytest.mark.skipif(
    shutil.which("racket") is None or shutil.which("raco") is None,
    reason="racket_harness tests need racket and raco on PATH",
)

WORKER = Path(racket_harness.__file__).parent / "racketharness" / "worker.rkt"

CALC_RKT = """#lang racket

(provide add greet twice)

(define (add a b) (+ a b))
(define (greet name) (string-append "hi " name))
(define (twice xs) (map (lambda (x) (* x 2)) xs))
"""

OTHER_RKT = """#lang racket

(provide add)

(define (add a b) (- a b))
"""

NO_PROVIDE_RKT = """#lang racket

(define (secret-fn x) (* x x))
"""

MAIN_RKT = """#lang racket

(module+ main
  (define args (current-command-line-arguments))
  (for ([a (in-vector args)])
    (displayln a)))
"""

BROKEN_RKT = """#lang racket

(define (oops) (car '()))
"""

UNIT_PASS_RKT = """#lang racket

(require rackunit "student.rkt")

(check-equal? (add 1 2) 3 "adds")
(check-equal? (greet "al") "hi al")
"""

UNIT_FAIL_RKT = """#lang racket

(require rackunit "student.rkt")

(test-case "addition"
  (check-equal? (add 2 3) 5)
  (check-equal? (add 2 3) 0 "wrong on purpose"))
"""

UNIT_ERROR_RKT = """#lang racket

(require rackunit "student.rkt")

(check-equal? (error "boom") 1)
"""


def _workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Lay out a fake sandbox: src/ sources, writable work/ dir."""
    src = tmp_path / "src"
    work = tmp_path / "work"
    src.mkdir(parents=True, exist_ok=True)
    (work / "jt").mkdir(parents=True, exist_ok=True)
    student = src / "student.rkt"
    if not student.exists():
        student.write_text(CALC_RKT)
    monkeypatch.setattr(racket_harness, "WORKER", str(WORKER))
    return {"src_dir": str(src), "work_dir": str(work)}


def _spec(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tests: list[dict[str, object]],
    **extra: object,
) -> str:
    ws = _workspace(tmp_path, monkeypatch)
    spec = {
        "src_dir": ws["src_dir"],
        "work_dir": ws["work_dir"],
        "language": "racket",
        "entrypoint": None,
        "max_output_bytes": 1024 * 1024,
        "tests": tests,
        **extra,
    }
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    return str(path)


def test_function_case_invokes_provided_function(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "add",
                "timeout_seconds": 60,
                "cases": [{"arguments": ["2", "3"]}],
            }
        ],
    )
    doc = racket_harness.run(spec)
    case = doc["tests"][0]["cases"][0]
    assert case["worker"]["ok"] is True
    assert case["worker"]["result"] == {"t": "int", "v": 5}
    assert doc["tests"][0]["file"] == "student.rkt"


def test_function_string_and_list_args(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "twice",
                "timeout_seconds": 60,
                "cases": [{"arguments": ["[1, 2, 3]"]}],
            },
            {
                "id": "t2",
                "kind": "function",
                "target_function": "greet",
                "timeout_seconds": 60,
                "cases": [{"arguments": ['"al"']}],
            },
        ],
    )
    doc = racket_harness.run(spec)
    by_id = {t["id"]: t for t in doc["tests"]}
    assert by_id["t1"]["cases"][0]["worker"]["result"] == {
        "t": "list",
        "v": [
            {"t": "int", "v": 2},
            {"t": "int", "v": 4},
            {"t": "int", "v": 6},
        ],
    }
    assert by_id["t2"]["cases"][0]["worker"]["result"] == {
        "t": "str",
        "v": "hi al",
    }


def test_function_dict_arg_maps_to_hash_and_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "swap",
                "timeout_seconds": 60,
                "cases": [{"arguments": ['{"a": 1}']}],
            }
        ],
    )
    src = Path(json.loads(Path(spec).read_text())["src_dir"])
    (src / "student.rkt").write_text(
        """#lang racket

(define (swap m) m)
"""
    )
    doc = racket_harness.run(spec)
    worker = doc["tests"][0]["cases"][0]["worker"]
    assert worker["ok"] is True
    # The dict argument decodes to an immutable hash; returning it
    # encodes straight back to the same tagged dict (order
    # canonicalized).
    assert worker["result"] == {
        "t": "dict",
        "v": [[{"t": "str", "v": "a"}, {"t": "int", "v": 1}]],
    }


def test_function_unprovided_binding_still_resolves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Single-file submissions often omit ``provide``; the module
    namespace still exposes top-level bindings to the worker."""
    src = Path(_workspace(tmp_path, monkeypatch)["src_dir"])
    (src / "student.rkt").write_text(NO_PROVIDE_RKT)
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "secret-fn",
                "timeout_seconds": 60,
                "cases": [{"arguments": ["4"]}],
            }
        ],
    )
    doc = racket_harness.run(spec)
    assert doc["tests"][0]["cases"][0]["worker"]["result"] == {
        "t": "int",
        "v": 16,
    }


def test_function_missing_and_ambiguous(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = _workspace(tmp_path, monkeypatch)
    src = Path(ws["src_dir"])
    (src / "other.rkt").write_text(OTHER_RKT)
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "missing",
                "kind": "function",
                "target_function": "nope",
                "timeout_seconds": 60,
                "cases": [{"arguments": []}],
            },
            {
                "id": "ambig",
                "kind": "function",
                "target_function": "add",
                "timeout_seconds": 60,
                "cases": [{"arguments": ["1", "2"]}],
            },
        ],
    )
    doc = racket_harness.run(spec)
    by_id = {t["id"]: t for t in doc["tests"]}
    assert by_id["missing"]["error"] == "function_not_found"
    assert by_id["ambig"]["error"] == "ambiguous_function"


def test_function_runtime_error_surfaces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = Path(_workspace(tmp_path, monkeypatch)["src_dir"])
    (src / "student.rkt").write_text(BROKEN_RKT)
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "oops",
                "timeout_seconds": 60,
                "cases": [{"arguments": []}],
            }
        ],
    )
    doc = racket_harness.run(spec)
    worker = doc["tests"][0]["cases"][0]["worker"]
    assert worker["ok"] is False
    assert worker["error"]["type"]
    assert worker["error"]["message"]


def test_unit_test_records_per_case_statuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = Path(_workspace(tmp_path, monkeypatch)["src_dir"])
    (src / "student.rkt").write_text(
        """#lang racket

(provide add greet)

(define (add a b) (+ a b))
(define (greet name) (string-append "hi " name))
"""
    )
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "pass",
                "kind": "unit_test",
                "source": UNIT_PASS_RKT,
                "timeout_seconds": 60,
                "cases": [],
            },
            {
                "id": "fail",
                "kind": "unit_test",
                "source": UNIT_FAIL_RKT,
                "timeout_seconds": 60,
                "cases": [],
            },
            {
                "id": "err",
                "kind": "unit_test",
                "source": UNIT_ERROR_RKT,
                "timeout_seconds": 60,
                "cases": [],
            },
        ],
    )
    doc = racket_harness.run(spec)
    by_id = {t["id"]: t for t in doc["tests"]}

    passed = by_id["pass"]
    assert passed["exit_code"] == 0
    statuses = {c["name"]: c["status"] for c in passed["cases"]}
    assert set(statuses.values()) == {"passed"}
    assert len(statuses) == 2

    failed = by_id["fail"]
    assert failed["exit_code"] == 1
    case_statuses = [c["status"] for c in failed["cases"]]
    assert "failed" in case_statuses

    errored = by_id["err"]
    assert errored["exit_code"] == 1
    assert any(c["status"] in {"error", "failed"} for c in errored["cases"])


def test_cli_discovers_module_plus_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = Path(_workspace(tmp_path, monkeypatch)["src_dir"])
    (src / "main.rkt").write_text(MAIN_RKT)
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "cli1",
                "kind": "cli",
                "timeout_seconds": 60,
                "cases": [{"args": ["alpha", "beta"], "stdin": ""}],
            }
        ],
    )
    doc = racket_harness.run(spec)
    test = doc["tests"][0]
    assert test["entrypoint"] == "main.rkt"
    case = test["cases"][0]
    assert case["exit_code"] == 0
    assert case["stdout"].splitlines() == ["alpha", "beta"]


def test_cli_explicit_entrypoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = Path(_workspace(tmp_path, monkeypatch)["src_dir"])
    (src / "tool.rkt").write_text(MAIN_RKT)
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "cli1",
                "kind": "cli",
                "timeout_seconds": 60,
                "cases": [{"args": ["x"], "stdin": ""}],
            }
        ],
        entrypoint="tool.rkt",
    )
    doc = racket_harness.run(spec)
    assert doc["tests"][0]["entrypoint"] == "tool.rkt"
    assert doc["tests"][0]["cases"][0]["stdout"].splitlines() == ["x"]


def test_cli_missing_entrypoint_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "cli1",
                "kind": "cli",
                "timeout_seconds": 60,
                "cases": [{"args": [], "stdin": ""}],
            }
        ],
    )
    doc = racket_harness.run(spec)
    # student.rkt has no (module+ main ...) → discovery fails.
    assert doc["tests"][0]["error"] == "entrypoint_not_found"


def test_freeze_requirements_lists_packages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(tmp_path, monkeypatch, [])
    doc = racket_harness.run(spec)
    assert doc["ok"] is True
    # `raco pkg show` runs successfully (None only on spawn/timeout/
    # non-zero exit); content depends on the local installation scope.
    assert doc["resolved_requirements"] is not None
