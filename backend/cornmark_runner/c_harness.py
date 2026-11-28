"""In-sandbox harness for C submissions (runs inside the gVisor container).

Mirrors :mod:`cornmark_runner.java_harness`: a trusted Python control
plane drives the GCC toolchain; student code only ever executes as
compiled ``gcc``/``g++`` binaries under the same isolation.

- ``unit_test`` — the submitted C++ (``.cc``) GoogleTest source is
  compiled with ``g++`` against every compile-stage object plus the
  baked ``libgtest.a``; per-case outcomes are read back from the
  ``GTEST_OUTPUT=xml:`` report. Project ``main`` functions never
  collide with the test ``main`` because the compile stage renames
  every ``main`` to a per-file unique symbol (see ``_main_symbol``).
- ``cli`` — the entrypoint is an archive-relative ``.c`` path
  containing ``main`` (explicit ``entrypoint`` or the sole discovered
  one); all objects are linked once per test together with a tiny
  trampoline object whose ``main`` forwards to the entrypoint's
  renamed symbol, then the binary runs once per case.
- ``function`` — a unique function *definition* is discovered by
  parsing ``.c``/``.h`` sources (C has no reflection), a ``worker.c``
  is generated with the recovered signature plus a stdin argument
  protocol and tagged-JSON result encoder, compiled with the defining
  translation unit ``#include``d (so ``static`` targets work), linked
  against the remaining objects, and run once per case. The call runs
  in a ``fork()``ed child so a student crash reports ``Crash`` (a
  student failure) rather than a missing-marker ``ProtocolError``
  (a config error).

Supported signature subset (ADR 0061): ``void``, ``_Bool``/``bool``,
the C integer types, ``float``/``double``, and ``char *``/``const
char *``. Anything else (structs, typedefs, arrays, function pointers,
``long double``, multiple pointers) yields the test-level
``unsupported_signature`` error.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import shutil
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cornmark_runner import harness as _h
from cornmark_runner import literals

DEFAULT_MAX_OUTPUT = _h.DEFAULT_MAX_OUTPUT
GCC = "gcc"
GXX = "g++"
C_STD = "gnu17"
# Baked GoogleTest layout produced by sandbox.c.Dockerfile.
GTEST_INCLUDE = "/opt/cornmark-c/gtest/include"
GTEST_LIBDIR = "/opt/cornmark-c/lib"
MAX_ARGS = 64
MAX_STDIN_PROTOCOL = 8 * 1024 * 1024
MAX_WORKER_STDIN_READ = MAX_STDIN_PROTOCOL + 4096
MAX_GTEST_XML_BYTES = 4 * 1024 * 1024
MAX_STRING_RESULT = 1024 * 1024


# ---------------------------------------------------------------------------
# C source scanning / signature recovery
# ---------------------------------------------------------------------------

_ATTR_RE = re.compile(r"__attribute__\s*\(.*?\)|__declspec\s*\(.*?\)", re.S)

# Tokens that may appear in a declaration prefix without affecting the
# type (storage class / qualifiers / compiler decorations).
_PREFIX_QUALIFIERS = {
    "const",
    "volatile",
    "static",
    "extern",
    "inline",
    "register",
    "_Noreturn",
    "__extension__",
    "__inline",
    "__inline__",
    "__const",
    "__const__",
    "__volatile__",
    "__signed__",
    "__typeof__",
}
_TYPE_KEYWORDS = {
    "void",
    "char",
    "short",
    "int",
    "long",
    "float",
    "double",
    "signed",
    "unsigned",
    "_Bool",
    "bool",
    "struct",
    "union",
    "enum",
}


# C++ raw string introducers: optional u8/u/U/L prefix + R"delim(.
# The delimiter is at most 16 chars and excludes whitespace, parens,
# and backslashes (d-char-sequence rules).
_RAW_STRING_RE = re.compile(r'(?:u8|u|U|L)?R"([^ \t\n()\\]{0,16})\(')


def _cpp_digit_separator(text: str, i: int, nxt: str) -> bool:
    """True when ``text[i] == "'"`` sits inside a C++ numeric literal.

    A pp-number may contain ``'`` between digits; the token before the
    apostrophe must be a numeric-looking run (starts with a digit,
    contains only identifier chars, ``.`` and ``_``) and the next char
    must continue it. Char-literal prefixes like ``L'a'`` fail because
    ``L`` does not start with a digit.
    """
    if not nxt.isalnum():
        return False
    j = i - 1
    while j >= 0 and (text[j].isalnum() or text[j] in "._"):
        j -= 1
    run = text[j + 1 : i]
    return bool(run) and run[0].isdigit()


def _strip_c(text: str, *, cpp: bool = False) -> str:
    """Blank out comments, string literals, and char literals.

    Keeps newlines and overall length so offsets still line up; the
    result is safe to regex over (no ``name(`` inside a string or
    comment can spoof a definition). With ``cpp=True`` the scanner
    additionally understands C++ digit separators (``1'000``) and raw
    strings (``R"delim(…)delim"``).
    """
    out = list(text)
    i, n = 0, len(text)
    state = "code"
    line_start = True  # only whitespace seen since the last newline
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state == "code":
            if c == "\n":
                line_start = True
                i += 1
                continue
            if line_start and c == "#":
                # Preprocessor directive: blank through end of line so
                # macro/type names can't pollute declaration prefixes.
                while i < n and text[i] != "\n":
                    out[i] = " "
                    i += 1
                continue
            if c in " \t\r":
                i += 1
                continue
            line_start = False
            if (
                cpp
                and c in "uULR"
                and not (i > 0 and (text[i - 1].isalnum() or text[i - 1] == "_"))
            ):
                m = _RAW_STRING_RE.match(text, i)
                if m is not None:
                    delim = m.group(1)
                    term = ")" + delim + '"'
                    end = text.find(term, m.end())
                    stop = n if end < 0 else end + len(term)
                    while i < stop:
                        if text[i] == "\n":
                            line_start = True
                        else:
                            out[i] = " "
                        i += 1
                    continue
            if c == "/" and nxt == "/":
                state = "line"
                out[i] = out[i + 1] = " "
                i += 2
                continue
            if c == "/" and nxt == "*":
                state = "block"
                out[i] = out[i + 1] = " "
                i += 2
                continue
            if c == '"':
                state = "string"
                out[i] = " "
                i += 1
                continue
            if c == "'":
                # C++ digit separators (1'000, 0xFF'FF) put an
                # apostrophe inside a numeric literal — not a char
                # literal. Detected by a numeric run immediately before
                # the quote (``L'a'``/``u8'a'`` prefixes stay literals).
                if cpp and _cpp_digit_separator(text, i, nxt):
                    i += 1
                    continue
                state = "char"
                out[i] = " "
                i += 1
                continue
            i += 1
            continue
        if state == "line":
            if c == "\n":
                state = "code"
                line_start = True
            else:
                out[i] = " "
            i += 1
            continue
        if state == "block":
            if c == "*" and nxt == "/":
                out[i] = out[i + 1] = " "
                i += 2
                state = "code"
                continue
            if c != "\n":
                out[i] = " "
            else:
                line_start = True
            i += 1
            continue
        # string / char literal: keep newlines (invalid in literals but
        # harmless), blank everything else until the closing quote.
        if c == "\\" and nxt:
            out[i] = out[i + 1] = " " if nxt != "\n" else "\n"
            if nxt == "\n":
                out[i] = " "
                line_start = True
            i += 2
            continue
        if (state == "string" and c == '"') or (state == "char" and c == "'"):
            out[i] = " "
            state = "code"
            i += 1
            continue
        out[i] = "\n" if c == "\n" else " "
        if c == "\n":
            line_start = True
        i += 1
    return "".join(out)


def _matching_paren(text: str, open_idx: int) -> int:
    """Index of the ``)`` matching ``text[open_idx] == '('``, or -1."""
    depth = 0
    for i in range(open_idx, len(text)):
        c = text[i]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
    return -1


def _function_definitions(text: str, name: str) -> list[tuple[str, str]]:
    """``(prefix, params_text)`` for each file-scope definition of ``name``.

    A definition is ``name ( ... ) {`` at brace depth 0 in comment- and
    literal-stripped source; prototypes (``;``), calls, and K&R-style
    definitions (untyped parameters) do not match.
    """
    stripped = _strip_c(text)
    out: list[tuple[str, str]] = []
    for m in re.finditer(rf"\b{re.escape(name)}\s*\(", stripped):
        open_idx = stripped.index("(", m.start())
        close_idx = _matching_paren(stripped, open_idx)
        if close_idx < 0:
            continue
        # Must sit at file scope (brace depth 0).
        depth = stripped.count("{", 0, m.start()) - stripped.count("}", 0, m.start())
        if depth != 0:
            continue
        j = close_idx + 1
        # Skip whitespace and trailing attributes/declarations like
        # ``__attribute__((...))`` before the body brace.
        for _ in range(4):
            while j < len(stripped) and stripped[j] in " \t\r\n":
                j += 1
            if stripped.startswith("__attribute__", j) or stripped.startswith("__declspec", j):
                paren = stripped.find("(", j)
                if paren < 0:
                    break
                j = _matching_paren(stripped, paren)
                if j < 0:
                    break
                j += 1
                continue
            break
        if j >= len(stripped) or stripped[j] != "{":
            continue
        # Declaration prefix: text since the previous ; { } boundary.
        boundary = max(
            stripped.rfind(";", 0, m.start()),
            stripped.rfind("{", 0, m.start()),
            stripped.rfind("}", 0, m.start()),
        )
        prefix = stripped[boundary + 1 : m.start()]
        params = stripped[open_idx + 1 : close_idx]
        out.append((prefix, params))
    return out


@dataclass(frozen=True)
class _CType:
    """A supported C type in the function-signature subset."""

    kind: str  # void | bool | int | float | double | string
    decl: str  # canonical declaration used in generated prototypes
    c_min: int | None = None
    c_max: int | None = None
    is_unsigned: bool = False


_VOID = _CType("void", "void")
_BOOL = _CType("bool", "_Bool")
_FLOAT = _CType("float", "float")
_DOUBLE = _CType("double", "double")
_STRING = _CType("string", "const char *")

# Keyed by *sorted specifier tuples* (multisets): ``long long`` must
# stay distinct from ``long`` — a frozenset would collapse the repeats.
_INT_TABLE: dict[tuple[str, ...], tuple[str, int, int, bool]] = {
    ("char",): ("char", -128, 127, False),
    ("char", "signed"): ("signed char", -128, 127, False),
    ("char", "unsigned"): ("unsigned char", 0, 255, True),
    ("short",): ("short", -32768, 32767, False),
    ("short", "signed"): ("short", -32768, 32767, False),
    ("short", "unsigned"): ("unsigned short", 0, 65535, True),
    ("int",): ("int", -(2**31), 2**31 - 1, False),
    ("signed",): ("int", -(2**31), 2**31 - 1, False),
    ("unsigned",): ("unsigned int", 0, 2**32 - 1, True),
    ("long",): ("long", -(2**63), 2**63 - 1, False),
    ("long", "signed"): ("long", -(2**63), 2**63 - 1, False),
    ("long", "unsigned"): ("unsigned long", 0, 2**64 - 1, True),
    ("long", "long"): ("long long", -(2**63), 2**63 - 1, False),
    ("long", "long", "signed"): ("long long", -(2**63), 2**63 - 1, False),
    ("long", "long", "unsigned"): ("unsigned long long", 0, 2**64 - 1, True),
}

_CHAR_BASES = {frozenset({"char"}), frozenset({"signed", "char"}), frozenset({"unsigned", "char"})}


def _resolve_base(specifiers: frozenset[str]) -> _CType | None:
    """Map a normalized specifier set to a supported base type."""
    spec = set(specifiers)
    # ``int`` is redundant alongside any other specifier (``long int``).
    if "int" in spec and len(spec) > 1:
        spec.discard("int")
    key = tuple(sorted(spec))
    if key == ("void",):
        return _VOID
    if key in (("_Bool",), ("bool",)):
        return _BOOL
    if key == ("float",):
        return _FLOAT
    if key == ("double",):
        return _DOUBLE
    hit = _INT_TABLE.get(key)
    if hit is not None:
        decl, lo, hi, uns = hit
        return _CType("int", decl, lo, hi, uns)
    return None


def _classify(specifiers: frozenset[str], stars: int) -> _CType | None:
    """Resolve (specifier set, pointer count) to a supported type."""
    base = _resolve_base(specifiers)
    if base is None:
        return None
    if stars == 0:
        return base
    # Only single pointers to char-family types are supported (strings).
    if stars == 1 and frozenset(specifiers) in _CHAR_BASES:
        return _STRING
    return None


_TOKEN_RE = re.compile(r"[A-Za-z_]\w*|\*+|\.\.\.")


def _decl_tokens(text: str) -> list[str]:
    """Ordered identifier / ``*`` / ``...`` tokens of a declaration."""
    return _TOKEN_RE.findall(text)


def _classify_return(prefix: str) -> _CType | None:
    """Classify a function's return type from its declaration prefix."""
    cleaned = _ATTR_RE.sub(" ", prefix)
    specifiers: set[str] = set()
    stars = 0
    for tok in _decl_tokens(cleaned):
        if set(tok) == {"*"}:
            stars += len(tok)
        elif tok in _PREFIX_QUALIFIERS:
            continue
        elif tok in _TYPE_KEYWORDS:
            specifiers.add(tok)
        else:
            # Typedef/macro/unknown identifier → unsupported signature.
            return None
    return _classify(frozenset(specifiers), stars)


def _split_params(params_text: str) -> list[str]:
    """Split a parameter list on top-level commas."""
    parts: list[str] = []
    depth = 0
    cur: list[str] = []
    for ch in params_text:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return [p.strip() for p in parts if p.strip()]


def _classify_param(param_text: str) -> _CType | None:
    """Classify one parameter; ``None`` when unsupported."""
    if "(" in param_text or ")" in param_text or "[" in param_text or "]" in param_text:
        return None  # function pointer / array params unsupported
    if "..." in param_text:
        return None
    specifiers: set[str] = set()
    stars = 0
    seen_name = False
    for tok in _decl_tokens(param_text):
        if tok == "...":
            return None
        if seen_name:
            continue
        if set(tok) == {"*"}:
            stars += len(tok)
        elif tok in _PREFIX_QUALIFIERS:
            continue
        elif tok in _TYPE_KEYWORDS:
            specifiers.add(tok)
        else:
            seen_name = True  # first non-keyword identifier = param name
    ctype = _classify(frozenset(specifiers), stars)
    if ctype is not None and ctype.kind == "void":
        return None  # void params handled at signature level
    return ctype


@dataclass(frozen=True)
class _Signature:
    name: str
    ret: _CType
    params: tuple[_CType, ...]
    source_rel: str  # archive-relative path of the defining file


def _iter_source_files(src_dir: Path, *, headers: bool) -> list[Path]:
    files: list[Path] = []
    for path in sorted(src_dir.rglob("*")):
        if not path.is_file():
            continue
        lower = path.name.lower()
        if lower.endswith(".c") or (headers and lower.endswith(".h")):
            files.append(path)
    return files


def _discover_function_c(spec: dict[str, Any], name: str) -> tuple[_Signature | None, str | None]:
    """Locate the unique definition of ``name``; returns (sig, error)."""
    src_dir = Path(spec["src_dir"])
    found: list[tuple[Path, str, str]] = []
    for path in _iter_source_files(src_dir, headers=True):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for prefix, params_text in _function_definitions(text, name):
            found.append((path, prefix, params_text))
    if not found:
        return None, "function_not_found"
    if len(found) > 1:
        return None, "ambiguous_function"
    path, prefix, params_text = found[0]
    ret = _classify_return(prefix)
    if ret is None:
        return None, "unsupported_signature"
    raw_params = _split_params(params_text)
    # ``(void)`` means no parameters.
    if len(raw_params) == 1 and raw_params[0] == "void":
        raw_params = []
    params: list[_CType] = []
    for raw in raw_params:
        ctype = _classify_param(raw)
        if ctype is None:
            return None, "unsupported_signature"
        params.append(ctype)
    if len(params) > MAX_ARGS:
        return None, "unsupported_signature"
    rel = path.relative_to(src_dir).as_posix()
    return _Signature(name=name, ret=ret, params=tuple(params), source_rel=rel), None


def _defines_main(text: str) -> bool:
    return bool(_function_definitions(text, "main"))


def _discover_entrypoint_c(spec: dict[str, Any]) -> tuple[str | None, str | None]:
    """Find the sole ``.c`` file defining ``main``; returns (rel, error)."""
    src_dir = Path(spec["src_dir"])
    mains: list[str] = []
    for path in _iter_source_files(src_dir, headers=False):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if _defines_main(text):
            mains.append(path.relative_to(src_dir).as_posix())
    if not mains:
        return None, "entrypoint_not_found"
    if len(mains) > 1:
        return None, "ambiguous_entrypoint"
    return mains[0], None


def _resolve_entrypoint_c(spec: dict[str, Any]) -> tuple[str | None, str | None]:
    """Explicit ``entrypoint`` (a .c path) or sole-main discovery."""
    explicit = spec.get("entrypoint")
    if explicit:
        ep = str(explicit)
        src_dir = Path(spec["src_dir"])
        candidate = (src_dir / ep).resolve()
        try:
            rel = candidate.relative_to(src_dir.resolve()).as_posix()
        except ValueError:
            return None, "entrypoint_not_found"
        if not ep.lower().endswith(".c") or "\x00" in ep or "\\" in ep or not candidate.is_file():
            return None, "entrypoint_not_found"
        try:
            text = candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None, "entrypoint_not_found"
        if not _defines_main(text):
            return None, "entrypoint_not_found"
        return rel, None
    return _discover_entrypoint_c(spec)


def _main_symbol(rel: str) -> str:
    """Per-file symbol the compile stage renames ``main`` to.

    ``languages/c.py`` compiles every ``.c`` with
    ``-Dmain=cornmark_program_main_<sha1(rel)[:16]>`` so student
    entrypoints coexist with harness ``main`` functions without any
    linker-specific duplicate-symbol flag. The hash input is the
    archive-relative path *with* extension (``sub/foo.c``); keep both
    sides in lockstep.
    """
    return "cornmark_program_main_" + hashlib.sha1(rel.encode("utf-8")).hexdigest()[:16]


def _objects(build_dir: Path) -> list[Path]:
    if not build_dir.is_dir():
        return []
    return sorted(p for p in build_dir.rglob("*.o") if p.is_file())


def _file_digest(path: Path) -> str | None:
    """SHA-256 of a linked test binary, or ``None`` if unreadable."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _tampered_outcome() -> dict[str, Any]:
    """Case outcome when a linked binary changed after it was built.

    ``/work/jt`` is writable by student code, so a previous case could
    replace a cached binary; refuse to execute it rather than run
    attacker-controlled code under the harness's authority.
    """
    return {
        "exit_code": 1,
        "stdout": "",
        "stderr": "[cornmark] test binary was modified after linking; refusing to run it",
        "timed_out": False,
        "output_exceeded": False,
        "spawn_error": None,
        "truncated": False,
    }


def _binary_intact(path: Path, digest: str | None) -> bool:
    return digest is not None and _file_digest(path) == digest


def _obj_for_source(build_dir: Path, rel: str) -> Path:
    # Mirrors the compile script's ``${rel%.*}.${rel##*.}.o`` mapping —
    # the extension stays in the object name so ``foo.c`` and ``foo.C``
    # cannot clobber each other's objects.
    stem, _, ext = rel.rpartition(".")
    return build_dir / f"{stem}.{ext}.o"


def _include_args(spec: dict[str, Any]) -> list[str]:
    """``-idirafter`` flags covering the source root and every source dir.

    Trusted translation units (``worker.c``, ``test.cc``) must never let
    student headers shadow system or baked GoogleTest headers, so
    student directories are appended *after* the system include path:
    ``#include <project.h>`` still resolves, but a student
    ``gtest/gtest.h`` or ``stdio.h`` cannot win over the real ones.
    """
    cached = spec.get("_c_include_args")
    if isinstance(cached, list):
        return cached
    src_dir = Path(spec["src_dir"])
    dirs = {src_dir}
    for path in src_dir.rglob("*"):
        if path.is_dir():
            dirs.add(path)
        if len(dirs) > 400:
            break
    args: list[str] = []
    for d in sorted(dirs, key=str):
        args += ["-idirafter", str(d)]
    spec["_c_include_args"] = args
    return args


def _c_env(spec: dict[str, Any]) -> dict[str, str]:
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


def _link_failure(outcome: dict[str, Any]) -> dict[str, Any]:
    return {
        "exit_code": outcome.get("exit_code") if outcome.get("exit_code") is not None else 1,
        "stdout": "",
        "stderr": (outcome.get("stderr") or "link failed")[-8000:],
        "timed_out": outcome.get("timed_out", False),
        "output_exceeded": outcome.get("output_exceeded", False),
        "spawn_error": outcome.get("spawn_error"),
        "truncated": outcome.get("truncated", False),
    }


# ---------------------------------------------------------------------------
# cli tests
# ---------------------------------------------------------------------------


def _run_cli_c(
    spec: dict[str, Any], test: dict[str, Any], timeout: float, max_output: int
) -> dict[str, Any]:
    rel, err = _resolve_entrypoint_c(spec)
    if err or not rel:
        return {"error": err or "entrypoint_not_found", "cases": []}
    build_dir = Path(spec.get("build_dir") or "")
    entry_obj = _obj_for_source(build_dir, rel)
    if not entry_obj.is_file():
        return {"error": "entrypoint_not_found", "cases": []}
    others = [str(p) for p in _objects(build_dir) if p != entry_obj]
    jt_dir = (
        Path(spec["work_dir"]) / "jt" / f"cli-{_h._sanitize_test_id(str(test.get('id') or 'cli'))}"
    )
    jt_dir.mkdir(parents=True, exist_ok=True)
    binary = jt_dir / "program"
    # The compile stage renamed the entrypoint's ``main`` to a unique
    # per-file symbol; a tiny trampoline supplies the real ``main``
    # the C runtime calls. No duplicate-symbol linker flags needed.
    sym = _main_symbol(rel)
    trampoline_c = jt_dir / "main_trampoline.c"
    trampoline_c.write_text(
        f"int {sym}();\nint main(int argc, char **argv) {{ return {sym}(argc, argv); }}\n",
        encoding="utf-8",
    )
    trampoline_o = jt_dir / "main_trampoline.o"
    tramp = _run(
        [GCC, "-std=" + C_STD, "-O0", "-c", str(trampoline_c), "-o", str(trampoline_o)],
        stdin=None,
        cwd=Path(spec["work_dir"]),
        env=_c_env(spec),
        timeout=min(timeout, 60.0),
        max_output=max_output,
    )
    if tramp["spawn_error"] or tramp["exit_code"] != 0:
        return {"error": "entrypoint_not_found", "cases": []}
    link = _run(
        [
            GCC,
            "-o",
            str(binary),
            str(entry_obj),
            str(trampoline_o),
            *others,
            "-lm",
        ],
        stdin=None,
        cwd=Path(spec["work_dir"]),
        env=_c_env(spec),
        timeout=min(timeout, 300.0),
        max_output=max_output,
    )
    if link["spawn_error"] or link["timed_out"] or link["exit_code"] != 0:
        # Student code that does not link is a student failure: every
        # case reports the linker diagnostics.
        failure = _link_failure(link)
        cases = []
        for case in test.get("cases") or []:
            cases.append(
                {
                    "args": [str(a) for a in case.get("args") or []],
                    "stdin": (case.get("stdin") or "")[:2000],
                    "exit_code": failure["exit_code"],
                    "stdout": failure["stdout"],
                    "stderr": failure["stderr"],
                    "timed_out": failure["timed_out"],
                    "output_exceeded": failure["output_exceeded"],
                    "spawn_error": failure["spawn_error"],
                    "truncated": failure["truncated"],
                }
            )
        return {"cases": cases, "entrypoint": rel}
    digest = _file_digest(binary)
    cases_out = []
    for case_index, case in enumerate(test.get("cases") or []):
        stdin_text = case.get("stdin") or ""
        if _binary_intact(binary, digest):
            outcome = _run(
                [str(binary), *[str(a) for a in case.get("args") or []]],
                stdin=stdin_text.encode("utf-8"),
                cwd=Path(spec["work_dir"]),
                env=_c_env(spec),
                timeout=timeout,
                max_output=max_output,
            )
        else:
            outcome = _tampered_outcome()
        _trace_c_cli(rel, case, case_index, outcome)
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
    return {"cases": cases_out, "entrypoint": rel}


# ---------------------------------------------------------------------------
# unit_test (GoogleTest via g++)
# ---------------------------------------------------------------------------


def _gtest_cases(xml_dir: Path) -> list[dict[str, str]]:
    """Parse gtest XML reports into harness case dicts."""
    cases: list[dict[str, str]] = []
    if not xml_dir.is_dir():
        return cases
    for path in sorted(xml_dir.glob("*.xml")):
        try:
            if path.stat().st_size > MAX_GTEST_XML_BYTES:
                continue
            root = ET.parse(path).getroot()
        except (ET.ParseError, OSError):
            continue
        for tc in root.iter("testcase"):
            classname = tc.get("classname") or ""
            name = tc.get("name") or ""
            status = "passed"
            detail = ""
            for child in tc:
                tag = child.tag.rsplit("}", 1)[-1]
                if tag == "skipped":
                    status = "skipped"
                elif tag == "failure":
                    status = "failed"
                    detail = ((child.get("message") or "") or (child.text or ""))[:2000]
            cases.append(
                {
                    "name": f"{classname}::{name}" if classname else name,
                    "status": status,
                    "detail": detail,
                }
            )
    return cases


def _run_unit_test_c(
    spec: dict[str, Any], test: dict[str, Any], timeout: float, max_output: int
) -> dict[str, Any]:
    jt_dir = (
        Path(spec["work_dir"]) / "jt" / f"ut-{_h._sanitize_test_id(str(test.get('id') or 'ut'))}"
    )
    jt_dir.mkdir(parents=True, exist_ok=True)
    # The report dir is writable by the test binary itself, so linked
    # project code could plant extra *.xml files and corrupt the
    # displayed per-case detail. Pass/fail is derived from exit_code,
    # not this report, so the exposure is cosmetic (same as Java).
    report_dir = jt_dir / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    source = test.get("source") or ""
    test_cc = jt_dir / "test.cc"
    test_cc.write_text(source, encoding="utf-8")
    binary = jt_dir / "tests"
    objects = [str(p) for p in _objects(Path(spec.get("build_dir") or ""))]
    compile_outcome = _run(
        [
            GXX,
            f"-std={C_STD.replace('gnu', 'c++')}",
            "-O0",
            "-g",
            *_include_args(spec),
            f"-I{GTEST_INCLUDE}",
            str(test_cc),
            *objects,
            f"-L{GTEST_LIBDIR}",
            "-lgtest",
            "-pthread",
            "-lm",
            "-o",
            str(binary),
        ],
        stdin=None,
        cwd=Path(spec["work_dir"]),
        env=_c_env(spec),
        timeout=min(timeout, 300.0),
        max_output=max_output,
    )
    outcome: dict[str, Any]
    if (
        compile_outcome["spawn_error"]
        or compile_outcome["timed_out"]
        or compile_outcome["output_exceeded"]
        or compile_outcome["exit_code"] != 0
    ):
        compile_outcome["cases"] = []
        compile_outcome["jt_source"] = source
        return compile_outcome
    env = _c_env(spec)
    # Trailing slash: gtest treats xml:<dir>/ as a directory and writes
    # test_detail.xml inside; without it the path is a literal filename.
    env["GTEST_OUTPUT"] = f"xml:{report_dir}/"
    # The binary was just linked by the compile step above and no
    # student code has run since, so no integrity re-check is needed
    # (unlike the per-case cli/function binaries, which are cached
    # across cases that execute student code).
    outcome = _run(
        [str(binary)],
        stdin=None,
        cwd=Path(spec["work_dir"]),
        env=env,
        timeout=timeout,
        max_output=max_output,
    )
    outcome["cases"] = _gtest_cases(report_dir)
    outcome["jt_source"] = source
    if outcome["exit_code"] == 0 and not outcome["cases"]:
        # A clean exit with no gtest report means the test main never
        # ran RUN_ALL_TESTS (or a project main shadowed it) — fail
        # loudly rather than scoring an empty pass.
        outcome["exit_code"] = 1
        outcome["stderr"] = (
            outcome.get("stderr", "") + "\n[cornmark] gtest produced no test report; "
            "did main() call RUN_ALL_TESTS()?\n"
        )
    return outcome


# ---------------------------------------------------------------------------
# function tests (generated C worker)
# ---------------------------------------------------------------------------


def _hex_decode_c() -> str:
    return """
static unsigned char *cm_hex_decode(const char *hex, size_t *out_len) {
    size_t n = strlen(hex);
    if (n % 2 != 0 || n > CM_MAX_STDIN_PROTOCOL) return NULL;
    size_t len = n / 2;
    unsigned char *buf = malloc(len + 1);
    if (!buf) return NULL;
    for (size_t i = 0; i < len; i++) {
        unsigned v;
        if (sscanf(hex + 2 * i, "%2x", &v) != 1) { free(buf); return NULL; }
        buf[i] = (unsigned char)v;
    }
    buf[len] = 0;
    *out_len = len;
    return buf;
}
"""


def _utf8_valid_c() -> str:
    return """
static int cm_valid_utf8(const unsigned char *s, size_t n) {
    size_t i = 0;
    while (i < n) {
        unsigned char c = s[i];
        if (c < 0x80) { i++; continue; }
        int need; unsigned long minv, cp;
        if ((c & 0xE0) == 0xC0) { need = 1; minv = 0x80; cp = c & 0x1F; }
        else if ((c & 0xF0) == 0xE0) { need = 2; minv = 0x800; cp = c & 0x0F; }
        else if ((c & 0xF8) == 0xF0) { need = 3; minv = 0x10000; cp = c & 0x07; }
        else return 0;
        if (i + need >= n) return 0;
        for (int k = 1; k <= need; k++) {
            unsigned char cc = s[i + k];
            if ((cc & 0xC0) != 0x80) return 0;
            cp = (cp << 6) | (cc & 0x3F);
        }
        if (cp < minv || (cp >= 0xD800 && cp <= 0xDFFF) || cp > 0x10FFFF) return 0;
        i += (size_t)need + 1;
    }
    return 1;
}
"""


_WORKER_EMIT_C = r"""
static void cm_emit_raw(const char *json) {
    cm_marker_prefix();
    printf("%s\n", json);
    fflush(stdout);
}

static void cm_emit_none(void) {
    cm_emit_raw("{\"ok\":true,\"result\":{\"t\":\"none\",\"v\":null}}");
}

static void cm_emit_bool(int v) {
    cm_emit_raw(v ? "{\"ok\":true,\"result\":{\"t\":\"bool\",\"v\":true}}"
                  : "{\"ok\":true,\"result\":{\"t\":\"bool\",\"v\":false}}");
}

static void cm_emit_int(long long v) {
    cm_marker_prefix();
    printf("{\"ok\":true,\"result\":{\"t\":\"int\",\"v\":%lld}}\n", v);
    fflush(stdout);
}

static void cm_emit_uint(unsigned long long v) {
    cm_marker_prefix();
    printf("{\"ok\":true,\"result\":{\"t\":\"int\",\"v\":%llu}}\n", v);
    fflush(stdout);
}

static void cm_emit_float(double v) {
    if (!isfinite(v)) {
        cm_emit_error("UnsupportedResult", "non-finite float result");
        return;
    }
    cm_marker_prefix();
    printf("{\"ok\":true,\"result\":{\"t\":\"float\",\"v\":%.17g}}\n", v);
    fflush(stdout);
}

static void cm_emit_cstr(const char *s) {
    if (s == NULL) {
        cm_emit_none();
        return;
    }
    size_t n = strnlen(s, CM_MAX_STR + 1);
    if (n > CM_MAX_STR) {
        cm_emit_error("UnsupportedResult", "result string too long");
        return;
    }
    if (!cm_valid_utf8((const unsigned char *)s, n)) {
        cm_emit_error("UnsupportedResult", "result string is not valid UTF-8");
        return;
    }
    cm_marker_prefix();
    fputs("{\"ok\":true,\"result\":{\"t\":\"str\",\"v\":", stdout);
    cm_put_json_escaped((const unsigned char *)s, n);
    fputs("}}\n", stdout);
    fflush(stdout);
}
"""


def _worker_source(sig: _Signature, include_rel: str | None, src_root: str = "/work/src") -> str:
    """Generate the C worker for one function-test signature."""
    parts = [
        "#include <stdio.h>",
        "#include <stdlib.h>",
        "#include <string.h>",
        "#include <stdint.h>",
        "#include <stdbool.h>",
        "#include <math.h>",
        "#include <unistd.h>",
        "#include <sys/wait.h>",
        "#include <signal.h>",
        "",
    ]
    if include_rel is not None:
        # Include the defining translation unit so static functions and
        # file-local state behave exactly as in the student's build.
        # ``main`` is renamed inside the include so a project entrypoint
        # co-located with the target cannot collide with the worker's
        # own main (same-TU redefinition would be a compile error).
        safe = include_rel.replace("\\", "\\\\").replace('"', '\\"')
        root = src_root.replace("\\", "\\\\").replace('"', '\\"')
        parts.append(f"#define main {_main_symbol(include_rel)}")
        parts.append(f'#include "{root}/{safe}"')
        parts.append("#undef main")
        parts.append("")
    else:
        proto_params = ", ".join(p.decl for p in sig.params) or "void"
        parts.append(f"{sig.ret.decl} {sig.name}({proto_params});")
        parts.append("")
    parts += [
        "#define CM_MAX_STDIN_PROTOCOL (8 * 1024 * 1024)",
        "#define CM_MAX_ARGS 64",
        "#define CM_MAX_STR (1024 * 1024)",
        "",
        # Per-case nonce delivered on stdin; every result marker is
        # tagged with it so student-spawned processes cannot forge a
        # result by printing marker lines to inherited stdout. Stored
        # as raw bytes — the hex form exists only transiently inside
        # cm_marker_prefix, never as a scannable string in memory.
        "static unsigned char cm_nonce[16];",
        "",
        "static void cm_nonce_hex(char out[33]) {",
        '    static const char *d = "0123456789abcdef";',
        "    for (int i = 0; i < 16; i++) {",
        "        out[2 * i] = d[cm_nonce[i] >> 4];",
        "        out[2 * i + 1] = d[cm_nonce[i] & 15];",
        "    }",
        "    out[32] = 0;",
        "}",
        "",
        "static void cm_marker_prefix(void) {",
        "    char h[33];",
        "    cm_nonce_hex(h);",
        '    printf("__CORNMARK_RESULT__ %s ", h);',
        "}",
        "",
        "static void cm_put_json_escaped(const unsigned char *s, size_t n) {",
        "    putchar('\"');",
        "    for (size_t i = 0; i < n; i++) {",
        "        unsigned char c = s[i];",
        '        if (c == \'"\') fputs("\\\\\\"", stdout);',
        "        else if (c == '\\\\') fputs(\"\\\\\\\\\", stdout);",
        "        else if (c == '\\n') fputs(\"\\\\n\", stdout);",
        "        else if (c == '\\r') fputs(\"\\\\r\", stdout);",
        "        else if (c == '\\t') fputs(\"\\\\t\", stdout);",
        '        else if (c < 0x20) printf("\\\\u%04x", c);',
        "        else putchar(c);",
        "    }",
        "    putchar('\"');",
        "}",
        "",
        _hex_decode_c(),
        _utf8_valid_c(),
        "static void cm_emit_error(const char *type, const char *message) {",
        "    cm_marker_prefix();",
        '    fputs("{\\"ok\\":false,\\"error\\":{\\"type\\":", stdout);',
        "    cm_put_json_escaped((const unsigned char *)type, strlen(type));",
        '    fputs(",\\"message\\":", stdout);',
        "    cm_put_json_escaped((const unsigned char *)message, strlen(message));",
        '    fputs("}}\\n", stdout);',
        "    fflush(stdout);",
        "}",
        "",
        _WORKER_EMIT_C,
        "static void cm_bad_spec(const char *msg) {",
        '    cm_emit_error("BadSpec", msg);',
        "}",
        "",
        "int main(void) {",
        "    size_t cap = 1 << 16, len = 0;",
        "    char *buf = malloc(cap + 1);",
        '    if (!buf) { cm_emit_error("ProtocolError", "out of memory"); return 2; }',
        "    size_t r;",
        "    while ((r = fread(buf + len, 1, cap - len, stdin)) > 0) {",
        "        len += r;",
        "        if (len >= CM_MAX_STDIN_PROTOCOL) break;",
        "        if (len == cap) {",
        "            cap *= 2;",
        "            if (cap > CM_MAX_STDIN_PROTOCOL + 1) cap = CM_MAX_STDIN_PROTOCOL + 1;",
        "            char *nb = realloc(buf, cap + 1);",
        '            if (!nb) { free(buf); cm_emit_error("ProtocolError", "out of memory"); return 2; }',
        "            buf = nb;",
        "        }",
        "    }",
        "    buf[len] = 0;",
        "    char *p = buf;",
        "    char *nl = memchr(p, '\\n', len);",
        '    if (!nl) { free(buf); cm_bad_spec("missing nonce"); return 2; }',
        "    *nl = 0;",
        '    if (strncmp(p, "nonce ", 6) != 0 || strlen(p) != 38) {',
        '        free(buf); cm_bad_spec("bad nonce line"); return 2;',
        "    }",
        "    size_t nn = 0;",
        "    unsigned char *nb = cm_hex_decode(p + 6, &nn);",
        "    if (!nb || nn != 16) { if (nb) free(nb);",
        '        free(buf); cm_bad_spec("bad nonce"); return 2; }',
        "    memcpy(cm_nonce, nb, 16);",
        "    free(nb);",
        # Scrub the nonce hex text so it cannot be recovered from the
        # freed stdin buffer by student code scanning memory.
        "    memset(p, 0, (size_t)(nl - p) + 1);",
        "    p = nl + 1;",
        "    nl = memchr(p, '\\n', (buf + len) - p);",
        '    if (!nl) { free(buf); cm_bad_spec("missing argument count"); return 2; }',
        "    *nl = 0;",
        "    long nargs = strtol(p, NULL, 10);",
        f'    if (nargs != {len(sig.params)}) {{ free(buf); cm_bad_spec("argument count mismatch"); return 2; }}',
        "    p = nl + 1;",
        "    static char tags[CM_MAX_ARGS];",
        "    static char *payloads[CM_MAX_ARGS];",
        f'    if ({len(sig.params)} > CM_MAX_ARGS) {{ free(buf); cm_bad_spec("too many arguments"); return 2; }}',
        "    for (long i = 0; i < nargs; i++) {",
        '        if (p >= buf + len) { free(buf); cm_bad_spec("truncated argument"); return 2; }',
        "        tags[i] = *p++;",
        "        if (*p != '\\t') { free(buf); cm_bad_spec(\"malformed argument\"); return 2; }",
        "        p++;",
        "        nl = memchr(p, '\\n', (buf + len) - p);",
        '        if (!nl) { free(buf); cm_bad_spec("truncated argument"); return 2; }',
        "        *nl = 0;",
        "        payloads[i] = p;",
        "        p = nl + 1;",
        "    }",
        "",
    ]
    # Per-argument conversion into typed variables v0..vN.
    for i, ptype in enumerate(sig.params):
        parts.append(f"    /* arg {i}: {ptype.kind} ({ptype.decl}) */")
        parts.append(f"    {ptype.decl} v{i};")
        parts.append("    {")
        parts.append(f"        const char *d{i} = payloads[{i}];")
        if ptype.kind == "int":
            parts.append(
                f"        if (tags[{i}] != 'i' && tags[{i}] != 'u') {{ free(buf); cm_emit_error(\"TypeError\", \"argument {i}: expected integer\"); return 0; }}"
            )
            conv = "strtoull" if ptype.is_unsigned else "strtoll"
            parts.append(
                f"        v{i} = ({ptype.decl})(tags[{i}] == 'u' ? {conv}(d{i}, NULL, 10) : strtoll(d{i}, NULL, 10));"
            )
        elif ptype.kind in ("float", "double"):
            parts.append(
                f"        if (tags[{i}] != 'd' && tags[{i}] != 'i' && tags[{i}] != 'u') {{ free(buf); cm_emit_error(\"TypeError\", \"argument {i}: expected number\"); return 0; }}"
            )
            parts.append(f"        v{i} = ({ptype.decl})strtod(d{i}, NULL);")
        elif ptype.kind == "bool":
            parts.append(
                f'        if (tags[{i}] != \'b\') {{ free(buf); cm_emit_error("TypeError", "argument {i}: expected boolean"); return 0; }}'
            )
            parts.append(f"        v{i} = (_Bool)(d{i}[0] == '1');")
        elif ptype.kind == "string":
            parts.append(f"        if (tags[{i}] == 'n') {{ v{i} = NULL; }}")
            parts.append(f"        else if (tags[{i}] == 's') {{")
            parts.append(f"            size_t n{i};")
            parts.append(f"            unsigned char *b{i} = cm_hex_decode(d{i}, &n{i});")
            parts.append(
                f'            if (!b{i}) {{ free(buf); cm_emit_error("BadLiteral", "argument {i}: malformed string"); return 0; }}'
            )
            parts.append(f"            v{i} = (const char *)b{i};")
            parts.append("        } else {")
            parts.append(
                f'            free(buf); cm_emit_error("TypeError", "argument {i}: expected string"); return 0;'
            )
            parts.append("        }")
        parts.append("    }")
        parts.append("")
    call_args = ", ".join(f"v{i}" for i in range(len(sig.params)))
    parts += [
        # All typed arguments are decoded by now; scrub the stdin
        # buffer (nonce + argument payloads) before it is freed so
        # student code cannot recover the nonce from freed memory.
        "    memset(buf, 0, len + 1);",
        "    free(buf);",
        "    pid_t pid = fork();",
        '    if (pid < 0) { cm_emit_error("ProtocolError", "fork failed"); return 2; }',
        "    if (pid == 0) {",
        "        /* Own process group so the parent can reap every",
        "           descendant the student call spawns. */",
        "        setpgid(0, 0);",
        "        /* CHILD: invoke the student function and report. */",
    ]
    parts += _child_report(sig, call_args)
    parts += [
        "        fflush(NULL);",
        "        _exit(0);",
        "    }",
        "    int status = 0;",
        "    while (waitpid(pid, &status, 0) < 0) {}",
        "    /* Reap any student-spawned descendants still alive in the",
        "       child's process group before this worker exits. */",
        "    kill(-pid, SIGKILL);",
        "    if (WIFSIGNALED(status)) {",
        "        char msg[96];",
        '        snprintf(msg, sizeof msg, "student code terminated by signal %d", WTERMSIG(status));',
        '        cm_emit_error("Crash", msg);',
        "    } else if (WIFEXITED(status) && WEXITSTATUS(status) != 0) {",
        '        cm_emit_error("Exit", "student code terminated with a nonzero status");',
        "    }",
        "    return 0;",
        "}",
        "",
    ]
    return "\n".join(parts)


def _child_report(sig: _Signature, call_args: str) -> list[str]:
    """C statements inside the forked child: call + tagged-JSON emit."""
    ret = sig.ret
    call = f"{sig.name}({call_args})"
    if ret.kind == "void":
        return [f"        {call};", "        cm_emit_none();"]
    if ret.kind == "bool":
        return [f"        cm_emit_bool((int)({call}));"]
    if ret.kind == "int":
        if ret.is_unsigned:
            return [f"        cm_emit_uint((unsigned long long)({call}));"]
        return [f"        cm_emit_int((long long)({call}));"]
    if ret.kind in ("float", "double"):
        return [f"        cm_emit_float((double)({call}));"]
    if ret.kind == "string":
        return [f"        cm_emit_cstr({call});"]
    raise AssertionError(f"unsupported return kind {ret.kind}")


# ---------------------------------------------------------------------------
# argument coercion → stdin protocol
# ---------------------------------------------------------------------------


def _encode_arg(ctype: _CType, value: Any) -> tuple[str, str]:
    """Map a decoded literal onto the worker's stdin protocol.

    Returns ``(tag, payload)``; raises :class:`_ArgTypeError` for values
    the C signature cannot accept (mirrors Java's ``TypeError`` worker
    error — a failed case, not a config error).
    """
    if ctype.kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise _ArgTypeError("expected an integer argument")
        assert ctype.c_min is not None and ctype.c_max is not None
        if value < ctype.c_min or value > ctype.c_max:
            raise _ArgTypeError("integer argument out of range for the C type")
        return ("u" if ctype.is_unsigned else "i", str(value))
    if ctype.kind in ("float", "double"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise _ArgTypeError("expected a numeric argument")
        try:
            return ("d", repr(float(value)))
        except (OverflowError, ValueError) as exc:
            raise _ArgTypeError("number argument out of range") from exc
    if ctype.kind == "bool":
        if not isinstance(value, bool):
            raise _ArgTypeError("expected a boolean argument")
        return ("b", "1" if value else "0")
    if ctype.kind == "string":
        if value is None:
            return ("n", "")
        if isinstance(value, str):
            try:
                raw = value.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise _ArgTypeError("string argument is not valid UTF-8") from exc
        elif isinstance(value, bytes):
            raw = value
        else:
            raise _ArgTypeError("expected a string argument")
        if b"\x00" in raw:
            raise _ArgTypeError("string argument contains NUL")
        return ("s", raw.hex())
    raise _ArgTypeError("unsupported parameter type")


class _ArgTypeError(Exception):
    pass


def _protocol_bytes(
    sig: _Signature, arg_sources: list[str], nonce: str
) -> tuple[bytes | None, dict[str, Any] | None]:
    """Build the worker stdin protocol, or a worker error dict.

    The first line carries a per-case ``nonce`` the worker echoes in
    its result marker; the runner only accepts markers tagged with it,
    so student-spawned processes cannot forge results on stdout.
    """
    if len(arg_sources) != len(sig.params):
        return None, {
            "ok": False,
            "error": {
                "type": "TypeError",
                "message": f"expected {len(sig.params)} argument(s), got {len(arg_sources)}",
            },
        }
    lines = [f"nonce {nonce}", str(len(sig.params))]
    try:
        for ctype, src in zip(sig.params, arg_sources, strict=True):
            try:
                value = literals.literal_eval_source(src, where="argument")
            except literals.LiteralError as exc:
                return None, {"ok": False, "error": {"type": "BadLiteral", "message": str(exc)}}
            try:
                tag, payload = _encode_arg(ctype, value)
            except _ArgTypeError as exc:
                return None, {"ok": False, "error": {"type": "TypeError", "message": str(exc)}}
            lines.append(f"{tag}\t{payload}")
    except literals.LiteralError as exc:
        return None, {"ok": False, "error": {"type": "BadLiteral", "message": str(exc)}}
    data = ("\n".join(lines) + "\n").encode("utf-8")
    if len(data) > MAX_STDIN_PROTOCOL:
        return None, {
            "ok": False,
            "error": {"type": "BadLiteral", "message": "arguments too large"},
        }
    return data, None


def _extract_worker(outcome: dict[str, Any], nonce: str) -> dict[str, Any]:
    """Worker marker parse; a crashed worker is a student failure."""
    marker_payload = outcome.get("marker")
    if marker_payload is not None:
        # ``_run_limited`` already isolated the last nonce-tagged line
        # from the FULL stdout capture, so descendant spam that flooded
        # past the retained tail cannot hide the real result.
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
                    "message": f"worker exited with status {exit_code}",
                },
            }
        if exit_code == 0:
            # Exit status 0 with no marker means the forked child
            # called exit()/_exit() (or closed stdout) instead of
            # returning — a student failure, not a broken worker.
            # ``None`` (timeout/spawn failure) stays a ProtocolError;
            # infra classification upstream reports those anyway.
            return {
                "ok": False,
                "error": {
                    "type": "Exit",
                    "message": "student code exited without returning a result",
                },
            }
    return parsed


# ---------------------------------------------------------------------------
# function test runner
# ---------------------------------------------------------------------------


def _build_function_worker(
    spec: dict[str, Any], sig: _Signature, timeout: float, max_output: int
) -> tuple[Path | None, dict[str, Any] | None, str | None]:
    """Generate + compile + link the worker; returns (binary, error, digest)."""
    jt_dir = (
        Path(spec["work_dir"])
        / "jt"
        / f"fn-{_h._sanitize_test_id(sig.name)}-{abs(hash(sig.source_rel)) % 100000}"
    )
    jt_dir.mkdir(parents=True, exist_ok=True)
    worker_c = jt_dir / "worker.c"
    worker_c.write_text(_worker_source(sig, sig.source_rel, str(spec["src_dir"])), encoding="utf-8")
    worker_o = jt_dir / "worker.o"
    binary = jt_dir / "worker"
    build_dir = Path(spec.get("build_dir") or "")
    # The defining TU is #included in worker.c, so its own object must
    # not be linked again (its symbols now live in worker.o).
    others = []
    if sig.source_rel.lower().endswith(".c"):
        excluded = _obj_for_source(build_dir, sig.source_rel)
        others = [str(p) for p in _objects(build_dir) if p != excluded]
    else:
        others = [str(p) for p in _objects(build_dir)]
    env = _c_env(spec)
    compile_outcome = _run(
        [
            GCC,
            f"-std={C_STD}",
            "-O0",
            "-g",
            *_include_args(spec),
            "-c",
            str(worker_c),
            "-o",
            str(worker_o),
        ],
        stdin=None,
        cwd=Path(spec["work_dir"]),
        env=env,
        timeout=min(timeout, 300.0),
        max_output=max_output,
    )
    if (
        compile_outcome["spawn_error"]
        or compile_outcome["timed_out"]
        or compile_outcome["output_exceeded"]
        or compile_outcome["exit_code"] != 0
    ):
        return None, _link_failure(compile_outcome), None
    link = _run(
        [GCC, "-o", str(binary), str(worker_o), *others, "-lm"],
        stdin=None,
        cwd=Path(spec["work_dir"]),
        env=env,
        timeout=min(timeout, 300.0),
        max_output=max_output,
    )
    if link["spawn_error"] or link["timed_out"] or link["exit_code"] != 0:
        return None, _link_failure(link), None
    return binary, None, _file_digest(binary)


def _run_function_c(
    spec: dict[str, Any],
    test: dict[str, Any],
    timeout: float,
    max_output: int,
    function_cache: dict[str, tuple[_Signature | None, str | None]],
    worker_cache: dict[str, tuple[Path | None, dict[str, Any] | None, str | None]],
) -> dict[str, Any]:
    target = str(test.get("target_function") or "")
    # ``main`` is renamed by the compile stage and calling it from the
    # worker would recurse into the worker's own entrypoint.
    if target == "main":
        return {"error": "function_not_found", "cases": []}
    if target not in function_cache:
        function_cache[target] = _discover_function_c(spec, target)
    sig, disc_err = function_cache[target]
    if disc_err or sig is None:
        return {"error": disc_err or "function_not_found", "cases": []}
    if target not in worker_cache:
        worker_cache[target] = _build_function_worker(spec, sig, timeout, max_output)
    binary, build_err, digest = worker_cache[target]
    if binary is None:
        err = build_err or {}
        worker_error = {
            "ok": False,
            "error": {
                "type": "LinkError",
                "message": str(err.get("stderr") or "worker build failed")[:2000],
            },
        }
        cases = []
        for case in test.get("cases") or []:
            arg_sources = [
                item.get("literal", "")
                if isinstance(item, dict)
                else item
                if isinstance(item, str)
                else ""
                for item in case.get("arguments") or []
            ]
            cases.append(
                {
                    "arguments": arg_sources,
                    "exit_code": err.get("exit_code"),
                    "stdout": "",
                    "stderr": "",
                    "timed_out": bool(err.get("timed_out")),
                    "output_exceeded": bool(err.get("output_exceeded")),
                    "spawn_error": err.get("spawn_error"),
                    "truncated": False,
                    "worker": worker_error,
                }
            )
        return {"cases": cases, "file": sig.source_rel, "target_function": target}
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
        stdin_bytes, arg_error = _protocol_bytes(sig, arg_sources, nonce)
        if arg_error is not None:
            outcome = {
                "exit_code": 0,
                "stdout": "",
                "stderr": "",
                "timed_out": False,
                "output_exceeded": False,
                "spawn_error": None,
                "truncated": False,
            }
            worker = arg_error
        else:
            if _binary_intact(binary, digest):
                outcome = _run(
                    [str(binary)],
                    stdin=stdin_bytes,
                    cwd=Path(spec["work_dir"]),
                    env=_c_env(spec),
                    timeout=timeout,
                    max_output=max_output,
                    marker_prefix=_h.RESULT_MARKER + nonce + " ",
                )
                worker = _extract_worker(outcome, nonce)
            else:
                outcome = _tampered_outcome()
                worker = {
                    "ok": False,
                    "error": {
                        "type": "TamperedBinary",
                        "message": "worker binary was modified after linking",
                    },
                }
        _trace_c_function(sig, target, arg_sources, case_index, outcome, worker)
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
    return {"cases": cases_out, "file": sig.source_rel, "target_function": target}


# ---------------------------------------------------------------------------
# tracing (mirrors java_harness)
# ---------------------------------------------------------------------------


def _trace_c_unit(test_id: str, outcome: dict[str, Any]) -> None:
    body = [f"exit: {_h._outcome_status(outcome)}"]
    body.extend(_h._output_excerpts(outcome))
    cases = outcome.get("cases") or []
    if cases:
        body.append(f"cases: {len(cases)}")
        for c in cases[:20]:
            body.append(f"  {c.get('name')}: {c.get('status')}")
    _h._trace_block(f"unit test {test_id} (c/gtest)", body)


def _trace_c_cli(
    entrypoint: str, case: dict[str, Any], index: int, outcome: dict[str, Any]
) -> None:
    body = [
        f"cmd: {entrypoint} {' '.join(str(a) for a in case.get('args') or [])}",
        f"exit: {_h._outcome_status(outcome)}",
    ]
    body.extend(_h._output_excerpts(outcome))
    _h._trace_block(f"cli test case {index}", body)


def _trace_c_function(
    sig: _Signature,
    target: str,
    arg_sources: list[str],
    index: int,
    outcome: dict[str, Any],
    worker: dict[str, Any],
) -> None:
    body = [
        f"call: {sig.name}({', '.join(arg_sources)}) [{sig.source_rel}]",
        f"exit: {_h._outcome_status(outcome)}",
    ]
    if worker.get("ok"):
        body.append(f"returned: {json.dumps(worker.get('result'))[:500]}")
    else:
        err = worker.get("error") or {}
        body.append(f"raised: {err.get('type')}: {str(err.get('message'))[:300]}")
    body.extend(_h._output_excerpts(outcome))
    _h._trace_block(f"function test case {index}", body)


# ---------------------------------------------------------------------------
# main entry
# ---------------------------------------------------------------------------


def _freeze_requirements_c(spec: dict[str, Any]) -> str:
    """C projects have no resolvable dependencies — the frozen set is empty."""
    del spec
    return ""


def run(spec_path: str) -> dict[str, Any]:
    spec = _h._load_spec(spec_path)
    spec["language"] = "c"
    max_output = int(spec.get("max_output_bytes") or DEFAULT_MAX_OUTPUT)
    tests = spec.get("tests") or []
    resolved_requirements = _freeze_requirements_c(spec)

    function_cache: dict[str, tuple[_Signature | None, str | None]] = {}
    worker_cache: dict[str, tuple[Path | None, dict[str, Any] | None, str | None]] = {}
    results: list[dict[str, Any]] = []
    jt_root = Path(spec["work_dir"]) / "jt"

    # ``/work/jt`` is a small tmpfs: count how many tests still need each
    # function worker so its directory can be reclaimed as soon as the
    # last test targeting it finishes (cli/unit_test scratch is per-test
    # and is removed right after that test runs).
    remaining_targets: dict[str, int] = {}
    for pending in tests:
        if pending.get("kind") == "function":
            name = str(pending.get("target_function") or "")
            remaining_targets[name] = remaining_targets.get(name, 0) + 1

    for test in tests:
        test_id = str(test.get("id") or "")
        kind = test.get("kind")
        timeout = float(test.get("timeout_seconds") or 60)
        base: dict[str, Any] = {"id": test_id, "kind": kind}
        try:
            if kind == "unit_test":
                outcome = _run_unit_test_c(spec, test, timeout, max_output)
                _trace_c_unit(test_id, outcome)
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
                base.update(_run_cli_c(spec, test, timeout, max_output))
            elif kind == "function":
                fn_result = _run_function_c(
                    spec, test, timeout, max_output, function_cache, worker_cache
                )
                base.update(fn_result)
            else:
                base.update({"error": "unknown_test_kind", "cases": []})
        except Exception as exc:  # harness bug must not kill the batch
            base.update({"error": f"harness_error:{type(exc).__name__}"})
            base["cases"] = []
        results.append(base)

        # Reclaim this test's scratch so ``/work/jt`` cannot fill up
        # mid-run; the final wipe below catches anything left over.
        if kind == "cli":
            shutil.rmtree(
                jt_root / f"cli-{_h._sanitize_test_id(test_id or 'cli')}",
                ignore_errors=True,
            )
        elif kind == "unit_test":
            shutil.rmtree(
                jt_root / f"ut-{_h._sanitize_test_id(test_id or 'ut')}",
                ignore_errors=True,
            )
        elif kind == "function":
            target = str(test.get("target_function") or "")
            remaining_targets[target] = remaining_targets.get(target, 0) - 1
            if remaining_targets[target] <= 0:
                entry = worker_cache.pop(target, None)
                if entry is not None and entry[0] is not None:
                    shutil.rmtree(entry[0].parent, ignore_errors=True)
                # Failed builds may have left a partial fn-* dir.
                for leftover in jt_root.glob(f"fn-{_h._sanitize_test_id(target)}-*"):
                    shutil.rmtree(leftover, ignore_errors=True)

    # /work/jt holds harness-built binaries and generated sources; wipe
    # it so student code cannot inspect or replay trusted artifacts
    # after the run. Errors are ignored — the workdir is ephemeral.
    shutil.rmtree(jt_root, ignore_errors=True)

    return {
        "ok": True,
        "resolved_requirements": resolved_requirements,
        "tests": results,
    }


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write("usage: c_harness.py <spec.json>\n")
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
