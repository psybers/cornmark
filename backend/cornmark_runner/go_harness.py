"""In-sandbox harness for Go submissions.

Drives the three CornMark test kinds against the materialized module in
``build_dir`` (``/work/build`` — the generated ``go.mod``/``go.sum`` plus
student sources, with ``_test.go`` files already stripped):

- ``unit_test`` — the author-supplied ``package``-clause test file is
  injected into a writable copy of the module and run with ``go test
  -v``; per-test ``--- PASS/FAIL/SKIP`` lines become the case list.
- ``cli`` — the ``package main`` directory named by ``entrypoint`` (or
  the unique discovered ``func main``) is built once with ``go build``
  into ``/work/jt`` and run once per case.
- ``function`` — top-level functions are discovered by the baked
  ``goindex`` AST index; a ``_test.go`` shim calling the target through
  reflection is injected into a writable module copy and ``go test``
  emits one nonce-tagged result marker per case (tagged-literal
  arguments/results use the shared ``literals`` encoding, bridged to Go
  types by the ``internal/cornmarkfn`` helper package).

Student code only ever runs inside ``go`` toolchain subprocesses or the
generated test binaries — never in this Python process.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
from pathlib import Path
from typing import Any

from cornmark_runner import harness as _h
from cornmark_runner import literals

DEFAULT_MAX_OUTPUT = 65536
GOINDEX = "/opt/cornmark-goindex"
FN_HELPER = Path(__file__).resolve().parent / "goharness" / "cornmarkfn" / "fn.go"
_HELPER_DIR = "internal/cornmarkfn"
_TEST_TIMEOUT = 300.0

_pkg_re = re.compile(r"^\s*package\s+([A-Za-z_][A-Za-z0-9_]*)")
_go_test_result = re.compile(r"^\s*---\s+(PASS|FAIL|SKIP):\s+(\S+)")

_index_cache: dict[str, dict[str, Any] | None] = {}
_modcopy_cache: dict[str, Path] = {}
_binary_cache: dict[str, tuple[str | None, dict[str, Any] | None]] = {}


def _module_root(spec: dict[str, Any]) -> Path | None:
    build = spec.get("build_dir")
    candidates = [build] if isinstance(build, str) and build else []
    # ``prepare`` requests skip the compile stage so ``build_dir`` is
    # absent from the spec; the package stage still materializes the
    # module at the fixed sandbox path when dependencies exist.
    candidates.append("/work/build")
    for candidate in candidates:
        root = Path(candidate)
        if (root / "go.mod").is_file():
            return root
    return None


def _go_env(spec: dict[str, Any]) -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("GOWORK", "off")
    if Path("/work/gomodcache").is_dir():
        env.setdefault("GOMODCACHE", "/work/gomodcache")
    env.setdefault("GOCACHE", "/tmp/go-cache")
    env.setdefault("GOTMPDIR", "/work/jt/gotmp")
    Path("/work/jt/gotmp").mkdir(parents=True, exist_ok=True)
    return env


def _run_go(
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: float,
    max_output: int,
    stdin: bytes | None = None,
) -> dict[str, Any]:
    return _h._run_limited(
        cmd,
        stdin_bytes=stdin,
        cwd=cwd,
        env=env,
        timeout=timeout,
        max_output=max_output,
    )


# --- module index ---------------------------------------------------------


def _index(spec: dict[str, Any]) -> dict[str, Any] | None:
    root = _module_root(spec)
    if root is None:
        return None
    key = str(root)
    if key in _index_cache:
        return _index_cache[key]
    outcome = _run_go(
        [GOINDEX, "-root", str(root)],
        cwd=root,
        env=_go_env(spec),
        timeout=60,
        max_output=DEFAULT_MAX_OUTPUT,
    )
    if outcome.get("exit_code") != 0 or outcome.get("timed_out") or outcome.get("spawn_error"):
        _index_cache[key] = None
        return None
    try:
        data = json.loads(outcome["stdout"])
    except json.JSONDecodeError:
        _index_cache[key] = None
        return None
    _index_cache[key] = data if isinstance(data, dict) else None
    return _index_cache[key]


def _funcs(index: dict[str, Any]) -> list[dict[str, Any]]:
    return [f for f in index.get("funcs") or [] if isinstance(f, dict)]


def _discover_function(
    index: dict[str, Any], target: str
) -> tuple[dict[str, Any] | None, str | None]:
    candidates = [
        f
        for f in _funcs(index)
        if f.get("name") == target and f.get("name") not in {"init", "main"}
    ]
    if not candidates:
        return None, "function_not_found"
    if any(f.get("generic") for f in candidates):
        return None, "unsupported_signature"
    dirs = {f.get("dir") for f in candidates}
    if len(dirs) > 1:
        return None, "ambiguous_function"
    return candidates[0], None


def _main_dirs(index: dict[str, Any]) -> list[dict[str, Any]]:
    return [m for m in index.get("mains") or [] if isinstance(m, dict)]


def _package_by_name(index: dict[str, Any], name: str) -> tuple[dict[str, Any] | None, str | None]:
    matches = [
        p for p in index.get("packages") or [] if isinstance(p, dict) and p.get("name") == name
    ]
    if not matches:
        return None, "package_not_found"
    if len({p.get("dir") for p in matches}) > 1:
        return None, "ambiguous_package"
    return matches[0], None


def _main_package(index: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    mains = _main_dirs(index)
    if not mains:
        return None, "entrypoint_not_found"
    main_dirs = {str(m.get("dir") or "") for m in mains}
    if len(main_dirs) > 1:
        return None, "ambiguous_entrypoint"
    pkg, err = _package_by_name(index, "main")
    if err or pkg is None:
        return None, err or "entrypoint_not_found"
    all_main_dirs = {
        str(p.get("dir") or "")
        for p in index.get("packages") or []
        if isinstance(p, dict) and p.get("name") == "main"
    }
    if all_main_dirs != main_dirs:
        return None, "ambiguous_entrypoint"
    return pkg, None


# --- writable module copy -------------------------------------------------


def _module_copy(spec: dict[str, Any]) -> Path | None:
    """One writable copy of the module per run for test injection."""
    root = _module_root(spec)
    if root is None:
        return None
    key = str(root)
    if key in _modcopy_cache:
        return _modcopy_cache[key]
    dest = Path(spec["work_dir"]) / "jt" / "gomod"
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(root, dest, symlinks=False)
    helper_dir = dest / _HELPER_DIR
    helper_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FN_HELPER, helper_dir / "fn.go")
    _modcopy_cache[key] = dest
    return dest


# --- freeze ----------------------------------------------------------------


def _freeze_requirements_go(spec: dict[str, Any]) -> str:
    root = _module_root(spec)
    if root is None:
        return ""
    outcome = _run_go(
        ["go", "list", "-m", "all"],
        cwd=root,
        env=_go_env(spec),
        timeout=60,
        max_output=DEFAULT_MAX_OUTPUT,
    )
    if outcome.get("exit_code") != 0:
        return ""
    stdout = outcome.get("stdout")
    return str(stdout)[:262144] if isinstance(stdout, str) else ""


# --- unit_test -------------------------------------------------------------


def _unit_package_dir(source: str, index: dict[str, Any]) -> tuple[str | None, str | None]:
    m = _pkg_re.match(source)
    if not m:
        return None, "bad_package_clause"
    name = m.group(1)
    target = name[:-5] if name.endswith("_test") else name
    if target == "main" or name == "main":
        pkg, err = _main_package(index)
        if err or pkg is None:
            return None, err or "entrypoint_not_found"
        return str(pkg.get("dir") or ""), None
    pkg, err = _package_by_name(index, target)
    if err or pkg is None:
        return None, err or "package_not_found"
    return str(pkg.get("dir") or ""), None


def _run_unit_go(
    spec: dict[str, Any], test: dict[str, Any], timeout: float, max_output: int
) -> dict[str, Any]:
    index = _index(spec)
    if index is None:
        return {"error": "index_unavailable", "cases": []}
    source = str(test.get("source") or "")
    pkg_dir, err = _unit_package_dir(source, index)
    if err or pkg_dir is None:
        return {"error": err or "bad_package_clause", "cases": []}
    mod = _module_copy(spec)
    if mod is None:
        return {"error": "module_unavailable", "cases": []}
    target = mod / pkg_dir if pkg_dir else mod
    if not target.is_dir():
        return {"error": "package_not_found", "cases": []}
    # Drop shim files left by earlier function/unit tests in this shared
    # module copy — `go test` compiles every _test.go in the package, and
    # stale shims would run and pollute the reported case list.
    for stale in target.glob("zz_cornmark_*_test.go"):
        stale.unlink()
    (target / "zz_cornmark_unit_test.go").write_text(source, encoding="utf-8")
    pkg_arg = f"./{pkg_dir}" if pkg_dir else "."
    outcome = _run_go(
        ["go", "test", "-count=1", "-v", pkg_arg],
        cwd=mod,
        env=_go_env(spec),
        timeout=min(timeout, _TEST_TIMEOUT),
        max_output=max_output,
    )
    return {
        "exit_code": outcome.get("exit_code"),
        "stdout": outcome.get("stdout") or "",
        "stderr": outcome.get("stderr") or "",
        "timed_out": bool(outcome.get("timed_out")),
        "output_exceeded": bool(outcome.get("output_exceeded")),
        "spawn_error": outcome.get("spawn_error"),
        "truncated": bool(outcome.get("truncated")),
        "cases": _parse_go_test_cases(outcome.get("stdout") or ""),
    }


def _parse_go_test_cases(stdout: str) -> list[dict[str, str]]:
    status_map = {"PASS": "passed", "FAIL": "failed", "SKIP": "skipped"}
    seen: dict[str, str] = {}
    order: list[str] = []
    for line in stdout.splitlines():
        m = _go_test_result.match(line)
        if not m:
            continue
        name = m.group(2)
        if name not in seen:
            order.append(name)
        seen[name] = status_map[m.group(1)]
    return [{"name": n, "status": seen[n]} for n in order]


# --- cli -------------------------------------------------------------------


def _resolve_main_pkg(
    spec: dict[str, Any], index: dict[str, Any]
) -> tuple[dict[str, Any] | None, str | None]:
    entrypoint = spec.get("entrypoint")
    if entrypoint:
        ep = str(entrypoint)
        root = _module_root(spec)
        if root is None or not (root / ep).is_file():
            return None, "entrypoint_not_found"
        pkg_dir = str(Path(ep).parent).replace("\\", "/")
        if pkg_dir == ".":
            pkg_dir = ""
        mains = {str(m.get("dir") or "") for m in _main_dirs(index)}
        if pkg_dir not in mains:
            return None, "entrypoint_not_found"
        for p in index.get("packages") or []:
            if (
                isinstance(p, dict)
                and str(p.get("dir") or "") == pkg_dir
                and p.get("name") == "main"
            ):
                return p, None
        return None, "entrypoint_not_found"
    return _main_package(index)


def _build_cli_binary(
    spec: dict[str, Any], pkg_dir: str, timeout: float, max_output: int
) -> tuple[str | None, dict[str, Any] | None]:
    key = pkg_dir or "."
    if key in _binary_cache:
        return _binary_cache[key]
    root = _module_root(spec)
    if root is None:
        _binary_cache[key] = (None, {"stderr": "module unavailable"})
        return _binary_cache[key]
    # Filename derives from the package dir (sanitized) plus a short hash
    # so distinct packages can never collide on one binary path.
    safe = _h._sanitize_test_id(pkg_dir.replace("/", "-")) or "root"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
    binary = Path(spec["work_dir"]) / "jt" / f"cli-{safe}-{digest}"
    pkg_arg = f"./{pkg_dir}" if pkg_dir else "."
    outcome = _run_go(
        ["go", "build", "-o", str(binary), pkg_arg],
        cwd=root,
        env=_go_env(spec),
        timeout=min(timeout, _TEST_TIMEOUT),
        max_output=max_output,
    )
    if outcome.get("exit_code") != 0 or outcome.get("timed_out") or outcome.get("spawn_error"):
        _binary_cache[key] = (
            None,
            {
                "exit_code": outcome.get("exit_code"),
                "stderr": outcome.get("stderr") or "",
                "timed_out": bool(outcome.get("timed_out")),
                "spawn_error": outcome.get("spawn_error"),
            },
        )
        return _binary_cache[key]
    _binary_cache[key] = (str(binary), None)
    return _binary_cache[key]


def _run_cli_go(
    spec: dict[str, Any], test: dict[str, Any], timeout: float, max_output: int
) -> dict[str, Any]:
    index = _index(spec)
    if index is None:
        return {"error": "index_unavailable", "cases": []}
    pkg, err = _resolve_main_pkg(spec, index)
    if err or pkg is None:
        return {"error": err or "entrypoint_not_found", "cases": []}
    pkg_dir = str(pkg.get("dir") or "")
    binary, build_err = _build_cli_binary(spec, pkg_dir, timeout, max_output)
    if binary is None:
        err_info: dict[str, Any] = build_err or {}
        cases = [
            {
                "args": [str(a) for a in case.get("args") or []],
                "stdin": str(case.get("stdin") or "")[:2000],
                "exit_code": err_info.get("exit_code"),
                "stdout": "",
                "stderr": str(err_info.get("stderr") or "")[: max_output * 2],
                "timed_out": bool(err_info.get("timed_out")),
                "output_exceeded": False,
                "spawn_error": err_info.get("spawn_error"),
                "truncated": False,
            }
            for case in test.get("cases") or []
        ]
        return {"cases": cases, "entrypoint": pkg_dir or "."}
    cases_out = []
    for case in test.get("cases") or []:
        args = [str(a) for a in case.get("args") or []]
        stdin_text = str(case.get("stdin") or "")
        outcome = _run_go(
            [binary, *args],
            cwd=Path(spec["work_dir"]),
            env=_go_env(spec),
            timeout=timeout,
            max_output=max_output,
            stdin=stdin_text.encode("utf-8"),
        )
        cases_out.append(
            {
                "args": args,
                "stdin": stdin_text[:2000],
                "exit_code": outcome.get("exit_code"),
                "stdout": outcome.get("stdout") or "",
                "stderr": outcome.get("stderr") or "",
                "timed_out": bool(outcome.get("timed_out")),
                "output_exceeded": bool(outcome.get("output_exceeded")),
                "spawn_error": outcome.get("spawn_error"),
                "truncated": bool(outcome.get("truncated")),
            }
        )
    return {"cases": cases_out, "entrypoint": pkg_dir or "."}


# --- function ---------------------------------------------------------------


def _case_arg_sources(case: dict[str, Any]) -> list[str]:
    return [
        item.get("literal", "") if isinstance(item, dict) else item if isinstance(item, str) else ""
        for item in case.get("arguments") or []
    ]


def _encode_case_arguments(
    arg_sources: list[str],
) -> tuple[list[dict[str, Any]] | None, dict[str, Any] | None]:
    encoded = []
    for src in arg_sources:
        try:
            value = literals.literal_eval_source(src, where="argument")
            encoded.append(literals.encode_result(value))
        except literals.LiteralError as exc:
            return None, {
                "ok": False,
                "error": {"type": "BadLiteral", "message": str(exc)[:500]},
            }
    return encoded, None


def _function_shim_source(pkg_name: str, func_name: str, test_func: str) -> str:
    # Cases (nonces + encoded arguments) arrive on stdin — they are never
    # written to the filesystem where student code could read the hidden
    # inputs or forge result markers.
    return (
        f"package {pkg_name}\n\n"
        'import (\n\t"os"\n\t"testing"\n'
        '\tcmfn "cornmark.local/submission/internal/cornmarkfn"\n)\n\n'
        f"func {test_func}(t *testing.T) {{\n"
        f"\tcmfn.Run({func_name}, os.Stdin)\n"
        "}\n"
    )


def _parse_function_markers(stdout: str, nonces: list[str]) -> dict[int, dict[str, Any]]:
    """Map case index -> worker payload from nonce-tagged markers."""
    nonce_to_idx = {n: i for i, n in enumerate(nonces)}
    results: dict[int, dict[str, Any]] = {}
    prefix = _h.RESULT_MARKER
    for line in stdout.splitlines():
        if not line.startswith(prefix):
            continue
        rest = line[len(prefix) :]
        nonce, _, payload = rest.partition(" ")
        idx = nonce_to_idx.get(nonce)
        if idx is None or not payload:
            continue
        try:
            doc = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if isinstance(doc, dict):
            results[idx] = doc
    return results


def _run_function_go(
    spec: dict[str, Any],
    test: dict[str, Any],
    timeout: float,
    max_output: int,
    function_cache: dict[str, tuple[dict[str, Any] | None, str | None]],
    shim_counter: list[int],
) -> dict[str, Any]:
    target = str(test.get("target_function") or "")
    if target in {"main", "init"}:
        return {"error": "function_not_found", "cases": []}
    if target not in function_cache:
        index = _index(spec)
        function_cache[target] = (
            _discover_function(index, target) if index is not None else (None, "index_unavailable")
        )
    func, disc_err = function_cache[target]
    if disc_err or func is None:
        return {"error": disc_err or "function_not_found", "cases": []}

    mod = _module_copy(spec)
    root = _module_root(spec)
    if mod is None or root is None:
        return {"error": "module_unavailable", "cases": []}
    pkg_dir = str(func.get("dir") or "")
    pkg_name = str(func.get("pkg") or "")
    target_dir = mod / pkg_dir if pkg_dir else mod
    if not pkg_name or not target_dir.is_dir():
        return {"error": "package_not_found", "cases": []}

    shim_counter[0] += 1
    n = shim_counter[0]
    test_func = f"TestCornMarkFn{n}"
    entries = []
    nonces = []
    for case in test.get("cases") or []:
        arg_sources = _case_arg_sources(case)
        encoded, err = _encode_case_arguments(arg_sources)
        nonce = secrets.token_hex(16)
        nonces.append(nonce)
        if err is not None:
            entries.append({"nonce": nonce, "worker_error": err["error"]})
        else:
            entries.append({"nonce": nonce, "arguments": encoded})
    cases_bytes = json.dumps(entries).encode("utf-8")
    shim_name = f"zz_cornmark_fn_{n}_test.go"
    (target_dir / shim_name).write_text(
        _function_shim_source(pkg_name, str(func.get("name") or ""), test_func),
        encoding="utf-8",
    )
    pkg_arg = f"./{pkg_dir}" if pkg_dir else "."
    # Compile the test binary once, then run it directly with the cases
    # JSON on stdin: `go test` does not reliably forward stdin to the
    # test binary, and running the binary ourselves keeps nonces and
    # hidden arguments off the filesystem entirely.
    binary = Path(spec["work_dir"]) / "jt" / f"fn-{n}.test"
    build = _run_go(
        ["go", "test", "-c", "-o", str(binary), pkg_arg],
        cwd=mod,
        env=_go_env(spec),
        timeout=min(timeout, _TEST_TIMEOUT),
        max_output=max_output,
    )
    if build.get("exit_code") != 0 or build.get("timed_out") or build.get("spawn_error"):
        outcome: dict[str, Any] = {
            "exit_code": build.get("exit_code"),
            "stdout": "",
            "stderr": build.get("stderr") or "",
            "timed_out": bool(build.get("timed_out")),
            "output_exceeded": bool(build.get("output_exceeded")),
            "spawn_error": build.get("spawn_error"),
            "truncated": bool(build.get("truncated")),
        }
    else:
        outcome = _run_go(
            [str(binary), "-test.v", "-test.run", f"^{test_func}$"],
            cwd=mod,
            env=_go_env(spec),
            timeout=min(timeout, _TEST_TIMEOUT),
            max_output=max_output,
            stdin=cases_bytes,
        )
    markers = _parse_function_markers(outcome.get("stdout") or "", nonces)
    infra = (
        outcome.get("timed_out")
        or outcome.get("spawn_error")
        or outcome.get("exit_code") not in (0, 1)
    )
    cases_out = []
    for i, case in enumerate(test.get("cases") or []):
        worker = markers.get(i)
        if worker is None:
            worker = {
                "ok": False,
                "error": {
                    "type": "ProtocolError" if not infra else "InfrastructureError",
                    "message": (
                        str(outcome.get("stderr") or "go test failed")[:500]
                        if infra
                        else "no result marker"
                    ),
                },
            }
        cases_out.append(
            {
                "arguments": _case_arg_sources(case),
                "exit_code": outcome.get("exit_code"),
                "stdout": "",
                "stderr": "",
                "timed_out": bool(outcome.get("timed_out")),
                "output_exceeded": bool(outcome.get("output_exceeded")),
                "spawn_error": outcome.get("spawn_error"),
                "truncated": bool(outcome.get("truncated")),
                "worker": worker,
            }
        )
    return {"cases": cases_out, "target_function": target}


# --- main -------------------------------------------------------------------


def run(spec_path: str) -> dict[str, Any]:
    spec = _h._load_spec(spec_path)
    spec["language"] = "go"
    max_output = int(spec.get("max_output_bytes") or DEFAULT_MAX_OUTPUT)
    tests = spec.get("tests") or []
    resolved_requirements = _freeze_requirements_go(spec)

    function_cache: dict[str, tuple[dict[str, Any] | None, str | None]] = {}
    shim_counter = [0]
    results: list[dict[str, Any]] = []

    for test in tests:
        test_id = str(test.get("id") or "")
        kind = test.get("kind")
        timeout = float(test.get("timeout_seconds") or 60)
        base: dict[str, Any] = {"id": test_id, "kind": kind}
        try:
            if kind == "unit_test":
                outcome = _run_unit_go(spec, test, timeout, max_output)
                if outcome.get("error"):
                    base.update({"error": outcome["error"], "cases": []})
                else:
                    base.update(
                        {
                            "exit_code": outcome.get("exit_code"),
                            "stdout": outcome.get("stdout") or "",
                            "stderr": outcome.get("stderr") or "",
                            "timed_out": outcome.get("timed_out"),
                            "output_exceeded": outcome.get("output_exceeded"),
                            "spawn_error": outcome.get("spawn_error"),
                            "truncated": outcome.get("truncated"),
                            "cases": outcome.get("cases") or [],
                        }
                    )
            elif kind == "cli":
                outcome = _run_cli_go(spec, test, timeout, max_output)
                if outcome.get("error"):
                    base.update({"error": outcome["error"], "cases": []})
                else:
                    base.update(outcome)
            elif kind == "function":
                outcome = _run_function_go(
                    spec, test, timeout, max_output, function_cache, shim_counter
                )
                if outcome.get("error"):
                    base.update({"error": outcome["error"], "cases": []})
                else:
                    base.update(outcome)
            else:
                base.update({"error": "unknown_kind", "cases": []})
        except Exception as exc:  # harness bug → infrastructure error
            base.update({"error": f"harness_error:{exc}"[:200], "cases": []})
        results.append(base)

    return {
        "ok": True,
        "resolved_requirements": resolved_requirements,
        "tests": results,
    }


if __name__ == "__main__":
    import sys

    doc = run(sys.argv[1])
    sys.stdout.write(json.dumps(doc) + "\n")
