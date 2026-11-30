"""In-sandbox harness for SWI-Prolog submissions (runs inside the
gVisor container only).

Mirrors :mod:`cornmark_runner.c_harness`: a trusted Python control
plane drives ``swipl``; student code only ever executes inside the
``swipl`` processes this harness spawns. All Prolog-term parsing,
predicate calls, and plunit runs happen in
:mod:`cornmark_runner.prolog_driver` (a ``.pl`` control script shipped
next to this module in the sandbox image); this module only builds
specs, invokes ``swipl``, and shapes outcomes — the same split as the
C worker/generated-``worker.c`` design.

- ``function`` — one ``swipl`` process per case loads every submitted
  ``.pl``/``.plt``/``.pro`` source, parses the case's Prolog term arguments via
  ``term_string/3``, calls ``name/arity`` (last-arg output convention
  or ``true``/``false``), and returns the result as canonical term
  text in the shared tagged-JSON ``str`` encoding.
- ``unit_test`` — one ``swipl`` process loads all sources plus the
  instructor's plunit ``source`` and enumerates ``current_test/5``;
  each test runs via ``run_tests(Unit:Name, [summary(S)])`` and its
  plunit summary maps to ``passed``/``failed``/``skipped``.
- ``cli`` — ``swipl -q -s <entrypoint> -- <argv>`` once per case.

Results return canonical Prolog term text; expected-side
canonicalization happens in the runner *service* via
:mod:`cornmark_runner.prologterm` (ADR 0094), never in the sandbox.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
import sys
from pathlib import Path
from typing import Any

from cornmark_runner import harness as _h

DEFAULT_MAX_OUTPUT = _h.DEFAULT_MAX_OUTPUT
RESULT_MARKER = _h.RESULT_MARKER
SWIPL = "swipl"
MAX_STDIN_PROTOCOL = 8 * 1024 * 1024
MAX_SOURCE_FILES = 400
# Driver error.type values (snake_case, emitted by prolog_driver.pl)
# mapped onto the worker error vocabulary the service classifies.
_DRIVER_ERROR_TYPES = {
    "bad_spec": "BadSpec",
    "missing_field": "BadSpec",
    "load_error": "LoadError",
    "arity_mismatch": "ArityMismatch",
    "bad_literal": "BadLiteral",
    "bad_result": "BadResult",
    "unbound_result": "UnboundResult",
    "missing_function": "MissingFunction",
    "prolog_error": "PrologError",
    "internal": "ProtocolError",
}

_DRIVER_PATH = Path(__file__).resolve().with_name("prolog_driver.pl")


# ``name/arity`` — the driver (prolog_driver.pl) is the strict
# validator; this cheap pre-check only rejects obvious garbage before
# spawning swipl once per case. A quoted atom name may itself contain
# ``/`` (``'a/b'/2``); an unquoted name may not, which also rejects
# ``a/b/2`` and ``a//2`` shapes.
def _valid_target(target: str) -> bool:
    name, sep, arity = target.strip().rpartition("/")
    if not sep or not arity.isdigit():
        return False
    name = name.strip()
    if name.startswith("'"):
        i = 1
        while i < len(name):
            if name[i] == "'":
                if i + 1 < len(name) and name[i + 1] == "'":
                    i += 2
                    continue
                return i == len(name) - 1
            i += 1
        return False
    return bool(name) and "/" not in name


# Entrypoint discovery: a file counts as a CLI entrypoint when it has an
# ``initialization`` directive whose goal mentions ``main``
# (``:- initialization(main, main).`` / ``initialization(main).``).
_INIT_MAIN_RE = re.compile(r"initialization\s*\([^)]*\bmain\b")


def _iter_source_files(src_dir: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(src_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() in (".pl", ".plt", ".pro"):
            files.append(path)
    return files[:MAX_SOURCE_FILES]


def _source_files_abs(spec: dict[str, Any]) -> list[str]:
    """Absolute paths of every submitted ``.pl``/``.plt``/``.pro`` source."""
    cached = spec.get("_prolog_files")
    if isinstance(cached, list):
        return cached
    src_dir = Path(spec["src_dir"])
    files = [str(p) for p in _iter_source_files(src_dir)]
    spec["_prolog_files"] = files
    return files


def _driver_cmd() -> list[str]:
    # ``-g cm_run -t halt``: the driver exposes ``cm_run/0`` rather than
    # ``initialization(main, main)`` so student sources defining
    # ``main/1`` (the CLI convention) never collide with driver
    # internals in the shared ``user`` module.
    return [SWIPL, "-q", "-s", str(_DRIVER_PATH), "-g", "cm_run", "-t", "halt"]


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


def _worker_env(spec: dict[str, Any]) -> dict[str, str]:
    return _h._worker_env(spec)


def _extract_worker(outcome: dict[str, Any], nonce: str) -> dict[str, Any]:
    """Driver marker parse + error-type mapping; a crashed driver is a
    student failure (same mapping as the C worker extractor)."""
    marker_payload = outcome.get("marker")
    if marker_payload is not None:
        parsed = _h._parse_worker_payload(marker_payload)
    else:
        parsed = _h._extract_worker_result_nonce(outcome["stdout"], nonce)
    err = parsed.get("error") or {}
    if (
        parsed.get("ok") is False
        and err.get("type") == "ProtocolError"
        and "no result marker" in str(err.get("message") or "")
    ):
        exit_code = outcome.get("exit_code")
        if exit_code not in (0, None):
            return {
                "ok": False,
                "error": {
                    "type": "Crash",
                    "message": f"swipl exited with status {exit_code}",
                },
            }
        if exit_code == 0:
            return {
                "ok": False,
                "error": {
                    "type": "Exit",
                    "message": "student code exited without returning a result",
                },
            }
    if parsed.get("ok") is False:
        mapped = _DRIVER_ERROR_TYPES.get(str(err.get("type") or ""))
        if mapped is not None:
            parsed = {
                "ok": False,
                "error": {"type": mapped, "message": str(err.get("message") or "")[:2000]},
            }
    return parsed


def _driver_payload(obj: dict[str, Any], nonce: str) -> bytes:
    return json.dumps({**obj, "nonce": nonce}).encode("utf-8")


def _arg_sources(case: dict[str, Any]) -> list[str]:
    return [
        item.get("literal", "") if isinstance(item, dict) else item if isinstance(item, str) else ""
        for item in case.get("arguments") or []
    ]


def _stdin_capped(payload: bytes) -> bytes | None:
    return payload if len(payload) <= MAX_STDIN_PROTOCOL else None


# ---------------------------------------------------------------------------
# cli tests
# ---------------------------------------------------------------------------


def _has_main_init(text: str) -> bool:
    return bool(_INIT_MAIN_RE.search(text))


def _resolve_entrypoint(spec: dict[str, Any]) -> tuple[str | None, str | None]:
    """Explicit ``entrypoint`` (a .pl/.plt/.pro path) or sole-main discovery."""
    src_dir = Path(spec["src_dir"])
    explicit = spec.get("entrypoint")
    if explicit:
        ep = str(explicit)
        candidate = (src_dir / ep).resolve()
        try:
            candidate.relative_to(src_dir.resolve())
        except ValueError:
            return None, "entrypoint_not_found"
        if (
            candidate.suffix.lower() not in (".pl", ".plt", ".pro")
            or "\x00" in ep
            or "\\" in ep
            or not candidate.is_file()
        ):
            return None, "entrypoint_not_found"
        try:
            text = candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None, "entrypoint_not_found"
        if not _has_main_init(text):
            return None, "entrypoint_not_found"
        return ep, None
    mains: list[str] = []
    for path in _iter_source_files(src_dir):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if _has_main_init(text):
            mains.append(path.relative_to(src_dir).as_posix())
    if not mains:
        return None, "entrypoint_not_found"
    if len(mains) > 1:
        return None, "ambiguous_entrypoint"
    return mains[0], None


def _run_cli(
    spec: dict[str, Any], test: dict[str, Any], timeout: float, max_output: int
) -> dict[str, Any]:
    rel, err = _resolve_entrypoint(spec)
    if err or not rel:
        return {"error": err or "entrypoint_not_found", "cases": []}
    src_dir = Path(spec["src_dir"])
    entry_abs = src_dir / rel
    cases_out = []
    for case_index, case in enumerate(test.get("cases") or []):
        argv = [str(a) for a in case.get("args") or []]
        stdin_text = case.get("stdin") or ""
        outcome = _run(
            [SWIPL, "-q", "-s", str(entry_abs), "--", *argv],
            stdin=stdin_text.encode("utf-8"),
            cwd=src_dir,
            env=_worker_env(spec),
            timeout=timeout,
            max_output=max_output,
        )
        _trace_cli(rel, case, case_index, outcome)
        cases_out.append(
            {
                "args": argv,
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
    return {"cases": cases_out, "entrypoint": rel}


# ---------------------------------------------------------------------------
# unit_test (plunit via the driver)
# ---------------------------------------------------------------------------


def _run_unit_test(
    spec: dict[str, Any], test: dict[str, Any], timeout: float, max_output: int
) -> dict[str, Any]:
    jt_dir = (
        Path(spec["work_dir"]) / "jt" / f"ut-{_h._sanitize_test_id(str(test.get('id') or 'ut'))}"
    )
    jt_dir.mkdir(parents=True, exist_ok=True)
    test_pl = jt_dir / "unit_test.pl"
    source = test.get("source") or ""
    test_pl.write_text(source, encoding="utf-8")
    files = [*_source_files_abs(spec), str(test_pl)]
    nonce = secrets.token_hex(16)
    payload = _driver_payload(
        {
            "mode": "unit",
            "files": files,
            "test_file": str(test_pl),
            "timeout": timeout,
        },
        nonce,
    )
    outcome = _run(
        _driver_cmd(),
        stdin=payload,
        cwd=Path(spec["src_dir"]),
        env=_worker_env(spec),
        timeout=timeout,
        max_output=max_output,
        marker_prefix=RESULT_MARKER + nonce + " ",
    )
    outcome["jt_source"] = source
    worker = _extract_worker(outcome, nonce)
    # The driver result marker is harness plumbing; unit-test stdout is
    # returned verbatim to the service (unlike function cases, which get
    # _clean_worker_stream), so strip marker lines here.
    outcome["stdout"] = "".join(
        line
        for line in str(outcome.get("stdout") or "").splitlines(keepends=True)
        if not line.startswith(RESULT_MARKER)
    )
    cases: list[dict[str, Any]] = []
    if worker.get("ok"):
        raw_cases = worker.get("cases")
        if isinstance(raw_cases, list):
            for c in raw_cases:
                if isinstance(c, dict):
                    status = str(c.get("status") or "")
                    cases.append(
                        {
                            "name": str(c.get("name") or "")[:200],
                            "status": status
                            if status in ("passed", "failed", "error", "skipped")
                            else "error",
                        }
                    )
                    if len(cases) >= 1000:
                        break
    outcome["cases"] = cases
    if worker.get("ok") and cases and any(c["status"] in ("failed", "error") for c in cases):
        # plunit enumerates and reports per-test statuses; a suite with
        # failures must not score as a pass (same contract as pytest's
        # non-zero exit). ``skipped`` stays non-fatal.
        outcome["exit_code"] = 1
        outcome["stderr"] = (
            str(outcome.get("stderr") or "") + "\n[cornmark] one or more plunit tests failed\n"
        )
    if worker.get("ok") and not cases:
        # A clean driver run that enumerated zero plunit tests means no
        # begin_tests block was found — fail loudly rather than scoring
        # an empty pass (same guard as the gtest report check).
        outcome["exit_code"] = 1
        outcome["stderr"] = (
            str(outcome.get("stderr") or "")
            + "\n[cornmark] no plunit tests found; did the source define begin_tests blocks?\n"
        )
    elif not worker.get("ok"):
        err = worker.get("error") or {}
        outcome["exit_code"] = 1 if outcome.get("exit_code") == 0 else outcome.get("exit_code")
        outcome["stderr"] = (
            str(outcome.get("stderr") or "")
            + f"\n[cornmark] {err.get('type', 'error')}: {str(err.get('message') or '')[:500]}\n"
        )
    return outcome


# ---------------------------------------------------------------------------
# function tests (driver per case)
# ---------------------------------------------------------------------------


def _run_function(
    spec: dict[str, Any],
    test: dict[str, Any],
    timeout: float,
    max_output: int,
) -> dict[str, Any]:
    target = str(test.get("target_function") or "")
    if not _valid_target(target):
        return {"error": "bad_target_function", "cases": []}
    files = _source_files_abs(spec)
    if not files:
        return {"error": "function_not_found", "cases": []}
    cases_out = []
    for case_index, case in enumerate(test.get("cases") or []):
        arg_sources = _arg_sources(case)
        nonce = secrets.token_hex(16)
        stdin_bytes = _stdin_capped(
            _driver_payload(
                {
                    "mode": "function",
                    "files": files,
                    "pred": target,
                    "args": arg_sources,
                },
                nonce,
            )
        )
        if stdin_bytes is None:
            outcome = {
                "exit_code": 0,
                "stdout": "",
                "stderr": "",
                "timed_out": False,
                "output_exceeded": False,
                "spawn_error": None,
                "truncated": False,
            }
            worker = {
                "ok": False,
                "error": {"type": "BadLiteral", "message": "arguments too large"},
            }
        else:
            outcome = _run(
                _driver_cmd(),
                stdin=stdin_bytes,
                cwd=Path(spec["src_dir"]),
                env=_worker_env(spec),
                timeout=timeout,
                max_output=max_output,
                marker_prefix=RESULT_MARKER + nonce + " ",
            )
            worker = _extract_worker(outcome, nonce)
        _trace_function(target, arg_sources, case_index, outcome, worker)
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
    return {"cases": cases_out, "target_function": target}


# ---------------------------------------------------------------------------
# tracing (mirrors c_harness/java_harness)
# ---------------------------------------------------------------------------


def _trace_unit(test_id: str, outcome: dict[str, Any]) -> None:
    body = [f"exit: {_h._outcome_status(outcome)}"]
    body.extend(_h._output_excerpts(outcome))
    cases = outcome.get("cases") or []
    if cases:
        body.append(f"cases: {len(cases)}")
        for c in cases[:20]:
            body.append(f"  {c.get('name')}: {c.get('status')}")
    _h._trace_block(f"unit test {test_id} (prolog/plunit)", body)


def _trace_cli(entrypoint: str, case: dict[str, Any], index: int, outcome: dict[str, Any]) -> None:
    body = [
        f"cmd: swipl -q -s {entrypoint} {' '.join(str(a) for a in case.get('args') or [])}",
        f"exit: {_h._outcome_status(outcome)}",
    ]
    body.extend(_h._output_excerpts(outcome))
    _h._trace_block(f"cli test case {index}", body)


def _trace_function(
    target: str,
    arg_sources: list[str],
    index: int,
    outcome: dict[str, Any],
    worker: dict[str, Any],
) -> None:
    body = [
        f"call: {target}({', '.join(arg_sources)})",
        f"exit: {_h._outcome_status(outcome)}",
    ]
    if worker.get("ok"):
        result = (worker.get("result") or {}).get("v")
        body.append(f"returned: {str(result)[:500]}")
    else:
        err = worker.get("error") or {}
        body.append(f"raised: {err.get('type')}: {str(err.get('message'))[:300]}")
    body.extend(_h._output_excerpts(outcome))
    _h._trace_block(f"function test case {index}", body)


# ---------------------------------------------------------------------------
# main entry
# ---------------------------------------------------------------------------


def _freeze_requirements(spec: dict[str, Any]) -> str:
    """Prolog projects have no resolvable dependencies — the frozen set
    is empty (same as C/C++)."""
    del spec
    return ""


def run(spec_path: str) -> dict[str, Any]:
    spec = _h._load_spec(spec_path)
    spec["language"] = "prolog"
    max_output = int(spec.get("max_output_bytes") or DEFAULT_MAX_OUTPUT)
    tests = spec.get("tests") or []
    resolved_requirements = _freeze_requirements(spec)

    results: list[dict[str, Any]] = []
    jt_root = Path(spec["work_dir"]) / "jt"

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
                base.update(_run_cli(spec, test, timeout, max_output))
            elif kind == "function":
                base.update(_run_function(spec, test, timeout, max_output))
            else:
                base.update({"error": "unknown_test_kind", "cases": []})
        except Exception as exc:  # harness bug must not kill the batch
            base.update({"error": f"harness_error:{type(exc).__name__}"})
            base["cases"] = []
        results.append(base)

        # Reclaim per-test scratch so ``/work/jt`` cannot fill up.
        if kind == "unit_test":
            shutil.rmtree(
                jt_root / f"ut-{_h._sanitize_test_id(test_id or 'ut')}",
                ignore_errors=True,
            )

    shutil.rmtree(jt_root, ignore_errors=True)

    return {
        "ok": True,
        "resolved_requirements": resolved_requirements,
        "tests": results,
    }


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write("usage: prolog_harness.py <spec.json>\n")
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
