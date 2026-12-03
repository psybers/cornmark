"""In-sandbox harness for Kotlin (JVM) submissions.

Mirrors :mod:`cornmark_runner.java_harness` but compiles ``unit_test``
sources with ``kotlinc`` and marks function-worker specs so the shared
``cornmark.harness.CornMark`` helper resolves Kotlin singleton receivers
(``object`` / ``companion object``) correctly:

- ``unit_test`` — the submitted JUnit Kotlin source is compiled with
  ``kotlinc`` into ``/work/jt/classes`` and run through the baked
  ``junit-platform-console-standalone`` jar; per-case outcomes are read
  back from the JUnit XML report.
- ``cli`` — the entrypoint is a fully-qualified JVM class name with
  ``public static void main(String[])`` (or Kotlin's generated
  ``main(String[])`` bridge); each case is a fresh
  ``java -cp … <class> <args>`` subprocess (discovered via the
  ``CornMark index`` helper when the spec omits ``entrypoint``).
- ``function`` — a unique class declaring a compatible method is
  located via the index, then each case is a ``CornMark worker``
  subprocess that parses the Python-literal argument sources, invokes
  the method reflectively, and emits the shared
  ``__CORNMARK_RESULT__`` marker protocol.

The runtime classpath is fixed by the sandbox contract (see
``languages/kotlin.py``): ``/work/build`` (compile-stage output,
read-only), the baked Kotlin stdlib jars, ``/work/libs/*`` (per-run
Maven-resolved jars), ``/opt/cornmark-libs/*`` (prebuilt env-image jars),
and the baked JUnit standalone jar. ``kotlinc`` cannot expand ``dir/*``
classpaths, so unit-test compilation enumerates jars explicitly.
"""

from __future__ import annotations

import glob
import json
import re
import secrets
import shutil
import sys
import xml.etree.ElementTree as ET
from contextlib import suppress
from pathlib import Path
from typing import Any

from cornmark_runner import harness as _h
from cornmark_runner.languages.kotlin import (
    BUILD_DIR,
    CLASSPATH,
    ENV_DEPS_DIR,
    JAVA_DEPS_DIR,
    JUNIT_JAR,
    KOTLIN_STDLIB_JARS,
)

DEFAULT_MAX_OUTPUT = _h.DEFAULT_MAX_OUTPUT
MAX_JUNIT_XML_BYTES = 4 * 1024 * 1024
CORNMARK_CP = "/opt/cornmark-harness"
JAVA_BIN = "java"
KOTLINC_BIN = "kotlinc"

# Kotlin package directives have no trailing semicolon (unlike Java).
_PACKAGE_RE = re.compile(r"^\s*package\s+([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)\s*;?\s*$", re.M)
_CLASS_RE = re.compile(
    r"\b(?:annotation\s+class|enum\s+class|class|interface|enum|annotation)"
    r"\s+([A-Za-z_$][\w$]*)"
)

_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_LINE_COMMENT_RE = re.compile(r"//[^\n]*")


def _kotlin_env(spec: dict[str, Any]) -> dict[str, str]:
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


def _explicit_classpath(*extra: str) -> str:
    """Classpath string for ``kotlinc`` (no ``dir/*`` wildcard support)."""
    entries = [BUILD_DIR, *KOTLIN_STDLIB_JARS, JUNIT_JAR]
    for pattern in (f"{JAVA_DEPS_DIR}/*.jar", f"{ENV_DEPS_DIR}/*.jar"):
        entries.extend(sorted(glob.glob(pattern)))
    entries.extend(extra)
    return ":".join(entries)


# --- class index --------------------------------------------------------


def _index_classes(spec: dict[str, Any], timeout: float = 120.0) -> dict[str, Any] | None:
    """Run ``CornMark index`` once; cache on the spec dict."""
    cached = spec.get("_kotlin_index")
    if isinstance(cached, dict):
        index: dict[str, Any] = cached
        return index
    build_dir = spec.get("build_dir")
    if not isinstance(build_dir, str) or not build_dir:
        return None
    outcome = _run(
        [
            JAVA_BIN,
            "-cp",
            f"{CORNMARK_CP}:{CLASSPATH}",
            "cornmark.harness.CornMark",
            "index",
            build_dir,
        ],
        stdin=None,
        cwd=Path(spec["work_dir"]),
        env=_kotlin_env(spec),
        timeout=timeout,
        max_output=4 * 1024 * 1024,
    )
    if outcome["spawn_error"] or outcome["timed_out"] or outcome["exit_code"] != 0:
        err_index: dict[str, Any] = {"error": outcome["stderr"][-2000:] or "index failed"}
        spec["_kotlin_index"] = err_index
        return err_index
    try:
        line = [ln for ln in outcome["stdout"].splitlines() if ln.strip().startswith("{")][-1]
        index = json.loads(line)
    except (IndexError, json.JSONDecodeError):
        bad_index: dict[str, Any] = {"error": "index output unparseable"}
        spec["_kotlin_index"] = bad_index
        return bad_index
    spec["_kotlin_index"] = index
    return index


def _index_error(index: dict[str, Any] | None) -> str | None:
    if index is None or "error" in index:
        return "index_failed"
    return None


def _discover_function(spec: dict[str, Any], name: str) -> tuple[str | None, str | None]:
    index = _index_classes(spec)
    err = _index_error(index)
    if err or index is None:
        return None, err or "index_failed"
    matches = [c["class"] for c in index.get("classes") or [] if name in (c.get("methods") or [])]
    if not matches:
        return None, "function_not_found"
    if len(matches) > 1:
        return None, "ambiguous_function"
    return matches[0], None


def _discover_entrypoint(spec: dict[str, Any]) -> tuple[str | None, str | None]:
    index = _index_classes(spec)
    err = _index_error(index)
    if err or index is None:
        return None, err or "index_failed"
    matches = [c["class"] for c in index.get("classes") or [] if c.get("main")]
    if not matches:
        return None, "entrypoint_not_found"
    if len(matches) > 1:
        return None, "ambiguous_entrypoint"
    return matches[0], None


# --- unit tests (JUnit via console launcher + XML report) -----------------


def _declared_class(source: str) -> tuple[str | None, str | None]:
    """(fqcn, simple_name) from a Kotlin source snippet, best-effort.

    Comments are stripped first so ``class`` mentions in KDoc or ``//``
    notes cannot spoof the declaration.
    """
    stripped = _LINE_COMMENT_RE.sub("", _BLOCK_COMMENT_RE.sub("", source))
    m = _CLASS_RE.search(stripped)
    if not m:
        return None, None
    simple = m.group(1)
    pkg_m = _PACKAGE_RE.search(stripped)
    pkg = pkg_m.group(1) if pkg_m else ""
    return (f"{pkg}.{simple}" if pkg else simple), simple


def _junit_cases(xml_path: Path) -> list[dict[str, str]]:
    """Parse JUnit XML report files into harness case dicts."""
    cases: list[dict[str, str]] = []
    for path in sorted(xml_path.parent.glob("*.xml")) if xml_path.parent.is_dir() else []:
        try:
            if path.stat().st_size > MAX_JUNIT_XML_BYTES:
                continue
            root = ET.parse(path).getroot()
        except (ET.ParseError, OSError):
            continue
        for tc in root.iter("testcase"):
            classname = tc.get("classname") or ""
            name = tc.get("name") or ""
            if name.endswith("()"):
                name = name[:-2]
            simple = classname.rsplit(".", 1)[-1]
            status = "passed"
            detail = ""
            for child in tc:
                tag = child.tag.rsplit("}", 1)[-1]
                if tag == "skipped":
                    status = "skipped"
                elif tag == "failure":
                    status = "failed"
                    detail = (child.get("message") or "")[:2000]
                elif tag == "error":
                    status = "error"
                    detail = (child.get("message") or "")[:2000]
            cases.append(
                {
                    "name": f"{simple}::{name}" if simple else name,
                    "status": status,
                    "detail": detail,
                }
            )
    return cases


def _run_unit_test(
    spec: dict[str, Any], test: dict[str, Any], timeout: float, max_output: int
) -> dict[str, Any]:
    jt_dir = Path(spec["work_dir"]) / "jt"
    classes_dir = jt_dir / "classes"
    reports_dir = jt_dir / f"reports-{_h._sanitize_test_id(test['id'])}"
    classes_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)
    source = test.get("source") or ""
    fqcn, simple = _declared_class(source)
    file_stem = simple or _h._sanitize_test_id(test["id"])
    kotlin_path = jt_dir / f"{file_stem}.kt"
    kotlin_path.write_text(source, encoding="utf-8")
    env = _kotlin_env(spec)
    outcome: dict[str, Any]
    try:
        compile_outcome = _run(
            [
                KOTLINC_BIN,
                "-nowarn",
                "-no-stdlib",
                "-no-reflect",
                "-classpath",
                _explicit_classpath(str(classes_dir)),
                "-d",
                str(classes_dir),
                str(kotlin_path),
            ],
            stdin=None,
            cwd=Path(spec["work_dir"]),
            env=env,
            timeout=timeout,
            max_output=max_output,
        )
        if (
            compile_outcome["spawn_error"]
            or compile_outcome["timed_out"]
            or compile_outcome["output_exceeded"]
            or compile_outcome["exit_code"] != 0
        ):
            compile_outcome["cases"] = []
            compile_outcome["jt_source"] = source
            return compile_outcome
        if not fqcn:
            outcome = dict(compile_outcome)
            outcome["exit_code"] = 1
            outcome["stderr"] = outcome.get("stderr", "") + "\nno class declaration found"
            outcome["cases"] = []
            outcome["jt_source"] = source
            return outcome
        full_cp = f"{CLASSPATH}:{classes_dir}"
        run_outcome = _run(
            [
                JAVA_BIN,
                "-cp",
                full_cp,
                "org.junit.platform.console.ConsoleLauncher",
                "execute",
                f"--select-class={fqcn}",
                f"--reports-dir={reports_dir}",
                "--details=summary",
                "--disable-banner",
            ],
            stdin=None,
            cwd=Path(spec["work_dir"]),
            env=env,
            timeout=timeout,
            max_output=max_output,
        )
        run_outcome["cases"] = _junit_cases(reports_dir / "dummy.xml")
        run_outcome["jt_source"] = source
        return run_outcome
    finally:
        with suppress(OSError):
            kotlin_path.unlink()
        shutil.rmtree(classes_dir, ignore_errors=True)
        shutil.rmtree(reports_dir, ignore_errors=True)


# --- freeze ----------------------------------------------------------------


def _freeze_requirements(spec: dict[str, Any]) -> str | None:
    """List resolved jar basenames (per-run + env-image libs + JUnit)."""
    outcome = _run(
        [
            "sh",
            "-c",
            "ls /work/libs/*.jar /opt/cornmark-libs/*.jar "
            "/opt/cornmark-kotlin/junit-standalone.jar 2>/dev/null "
            "| xargs -n1 basename 2>/dev/null | sort -u",
        ],
        stdin=None,
        cwd=Path(spec["work_dir"]),
        env=_kotlin_env(spec),
        timeout=60,
        max_output=262144,
    )
    if outcome["spawn_error"] or outcome["timed_out"] or outcome["exit_code"] != 0:
        return None
    text = outcome["stdout"].strip()
    return text or ""


# --- tracing wrappers -------------------------------------------------------


def _trace_unit(test_id: str, outcome: dict[str, Any]) -> None:
    body = [f"exit: {_h._outcome_status(outcome)}"]
    body.extend(_h._output_excerpts(outcome))
    cases = outcome.get("cases") or []
    if cases:
        body.append(f"cases: {len(cases)}")
        for c in cases[:20]:
            body.append(f"  {c.get('name')}: {c.get('status')}")
    _h._trace_block(f"unit test {test_id} (kotlin/junit)", body)


def _trace_function(
    class_name: str,
    method: str,
    arg_sources: list[str],
    index: int,
    outcome: dict[str, Any],
    worker: dict[str, Any],
) -> None:
    body = [
        f"call: {class_name}.{method}({', '.join(arg_sources)})",
        f"exit: {_h._outcome_status(outcome)}",
    ]
    if worker.get("ok"):
        body.append(f"returned: {json.dumps(worker.get('result'))[:500]}")
    else:
        err = worker.get("error") or {}
        body.append(f"raised: {err.get('type')}: {str(err.get('message'))[:300]}")
    body.extend(_h._output_excerpts(outcome))
    _h._trace_block(f"function test case {index}", body)


def _trace_cli(entrypoint: str, case: dict[str, Any], index: int, outcome: dict[str, Any]) -> None:
    body = [
        f"cmd: java {entrypoint} {' '.join(str(a) for a in case.get('args') or [])}",
        f"exit: {_h._outcome_status(outcome)}",
    ]
    body.extend(_h._output_excerpts(outcome))
    _h._trace_block(f"cli test case {index}", body)


# --- main entry -------------------------------------------------------------


def run(spec_path: str) -> dict[str, Any]:
    spec = _h._load_spec(spec_path)
    spec["language"] = "kotlin"
    max_output = int(spec.get("max_output_bytes") or DEFAULT_MAX_OUTPUT)
    tests = spec.get("tests") or []
    resolved_requirements = _freeze_requirements(spec)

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
                outcome = _run_unit_test(spec, test, timeout, max_output)
                _trace_unit(test_id, outcome)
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
                requested = spec.get("entrypoint")
                entrypoint: str | None
                entry_err: str | None
                if requested:
                    entrypoint, entry_err = str(requested), None
                    build_dir = spec.get("build_dir")
                    if (
                        entrypoint
                        and isinstance(build_dir, str)
                        and build_dir
                        and not (
                            Path(build_dir) / (entrypoint.replace(".", "/") + ".class")
                        ).is_file()
                    ):
                        entry_err = "entrypoint_not_found"
                else:
                    if entrypoint_cache is None:
                        entrypoint_cache = _discover_entrypoint(spec)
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
                            JAVA_BIN,
                            "-cp",
                            CLASSPATH,
                            entrypoint,
                            *[str(a) for a in case.get("args") or []],
                        ]
                        stdin_text = case.get("stdin") or ""
                        outcome = _run(
                            cmd,
                            stdin=stdin_text.encode("utf-8"),
                            cwd=Path(spec["work_dir"]),
                            env=_kotlin_env(spec),
                            timeout=timeout,
                            max_output=max_output,
                        )
                        _trace_cli(entrypoint, case, case_index, outcome)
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
                    function_cache[target] = _discover_function(spec, target)
                class_name, disc_err = function_cache[target]
                if disc_err or not class_name:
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
                                "build_dir": spec.get("build_dir"),
                                "class_name": class_name,
                                "method": target,
                                "arguments": arg_sources,
                                "kotlin": True,
                                "nonce": nonce,
                            }
                        ).encode("utf-8")
                        outcome = _run(
                            [
                                JAVA_BIN,
                                "-cp",
                                f"{CORNMARK_CP}:{CLASSPATH}",
                                "cornmark.harness.CornMark",
                                "worker",
                            ],
                            stdin=worker_spec,
                            cwd=Path(spec["work_dir"]),
                            env=_kotlin_env(spec),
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
                        _trace_function(
                            class_name, target, arg_sources, case_index, outcome, worker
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
                    base["file"] = class_name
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
        sys.stderr.write("usage: kotlin_harness.py <spec.json>\n")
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
