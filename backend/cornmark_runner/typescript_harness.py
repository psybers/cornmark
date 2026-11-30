"""In-sandbox harness for TypeScript submissions (ADR 0090).

Mirrors :mod:`cornmark_runner.javascript_harness`: a trusted Python
control plane drives the Node.js toolchain; student code only ever
executes as ``node`` child processes. The difference is the compile
stage — the service runs ``tsharness/compile.mjs`` first, so this
harness discovers exports/entrypoints in the *sources* under
``/work/src`` (the same static scan the JavaScript harness uses; the
regex machinery tolerates TS syntax) and then executes the compiled
JavaScript counterparts under ``/work/build``:

- ``.ts``→``.js``, ``.mts``→``.mjs``, ``.cts``→``.cjs``; plain
  ``.js``/``.mjs``/``.cjs`` members are copied verbatim, so mixed
  submissions work.
- ``unit_test`` — the instructor's TypeScript source is transpiled to
  ``/work/jt/<id>.test.mjs`` (``../src/…`` specifiers rewritten to
  ``../build/…``) and run under ``node:test`` with the TAP reporter,
  exactly like the JavaScript harness.
- ``cli`` — explicit entrypoint (TS or JS path) or the sole
  ``require.main === module``-guarded source; each case a fresh
  ``node <compiled-file> <args>`` subprocess.
- ``function`` — a source file exporting the target name is located by
  static scan, then each case is a ``node worker.mjs`` subprocess
  against the *compiled* file (the worker only accepts
  ``.js``/``.mjs``/``.cjs``).

When ``build_dir`` is absent (``prepare`` requests skip the compile
stage) there are no tests to run; ``resolved_requirements`` is still
reported from the installed ``node_modules``.
"""

from __future__ import annotations

import json
import secrets
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any

from cornmark_runner import harness as _h
from cornmark_runner import javascript_harness as _jh

DEFAULT_MAX_OUTPUT = _h.DEFAULT_MAX_OUTPUT
NODE_BIN = "node"
_TS_HARNESS = Path(__file__).parent / "tsharness"
COMPILE_MJS = str(_TS_HARNESS / "compile.mjs")
WORKER_MJS = _jh.WORKER_MJS

_TS_SOURCE_EXTS = (".ts", ".mts", ".cts")
_JS_SOURCE_EXTS = (".js", ".mjs", ".cjs")
_ENTRYPOINT_EXTS = _TS_SOURCE_EXTS + _JS_SOURCE_EXTS
_DECLARATION_SUFFIXES = (".d.ts", ".d.mts", ".d.cts")


def _ext_of(name: str) -> str:
    dot = name.rfind(".")
    return name[dot:].lower() if dot >= 0 else ""


def _is_ts_source(rel: str) -> bool:
    lower = rel.lower()
    return _ext_of(rel) in _TS_SOURCE_EXTS and not lower.endswith(_DECLARATION_SUFFIXES)


def _is_candidate_source(rel: str) -> bool:
    """TS sources plus plain-JS members (mixed submissions)."""
    return _is_ts_source(rel) or _ext_of(rel) in _JS_SOURCE_EXTS


def _build_rel(src_rel: str) -> str:
    """Map an archive-relative source path to its compiled path."""
    ext = _ext_of(src_rel)
    if ext == ".ts":
        return src_rel[: -len(ext)] + ".js"
    if ext == ".mts":
        return src_rel[: -len(ext)] + ".mjs"
    if ext == ".cts":
        return src_rel[: -len(ext)] + ".cjs"
    return src_rel  # plain JS is copied verbatim


def _iter_candidate_sources(src_dir: Path) -> list[tuple[Path, str]]:
    """``(source path, build-relative path)`` for every candidate."""
    out: list[tuple[Path, str]] = []
    for path in sorted(src_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(src_dir).as_posix()
        parts = path.relative_to(src_dir).parts
        if "node_modules" in parts or not _is_candidate_source(rel):
            continue
        out.append((path, _build_rel(rel)))
    return out


def _discover_function_ts(spec: dict[str, Any], name: str) -> tuple[str | None, str | None]:
    """Locate the source exporting ``name``; returns (build_rel, error)."""
    src_dir = Path(spec["src_dir"])
    candidates: list[str] = []
    for path, build_rel in _iter_candidate_sources(src_dir):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if name in _jh._js_export_names(text):
            candidates.append(build_rel)
    if not candidates:
        return None, "function_not_found"
    if len(candidates) > 1:
        return None, "ambiguous_function"
    return candidates[0], None


def _discover_entrypoint_ts(
    spec: dict[str, Any],
) -> tuple[str | None, str | None]:
    """Find the sole ``require.main === module``-guarded source."""
    src_dir = Path(spec["src_dir"])
    guarded: list[str] = []
    for path, build_rel in _iter_candidate_sources(src_dir):
        # ``require`` does not exist in ESM — a guard in an .mjs/.mts
        # file is dead text, not an entrypoint signal.
        if _ext_of(path.name) in (".mjs", ".mts"):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if _jh._MAIN_GUARD_RE.search(_jh._js_code(text)):
            guarded.append(build_rel)
    if len(guarded) == 1:
        return guarded[0], None
    if not guarded:
        return None, "entrypoint_not_found"
    return None, "ambiguous_entrypoint"


# --- unit tests (node:test via TAP reporter, on transpiled source) ----------

_TAP_CASE_RE = _jh._TAP_CASE_RE
_MAX_UNIT_CASES = _jh._MAX_UNIT_CASES
_tap_cases = _jh._tap_cases


def _run_unit_test_ts(
    spec: dict[str, Any],
    test: dict[str, Any],
    timeout: float,
    max_output: int,
    build_dir: Path,
) -> dict[str, Any]:
    jt_dir = Path(spec["work_dir"]) / "jt"
    jt_dir.mkdir(parents=True, exist_ok=True)
    test_id = _h._sanitize_test_id(test["id"])
    src_path = jt_dir / f"{test_id}.test.ts"
    js_path = jt_dir / f"{test_id}.test.mjs"
    source = test.get("source") or ""
    src_path.write_text(source, encoding="utf-8")
    try:
        compile_outcome = _h._run_limited(
            [NODE_BIN, COMPILE_MJS, "test", str(src_path), str(js_path)],
            stdin_bytes=None,
            cwd=build_dir,
            env=_ts_env(spec),
            timeout=min(timeout, 60),
            max_output=max_output,
        )
        if compile_outcome["exit_code"] != 0 or compile_outcome["spawn_error"]:
            return {
                "exit_code": compile_outcome["exit_code"],
                "stdout": "",
                "stderr": compile_outcome["stderr"] or "typescript test transpile failed",
                "timed_out": compile_outcome["timed_out"],
                "output_exceeded": compile_outcome["output_exceeded"],
                "spawn_error": compile_outcome["spawn_error"],
                "truncated": compile_outcome["truncated"],
                "cases": [],
                "jt_source": source,
            }
        # ``node --test <file>`` wraps the file itself as a subtest, so
        # per-test lines come out indented. Running the file directly
        # with ``--test-reporter=tap`` executes the node:test suite it
        # imports and emits each test as a top-level TAP line — same
        # reasoning as the JavaScript harness.
        outcome = _h._run_limited(
            [NODE_BIN, "--test-reporter=tap", str(js_path)],
            stdin_bytes=None,
            cwd=build_dir,
            env=_ts_env(spec),
            timeout=timeout,
            max_output=max_output,
        )
        outcome["cases"] = _tap_cases(outcome["stdout"])
        outcome["jt_source"] = source
        return outcome
    finally:
        for p in (src_path, js_path):
            with suppress(OSError):
                p.unlink()


# --- freeze ------------------------------------------------------------------


def _freeze_requirements_ts(spec: dict[str, Any]) -> str | None:
    return _jh._freeze_requirements_js(spec)


# --- tracing wrappers ---------------------------------------------------------


def _ts_env(spec: dict[str, Any]) -> dict[str, str]:
    return _h._worker_env(spec)


def _trace_ts_unit(test_id: str, outcome: dict[str, Any]) -> None:
    body = [f"exit: {_h._outcome_status(outcome)}"]
    body.extend(_h._output_excerpts(outcome))
    cases = outcome.get("cases") or []
    if cases:
        body.append(f"cases: {len(cases)}")
        for c in cases[:20]:
            body.append(f"  {c.get('name')}: {c.get('status')}")
    _h._trace_block(f"unit test {test_id} (typescript/node:test)", body)


def _trace_ts_function(
    relpath: str,
    name: str,
    arg_sources: list[str],
    index: int,
    outcome: dict[str, Any],
    worker: dict[str, Any],
) -> None:
    body = [
        f"call: {relpath}::{name}({', '.join(arg_sources)})",
        f"exit: {_h._outcome_status(outcome)}",
    ]
    if worker.get("ok"):
        body.append(f"returned: {json.dumps(worker.get('result'))[:500]}")
    else:
        err = worker.get("error") or {}
        body.append(f"raised: {err.get('type')}: {str(err.get('message'))[:300]}")
    body.extend(_h._output_excerpts(outcome))
    _h._trace_block(f"function test case {index}", body)


def _trace_ts_cli(
    entrypoint: str, case: dict[str, Any], index: int, outcome: dict[str, Any]
) -> None:
    body = [
        f"cmd: node {entrypoint} {' '.join(str(a) for a in case.get('args') or [])}",
        f"exit: {_h._outcome_status(outcome)}",
    ]
    body.extend(_h._output_excerpts(outcome))
    _h._trace_block(f"cli test case {index}", body)


# --- main entry ---------------------------------------------------------------


def run(spec_path: str) -> dict[str, Any]:
    spec = _h._load_spec(spec_path)
    spec["language"] = "typescript"
    build_dir_raw = spec.get("build_dir")
    build_dir = Path(build_dir_raw) if isinstance(build_dir_raw, str) and build_dir_raw else None
    max_output = int(spec.get("max_output_bytes") or DEFAULT_MAX_OUTPUT)
    tests = spec.get("tests") or []
    resolved_requirements = _freeze_requirements_ts(spec)

    function_cache: dict[str, tuple[str | None, str | None]] = {}
    entrypoint_cache: tuple[str | None, str | None] | None = None
    results: list[dict[str, Any]] = []

    for test in tests:
        test_id = str(test.get("id") or "")
        kind = test.get("kind")
        timeout = float(test.get("timeout_seconds") or 60)
        base: dict[str, Any] = {"id": test_id, "kind": kind}
        try:
            if kind == "unit_test":
                if build_dir is None:
                    base.update({"error": "missing_build", "cases": []})
                    _h._trace_block(f"unit test {test_id}: no build_dir in spec", [])
                    results.append(base)
                    continue
                outcome = _run_unit_test_ts(spec, test, timeout, max_output, build_dir)
                _trace_ts_unit(test_id, outcome)
                base.update(
                    {
                        "exit_code": outcome["exit_code"],
                        "stdout": outcome["stdout"],
                        "stderr": outcome["stderr"],
                        "timed_out": outcome["timed_out"],
                        "output_exceeded": outcome["output_exceeded"],
                        "spawn_error": outcome["spawn_error"],
                        "truncated": outcome["truncated"],
                        "cases": outcome.get("cases") or [],
                    }
                )
            elif kind == "cli":
                explicit = spec.get("entrypoint")
                entrypoint: str | None
                entry_err: str | None
                if explicit:
                    ep = str(explicit)
                    entrypoint = _build_rel(ep) if _ext_of(ep) in _TS_SOURCE_EXTS else ep
                    entry_err = None
                    if (
                        _ext_of(ep) not in _ENTRYPOINT_EXTS
                        or build_dir is None
                        or not (build_dir / entrypoint).is_file()
                        or not (build_dir / entrypoint)
                        .resolve()
                        .is_relative_to(build_dir.resolve())
                    ):
                        entry_err = "entrypoint_not_found"
                else:
                    if entrypoint_cache is None:
                        entrypoint_cache = _discover_entrypoint_ts(spec)
                    entrypoint, entry_err = entrypoint_cache or (None, None)
                if entry_err or not entrypoint or build_dir is None:
                    base.update({"error": entry_err or "entrypoint_not_found", "cases": []})
                    _h._trace_block(
                        f"cli test {test_id}: entrypoint discovery failed "
                        f"({entry_err or 'entrypoint_not_found'})",
                        [],
                    )
                else:
                    cases_out = []
                    for case_index, case in enumerate(test.get("cases") or []):
                        cmd = [
                            NODE_BIN,
                            str(build_dir / entrypoint),
                            *[str(a) for a in case.get("args") or []],
                        ]
                        stdin_text = case.get("stdin") or ""
                        outcome = _h._run_limited(
                            cmd,
                            stdin_bytes=stdin_text.encode("utf-8"),
                            # cwd is the compiled tree (the JS harness
                            # uses the source tree): non-TS members are
                            # copied verbatim, so cwd-relative reads see
                            # the same files — minus types-only .d.ts
                            # and the ignored node_modules.
                            cwd=build_dir,
                            env=_ts_env(spec),
                            timeout=timeout,
                            max_output=max_output,
                        )
                        _trace_ts_cli(entrypoint, case, case_index, outcome)
                        cases_out.append(
                            {
                                "args": [str(a) for a in case.get("args") or []],
                                "stdin": stdin_text[:2000],
                                "exit_code": outcome["exit_code"],
                                "stdout": outcome["stdout"],
                                "stderr": outcome["stderr"],
                                "timed_out": outcome["timed_out"],
                                "output_exceeded": outcome["output_exceeded"],
                                "spawn_error": outcome["spawn_error"],
                                "truncated": outcome["truncated"],
                            }
                        )
                    base["cases"] = cases_out
                    base["entrypoint"] = entrypoint
            elif kind == "function":
                target = str(test.get("target_function") or "")
                if target not in function_cache:
                    function_cache[target] = _discover_function_ts(spec, target)
                build_rel, disc_err = function_cache[target]
                if disc_err or not build_rel or build_dir is None:
                    base.update({"error": disc_err or "function_not_found", "cases": []})
                    _h._trace_block(
                        f"function test {test_id}: target {target!r} — "
                        f"{disc_err or 'function_not_found'}",
                        [],
                    )
                else:
                    cases_out = []
                    for case_index, case in enumerate(test.get("cases") or []):
                        arg_sources = [
                            item.get("literal", "")
                            if isinstance(item, dict)
                            else item
                            if isinstance(item, str)
                            else ""
                            for item in case.get("arguments") or []
                        ]
                        nonce = secrets.token_hex(16)
                        worker_spec = json.dumps(
                            {
                                "file": str(build_dir / build_rel),
                                # The worker confines loads to this
                                # root — the compiled tree, not the
                                # TypeScript sources.
                                "src_dir": str(build_dir),
                                "function": target,
                                "arguments": arg_sources,
                                # Per-case nonce echoed in the result
                                # marker (same protocol as the other
                                # workers) so student code cannot forge
                                # ``__CORNMARK_RESULT__`` lines.
                                "nonce": nonce,
                            }
                        ).encode("utf-8")
                        outcome = _h._run_limited(
                            [NODE_BIN, WORKER_MJS],
                            stdin_bytes=worker_spec,
                            cwd=Path(spec["work_dir"]),
                            env=_ts_env(spec),
                            timeout=timeout,
                            max_output=max_output,
                            marker_prefix=_h.RESULT_MARKER + nonce + " ",
                        )
                        marker = outcome.get("marker")
                        worker = (
                            _h._parse_worker_payload(marker)
                            if marker is not None
                            else _h._extract_worker_result_nonce(outcome["stdout"], nonce)
                        )
                        _trace_ts_function(
                            build_rel, target, arg_sources, case_index, outcome, worker
                        )
                        cases_out.append(
                            {
                                "arguments": arg_sources,
                                "exit_code": outcome["exit_code"],
                                "stdout": outcome["stdout"],
                                "stderr": outcome["stderr"],
                                "timed_out": outcome["timed_out"],
                                "output_exceeded": outcome["output_exceeded"],
                                "spawn_error": outcome["spawn_error"],
                                "truncated": outcome["truncated"],
                                "worker": worker,
                            }
                        )
                    base["cases"] = cases_out
                    base["file"] = build_rel
                    base["target_function"] = target
            else:
                base.update({"error": "unknown_test_kind", "cases": []})
        except Exception as exc:  # harness bug must not kill the batch
            base.update({"error": f"harness_error:{type(exc).__name__}", "cases": []})
        results.append(base)

    return {
        "ok": True,
        "resolved_requirements": resolved_requirements,
        "tests": results,
    }


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write("usage: typescript_harness.py <spec.json>\n")
        return 2
    try:
        document = run(argv[1])
    except _h.HarnessError as exc:
        sys.stderr.write(f"harness error: {exc}\n")
        return 2
    sys.stdout.write(json.dumps(document) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
