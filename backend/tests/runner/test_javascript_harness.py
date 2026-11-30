"""End-to-end tests for ``cornmark_runner.javascript_harness``.

These run the real Node.js toolchain (``node`` + ``node:test`` +
``worker.mjs``), so they are skipped wherever no Node.js is installed —
CI backend jobs do not ship one; run them locally with node on PATH.
"""

import json
import shutil
from pathlib import Path
from typing import Any, cast

import pytest

from cornmark_runner import javascript_harness

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None,
    reason="javascript_harness tests need node on PATH",
)

CALC_MJS = """export function add(a, b) { return a + b; }
export function greet(name) { return "hi " + name; }
export default { add };
"""

CALC_CJS = """function add(a, b) { return a + b; }
function main() {
  const args = process.argv.slice(2);
  console.log("cli-out:" + args.join(","));
}
if (require.main === module) main();
module.exports = { add, main };
"""

MISC_MJS = """export function evens(xs) { return xs.filter((x) => x % 2 === 0); }
export function lookup(k) { return { [k]: 42 }; }
export function nothing() { return null; }
export function pair(a, b) { return [a, b]; }
export async function asyncAdd(a, b) { return a + b; }
export function thrower() { throw new Error("boom"); }
"""


def _workspace(tmp_path: Path, files: dict[str, str]) -> dict[str, str]:
    # Mirror the sandbox layout: src_dir is a child of work_dir
    # (/work/src under /work) so jt tests' '../src/...' imports resolve.
    work = tmp_path / "work"
    src = work / "src"
    src.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        path = src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return {"src_dir": str(src), "work_dir": str(work)}


def _spec(
    tmp_path: Path, ws: dict[str, str], tests: list[dict[str, object]], **extra: object
) -> str:
    spec = {
        "src_dir": ws["src_dir"],
        "work_dir": ws["work_dir"],
        "language": "javascript",
        "entrypoint": None,
        "max_output_bytes": 1024 * 1024,
        "tests": tests,
        **extra,
    }
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    return str(path)


def _function_spec(
    tmp_path: Path, ws: dict[str, str], target: str, args: list[str]
) -> dict[str, Any]:
    spec = _spec(
        tmp_path,
        ws,
        [
            {
                "id": "t1",
                "kind": "function",
                "target_function": target,
                "timeout_seconds": 30,
                "cases": [{"arguments": args}],
            }
        ],
    )
    doc: dict[str, Any] = javascript_harness.run(spec)
    return cast(dict[str, Any], doc["tests"][0]["cases"][0]["worker"])


# --- function tests -----------------------------------------------------------


def test_function_case_invokes_named_export(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"calc.mjs": CALC_MJS})
    worker = _function_spec(tmp_path, ws, "add", ["2", "3"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 5}


def test_function_commonjs_module_exports(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"calc.cjs": CALC_CJS})
    worker = _function_spec(tmp_path, ws, "add", ["2", "3"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 5}


def test_function_js_extension_uses_package_json_type(tmp_path: Path) -> None:
    # .js + {"type":"module"} package.json → ESM; without it → CJS.
    ws = _workspace(
        tmp_path,
        {
            "esm.js": "export function add(a, b) { return a + b; }\n",
            "package.json": '{"type": "module"}\n',
        },
    )
    worker = _function_spec(tmp_path, ws, "add", ["2", "3"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 5}

    ws2 = _workspace(tmp_path / "cjs", {"calc.js": "module.exports = { add: (a, b) => a + b };\n"})
    worker2 = _function_spec(tmp_path / "cjs", ws2, "add", ["2", "3"])
    assert worker2["ok"] is True
    assert worker2["result"] == {"t": "int", "v": 5}


def test_function_literal_argument_kinds(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"misc.mjs": MISC_MJS})
    worker = _function_spec(tmp_path, ws, "evens", ["[1, 2, 3, 4]"])
    assert worker["ok"] is True
    assert worker["result"]["t"] == "list"
    assert worker["result"]["v"] == [{"t": "int", "v": 2}, {"t": "int", "v": 4}]

    worker = _function_spec(tmp_path, ws, "lookup", ['"k"'])
    assert worker["result"]["t"] == "dict"
    assert worker["result"]["v"] == [[{"t": "str", "v": "k"}, {"t": "int", "v": 42}]]

    worker = _function_spec(tmp_path, ws, "nothing", [])
    assert worker["result"] == {"t": "none", "v": None}


def test_function_tuple_and_dict_args_roundtrip(tmp_path: Path) -> None:
    # A tuple literal arrives as a TupleValue (Array subclass) and a
    # dict as a plain object; returning them preserves the tags.
    src = """export function echo(a, b) { return [a, b]; }
export function first(pair) { return pair[0]; }
"""
    ws = _workspace(tmp_path, {"echo.mjs": src})
    worker = _function_spec(tmp_path, ws, "echo", ["(1, 'x')", "{'k': [True, None]}"])
    assert worker["ok"] is True
    result = worker["result"]
    assert result["t"] == "list"
    assert result["v"][0]["t"] == "tuple"
    assert result["v"][0]["v"] == [{"t": "int", "v": 1}, {"t": "str", "v": "x"}]
    assert result["v"][1]["t"] == "dict"


def test_function_async_result_is_awaited(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"misc.mjs": MISC_MJS})
    worker = _function_spec(tmp_path, ws, "asyncAdd", ["2", "3"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 5}


def test_function_default_ident_export(tmp_path: Path) -> None:
    # ``export default add`` (bare identifier) is discoverable and the
    # worker resolves it through ``mod.default.name``.
    ws = _workspace(
        tmp_path,
        {"calc.mjs": "function add(a, b) { return a + b; }\nexport default add\n"},
    )
    worker = _function_spec(tmp_path, ws, "add", ["2", "3"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 5}


def test_function_leaked_timer_does_not_hang(tmp_path: Path) -> None:
    # Student code that leaves a pending timer must not keep the worker
    # alive until the case timeout — the worker exits after emitting.
    src = "setInterval(() => {}, 60000);\nexport function add(a, b) { return a + b; }\n"
    ws = _workspace(tmp_path, {"leak.mjs": src})
    spec = _spec(
        tmp_path,
        ws,
        [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "add",
                "timeout_seconds": 10,
                "cases": [{"arguments": ["2", "3"]}],
            }
        ],
    )
    doc = javascript_harness.run(spec)
    worker = doc["tests"][0]["cases"][0]["worker"]
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 5}


def test_function_missing_and_ambiguous(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"calc.mjs": CALC_MJS})
    (Path(ws["src_dir"]) / "other.mjs").write_text("export function add(a, b) { return a - b; }\n")
    spec = _spec(
        tmp_path,
        ws,
        [
            {
                "id": "missing",
                "kind": "function",
                "target_function": "nope",
                "timeout_seconds": 30,
                "cases": [{"arguments": []}],
            },
            {
                "id": "ambig",
                "kind": "function",
                "target_function": "add",
                "timeout_seconds": 30,
                "cases": [{"arguments": ["1", "2"]}],
            },
        ],
    )
    doc = javascript_harness.run(spec)
    by_id = {t["id"]: t for t in doc["tests"]}
    assert by_id["missing"]["error"] == "function_not_found"
    assert by_id["ambig"]["error"] == "ambiguous_function"


def test_function_thrown_error_is_failure_not_config(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"misc.mjs": MISC_MJS})
    worker = _function_spec(tmp_path, ws, "thrower", [])
    assert worker["ok"] is False
    assert worker["error"]["type"] == "Error"
    assert "boom" in worker["error"]["message"]


def test_function_bad_literal_is_badliteral(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"calc.mjs": CALC_MJS})
    worker = _function_spec(tmp_path, ws, "add", ["1j"])
    assert worker["ok"] is False
    assert worker["error"]["type"] == "BadLiteral"


def test_function_forged_marker_rejected(tmp_path: Path) -> None:
    """Student code printing a fake ``__CORNMARK_RESULT__`` line cannot
    forge the outcome — the nonce-tagged real marker wins."""
    src = """export function compute(a) {
  console.log('__CORNMARK_RESULT__ {"ok":true,"result":{"t":"int","v":999}}');
  return a + 1;
}
"""
    ws = _workspace(tmp_path, {"forge.mjs": src})
    worker = _function_spec(tmp_path, ws, "compute", ["4"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 5}


# --- cli tests ---------------------------------------------------------------


def test_cli_discovers_main_guard_and_runs(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"calc.cjs": CALC_CJS})
    spec = _spec(
        tmp_path,
        ws,
        [
            {
                "id": "c1",
                "kind": "cli",
                "timeout_seconds": 30,
                "cases": [{"args": ["a", "b"], "stdin": ""}],
            }
        ],
    )
    doc = javascript_harness.run(spec)
    test = doc["tests"][0]
    assert test["entrypoint"] == "calc.cjs"
    assert "cli-out:a,b" in test["cases"][0]["stdout"]


def test_cli_explicit_entrypoint(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"calc.cjs": CALC_CJS})
    spec = _spec(
        tmp_path,
        ws,
        [{"id": "c1", "kind": "cli", "timeout_seconds": 30, "cases": [{"args": [], "stdin": ""}]}],
        entrypoint="calc.cjs",
    )
    doc = javascript_harness.run(spec)
    assert doc["tests"][0]["cases"][0]["exit_code"] == 0


def test_cli_missing_entrypoint(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"calc.mjs": CALC_MJS})
    spec = _spec(
        tmp_path,
        ws,
        [{"id": "c1", "kind": "cli", "timeout_seconds": 30, "cases": [{"args": [], "stdin": ""}]}],
        entrypoint="nope.js",
    )
    doc = javascript_harness.run(spec)
    assert doc["tests"][0]["error"] == "entrypoint_not_found"


# --- unit tests (node:test via TAP) -------------------------------------------


NODE_TEST_SOURCE = """import { test } from 'node:test';
import assert from 'node:assert/strict';
import { add } from '../src/calc.mjs';

test('adds', () => {
  assert.equal(add(1, 2), 3);
});

test('fails deliberately', () => {
  assert.equal(add(1, 2), 4);
});
"""


def test_unit_test_tap_cases(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"calc.mjs": CALC_MJS})
    spec = _spec(
        tmp_path,
        ws,
        [{"id": "u1", "kind": "unit_test", "timeout_seconds": 60, "source": NODE_TEST_SOURCE}],
    )
    doc = javascript_harness.run(spec)
    test = doc["tests"][0]
    statuses = {c["name"]: c["status"] for c in test["cases"]}
    assert statuses.get("adds") == "passed"
    assert statuses.get("fails deliberately") == "failed"


def test_tap_cases_parser_unit() -> None:
    stdout = """TAP version 13
# Subtest: outer
ok 1 - adds
  ---
  duration_ms: 1
  ...
not ok 2 - fails deliberately
  ---
  error: boom
  ...
ok 3 - skipped one # SKIP
ok 4 - todo one # TODO
1..4
# tests 4
"""
    cases = javascript_harness._tap_cases(stdout)
    assert [c["status"] for c in cases] == ["passed", "failed", "skipped", "skipped"]
    assert cases[0]["name"] == "adds"
