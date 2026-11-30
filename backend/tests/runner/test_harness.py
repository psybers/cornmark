"""Real-execution tests for the in-sandbox harness.

These run ``cornmark_runner.harness`` as a genuine subprocess (no mocks,
no Docker): they verify function discovery, the ``__main__`` tiebreak,
literal argument passing, CLI execution, pytest unit tests, per-test
timeouts with process-group kill, output bounds, and spec hygiene. The
gVisor container wrapping is verified separately (and only where a
runsc host is available — see test_live.py).
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[2]


def _harness_proc(
    tmp_path: Path,
    src_files: dict[str, str],
    tests: list[dict[str, Any]],
    *,
    entrypoint: str | None = None,
    interpreter: str | None = None,
    timeout: float = 30.0,
    max_output: int = 4096,
) -> subprocess.CompletedProcess[str]:
    src_dir = tmp_path / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    for name, content in src_files.items():
        path = src_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    work_dir = tmp_path / "work"
    work_dir.mkdir(exist_ok=True)
    spec = {
        "src_dir": str(src_dir),
        "work_dir": str(work_dir),
        "interpreter": interpreter,
        "language": "python",
        "entrypoint": entrypoint,
        "max_output_bytes": max_output,
        "tests": tests,
    }
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(spec))
    env = dict(os.environ)
    env["PYTHONPATH"] = str(BACKEND_DIR) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-m", "cornmark_runner.harness", str(spec_path)],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        cwd=str(tmp_path),
    )
    assert spec_path.exists() is False, "harness must delete the spec file"
    assert proc.returncode == 0, proc.stderr
    return proc


def run_harness(
    tmp_path: Path,
    src_files: dict[str, str],
    tests: list[dict[str, Any]],
    *,
    entrypoint: str | None = None,
    interpreter: str | None = None,
    timeout: float = 30.0,
    max_output: int = 4096,
) -> dict[str, Any]:
    proc = _harness_proc(
        tmp_path,
        src_files,
        tests,
        entrypoint=entrypoint,
        interpreter=interpreter,
        timeout=timeout,
        max_output=max_output,
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])  # type: ignore[no-any-return]


def function_test(
    test_id: str = "t1",
    target: str = "add",
    cases: list[dict[str, Any]] | None = None,
    timeout: int = 10,
) -> dict[str, Any]:
    return {
        "id": test_id,
        "kind": "function",
        "target_function": target,
        "cases": cases or [{"arguments": ["1", "2"]}],
        "timeout_seconds": timeout,
    }


def cli_test(
    test_id: str = "c1",
    cases: list[dict[str, Any]] | None = None,
    timeout: int = 10,
) -> dict[str, Any]:
    return {
        "id": test_id,
        "kind": "cli",
        "cases": cases or [{"args": [], "stdin": ""}],
        "timeout_seconds": timeout,
    }


def unit_test(
    test_id: str = "u1",
    source: str = "def test_ok():\n    assert 1 == 1\n",
    timeout: int = 30,
) -> dict[str, Any]:
    return {"id": test_id, "kind": "unit_test", "source": source, "timeout_seconds": timeout}


# --- function discovery ---


def test_function_sole_match(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {"a.py": "def add(a, b):\n    return a + b\n"},
        [function_test(cases=[{"arguments": ["1", "2"]}])],
    )
    test = result["tests"][0]
    assert test["file"] == "a.py"
    worker = test["cases"][0]["worker"]
    assert worker["ok"] is True
    assert worker["result"]["t"] == "int"
    assert worker["result"]["v"] == 3


def test_function_ambiguous_without_guard(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {
            "a.py": "def target():\n    return 1\n",
            "b.py": "def target():\n    return 2\n",
        },
        [function_test(target="target")],
    )
    assert result["tests"][0]["error"] == "ambiguous_function"


def test_function_guard_tiebreak(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {
            "lib.py": "def target():\n    return 'lib'\n",
            "main.py": "def target():\n    return 'main'\n\nif __name__ == '__main__':\n    pass\n",
        },
        [function_test(target="target", cases=[{"arguments": []}])],
    )
    test = result["tests"][0]
    assert test["file"] == "main.py"
    assert test["cases"][0]["worker"]["result"]["v"] == "main"


def test_function_multiple_guards_error(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {
            "a.py": "def target():\n    return 1\n\nif __name__ == '__main__':\n    pass\n",
            "b.py": 'def target():\n    return 2\n\nif __name__ == "__main__":\n    pass\n',
        },
        [function_test(target="target")],
    )
    assert result["tests"][0]["error"] == "ambiguous_function"


def test_function_not_found(tmp_path: Path) -> None:
    result = run_harness(tmp_path, {"a.py": "x = 1\n"}, [function_test(target="missing")])
    assert result["tests"][0]["error"] == "function_not_found"


def test_function_missing_in_chosen_file(tmp_path: Path) -> None:
    # A `def` nested inside a compound statement is not a module-level
    # definition, so AST discovery must not find it.
    result = run_harness(
        tmp_path,
        {"a.py": "if False:\n    def add(a, b):\n        return a + b\n"},
        [function_test(target="add")],
    )
    # `def` nested under `if` is not in tree.body → not discovered.
    assert result["tests"][0]["error"] == "function_not_found"


def test_function_typed_literals(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {"m.py": "def f(a, b, c):\n    return [a, b, c]\n"},
        [
            function_test(
                target="f",
                cases=[{"arguments": ['"x"', "(1, 2)", "{'k': b'v'}"]}],
            )
        ],
    )
    worker = result["tests"][0]["cases"][0]["worker"]
    assert worker["ok"] is True
    decoded = worker["result"]
    # list of [str, tuple, dict]
    assert decoded["t"] == "list"


def test_function_exception_is_worker_error(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {"m.py": "def f():\n    raise ValueError('boom')\n"},
        [function_test(target="f", cases=[{"arguments": []}])],
    )
    worker = result["tests"][0]["cases"][0]["worker"]
    assert worker["ok"] is False
    assert worker["error"]["type"] == "ValueError"


def test_function_timeout_kills(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {"m.py": "import time\ndef f():\n    time.sleep(30)\n"},
        [function_test(target="f", cases=[{"arguments": []}], timeout=1)],
        timeout=30,
    )
    case = result["tests"][0]["cases"][0]
    assert case["timed_out"] is True


def test_function_descendant_killed_on_timeout(tmp_path: Path) -> None:
    # Student spawns a child then sleeps; timeout must kill the group.
    result = run_harness(
        tmp_path,
        {
            "m.py": (
                "import subprocess, time\n"
                "def f():\n"
                "    subprocess.Popen(['sleep', '30'])\n"
                "    time.sleep(30)\n"
            )
        },
        [function_test(target="f", cases=[{"arguments": []}], timeout=1)],
        timeout=30,
    )
    assert result["tests"][0]["cases"][0]["timed_out"] is True


def test_function_setsid_flood_cannot_hide_result(tmp_path: Path) -> None:
    """A ``setsid``'d descendant escapes the process-group kill and keeps
    writing to the inherited stdout after the worker exits. The shared
    capture offset let those late writes overwrite the result marker
    (and the retained tail could evict it entirely); capture must use
    offset-preserving reads and full-buffer marker extraction instead.
    """
    result = run_harness(
        tmp_path,
        {
            "m.py": (
                "import os\n"
                "def f():\n"
                "    pid = os.fork()\n"
                "    if pid == 0:\n"
                "        os.setsid()\n"
                "        for i in range(60000):\n"
                "            os.write(1, b'FORGED %d\\n' % i)\n"
                "        os._exit(0)\n"
                "    return 42\n"
            )
        },
        [function_test(target="f", cases=[{"arguments": []}])],
        max_output=4096,
    )
    case = result["tests"][0]["cases"][0]
    assert case["worker"]["ok"] is True
    assert case["worker"]["result"]["v"] == 42


def test_function_forged_marker_rejected(tmp_path: Path) -> None:
    """Student code printing fake ``__CORNMARK_RESULT__`` lines cannot
    override the nonce-tagged real result — whether the forgery comes
    from ``atexit`` during interpreter shutdown or a detached
    ``setsid``'d descendant writing to the inherited stdout after the
    worker exits."""
    forged = '__CORNMARK_RESULT__ {"ok": true, "result": {"t": "int", "v": 999}}'
    result = run_harness(
        tmp_path,
        {
            "m.py": (
                "import atexit, os\n"
                f"FORGED = {forged!r}\n"
                "def f():\n"
                "    atexit.register(lambda: print(FORGED))\n"
                "    pid = os.fork()\n"
                "    if pid == 0:\n"
                "        os.setsid()\n"
                "        os.write(1, (FORGED + '\\n').encode())\n"
                "        os._exit(0)\n"
                "    return 42\n"
            )
        },
        [function_test(target="f", cases=[{"arguments": []}])],
    )
    case = result["tests"][0]["cases"][0]
    assert case["worker"]["ok"] is True
    assert case["worker"]["result"]["v"] == 42


def test_function_awaitable(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {"m.py": "async def f():\n    return 42\n"},
        [function_test(target="f", cases=[{"arguments": []}])],
    )
    assert result["tests"][0]["cases"][0]["worker"]["result"]["v"] == 42


# --- CLI tests ---


def test_cli_discovery_and_run(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {
            "main.py": (
                "import sys\n"
                "if __name__ == '__main__':\n"
                "    data = sys.stdin.read()\n"
                "    print('args:' + ','.join(sys.argv[1:]))\n"
                "    print('stdin:' + data)\n"
            )
        },
        [
            cli_test(
                cases=[
                    {"args": ["a", "b c"], "stdin": "hello"},
                    {"args": [], "stdin": ""},
                ]
            )
        ],
    )
    test = result["tests"][0]
    assert test["entrypoint"] == "main.py"
    assert "args:a,b c" in test["cases"][0]["stdout"]
    assert "stdin:hello" in test["cases"][0]["stdout"]
    assert test["cases"][0]["exit_code"] == 0
    assert test["cases"][1]["exit_code"] == 0


def test_cli_ambiguous_entrypoint(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {
            "a.py": "if __name__ == '__main__':\n    pass\n",
            "b.py": "if __name__ == '__main__':\n    pass\n",
        },
        [cli_test()],
    )
    assert result["tests"][0]["error"] == "ambiguous_entrypoint"


def test_cli_explicit_entrypoint(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {"prog.py": "print('explicit')\n"},
        [cli_test()],
        entrypoint="prog.py",
    )
    assert "explicit" in result["tests"][0]["cases"][0]["stdout"]


def test_cli_missing_entrypoint(tmp_path: Path) -> None:
    result = run_harness(tmp_path, {"x.py": "x=1\n"}, [cli_test()])
    assert result["tests"][0]["error"] == "entrypoint_not_found"


def test_cli_exit_code_propagates(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {"m.py": "raise SystemExit(3)\n"},
        [cli_test(cases=[{"args": []}])],
        entrypoint="m.py",
    )
    assert result["tests"][0]["cases"][0]["exit_code"] == 3


# --- unit tests ---


def test_unit_test_pass(tmp_path: Path) -> None:
    result = run_harness(tmp_path, {"sol.py": "def add(a, b):\n    return a + b\n"}, [unit_test()])
    assert result["tests"][0]["exit_code"] == 0


def test_unit_test_fail(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {"sol.py": "x = 1\n"},
        [unit_test(source="def test_bad():\n    assert False\n")],
    )
    assert result["tests"][0]["exit_code"] != 0


def test_unit_test_imports_student_code(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {"sol.py": "def add(a, b):\n    return a + b\n"},
        [unit_test(source=("from sol import add\ndef test_add():\n    assert add(2, 3) == 5\n"))],
    )
    assert result["tests"][0]["exit_code"] == 0


def test_unit_test_auto_binds_undefined_call(tmp_path: Path) -> None:
    """A bare-name call the test never defines/imports is bound to the
    student file that uniquely defines it — no import needed."""
    result = run_harness(
        tmp_path,
        {"sol.py": "def add(a, b):\n    return a + b\n"},
        [unit_test(source="def test_add():\n    assert add(2, 3) == 5\n")],
    )
    test = result["tests"][0]
    assert test["exit_code"] == 0
    assert "1 passed" in test["stdout"]


def test_unit_test_auto_bind_multiple_names_and_files(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {
            "calc.py": "def add(a, b):\n    return a + b\n",
            "strs.py": "def shout(s):\n    return s.upper() + '!'\n",
        },
        [
            unit_test(
                source=(
                    "def test_both():\n    assert add(1, 2) == 3\n    assert shout('hi') == 'HI!'\n"
                )
            )
        ],
    )
    assert result["tests"][0]["exit_code"] == 0


def test_unit_test_auto_bind_non_identifier_filename(tmp_path: Path) -> None:
    """Discovery + injection works for filenames that are not valid
    module names (loaded by path, like the function-test worker)."""
    result = run_harness(
        tmp_path,
        {"my-solver.py": "def compute(x):\n    return x * 2\n"},
        [unit_test(source="def test_c():\n    assert compute(3) == 6\n")],
    )
    assert result["tests"][0]["exit_code"] == 0


def test_unit_test_ambiguous_name_stays_undefined(tmp_path: Path) -> None:
    """Two files defining the same name → no injection → NameError,
    exactly as before the feature."""
    result = run_harness(
        tmp_path,
        {
            "a.py": "def add(a, b):\n    return a + b\n",
            "b.py": "def add(a, b):\n    return a - b\n",
        },
        [unit_test(source="def test_add():\n    assert add(1, 2) == 3\n")],
    )
    test = result["tests"][0]
    assert test["exit_code"] != 0
    assert "NameError" in test["stdout"] + test["stderr"]


def test_unit_test_missing_name_stays_undefined(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {"sol.py": "x = 1\n"},
        [unit_test(source="def test_x():\n    assert missing_fn() is None\n")],
    )
    test = result["tests"][0]
    assert test["exit_code"] != 0
    assert "NameError" in test["stdout"] + test["stderr"]


def test_unit_test_defined_and_imported_names_not_rebound(tmp_path: Path) -> None:
    """Names the test defines/imports itself are never auto-bound —
    the student's file is not consulted for them."""
    result = run_harness(
        tmp_path,
        {"sol.py": "def add(a, b):\n    return 999\n"},
        [
            unit_test(
                source=(
                    "def add(a, b):\n    return a + b\n"
                    "def test_local():\n    assert add(1, 2) == 3\n"
                )
            ),
            unit_test(
                test_id="u2",
                source=(
                    "from sol import add as _student_add\n"
                    "def test_imported():\n"
                    "    assert _student_add(1, 2) == 999\n"
                ),
            ),
        ],
    )
    assert all(t["exit_code"] == 0 for t in result["tests"])


def test_unit_test_builtin_calls_not_discovered(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {"sol.py": "x = 1\n"},
        [unit_test(source="def test_b():\n    assert len([1, 2]) == 2\n")],
    )
    assert result["tests"][0]["exit_code"] == 0


def test_unit_test_bound_test_named_function_not_collected(tmp_path: Path) -> None:
    """A bound name matching pytest's ``test*`` pattern (e.g. the student
    function is itself called ``test``) must not be collected as a test
    case — ``__test__ = False`` keeps it callable but uncollectable."""
    result = run_harness(
        tmp_path,
        {"my.py": "def test(a, b):\n    return a + b\n"},
        [
            unit_test(
                source=(
                    "def test_add():\n    assert test(1, 2) == 3\n    assert test(3, 9) == 12\n"
                )
            )
        ],
    )
    test = result["tests"][0]
    assert test["exit_code"] == 0
    assert "1 passed" in test["stdout"]
    assert "fixture" not in test["stdout"] + test["stderr"]


def test_unit_test_reports_per_case_outcomes(tmp_path: Path) -> None:
    """``-rA`` summary parsing yields one ``{name, status}`` case per
    collected pytest item — pass, fail, and skip alike."""
    result = run_harness(
        tmp_path,
        {"sol.py": "def add(a, b):\n    return a + b\n"},
        [
            unit_test(
                source=(
                    "import pytest\n"
                    "def test_ok():\n    assert add(1, 2) == 3\n"
                    "def test_bad():\n    assert add(1, 2) == 4\n"
                    "def test_skip():\n    pytest.skip('not today')\n"
                )
            )
        ],
    )
    test = result["tests"][0]
    assert test["exit_code"] == 1
    by_name = {c["name"]: c["status"] for c in test["cases"]}
    assert by_name["test_ok"] == "passed"
    assert by_name["test_bad"] == "failed"
    # Skips report the call-site ``file:line``, not a test nodeid.
    skipped = [n for n, s in by_name.items() if s == "skipped"]
    assert len(skipped) == 1 and skipped[0].startswith("u1.py:")


def test_unit_test_no_collected_cases_is_empty(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {"sol.py": "x = 1\n"},
        [unit_test(source="VALUE = 1\n")],
    )
    test = result["tests"][0]
    assert test["exit_code"] == 5
    assert test["cases"] == []


# --- bounds + hygiene ---


def test_output_bounded(tmp_path: Path) -> None:
    # A continuous flood keeps the child alive past the size poll, so
    # the harness kills it and flags output_exceeded.
    result = run_harness(
        tmp_path,
        {"m.py": "while True:\n    print('x' * 1000)\n"},
        [cli_test(cases=[{"args": []}])],
        entrypoint="m.py",
        max_output=1024,
    )
    case = result["tests"][0]["cases"][0]
    assert case["output_exceeded"] is True
    assert len(case["stdout"]) <= 1100


def test_function_output_captured_not_in_result(tmp_path: Path) -> None:
    # Student prints during the call; the encoded result stays clean.
    result = run_harness(
        tmp_path,
        {"m.py": "def f():\n    print('noise')\n    return 7\n"},
        [function_test(target="f", cases=[{"arguments": []}])],
    )
    worker = result["tests"][0]["cases"][0]["worker"]
    assert worker["ok"] is True
    assert worker["result"]["v"] == 7


def test_freeze_skipped_without_venv(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {"m.py": "x=1\n"},
        [],
    )
    assert result["resolved_requirements"] is None
    assert result["tests"] == []


# --- student-startup-code isolation ---


def test_sitecustomize_not_executed(tmp_path: Path) -> None:
    """A student ``sitecustomize.py`` must never run at interpreter startup.

    Regression: the submission dir used to be appended to PYTHONPATH, so
    ``sitecustomize.py`` executed before the harness/pytest in every
    sandboxed subprocess — it could plant ``jt/conftest.py`` and forge
    later unit-test results.
    """
    result = run_harness(
        tmp_path,
        {
            "sitecustomize.py": ("import sys\nprint('SITECUSTOMIZE_RAN', file=sys.stderr)\n"),
            "sol.py": "def add(a, b):\n    return a + b\n",
        },
        [
            function_test(cases=[{"arguments": ["1", "2"]}]),
            unit_test(),
        ],
    )
    fn_stderr = result["tests"][0]["cases"][0]["stderr"]
    unit_stderr = result["tests"][1]["stderr"]
    assert "SITECUSTOMIZE_RAN" not in fn_stderr
    assert "SITECUSTOMIZE_RAN" not in unit_stderr
    assert result["tests"][0]["cases"][0]["worker"]["ok"] is True


def test_large_stdin_does_not_block_timeout(tmp_path: Path) -> None:
    """A child that never reads stdin must still hit the wall-clock kill.

    Regression: stdin was written with a blocking ``write`` before the
    poll loop, so a payload larger than the pipe buffer deadlocked the
    harness until the container-level timeout.
    """
    result = run_harness(
        tmp_path,
        {"slow.py": "import time\ntime.sleep(30)\n"},
        [cli_test(cases=[{"args": [], "stdin": "x" * 200_000}], timeout=2)],
        entrypoint="slow.py",
        timeout=20,
    )
    case = result["tests"][0]["cases"][0]
    assert case["timed_out"] is True


# --- invocation tracing (staff debug records) ---


def test_trace_function_case_shows_call_return_and_output(tmp_path: Path) -> None:
    proc = _harness_proc(
        tmp_path,
        {"calc.py": ("def add(a, b):\n    print('adding', a, b)\n    return a + b\n")},
        [function_test(cases=[{"arguments": ["1", "2"]}])],
    )
    err = proc.stderr
    assert "[trace] function case 0: calc.py::add(1, 2)" in err
    assert "returned 3" in err
    assert "adding 1 2" in err
    # The worker's result-marker protocol line is plumbing, not output.
    assert "CORNMARK_RESULT" not in err
    # Trace lines must never leak into the result document on stdout.
    result = json.loads(proc.stdout.strip().splitlines()[-1])
    assert result["tests"][0]["cases"][0]["worker"]["ok"] is True


def test_trace_function_case_shows_raised_error(tmp_path: Path) -> None:
    proc = _harness_proc(
        tmp_path,
        {"boom.py": "def f(x):\n    raise ValueError('nope')\n"},
        [function_test(target="f", cases=[{"arguments": ["1"]}])],
    )
    assert "[trace] function case 0: boom.py::f(1)" in proc.stderr
    assert "error ValueError: nope" in proc.stderr


def test_trace_cli_case_shows_command_and_output(tmp_path: Path) -> None:
    proc = _harness_proc(
        tmp_path,
        {"main.py": ("import sys\ndata = sys.stdin.read()\nprint('echo:' + data)\n")},
        [cli_test(cases=[{"args": ["--flag"], "stdin": "hello"}])],
        entrypoint="main.py",
    )
    err = proc.stderr
    assert "[trace] cli case 0: python main.py --flag" in err
    assert "exit 0" in err
    assert "stdin: hello" in err
    assert "echo:hello" in err


def test_trace_unit_test_shows_pytest_invocation(tmp_path: Path) -> None:
    proc = _harness_proc(
        tmp_path,
        {"m.py": "x = 1\n"},
        [unit_test(source="def test_ok():\n    assert 1 == 1\n")],
    )
    err = proc.stderr
    assert "[trace] unit_test u1: pytest u1.py -q --tb=short" in err
    assert "exit 0" in err


def test_trace_unit_test_dumps_sources_and_generated_file(tmp_path: Path) -> None:
    proc = _harness_proc(
        tmp_path,
        {"calc.py": "def add(a, b):\n    return a + b\n"},
        [unit_test(source="def test_add():\n    assert add(1, 2) == 3\n")],
    )
    err = proc.stderr
    # Student sources are dumped before the run; the generated pytest
    # file (auto-bind preamble + instructor source) precedes the result.
    src_at = err.index("[trace] unit_test u1 src calc.py")
    assert "def add(a, b):" in err[src_at:]
    gen_at = err.index("[trace] unit_test u1 generated u1.py")
    assert "cornmark_student_calc" in err[gen_at:]
    assert "assert add(1, 2) == 3" in err[gen_at:]
    pytest_at = err.index("[trace] unit_test u1: pytest u1.py")
    assert src_at < gen_at < pytest_at
    # The dump never leaks into the result document.
    result = json.loads(proc.stdout.strip().splitlines()[-1])
    assert "jt_source" not in json.dumps(result)


def test_trace_function_not_found(tmp_path: Path) -> None:
    proc = _harness_proc(
        tmp_path,
        {"m.py": "x = 1\n"},
        [function_test(target="missing")],
    )
    assert "function_not_found" in proc.stderr
    assert "[trace]" in proc.stderr


def test_trace_output_is_bounded(tmp_path: Path) -> None:
    proc = _harness_proc(
        tmp_path,
        {"noisy.py": "def f(x):\n    print('y' * 100000)\n    return x\n"},
        [function_test(cases=[{"arguments": ["1"]}])],
        max_output=4096,
    )
    # The excerpt is capped far below the raw output size.
    assert "trace truncated" not in proc.stderr
    assert len(proc.stderr) < 20000


def test_result_echoes_call_signature(tmp_path: Path) -> None:
    """The result document carries enough info to render each call."""
    result = run_harness(
        tmp_path,
        {"a.py": "def add(a, b):\n    return a + b\n"},
        [function_test(cases=[{"arguments": ["1", "2"]}])],
    )
    test = result["tests"][0]
    assert test["target_function"] == "add"
    assert test["cases"][0]["arguments"] == ["1", "2"]


def test_cli_result_echoes_args_and_stdin(tmp_path: Path) -> None:
    result = run_harness(
        tmp_path,
        {"main.py": "import sys\nprint(sys.argv[1:])\n"},
        [cli_test(cases=[{"args": ["--flag", "x"], "stdin": "data"}])],
        entrypoint="main.py",
    )
    case = result["tests"][0]["cases"][0]
    assert case["args"] == ["--flag", "x"]
    assert case["stdin"] == "data"
