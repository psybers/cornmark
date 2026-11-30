"""In-sandbox harness for Racket submissions.

Mirrors :mod:`cornmark_runner.java_harness`: a trusted Python control
plane (this module runs under the sandbox image's ``python3``) drives
sandboxed ``racket`` worker processes. The Racket-side worker lives at
``cornmark_runner/racketharness/worker.rkt`` and speaks the shared
nonce-tagged ``__CORNMARK_RESULT__`` marker protocol.

- ``unit_test`` — the generated test file is dropped into a per-test
  directory of symlinks to the module tree (so relative ``require``
  forms resolve while student code cannot modify the read-only
  sources), then ``worker.rkt unit`` loads it under instrumented
  rackunit parameters and reports one ``{name, status, detail}`` entry
  per executed test case / bare check.
- ``cli`` — the entrypoint is a ``.rkt`` module path; each case is a
  fresh ``racket <file> <args>`` subprocess (discovered via a
  ``(module+ main ...)`` scan when the spec omits ``entrypoint``).
- ``function`` — a unique module binding is located by probing every
  ``.rkt`` module in bounded worker subprocesses; each case then runs
  ``worker.rkt call`` which loads the module, resolves the binding
  (provided or not — ``module->namespace`` sees the full top-level),
  applies the tagged-literal arguments, and emits the tagged-JSON
  result encoding from ``cornmark_runner.literals``.
- ``prepare``/freeze — ``raco pkg show`` records the resolved package
  set (user scope under ``PLTADDONDIR`` plus any env-image
  installation-scope packages).

Student code only ever runs inside ``racket`` worker/CLI subprocesses —
this module itself is trusted runner tooling, same as the CPython and
Java harnesses.
"""

from __future__ import annotations

import concurrent.futures
import json
import re
import secrets
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from cornmark_runner import harness as _h
from cornmark_runner import literals

DEFAULT_MAX_OUTPUT = _h.DEFAULT_MAX_OUTPUT
WORKER = "/opt/cornmark/cornmark_runner/racketharness/worker.rkt"
RAKET_BIN = "racket"
RACO_BIN = "raco"

# Function discovery probes every .rkt module in its own bounded worker
# process; modules run in parallel but each is capped so a pathological
# top-level (infinite loop, huge print) cannot stall discovery for the
# whole submission.
_PROBE_MODULE_TIMEOUT = 20.0
_PROBE_WORKERS = 4
_PROBE_MAX_OUTPUT = 1024 * 1024
# Aggregate wall-clock budget for the whole discovery pass: without it,
# MAX_ARCHIVE_MEMBERS modules x per-probe timeout could exceed the exec
# container's max_run_seconds and turn bounded per-test failures into
# a whole-run infrastructure timeout.
_PROBE_DISCOVERY_BUDGET = 120.0
_ENTRYPOINT_RE = re.compile(rb"\(\s*module\+\s+main(?![A-Za-z0-9_\-])")


def _mask_racket_noncode(data: bytes) -> bytes:
    """Blank comments, strings, and datum comments so lexical scans only
    see code. Output is the same length; newlines are preserved.

    Handles ``;`` line comments, nested ``#|...|#`` block comments,
    ``#;`` datum comments (including chains and datums containing
    parens), ``"..."`` strings with backslash escapes, and ``#\\``
    character literals (so ``#\\;`` cannot fake a comment and
    ``#\\(`` cannot fake a paren).
    """
    n = len(data)
    out = bytearray(data)

    def blank(a: int, b: int) -> None:
        for k in range(a, b):
            if out[k] != 0x0A:
                out[k] = 0x20

    def skip_string(i: int) -> int:
        i += 1
        while i < n:
            c = data[i]
            if c == 0x5C:
                i += 2
                continue
            if c == 0x22:
                return i + 1
            i += 1
        return n

    def skip_block(i: int) -> int:
        # i points at '#' of a '#|' opener; block comments nest.
        depth = 1
        i += 2
        while i < n and depth:
            if data[i : i + 2] == b"#|":
                depth += 1
                i += 2
            elif data[i : i + 2] == b"|#":
                depth -= 1
                i += 2
            else:
                i += 1
        return i

    def skip_charlit(i: int) -> int:
        # i points at '#' of '#\\'; consume the character or name.
        i += 2
        if i < n and (0x41 <= data[i] <= 0x5A or 0x61 <= data[i] <= 0x7A):
            while i < n and (
                0x41 <= data[i] <= 0x5A or 0x61 <= data[i] <= 0x7A or 0x30 <= data[i] <= 0x39
            ):
                i += 1
        elif i < n:
            i += 1
        return i

    def skip_line(i: int) -> int:
        j = data.find(b"\n", i)
        return n if j < 0 else j

    def skip_atom(i: int) -> int:
        while i < n and data[i] not in b' \t\r\n()[]{}";':
            i += 1
        return i

    def skip_balanced(i: int) -> int:
        # i at an opening bracket; returns just past the match.
        depth = 1
        i += 1
        while i < n and depth:
            c = data[i]
            two = data[i : i + 2]
            if c == 0x3B:
                i = skip_line(i)
            elif two == b"#|":
                i = skip_block(i)
            elif two == b"#;":
                i = skip_datum(i + 2)
            elif c == 0x22:
                i = skip_string(i)
            elif two == b"#\\":
                i = skip_charlit(i)
            elif c in b"([{":
                depth += 1
                i += 1
            elif c in b")]}":
                depth -= 1
                i += 1
            else:
                i += 1
        return i

    def skip_trivia(i: int) -> int:
        # Whitespace plus comments (including datum comments).
        while i < n:
            c = data[i]
            if c in b" \t\r\n":
                i += 1
            elif c == 0x3B:
                i = skip_line(i)
            elif data[i : i + 2] == b"#|":
                i = skip_block(i)
            elif data[i : i + 2] == b"#;":
                i = skip_datum(i + 2)
            else:
                return i
        return i

    def skip_datum(i: int) -> int:
        i = skip_trivia(i)
        if i >= n:
            return i
        c = data[i]
        if c in b"([{":
            return skip_balanced(i)
        if c == 0x22:
            return skip_string(i)
        if data[i : i + 2] == b"#\\":
            i = skip_charlit(i)
        elif c == 0x23:
            # '#'-prefixed datum: skip the head atom, then any bracket
            # or string immediately attached (``#hash(...)]``,
            # ``#rx"..."``, ``#"..."``). Only '#' datums get this —
            # ``foo(bar)`` is two datums in Racket.
            i = skip_atom(i)
            while i < n and data[i] in b'([{"':
                if data[i] == 0x22:
                    i = skip_string(i)
                elif data[i] in b"([{":
                    i = skip_balanced(i)
                else:
                    break
        else:
            i = skip_atom(i)
        return i

    i = 0
    while i < n:
        c = data[i]
        two = data[i : i + 2]
        start = i
        if c == 0x3B:
            i = skip_line(i)
        elif two == b"#|":
            i = skip_block(i)
        elif two == b"#;":
            i = skip_datum(i + 2)
        elif c == 0x22:
            i = skip_string(i)
        elif two == b"#\\":
            i = skip_charlit(i)
        else:
            i += 1
            continue
        blank(start, i)
    return bytes(out)


def _racket_env(spec: dict[str, Any]) -> dict[str, str]:
    # Same PYTHONPATH discipline as the CPython/Java harnesses: only the
    # trusted /opt/cornmark path; nothing student-controlled.
    return _h._worker_env(spec)


def _run(
    cmd: list[str],
    *,
    stdin: bytes | None,
    cwd: Path,
    env: dict[str, str],
    timeout: float,
    max_output: int,
    marker_prefix: str | None = None,
) -> dict[str, Any]:
    return _h._run_limited(
        cmd,
        stdin_bytes=stdin,
        cwd=cwd,
        env=env,
        timeout=timeout,
        max_output=max_output,
        marker_prefix=marker_prefix,
    )


def _worker_cmd(mode: str) -> list[str]:
    return [RAKET_BIN, WORKER, mode]


def _module_root(spec: dict[str, Any]) -> Path:
    """Tree student modules load from: compile output when present."""
    build_dir = spec.get("build_dir")
    if isinstance(build_dir, str) and build_dir and Path(build_dir).is_dir():
        return Path(build_dir)
    return Path(spec["src_dir"])


def _iter_rkt_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        # ``.RKT`` counts as source (the adapter accepts it case-
        # insensitively); skip anything under a ``compiled`` dir.
        if path.is_file() and path.suffix.lower() == ".rkt" and "compiled" not in path.parts:
            files.append(path)
    return files


# --- function discovery (per-module probe workers) --------------------


def _probe_one(
    spec: dict[str, Any], module: Path, names: list[str], env: dict[str, str]
) -> dict[str, Any]:
    """Probe a single module for bound names; returns {ok, bound|error}."""
    nonce = secrets.token_hex(16)
    payload = json.dumps({"module": str(module), "names": names, "nonce": nonce}).encode("utf-8")
    outcome = _run(
        _worker_cmd("probe"),
        stdin=payload,
        cwd=Path(spec["work_dir"]),
        env=env,
        timeout=_PROBE_MODULE_TIMEOUT,
        max_output=_PROBE_MAX_OUTPUT,
        marker_prefix=_h.RESULT_MARKER + nonce + " ",
    )
    marker = outcome.get("marker")
    parsed = (
        _h._parse_worker_payload(marker)
        if marker is not None
        else _h._extract_worker_result_nonce(outcome["stdout"], nonce)
    )
    return parsed


def _probe_modules(spec: dict[str, Any], modules: list[Path], names: list[str]) -> dict[str, Any]:
    """Map each module path to the probed names it binds.

    Returns ``{"modules": {path: [names]}, "errors": {path: message}}``;
    a module that fails to load or times out contributes an error entry
    and no bindings.
    """
    env = _racket_env(spec)
    result: dict[str, Any] = {"modules": {}, "errors": {}}
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=_PROBE_WORKERS)
    try:
        futures = {pool.submit(_probe_one, spec, module, names, env): module for module in modules}
        pending = set(futures)
        deadline = time.monotonic() + _PROBE_DISCOVERY_BUDGET
        while pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            done, pending = concurrent.futures.wait(
                pending,
                timeout=remaining,
                return_when=concurrent.futures.FIRST_COMPLETED,
            )
            for future in done:
                module = futures[future]
                try:
                    parsed = future.result()
                except Exception as exc:  # harness bug must not kill discovery
                    result["errors"][str(module)] = f"probe crashed: {type(exc).__name__}"
                    continue
                key = str(module)
                if parsed.get("ok"):
                    bound = parsed.get("bound") or []
                    result["modules"][key] = [n for n in bound if isinstance(n, str)]
                else:
                    err = parsed.get("error") or {}
                    result["errors"][key] = str(err.get("message") or "probe failed")[:500]
        for future in pending:
            result["errors"][str(futures[future])] = "probe budget exceeded"
            future.cancel()
    finally:
        # Queued probes are cancelled; running ones still finish inside
        # their own 20s per-probe cap so the worker process does not
        # linger past the exec stage.
        pool.shutdown(wait=False, cancel_futures=True)
    return result


def _build_function_index(spec: dict[str, Any], names: list[str]) -> dict[str, Any]:
    root = _module_root(spec)
    modules = _iter_rkt_files(root)
    index: dict[str, Any] = {"by_name": {n: [] for n in names}, "probe_errors": {}}
    if not modules or not names:
        return index
    probed = _probe_modules(spec, modules, names)
    for module in modules:
        key = str(module)
        bound = probed["modules"].get(key) or []
        rel = str(module.relative_to(root))
        for name in bound:
            if name in index["by_name"]:
                index["by_name"][name].append(rel)
    index["probe_errors"] = probed["errors"]
    return index


def _discover_function_racket(index: dict[str, Any], name: str) -> tuple[str | None, str | None]:
    matches = index["by_name"].get(name) or []
    if not matches:
        return None, "function_not_found"
    if len(matches) > 1:
        return None, "ambiguous_function"
    return matches[0], None


# --- CLI entrypoint discovery ------------------------------------------


def _discover_entrypoint_racket(root: Path) -> tuple[str | None, str | None]:
    """Find the sole ``(module+ main ...)`` submodule across sources."""
    found: list[str] = []
    for path in _iter_rkt_files(root):
        try:
            data = path.read_bytes()
        except OSError:
            continue
        # Mask comments/strings/datum comments first so a ``(module+
        # main`` appearing in a docstring or commented-out code cannot
        # fake (or hide) the real entrypoint.
        if _ENTRYPOINT_RE.search(_mask_racket_noncode(data)):
            found.append(str(path.relative_to(root)))
    if len(found) == 1:
        return found[0], None
    if not found:
        return None, "entrypoint_not_found"
    return None, "ambiguous_entrypoint"


# --- unit tests ---------------------------------------------------------


def _link_farm(src_root: Path, dst: Path) -> None:
    """Populate ``dst`` with symlinks mirroring ``src_root``.

    Test files can ``require`` student modules by relative path while
    any write attempt lands on the read-only bind mount (or only
    replaces a symlink inside this test's own directory, which is
    rebuilt per test anyway). Pure-Python so it works on hosts without
    GNU ``cp -as``.
    """
    for path in sorted(src_root.rglob("*")):
        rel = path.relative_to(src_root)
        target = dst / rel
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif path.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(path)


def _run_unit_test_racket(
    spec: dict[str, Any], test: dict[str, Any], timeout: float, max_output: int
) -> dict[str, Any]:
    root = _module_root(spec)
    jt_base = Path(spec["work_dir"]) / "jt"
    jt_base.mkdir(parents=True, exist_ok=True)
    test_dir = jt_base / f"rkt-{_h._sanitize_test_id(test['id'])}"
    source = test.get("source") or ""
    nonce = secrets.token_hex(16)
    # Nonce-unique name: a student module literally named
    # ``cornmark_test.rkt`` would otherwise be symlinked into the farm
    # and ``write_text`` would follow the link into student source.
    test_path = test_dir / f"cornmark_test_{nonce}.rkt"
    outcome: dict[str, Any]
    try:
        # Drop stale state from a killed previous run before linking.
        shutil.rmtree(test_dir, ignore_errors=True)
        test_dir.mkdir(parents=True, exist_ok=True)
        _link_farm(root, test_dir)
        test_path.write_text(source, encoding="utf-8")
        payload = json.dumps({"module": str(test_path), "nonce": nonce}).encode("utf-8")
        outcome = _run(
            _worker_cmd("unit"),
            stdin=payload,
            cwd=test_dir,
            env=_racket_env(spec),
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
        outcome["worker"] = worker
        if worker.get("ok"):
            cases = worker.get("cases")
            outcome["cases"] = cases if isinstance(cases, list) else []
        else:
            # Module load failure: keep any cases recorded before the
            # crash and surface the error through stderr (the exit code
            # already fails the test).
            cases = worker.get("cases")
            outcome["cases"] = cases if isinstance(cases, list) else []
            if worker.get("error"):
                err = worker["error"]
                outcome["stderr"] = (
                    str(outcome.get("stderr") or "")
                    + f"\n{err.get('type', 'Error')}: {err.get('message', '')}"
                )[-max_output:]
        outcome["jt_source"] = source
        return outcome
    finally:
        # The link farm is cheap to rebuild; removing it keeps the
        # shared /work/jt tmpfs from accumulating per-test trees.
        shutil.rmtree(test_dir, ignore_errors=True)


# --- freeze ----------------------------------------------------------------


def _freeze_requirements_racket(spec: dict[str, Any]) -> str | None:
    """``raco pkg show`` listing of resolved packages (bounded)."""
    outcome = _run(
        [RACO_BIN, "pkg", "show"],
        stdin=None,
        cwd=Path(spec["work_dir"]),
        env=_racket_env(spec),
        timeout=60,
        max_output=262144,
    )
    if outcome["spawn_error"] or outcome["timed_out"] or outcome["exit_code"] != 0:
        return None
    text = outcome["stdout"].strip()
    return text or ""


# --- tagged-result canonicalization ---------------------------------------


def _canonicalize_encoded(node: Any) -> Any:
    """Sort ``dict``/``set`` payload order to match ``literals.encode_result``.

    The service compares encoded documents with ``encoded_equal``, whose
    canonical JSON keeps list order — and ``encode_result`` sorts dict
    items and set members by ``json.dumps(key, sort_keys=True)``. The
    Racket worker emits those collections unordered, so the trusted
    control plane re-sorts them with the identical key function.
    """
    if isinstance(node, dict):
        tag = node.get("t")
        value = node.get("v")
        if tag == "dict" and isinstance(value, list):
            # Pair entries are [key-doc, value-doc] lists.
            pairs = [
                [_canonicalize_encoded(item[0]), _canonicalize_encoded(item[1])]
                for item in value
                if isinstance(item, list) and len(item) == 2
            ]
            pairs.sort(key=lambda pair: json.dumps(pair[0], sort_keys=True))
            return {"t": "dict", "v": pairs}
        if tag == "set" and isinstance(value, list):
            items = [_canonicalize_encoded(item) for item in value]
            items.sort(key=lambda item: json.dumps(item, sort_keys=True))
            return {"t": "set", "v": items}
        return {key: _canonicalize_encoded(item) for key, item in node.items()}
    if isinstance(node, list):
        return [_canonicalize_encoded(item) for item in node]
    return node


# --- tracing wrappers -------------------------------------------------------


def _trace_racket_unit(test_id: str, outcome: dict[str, Any]) -> None:
    body = [f"exit: {_h._outcome_status(outcome)}"]
    worker = outcome.get("worker") or {}
    if worker and not worker.get("ok"):
        err = worker.get("error") or {}
        body.append(f"worker error {err.get('type', '?')}: {str(err.get('message', ''))[:300]}")
    body.extend(_h._output_excerpts(outcome))
    cases = outcome.get("cases") or []
    if cases:
        body.append(f"cases: {len(cases)}")
        for c in cases[:20]:
            body.append(f"  {c.get('name')}: {c.get('status')}")
    _h._trace_block(f"unit test {test_id} (racket/rackunit)", body)


def _trace_racket_function(
    module: str,
    name: str,
    arg_sources: list[str],
    index: int,
    outcome: dict[str, Any],
    worker: dict[str, Any],
) -> None:
    body = [
        f"call: {module}::{name}({', '.join(arg_sources)})",
        f"exit: {_h._outcome_status(outcome)}",
    ]
    if worker.get("ok"):
        body.append(f"returned: {json.dumps(worker.get('result'))[:500]}")
    else:
        err = worker.get("error") or {}
        body.append(f"raised: {err.get('type')}: {str(err.get('message'))[:300]}")
    body.extend(_h._output_excerpts(outcome))
    _h._trace_block(f"function test case {index}", body)


def _trace_racket_cli(
    entrypoint: str, case: dict[str, Any], index: int, outcome: dict[str, Any]
) -> None:
    body = [
        f"cmd: racket {entrypoint} {' '.join(str(a) for a in case.get('args') or [])}",
        f"exit: {_h._outcome_status(outcome)}",
    ]
    body.extend(_h._output_excerpts(outcome))
    _h._trace_block(f"cli test case {index}", body)


# --- main entry -------------------------------------------------------------


def run(spec_path: str) -> dict[str, Any]:
    spec = _h._load_spec(spec_path)
    spec["language"] = "racket"
    max_output = int(spec.get("max_output_bytes") or DEFAULT_MAX_OUTPUT)
    tests = spec.get("tests") or []
    resolved_requirements = _freeze_requirements_racket(spec)

    # Function discovery needs every candidate module probed once;
    # collect all targets up front so a single parallel probe pass
    # covers them.
    function_targets = sorted(
        {str(t.get("target_function") or "") for t in tests if t.get("kind") == "function"} - {""}
    )
    function_index: dict[str, Any] | None = None
    entrypoint_cache: tuple[str | None, str | None] | None = None
    module_root: Path | None = None
    results: list[dict[str, Any]] = []

    def root() -> Path:
        nonlocal module_root
        if module_root is None:
            module_root = _module_root(spec)
        return module_root

    for test in tests:
        test_id = str(test.get("id") or "")
        kind = test.get("kind")
        timeout = float(test.get("timeout_seconds") or 60)
        base: dict[str, Any] = {"id": test_id, "kind": kind}
        try:
            if kind == "unit_test":
                outcome = _run_unit_test_racket(spec, test, timeout, max_output)
                _trace_racket_unit(test_id, outcome)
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
                nonlocal_entry = spec.get("entrypoint")
                entrypoint: str | None
                entry_err: str | None
                if nonlocal_entry:
                    entrypoint, entry_err = str(nonlocal_entry), None
                    if entrypoint and not (root() / entrypoint).is_file():
                        entry_err = "entrypoint_not_found"
                else:
                    if entrypoint_cache is None:
                        entrypoint_cache = _discover_entrypoint_racket(root())
                    entrypoint, entry_err = entrypoint_cache or (None, None)
                if entry_err or not entrypoint:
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
                            RAKET_BIN,
                            str(root() / entrypoint),
                            *[str(a) for a in case.get("args") or []],
                        ]
                        stdin_text = case.get("stdin") or ""
                        outcome = _run(
                            cmd,
                            stdin=stdin_text.encode("utf-8"),
                            cwd=Path(spec["work_dir"]),
                            env=_racket_env(spec),
                            timeout=timeout,
                            max_output=max_output,
                        )
                        _trace_racket_cli(entrypoint, case, case_index, outcome)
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
                if function_index is None:
                    function_index = _build_function_index(spec, function_targets)
                relpath, disc_err = _discover_function_racket(function_index, target)
                if disc_err or not relpath:
                    base.update({"error": disc_err or "function_not_found", "cases": []})
                    _h._trace_block(
                        f"function test {test_id}: target {target!r} — "
                        f"{disc_err or 'function_not_found'}",
                        [],
                    )
                else:
                    module_path = root() / relpath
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
                        # Encode literal sources with the trusted Python
                        # parser so the Racket worker only ever sees the
                        # shared tagged-JSON document format.
                        try:
                            encoded_args = [
                                literals.encode_result(
                                    literals.literal_eval_source(src, where="argument")
                                )
                                for src in arg_sources
                            ]
                            worker_spec = json.dumps(
                                {
                                    "module": str(module_path),
                                    "name": target,
                                    "arguments": encoded_args,
                                    "nonce": nonce,
                                }
                            ).encode("utf-8")
                            outcome = _run(
                                _worker_cmd("call"),
                                stdin=worker_spec,
                                cwd=Path(spec["work_dir"]),
                                env=_racket_env(spec),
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
                        except literals.LiteralError as exc:
                            outcome = {
                                "exit_code": None,
                                "stdout": "",
                                "stderr": "",
                                "timed_out": False,
                                "output_exceeded": False,
                                "spawn_error": None,
                                "truncated": False,
                            }
                            worker = {
                                "ok": False,
                                "error": {
                                    "type": "BadLiteral",
                                    "message": str(exc)[:2000],
                                },
                            }
                        if worker.get("ok") and isinstance(worker.get("result"), (dict, list)):
                            worker["result"] = _canonicalize_encoded(worker["result"])
                        _trace_racket_function(
                            relpath, target, arg_sources, case_index, outcome, worker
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
                    base["file"] = relpath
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
        sys.stderr.write("usage: racket_harness.py <spec.json>\n")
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
