"""End-to-end tests for ``cornmark_runner.typescript_harness``.

These run the real toolchain — ``node``, the ``typescript`` package
(via ``tsharness/compile.mjs``), and ``jsharness/worker.mjs`` — so they
are skipped wherever Node.js or a resolvable TypeScript install is
unavailable. Set ``CORNMARK_TS_ROOT`` to a directory whose
``node_modules`` contains ``typescript`` (the sandbox image uses
``/opt/cornmark-ts``); the repo's ``frontend/node_modules`` works for
local runs after ``pnpm install``.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, cast

import pytest

from cornmark_runner import typescript_harness

REPO_ROOT = Path(__file__).resolve().parents[3]


def _typescript_root() -> Path | None:
    env = os.environ.get("CORNMARK_TS_ROOT", "").strip()
    candidates = [Path(env)] if env else []
    candidates += [
        Path("/opt/cornmark-ts"),
        REPO_ROOT / "frontend",
    ]
    for root in candidates:
        if (root / "node_modules" / "typescript" / "package.json").is_file():
            return root
    return None


_TS_ROOT = _typescript_root()

# The harness spawns `node compile.mjs …` with a copy of os.environ —
# publish the resolved root so per-test transpiles find typescript.
if _TS_ROOT is not None:
    os.environ["CORNMARK_TS_ROOT"] = str(_TS_ROOT)

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or _TS_ROOT is None,
    reason="typescript_harness tests need node and a resolvable typescript install",
)

CALC_TS = """export function add(a: number, b: number): number {
  return a + b;
}
export function greet(name: string): string {
  return "hi " + name;
}
"""

CALC_CJS_TS = """function add(a: number, b: number): number {
  return a + b;
}
function main() {
  const args = process.argv.slice(2);
  console.log("cli-out:" + args.join(","));
}
if (require.main === module) main();
export { add, main };
"""

MISC_TS = """export function evens(xs: number[]): number[] {
  return xs.filter((x) => x % 2 === 0);
}
export function lookup(k: string): Record<string, number> {
  return { [k]: 42 };
}
export function nothing(): null {
  return null;
}
export function pair(a: number, b: number): [number, number] {
  return [a, b];
}
export async function asyncAdd(a: number, b: number): Promise<number> {
  return a + b;
}
export function thrower(): never {
  throw new Error("boom");
}
"""

ENUM_TS = """export enum Color { Red, Green }
export function add(a: number, b: number): number { return a + b; }
export interface Point { x: number; y: number }
export type Alias = number;
"""


def _workspace(tmp_path: Path, files: dict[str, str]) -> dict[str, str]:
    # Mirror the sandbox layout: src_dir holds the TS sources, build_dir
    # the compiled output (produced by compile.mjs like the service's
    # compile stage), work_dir the shared parent (/work).
    work = tmp_path / "work"
    src = work / "src"
    build = work / "build"
    src.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        path = src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    compile_mjs = Path(typescript_harness.__file__).parent / "tsharness" / "compile.mjs"
    env = dict(os.environ)
    env["CORNMARK_TS_ROOT"] = str(_TS_ROOT)
    proc = subprocess.run(
        ["node", str(compile_mjs), "src", str(src), str(build)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    return {
        "src_dir": str(src),
        "work_dir": str(work),
        "build_dir": str(build),
    }


def _spec(
    tmp_path: Path, ws: dict[str, str], tests: list[dict[str, object]], **extra: object
) -> str:
    spec = {
        "src_dir": ws["src_dir"],
        "work_dir": ws["work_dir"],
        "build_dir": ws["build_dir"],
        "language": "typescript",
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
    doc: dict[str, Any] = typescript_harness.run(spec)
    return cast(dict[str, Any], doc["tests"][0]["cases"][0]["worker"])


# --- function tests -----------------------------------------------------------


def test_function_case_invokes_named_export(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"calc.ts": CALC_TS})
    worker = _function_spec(tmp_path, ws, "add", ["2", "3"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 5}


def test_function_mts_and_cts_module_formats(tmp_path: Path) -> None:
    ws = _workspace(
        tmp_path,
        {
            "esm.mts": "export function add(a: number, b: number): number { return a + b; }\n",
            "cjs.cts": "export function sub(a: number, b: number): number { return a - b; }\n",
        },
    )
    # .mts compiles to .mjs (ESM); .cts to .cjs (CommonJS).
    assert (Path(ws["build_dir"]) / "esm.mjs").is_file()
    assert (Path(ws["build_dir"]) / "cjs.cjs").is_file()
    worker = _function_spec(tmp_path, ws, "add", ["2", "3"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 5}
    spec = _spec(
        tmp_path,
        ws,
        [
            {
                "id": "t2",
                "kind": "function",
                "target_function": "sub",
                "timeout_seconds": 30,
                "cases": [{"arguments": ["5", "2"]}],
            }
        ],
    )
    doc = typescript_harness.run(spec)
    worker2 = doc["tests"][0]["cases"][0]["worker"]
    assert worker2["ok"] is True
    assert worker2["result"] == {"t": "int", "v": 3}


def test_function_ts_uses_package_json_type(tmp_path: Path) -> None:
    # .ts + {"type":"module"} package.json → ESM emit; without it → CJS.
    ws = _workspace(
        tmp_path,
        {
            "esm.ts": "export function add(a: number, b: number): number { return a + b; }\n",
            "package.json": '{"type": "module"}\n',
        },
    )
    worker = _function_spec(tmp_path, ws, "add", ["2", "3"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 5}

    ws2 = _workspace(
        tmp_path / "cjs",
        {"calc.ts": "export function add(a: number, b: number): number { return a + b; }\n"},
    )
    worker2 = _function_spec(tmp_path / "cjs", ws2, "add", ["2", "3"])
    assert worker2["ok"] is True
    assert worker2["result"] == {"t": "int", "v": 5}


def test_function_mixed_ts_and_js(tmp_path: Path) -> None:
    # A hand-written .js helper is copied verbatim and discoverable.
    calc_ts = (
        "import { double } from './helper.js';\n"
        "export function add(a: number, b: number): number { return double(a) + b; }\n"
    )
    ws = _workspace(
        tmp_path,
        {
            "calc.ts": calc_ts,
            "helper.js": "export function double(x) { return x * 2; }\n",
            "package.json": '{"type": "module"}\n',
        },
    )
    worker = _function_spec(tmp_path, ws, "add", ["2", "3"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 7}


def test_function_literal_argument_kinds(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"misc.ts": MISC_TS})
    worker = _function_spec(tmp_path, ws, "evens", ["[1, 2, 3, 4]"])
    assert worker["ok"] is True
    assert worker["result"]["t"] == "list"
    assert worker["result"]["v"] == [{"t": "int", "v": 2}, {"t": "int", "v": 4}]

    worker = _function_spec(tmp_path, ws, "lookup", ['"k"'])
    assert worker["result"]["t"] == "dict"
    assert worker["result"]["v"] == [[{"t": "str", "v": "k"}, {"t": "int", "v": 42}]]

    worker = _function_spec(tmp_path, ws, "nothing", [])
    assert worker["result"] == {"t": "none", "v": None}


def test_function_async_result_is_awaited(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"misc.ts": MISC_TS})
    worker = _function_spec(tmp_path, ws, "asyncAdd", ["2", "3"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 5}


def test_function_type_only_exports_are_not_functions(tmp_path: Path) -> None:
    # enum/interface/type exports compile away or are non-callable —
    # only `add` is a function target.
    ws = _workspace(tmp_path, {"enum.ts": ENUM_TS})
    worker = _function_spec(tmp_path, ws, "add", ["2", "3"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 5}
    spec = _spec(
        tmp_path,
        ws,
        [
            {
                "id": "t2",
                "kind": "function",
                "target_function": "Color",
                "timeout_seconds": 30,
                "cases": [{"arguments": []}],
            }
        ],
    )
    doc = typescript_harness.run(spec)
    # `export enum` is not a name pattern the export scanner recognizes
    # (enums are objects, not functions), so the target is not found.
    assert doc["tests"][0]["error"] == "function_not_found"


def test_function_default_ident_export(tmp_path: Path) -> None:
    # ``export default add`` survives source scanning (CJS emit would
    # lose the name — this is why discovery reads sources).
    calc_ts = "function add(a: number, b: number): number { return a + b; }\nexport default add\n"
    ws = _workspace(tmp_path, {"calc.ts": calc_ts})
    worker = _function_spec(tmp_path, ws, "add", ["2", "3"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 5}


def test_compile_output_path_collision_fails(tmp_path: Path) -> None:
    # foo.ts transpiles to foo.js, colliding with the verbatim foo.js —
    # compile.mjs must fail deterministically instead of letting
    # whichever file wrote last win.
    src = tmp_path / "src"
    src.mkdir()
    (src / "foo.ts").write_text("export const x: number = 1;\n")
    (src / "foo.js").write_text("export const x = 2;\n")
    build = tmp_path / "build"
    compile_mjs = Path(typescript_harness.__file__).parent / "tsharness" / "compile.mjs"
    env = dict(os.environ)
    env["CORNMARK_TS_ROOT"] = str(_TS_ROOT)
    proc = subprocess.run(
        ["node", str(compile_mjs), "src", str(src), str(build)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert "collision" in proc.stderr


def test_function_missing_and_ambiguous(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"calc.ts": CALC_TS})
    (Path(ws["src_dir"]) / "other.ts").write_text(
        "export function add(a: number, b: number): number { return a - b; }\n"
    )
    # Recompile so the second source lands in build_dir.
    compile_mjs = Path(typescript_harness.__file__).parent / "tsharness" / "compile.mjs"
    env = dict(os.environ, CORNMARK_TS_ROOT=str(_TS_ROOT))
    subprocess.run(
        ["node", str(compile_mjs), "src", ws["src_dir"], ws["build_dir"]],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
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
    doc = typescript_harness.run(spec)
    by_id = {t["id"]: t for t in doc["tests"]}
    assert by_id["missing"]["error"] == "function_not_found"
    assert by_id["ambig"]["error"] == "ambiguous_function"


def test_function_thrown_error_is_failure_not_config(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"misc.ts": MISC_TS})
    worker = _function_spec(tmp_path, ws, "thrower", [])
    assert worker["ok"] is False
    assert worker["error"]["type"] == "Error"
    assert "boom" in worker["error"]["message"]


def test_function_bad_literal_is_badliteral(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"calc.ts": CALC_TS})
    worker = _function_spec(tmp_path, ws, "add", ["1j"])
    assert worker["ok"] is False
    assert worker["error"]["type"] == "BadLiteral"


def test_function_forged_marker_rejected(tmp_path: Path) -> None:
    src = """export function compute(a: number): number {
  console.log('__CORNMARK_RESULT__ {"ok":true,"result":{"t":"int","v":999}}');
  return a + 1;
}
"""
    ws = _workspace(tmp_path, {"forge.ts": src})
    worker = _function_spec(tmp_path, ws, "compute", ["4"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 5}


# --- cli tests ---------------------------------------------------------------


def test_cli_discovers_main_guard_and_runs(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"calc.ts": CALC_CJS_TS})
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
    doc = typescript_harness.run(spec)
    test = doc["tests"][0]
    assert test["entrypoint"] == "calc.js"
    assert "cli-out:a,b" in test["cases"][0]["stdout"]


def test_cli_explicit_ts_entrypoint(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"calc.ts": CALC_CJS_TS})
    spec = _spec(
        tmp_path,
        ws,
        [{"id": "c1", "kind": "cli", "timeout_seconds": 30, "cases": [{"args": [], "stdin": ""}]}],
        entrypoint="calc.ts",
    )
    doc = typescript_harness.run(spec)
    assert doc["tests"][0]["cases"][0]["exit_code"] == 0


def test_cli_missing_entrypoint(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"calc.ts": CALC_TS})
    spec = _spec(
        tmp_path,
        ws,
        [{"id": "c1", "kind": "cli", "timeout_seconds": 30, "cases": [{"args": [], "stdin": ""}]}],
        entrypoint="nope.ts",
    )
    doc = typescript_harness.run(spec)
    assert doc["tests"][0]["error"] == "entrypoint_not_found"


# --- unit tests (node:test via TAP, on transpiled source) ----------------------

NODE_TEST_SOURCE = """import { test } from 'node:test';
import assert from 'node:assert/strict';
import { add } from '../src/calc.js';

test('adds', () => {
  const sum: number = add(1, 2);
  assert.equal(sum, 3);
});

test('fails deliberately', () => {
  assert.equal(add(1, 2), 4);
});
"""


def test_unit_test_tap_cases(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, {"calc.ts": CALC_TS})
    spec = _spec(
        tmp_path,
        ws,
        [{"id": "u1", "kind": "unit_test", "timeout_seconds": 60, "source": NODE_TEST_SOURCE}],
    )
    doc = typescript_harness.run(spec)
    test = doc["tests"][0]
    statuses = {c["name"]: c["status"] for c in test["cases"]}
    assert statuses.get("adds") == "passed"
    assert statuses.get("fails deliberately") == "failed"


def test_unit_test_src_specifier_rewrite(tmp_path: Path) -> None:
    # The transpiled test must resolve '../src/calc.js' to the compiled
    # '../build/calc.js' — verified end-to-end by the passing 'adds' case
    # above; here we also cover .mts → .mjs specifier mapping.
    ws = _workspace(
        tmp_path,
        {"calc.mts": "export function add(a: number, b: number): number { return a + b; }\n"},
    )
    source = """import { test } from 'node:test';
import assert from 'node:assert/strict';
import { add } from '../src/calc.mjs';

test('adds', () => {
  assert.equal(add(2, 3), 5);
});
"""
    spec = _spec(
        tmp_path,
        ws,
        [{"id": "u1", "kind": "unit_test", "timeout_seconds": 60, "source": source}],
    )
    doc = typescript_harness.run(spec)
    test = doc["tests"][0]
    statuses = {c["name"]: c["status"] for c in test["cases"]}
    assert statuses.get("adds") == "passed"


def test_unit_test_ts_extension_specifier_rewrite(tmp_path: Path) -> None:
    # '../src/calc.ts' names the *source* extension; compile.mjs rewrites
    # it to the emitted '../build/calc.js' so the import resolves.
    ws = _workspace(tmp_path, {"calc.ts": CALC_TS})
    source = """import { test } from 'node:test';
import assert from 'node:assert/strict';
import { add } from '../src/calc.ts';

test('adds', () => {
  assert.equal(add(2, 3), 5);
});
"""
    spec = _spec(
        tmp_path,
        ws,
        [{"id": "u1", "kind": "unit_test", "timeout_seconds": 60, "source": source}],
    )
    doc = typescript_harness.run(spec)
    test = doc["tests"][0]
    statuses = {c["name"]: c["status"] for c in test["cases"]}
    assert statuses.get("adds") == "passed"


def test_prepare_without_tests_reports_resolved_requirements(tmp_path: Path) -> None:
    # A spec with no build_dir and no tests (prepare shape) still returns
    # the result document with resolved_requirements.
    ws = _workspace(tmp_path, {"calc.ts": CALC_TS})
    spec: dict[str, Any] = {
        "src_dir": ws["src_dir"],
        "work_dir": ws["work_dir"],
        "language": "typescript",
        "entrypoint": None,
        "max_output_bytes": 1024 * 1024,
        "tests": [],
    }
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    doc = typescript_harness.run(str(path))
    assert doc["ok"] is True
    assert doc["tests"] == []
    assert "resolved_requirements" in doc
