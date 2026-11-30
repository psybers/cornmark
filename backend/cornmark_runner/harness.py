"""In-sandbox test harness for CPython submissions (runs inside the
gVisor container only).

This module is the Python-language harness: the ``python`` runtime's
``exec_argv`` invokes it. Other languages ship their own harness entry
point through the same contract; everything language-specific here
(venv discovery, pytest unit tests, AST function/entrypoint lookup,
``pip freeze``) belongs to the Python adapter, not the runner service.

Invoked as::

    python /opt/cornmark/cornmark_runner/harness.py SPEC_JSON_PATH
    python -m cornmark_runner.harness --worker   # stdin: worker spec JSON

The harness reads the (pre-sanitized) spec, deletes it immediately so
student code never sees it on disk, then executes each test in a bounded
subprocess with wall-clock timeout and process-group kill (descendants
included). It captures bounded stdout/stderr and returns raw outcomes —
comparison, literal decoding, and matcher evaluation all happen in the
runner *service*, outside the sandbox.

What the sandbox never receives: expected outputs, matcher expressions,
or resolved package metadata. Function/CLI case *arguments* are passed
to workers over stdin pipes, never written to disk.

The final result document is the only stdout write; diagnostics go to
stderr. A compromised student process can at worst corrupt its own
test's reported outcome — it cannot reach other tests, the evaluator,
or the control plane (no network, read-only mounts, cgroup limits,
wall-clock container kill as backstop).
"""

import ast
import asyncio
import builtins
import importlib.util
import inspect
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

from cornmark_runner import literals

RESULT_MARKER = "__CORNMARK_RESULT__ "
DEFAULT_MAX_OUTPUT = 65536
# Trace lines go to the harness's own stderr (never stdout — that stream
# carries only the final result document). They land in the execution
# container's stderr, which the runner service captures into the
# staff-only sandbox debug record. Per-excerpt and per-line bounds keep
# a verbose student program from flooding the bounded log tail.
TRACE_EXCERPT_CHARS = 1500
TRACE_LINE_CHARS = 500
TRACE_BLOCK_CHARS = 6000
# Must exceed the largest sanitized spec the service can emit; the run
# contract caps the request body at 24 MiB and the spec is a strict
# subset of it (expected outputs/matchers stripped).
MAX_SPEC_BYTES = 32 * 1024 * 1024
_POLL_SECONDS = 0.05
_KILL_GRACE_SECONDS = 0.2
_STDIN_CHUNK = 4096


class HarnessError(Exception):
    """Harness-level failure (reported as infrastructure, not a test fail)."""


def _load_spec(path: str) -> dict[str, Any]:
    spec_path = Path(path)
    try:
        raw = spec_path.read_bytes()
    except OSError as exc:
        raise HarnessError(f"cannot read spec: {exc}") from exc
    # Remove the spec before any student code can run: arguments for
    # hidden cases must not remain on the sandbox filesystem.
    with suppress(OSError):
        spec_path.unlink()
    if len(raw) > MAX_SPEC_BYTES:
        raise HarnessError("spec is too large.")
    try:
        spec = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HarnessError(f"spec is not valid JSON: {exc}") from exc
    if not isinstance(spec, dict):
        raise HarnessError("spec must be a JSON object.")
    return spec


def _python_for(spec: dict[str, Any]) -> str:
    interpreter = spec.get("interpreter")
    if isinstance(interpreter, str) and interpreter:
        return interpreter
    return sys.executable


def _has_main_guard(tree: ast.AST) -> bool:
    """True when the module contains ``if __name__ == '__main__':``."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        test = node.test
        if not isinstance(test, ast.Compare):
            continue
        left = test.left
        comparators = test.comparators
        if (
            isinstance(left, ast.Name)
            and left.id == "__name__"
            and len(comparators) == 1
            and isinstance(comparators[0], ast.Constant)
            and comparators[0].value == "__main__"
        ):
            return True
        # __name__ == "__main__" may also appear reversed.
        if (
            comparators
            and isinstance(comparators[0], ast.Name)
            and comparators[0].id == "__name__"
            and isinstance(left, ast.Constant)
            and left.value == "__main__"
        ):
            return True
    return False


def _iter_python_files(src_dir: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(src_dir.rglob("*.py")):
        if path.is_file():
            files.append(path)
    return files


def _find_function_defs(path: Path, name: str) -> bool:
    """AST-only check: does this file define ``name`` at module level?"""
    try:
        tree = ast.parse(path.read_bytes(), filename=str(path))
    except (SyntaxError, ValueError, UnicodeDecodeError, OSError):
        return False
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return True
    return False


def _discover_function(src_dir: Path, name: str) -> tuple[str | None, str | None]:
    """Locate the file defining ``name``; returns (relpath, error)."""
    candidates: list[tuple[Path, bool]] = []
    for path in _iter_python_files(src_dir):
        if not _find_function_defs(path, name):
            continue
        try:
            tree = ast.parse(path.read_bytes(), filename=str(path))
        except (SyntaxError, ValueError, UnicodeDecodeError, OSError):
            guard = False
        else:
            guard = _has_main_guard(tree)
        candidates.append((path, guard))
    if not candidates:
        return None, "function_not_found"
    if len(candidates) == 1:
        return str(candidates[0][0].relative_to(src_dir)), None
    guarded = [p for p, g in candidates if g]
    if len(guarded) == 1:
        return str(guarded[0].relative_to(src_dir)), None
    if not guarded:
        return None, "ambiguous_function"
    return None, "ambiguous_function"


def _discover_entrypoint(src_dir: Path) -> tuple[str | None, str | None]:
    """Find the sole ``__main__``-guarded file for CLI tests."""
    guarded: list[Path] = []
    for path in _iter_python_files(src_dir):
        try:
            tree = ast.parse(path.read_bytes(), filename=str(path))
        except (SyntaxError, ValueError, UnicodeDecodeError, OSError):
            continue
        if _has_main_guard(tree):
            guarded.append(path)
    if len(guarded) == 1:
        return str(guarded[0].relative_to(src_dir)), None
    if not guarded:
        return None, "entrypoint_not_found"
    return None, "ambiguous_entrypoint"


def _run_limited(
    cmd: list[str],
    *,
    stdin_bytes: bytes | None,
    cwd: Path,
    env: dict[str, str],
    timeout: float,
    max_output: int,
    marker_prefix: str | None = None,
) -> dict[str, Any]:
    """Run ``cmd`` with stdin payload, wall-clock timeout, output caps.

    stdout/stderr go to temp files so output larger than a pipe buffer
    cannot deadlock the child; sizes are polled and the process group is
    killed (SIGKILL, descendants included) on timeout or output flood.
    After the child exits its process group is killed again to reap any
    detached descendants before results are read.

    ``marker_prefix`` optionally names a line prefix (e.g. a nonce-tagged
    result marker); the payload of the LAST matching line in the full
    captured stdout — not just the retained tail — is returned as
    ``marker``. Descendant processes can keep writing to the inherited
    stdout after the worker exits, which can push the real marker out of
    the ``max_output`` tail window; scanning the full buffer keeps result
    extraction immune to that flood.
    """
    result: dict[str, Any] = {
        "exit_code": None,
        "stdout": "",
        "stderr": "",
        "timed_out": False,
        "output_exceeded": False,
        "spawn_error": None,
        "truncated": False,
        "marker": None,
    }
    with tempfile.TemporaryFile() as out_f, tempfile.TemporaryFile() as err_f:
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE if stdin_bytes is not None else subprocess.DEVNULL,
                stdout=out_f,
                stderr=err_f,
                cwd=str(cwd),
                env=env,
                start_new_session=True,
            )
        except OSError as exc:
            result["spawn_error"] = f"{type(exc).__name__}: {exc}"
            return result
        stdin_stream = proc.stdin
        stdin_pending = stdin_bytes is not None and stdin_stream is not None
        if stdin_pending and stdin_stream is not None:
            # Non-blocking so a child that never reads stdin cannot
            # deadlock us before the wall-clock/output checks run.
            os.set_blocking(stdin_stream.fileno(), False)
        stdin_view = memoryview(stdin_bytes) if stdin_bytes is not None else None
        stdin_off = 0
        try:
            deadline = time.monotonic() + timeout
            killed = False
            while proc.poll() is None:
                now = time.monotonic()
                if stdin_pending and stdin_stream is not None and stdin_view is not None:
                    if stdin_off >= len(stdin_view):
                        with suppress(OSError):
                            stdin_stream.close()
                        stdin_pending = False
                    else:
                        try:
                            written = os.write(
                                stdin_stream.fileno(),
                                stdin_view[stdin_off : stdin_off + _STDIN_CHUNK],
                            )
                            stdin_off += written
                        except OSError:
                            pass
                out_size = os.fstat(out_f.fileno()).st_size
                err_size = os.fstat(err_f.fileno()).st_size
                if out_size > max_output or err_size > max_output:
                    result["output_exceeded"] = True
                    _kill_group(proc.pid)
                    killed = True
                    break
                if now >= deadline:
                    result["timed_out"] = True
                    _kill_group(proc.pid)
                    killed = True
                    break
                time.sleep(_POLL_SECONDS)
            try:
                proc.wait(timeout=_KILL_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                _kill_group(proc.pid)
                proc.wait()
            # Reap any descendant that escaped the direct kill (e.g.
            # double-forked) while it still shares our process group.
            _kill_group(proc.pid)
            result["exit_code"] = proc.returncode
            if killed and result["timed_out"]:
                pass
            elif killed:
                result["exit_code"] = -9
        finally:
            if proc.poll() is None:
                _kill_group(proc.pid)
                proc.wait()
            if stdin_stream is not None:
                with suppress(OSError):
                    stdin_stream.close()
        out_bytes = _read_all_pread(out_f.fileno())
        err_bytes = _read_all_pread(err_f.fileno())
    result["stdout"] = _tail_text(out_bytes, max_output)
    result["stderr"] = _tail_text(err_bytes, max_output)
    if len(out_bytes) > max_output or len(err_bytes) > max_output:
        result["truncated"] = True
    if marker_prefix is not None:
        result["marker"] = _last_marker_payload(out_bytes, marker_prefix)
    return result


def _read_all_pread(fd: int) -> bytes:
    """Read a whole capture file without moving its shared offset.

    stdout/stderr are inherited file descriptions: a descendant that
    escapes the process-group kill keeps writing through the same offset.
    A seek+read would move that offset and let the next descendant
    ``write()`` land mid-file, overwriting already-captured bytes —
    including the nonce-tagged result marker. ``pread`` reads at an
    explicit offset and leaves the writers' position untouched.
    """
    size = os.fstat(fd).st_size
    chunks: list[bytes] = []
    offset = 0
    while offset < size:
        chunk = os.pread(fd, min(1 << 20, size - offset), offset)
        if not chunk:
            break
        chunks.append(chunk)
        offset += len(chunk)
    return b"".join(chunks)


def _last_marker_payload(data: bytes, prefix: str) -> str | None:
    """Payload of the last line in ``data`` starting with ``prefix``.

    Searches the full buffer (which ``_run_limited`` already holds in
    memory) rather than the retained tail so post-exit descendant spam
    cannot evict the real marker. Walks backwards so floods of forged
    marker lines stay cheap.
    """
    needle = prefix.encode("utf-8")
    pos = len(data)
    while True:
        i = data.rfind(needle, 0, pos)
        if i < 0:
            return None
        # The prefix must begin a line: start of buffer or right after \n.
        if i == 0 or data[i - 1 : i] == b"\n":
            end = data.find(b"\n", i + len(needle))
            line = data[i:] if end < 0 else data[i:end]
            return line[len(needle) :].decode("utf-8", errors="replace")
        pos = i


def _kill_group(pid: int) -> None:
    with suppress(ProcessLookupError, PermissionError, OSError):
        os.killpg(pid, signal.SIGKILL)


def _tail_text(data: bytes, limit: int) -> str:
    text = data.decode("utf-8", errors="replace")
    if len(text) > limit:
        return "…" + text[-limit:]
    return text


def _worker_env(spec: dict[str, Any]) -> dict[str, str]:
    env = dict(os.environ)
    # The submission directory is deliberately NOT placed on PYTHONPATH:
    # a student-shipped ``sitecustomize.py``/``usercustomize.py`` at the
    # project root would otherwise execute at interpreter startup in
    # every sandboxed subprocess (workers, pytest, CLI, pip freeze) —
    # before the harness reads its spec — letting student code plant
    # persistent state (e.g. ``/work/jt/conftest.py``) that forges later
    # test outcomes. Workers insert ``src`` into ``sys.path`` themselves
    # after startup; pytest does the same via the ``-c`` shim in
    # ``_run_unit_test``; CLI entrypoints get their directory from the
    # script path. Only the image's own trusted ``PYTHONPATH``
    # (``/opt/cornmark``, which provides ``cornmark_runner``) is preserved
    # so student modules can never shadow the harness.
    pylibs = os.path.join(spec["work_dir"], "pylibs")
    extra = [pylibs] if os.path.isdir(pylibs) else []
    # Drop empty PYTHONPATH elements: an empty entry resolves to the
    # process cwd (the submission dir for workers), which would put
    # student ``sitecustomize.py`` back on the startup import path.
    existing = [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
    env["PYTHONPATH"] = os.pathsep.join(existing + extra)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _worker_spec_payload(
    spec: dict[str, Any], relpath: str, function: str, args: list[str], nonce: str
) -> bytes:
    return json.dumps(
        {
            "src_dir": spec["src_dir"],
            "work_dir": spec["work_dir"],
            "file": relpath,
            "function": function,
            "arguments": args,
            # Per-case nonce the worker echoes in its result marker so
            # student code or student-spawned processes cannot forge a
            # result by printing ``__CORNMARK_RESULT__`` lines — they
            # never learn the nonce (same protocol as the C/C++
            # workers). Residual: student code shares the worker's
            # interpreter and could recover the nonce via frame
            # introspection or ``sys.stdout`` patching — the same
            # class of in-process tampering the compiled workers
            # accept — so this raises the forgery bar rather than
            # making it impossible.
            "nonce": nonce,
        }
    ).encode("utf-8")


def run_function_case(
    spec: dict[str, Any],
    *,
    relpath: str,
    function: str,
    arg_sources: list[str],
    timeout: float,
    max_output: int,
) -> dict[str, Any]:
    """Invoke the worker subprocess for one function-test case."""
    worker_cmd = [
        _python_for(spec),
        "-m",
        "cornmark_runner.harness",
        "--worker",
    ]
    nonce = secrets.token_hex(16)
    outcome = _run_limited(
        worker_cmd,
        stdin_bytes=_worker_spec_payload(spec, relpath, function, arg_sources, nonce),
        cwd=Path(spec["src_dir"]),
        env=_worker_env(spec),
        timeout=timeout,
        max_output=max_output,
        marker_prefix=RESULT_MARKER + nonce + " ",
    )
    marker = outcome.get("marker")
    parsed = (
        _parse_worker_payload(marker)
        if marker is not None
        else _extract_worker_result_nonce(outcome["stdout"], nonce)
    )
    outcome["worker"] = parsed
    return outcome


def _extract_worker_result_nonce(stdout: str, nonce: str) -> dict[str, Any]:
    """Parse the last marker line carrying ``nonce``.

    Workers (C/C++, CPython, Java) tag every result marker with a
    per-case nonce delivered over the stdin protocol, so student code
    or student-spawned processes cannot forge a result by printing
    ``__CORNMARK_RESULT__`` lines to the inherited stdout — they never
    learn the nonce.
    """
    prefix = RESULT_MARKER + nonce + " "
    marker = None
    for line in stdout.splitlines():
        if line.startswith(prefix):
            marker = line[len(prefix) :]
    return _parse_worker_payload(marker)


def _parse_worker_payload(marker: str | None) -> dict[str, Any]:
    if marker is None:
        return {"ok": False, "error": {"type": "ProtocolError", "message": "no result marker"}}
    try:
        payload = json.loads(marker)
    except json.JSONDecodeError:
        return {"ok": False, "error": {"type": "ProtocolError", "message": "bad result JSON"}}
    if not isinstance(payload, dict):
        return {"ok": False, "error": {"type": "ProtocolError"}}
    return payload


def _worker_main() -> int:
    """Worker entry: read spec on stdin, call the function, emit result."""
    raw = sys.stdin.buffer.read(MAX_SPEC_BYTES + 1)
    if len(raw) > MAX_SPEC_BYTES:
        _emit_worker_error("SpecTooLarge", "worker spec too large")
        return 2
    try:
        spec = json.loads(raw)
    except json.JSONDecodeError:
        _emit_worker_error("BadSpec", "worker spec is not valid JSON")
        return 2
    # Result markers are nonce-tagged (see _worker_spec_payload): only a
    # line carrying this case's nonce is a real result.
    nonce = spec.get("nonce")
    marker_prefix = (
        RESULT_MARKER + nonce + " " if isinstance(nonce, str) and nonce else RESULT_MARKER
    )
    src_dir = Path(spec["src_dir"])
    relpath = spec["file"]
    function_name = spec["function"]
    arg_sources = spec["arguments"]

    def fail(exc_type: str, message: str) -> int:
        _emit_worker_error(exc_type, message, marker_prefix)
        return 2

    target = src_dir / relpath
    if not target.is_file() or not str(target.resolve()).startswith(str(src_dir.resolve())):
        return fail("FileNotFound", f"student file {relpath!r} not found")
    sys.path.insert(0, str(src_dir))
    module_name = "cornmark_student_" + Path(relpath).stem.replace("-", "_")
    try:
        module_spec = importlib.util.spec_from_file_location(module_name, target)
        if module_spec is None or module_spec.loader is None:
            return fail("ImportError", "cannot load student module")
        module = importlib.util.module_from_spec(module_spec)
        sys.modules[module_name] = module
        module_spec.loader.exec_module(module)
    except BaseException as exc:  # student import-time failure is data
        return fail(type(exc).__name__, str(exc)[:2000])
    func = getattr(module, function_name, None)
    if func is None or not callable(func):
        return fail("MissingFunction", f"{function_name!r} not found in {relpath}")
    try:
        args = [literals.literal_eval_source(src, where="argument") for src in arg_sources]
    except literals.LiteralError as exc:
        return fail("BadLiteral", str(exc))
    try:
        result = func(*args)
        if inspect.isawaitable(result):
            result = asyncio.run(_resolve_awaitable(result))
    except BaseException as exc:
        return fail(type(exc).__name__, str(exc)[:2000])
    try:
        encoded = literals.encode_result(result)
    except literals.LiteralError as exc:
        return fail("UnsupportedResult", str(exc))
    sys.stdout.write(marker_prefix + json.dumps({"ok": True, "result": encoded}) + "\n")
    sys.stdout.flush()
    return 0


async def _resolve_awaitable(awaitable: Any) -> Any:
    """Adapt an arbitrary awaitable to a coroutine ``asyncio.run`` accepts."""
    return await awaitable


def _emit_worker_error(exc_type: str, message: str, prefix: str = RESULT_MARKER) -> None:
    payload = {"ok": False, "error": {"type": exc_type, "message": message[:2000]}}
    sys.stdout.write(prefix + json.dumps(payload) + "\n")
    sys.stdout.flush()


# pytest ``-rA`` summary outcome tokens → harness case statuses. XPASS
# counts as a pass, XFAIL/SKIPPED as skipped (reported, not run).
_PYTEST_CASE_STATUS = {
    "PASSED": "passed",
    "XPASS": "passed",
    "FAILED": "failed",
    "ERROR": "error",
    "SKIPPED": "skipped",
    "XFAIL": "skipped",
}
_MAX_UNIT_CASES = 1000
_SUMMARY_MARKER = "short test summary info"
_SUMMARY_LINE = re.compile(r"^([A-Z]+)\s+(\S.*?)\s*$")


def _pytest_case_name(location: str) -> str:
    """``../jt/2.py::TestFoo::test_bar`` → ``TestFoo::test_bar``;
    skip locations ``../jt/2.py:14: reason`` → ``2.py:14``.
    """
    if "::" in location:
        return location.split("::", 1)[1]
    return location.split(": ", 1)[0].rsplit("/", 1)[-1]


def _pytest_summary_cases(stdout: str) -> list[dict[str, str]]:
    """Parse pytest's ``-rA`` "short test summary info" into per-case
    ``{name, status}`` entries. The section is the last thing pytest
    prints, so it survives the tail-bounded stdout capture; anything
    unparseable is skipped rather than failing the test.
    """
    marker_at = stdout.rfind(_SUMMARY_MARKER)
    if marker_at < 0:
        return []
    cases: list[dict[str, str]] = []
    for line in stdout[marker_at:].splitlines()[1:]:
        match = _SUMMARY_LINE.match(line.strip())
        if not match:
            continue
        outcome, location = match.groups()
        status = _PYTEST_CASE_STATUS.get(outcome)
        if status is None:
            continue
        # ``location`` may carry a `` - reason`` suffix and, for skips,
        # a ``[n]`` count prefix — neither is part of the case name.
        location = location.partition(" - ")[0].strip()
        location = re.sub(r"^\[\d+\]\s+", "", location)
        name = _pytest_case_name(location)
        cases.append({"name": name[:200], "status": status})
        if len(cases) >= _MAX_UNIT_CASES:
            break
    return cases


def _sanitize_test_id(test_id: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in test_id)[:80] or "test"


def _bound_names(tree: ast.AST) -> set[str]:
    """Names bound anywhere in the test module (deliberately
    over-approximate across scopes: a name treated as bound is never
    auto-injected, so the worst case is today's plain ``NameError``).
    """
    bound: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bound.add(node.id)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                bound.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                bound.add(alias.asname or alias.name)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bound.update(node.names)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            bound.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            bound.add(node.rest)
    return bound


def _undefined_call_names(source: str) -> set[str]:
    """Bare-name call targets in ``source`` that nothing in the module
    defines or imports — candidates for auto-binding to student files.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return set()
    bound = _bound_names(tree)
    calls: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            calls.add(node.func.id)
    return calls - bound - set(dir(builtins))


def _unit_test_bindings(src_dir: Path, source: str) -> dict[str, list[str]]:
    """``relpath -> [names]`` for undefined call targets that resolve to
    exactly one student file via the same discovery function tests use.
    Names with zero or ambiguous matches are left undefined so the test
    fails with a plain ``NameError`` exactly as before.
    """
    out: dict[str, list[str]] = {}
    for name in sorted(_undefined_call_names(source)):
        relpath, _err = _discover_function(src_dir, name)
        if relpath:
            out.setdefault(relpath, []).append(name)
    return out


def _unit_test_binding_preamble(src_dir: Path, bindings: dict[str, list[str]]) -> str:
    """Module-level loader that binds discovered student functions into
    the generated pytest file's globals (each name keeps its own name,
    so ``assert add(1, 2) == 3`` just works).
    """
    lines = ["import importlib.util as _cornmark_ilu"]
    for index, (relpath, names) in enumerate(sorted(bindings.items())):
        module_name = "cornmark_student_" + Path(relpath).stem.replace("-", "_")
        target = src_dir / relpath
        lines.append(
            f"_cornmark_spec_{index} = _cornmark_ilu.spec_from_file_location("
            f"{module_name!r}, {str(target)!r})"
        )
        lines.append(
            f"_cornmark_mod_{index} = _cornmark_ilu.module_from_spec(_cornmark_spec_{index})"
        )
        lines.append(f"_cornmark_spec_{index}.loader.exec_module(_cornmark_mod_{index})")
        for name in names:
            lines.append(f"{name} = _cornmark_mod_{index}.{name}")
            # A bound name like ``test``/``test_foo`` would otherwise be
            # collected by pytest as a test function itself (fixtures
            # 'a'/'b' not found). ``__test__ = False`` keeps it callable
            # but uncollectable; instructor-defined test_* functions in
            # the generated file are unaffected.
            lines.append(f"{name}.__test__ = False")
    return "\n".join(lines) + "\n\n"


def _run_unit_test(
    spec: dict[str, Any], test: dict[str, Any], timeout: float, max_output: int
) -> dict[str, Any]:
    src_dir = Path(spec["src_dir"])
    jt_dir = Path(spec["work_dir"]) / "jt"
    jt_dir.mkdir(parents=True, exist_ok=True)
    jt_path = jt_dir / f"{_sanitize_test_id(test['id'])}.py"
    source = test.get("source") or ""
    # Auto-bind bare-name call targets the test never defines/imports to
    # the student file that uniquely defines them (same discovery as
    # function tests). Undiscovered names stay undefined → NameError.
    bindings = _unit_test_bindings(src_dir, source)
    preamble = _unit_test_binding_preamble(src_dir, bindings) if bindings else ""
    jt_path.write_text(preamble + source, encoding="utf-8")
    # Run pytest through a ``-c`` shim that puts the submission directory
    # on ``sys.path`` only AFTER interpreter startup. ``python -m pytest``
    # with the src dir on PYTHONPATH would let a student ``sitecustomize``
    # run before pytest — and a planted ``conftest.py`` in the shared
    # ``jt`` tmpfs could then forge every later unit-test result.
    shim = (
        "import sys; sys.path.insert(0, "
        + repr(str(src_dir))
        + "); import pytest; raise SystemExit(pytest.main(sys.argv[1:]))"
    )
    try:
        cmd = [
            _python_for(spec),
            "-c",
            shim,
            str(jt_path),
            "-p",
            "no:cacheprovider",
            "-q",
            "--tb=short",
            # ``-rA`` makes pytest print every collected case's outcome
            # in the trailing summary — parsed into ``cases`` below for
            # per-case status and proportional scoring.
            "-rA",
            "-o",
            "addopts=",
        ]
        outcome = _run_limited(
            cmd,
            stdin_bytes=None,
            cwd=src_dir,
            env=_worker_env(spec),
            timeout=timeout,
            max_output=max_output,
        )
        outcome["cases"] = _pytest_summary_cases(outcome["stdout"])
        # Kept on the outcome for the staff trace only; ``run`` copies
        # explicit keys into the result document, so this never leaks.
        outcome["jt_source"] = preamble + source
        if bindings:
            outcome["bound"] = sorted(n for names in bindings.values() for n in names)
        return outcome
    finally:
        with suppress(OSError):
            jt_path.unlink()


def _freeze_requirements(spec: dict[str, Any]) -> str | None:
    # With a prebuilt environment image and no student venv there is no
    # ``interpreter``; freeze via the image's own interpreter so the
    # recorded resolved set still covers the preinstalled packages.
    interpreter = spec.get("interpreter")
    python = interpreter if isinstance(interpreter, str) and interpreter else sys.executable
    outcome = _run_limited(
        [python, "-m", "pip", "freeze"],
        stdin_bytes=None,
        cwd=Path(spec["work_dir"]),
        env=_worker_env(spec),
        timeout=60,
        max_output=262144,
    )
    if outcome["spawn_error"] or outcome["timed_out"] or outcome["exit_code"] != 0:
        return None
    text = outcome["stdout"].strip()
    return text or ""


# --- invocation tracing (staff debug records) -------------------------
#
# Every test/case emits a bounded ``[trace]`` block to stderr describing
# exactly what was invoked and what came back: the call/command line,
# the return value or raised error, and excerpts of the student
# program's own stdout/stderr. The service never sees these on stdout,
# so they cannot corrupt the result document; they only enrich the
# debug record's container logs.


def _clip(text: str, limit: int) -> str:
    text = text.strip("\n")
    if len(text) <= limit:
        return text
    return "…" + text[-limit:]


def _trace_block(header: str, body: list[str]) -> None:
    """Write one bounded trace block; total output is capped per block."""
    lines = [f"[trace] {_clip(header, TRACE_LINE_CHARS)}"]
    used = len(lines[0])
    for line in body:
        clipped = _clip(line, TRACE_LINE_CHARS)
        if used + len(clipped) + 16 > TRACE_BLOCK_CHARS:
            lines.append("[trace]   … (trace truncated)")
            break
        lines.append(f"[trace]   {clipped}")
        used += len(clipped) + 16
    sys.stderr.write("\n".join(lines) + "\n")
    sys.stderr.flush()


def _outcome_status(outcome: dict[str, Any]) -> str:
    if outcome.get("spawn_error"):
        return f"spawn error: {outcome['spawn_error']}"
    if outcome.get("timed_out"):
        return "timed out"
    if outcome.get("output_exceeded"):
        return "output limit exceeded"
    code = outcome.get("exit_code")
    return f"exit {code}" if code is not None else "no exit code"


def _output_excerpts(outcome: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for stream in ("stdout", "stderr"):
        text = str(outcome.get(stream) or "")
        if not text.strip():
            continue
        # Worker stdout interleaves the result-marker protocol line with
        # student prints; the marker is harness plumbing, not program
        # output, so keep it out of the staff-facing excerpt.
        text = "\n".join(line for line in text.splitlines() if not line.startswith(RESULT_MARKER))
        if text.strip():
            lines.append(f"{stream}:")
            lines.extend(_clip(text, TRACE_EXCERPT_CHARS).splitlines())
    return lines


def _trace_function_case(
    relpath: str,
    function: str,
    arg_sources: list[str],
    index: int,
    outcome: dict[str, Any],
    worker: dict[str, Any],
) -> None:
    args = ", ".join(_clip(src, 120) for src in arg_sources)
    header = f"function case {index}: {relpath}::{function}({args})"
    body = [_outcome_status(outcome)]
    if worker.get("ok"):
        body.append("returned " + _clip(_render_return(worker.get("result")), 400))
    elif worker:
        err = worker.get("error") or {}
        body.append(f"error {err.get('type', '?')}: {_clip(str(err.get('message', '')), 300)}")
    body.extend(_output_excerpts(outcome))
    _trace_block(header, body)


def _render_return(encoded: Any) -> str:
    """Human-readable rendering of a worker's encoded return value."""
    try:
        return repr(literals.decode_result(encoded))
    except Exception:
        return json.dumps(encoded, default=str)


def _trace_cli_case(
    entrypoint: str,
    case: dict[str, Any],
    index: int,
    outcome: dict[str, Any],
    language: str,
) -> None:
    argv = " ".join(str(a) for a in case.get("args") or [])
    stdin = case.get("stdin") or ""
    header = f"cli case {index}: {language} {entrypoint} {argv}".rstrip()
    body = [_outcome_status(outcome)]
    if stdin:
        body.append(f"stdin: {_clip(stdin, 300)}")
    body.extend(_output_excerpts(outcome))
    _trace_block(header, body)


def _trace_unit_test_sources(src_dir: Path, test_id: str) -> None:
    """Dump every student ``.py`` file before the pytest run so the debug
    record shows exactly what auto-binding discovery scanned. Emitted
    ahead of the invocation block: the runner keeps a bounded *tail* of
    container stderr, so earlier dumps are evicted before the pytest
    output that follows them.
    """
    for path in _iter_python_files(src_dir):
        rel = path.relative_to(src_dir)
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            content = f"<unreadable: {exc}>"
        _trace_block(f"unit_test {test_id} src {rel}", content.splitlines() or ["(empty)"])


def _trace_unit_test(test_id: str, outcome: dict[str, Any]) -> None:
    jt_name = f"{_sanitize_test_id(test_id)}.py"
    jt_source = outcome.get("jt_source")
    if isinstance(jt_source, str) and jt_source:
        _trace_block(f"unit_test {test_id} generated {jt_name}", jt_source.splitlines())
    header = f"unit_test {test_id}: pytest {jt_name} -q --tb=short -rA"
    body = [_outcome_status(outcome)]
    if outcome.get("bound"):
        body.append(f"auto-bound: {', '.join(outcome['bound'])}")
    body.extend(_output_excerpts(outcome))
    _trace_block(header, body)


def run(spec_path: str) -> dict[str, Any]:
    """Execute all tests in the spec; return the harness result document."""
    spec = _load_spec(spec_path)
    src_dir = Path(spec["src_dir"])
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
                _trace_unit_test_sources(src_dir, test_id)
                outcome = _run_unit_test(spec, test, timeout, max_output)
                _trace_unit_test(test_id, outcome)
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
                else:
                    if entrypoint_cache is None:
                        entrypoint_cache = _discover_entrypoint(src_dir)
                    entrypoint, entry_err = entrypoint_cache or (None, None)
                if entry_err or not entrypoint:
                    base.update({"error": entry_err or "entrypoint_not_found", "cases": []})
                    _trace_block(
                        f"cli test {test_id}: entrypoint discovery failed "
                        f"({entry_err or 'entrypoint_not_found'})",
                        [],
                    )
                elif not (src_dir / entrypoint).is_file():
                    base.update({"error": "entrypoint_not_found", "cases": []})
                    _trace_block(f"cli test {test_id}: entrypoint {entrypoint!r} not found", [])
                else:
                    cases_out = []
                    for case_index, case in enumerate(test.get("cases") or []):
                        cmd = [
                            _python_for(spec),
                            str(src_dir / entrypoint),
                            *[str(a) for a in case.get("args") or []],
                        ]
                        stdin_text = case.get("stdin") or ""
                        outcome = _run_limited(
                            cmd,
                            stdin_bytes=stdin_text.encode("utf-8"),
                            cwd=src_dir,
                            env=_worker_env(spec),
                            timeout=timeout,
                            max_output=max_output,
                        )
                        _trace_cli_case(
                            entrypoint,
                            case,
                            case_index,
                            outcome,
                            str(spec.get("language") or ""),
                        )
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
                    function_cache[target] = _discover_function(src_dir, target)
                relpath, disc_err = function_cache[target]
                if disc_err or not relpath:
                    base.update({"error": disc_err or "function_not_found", "cases": []})
                    _trace_block(
                        f"function test {test_id}: target {target!r} — "
                        f"{disc_err or 'function_not_found'}",
                        [],
                    )
                else:
                    cases_out = []
                    for case_index, case in enumerate(test.get("cases") or []):
                        # Sanitized specs carry bare literal-source strings;
                        # accept {"literal": ...} dicts too for robustness.
                        arg_sources = [
                            item.get("literal", "")
                            if isinstance(item, dict)
                            else item
                            if isinstance(item, str)
                            else ""
                            for item in case.get("arguments") or []
                        ]
                        outcome = run_function_case(
                            spec,
                            relpath=relpath,
                            function=target,
                            arg_sources=arg_sources,
                            timeout=timeout,
                            max_output=max_output,
                        )
                        worker = outcome.pop("worker", {})
                        _trace_function_case(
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
    if argv and argv[0] == "--worker":
        return _worker_main()
    if len(argv) != 1:
        sys.stderr.write("usage: harness.py SPEC_JSON_PATH | --worker\n")
        return 2
    try:
        result = run(argv[0])
    except Exception as exc:  # report, never traceback into student view
        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "tests": []}
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
