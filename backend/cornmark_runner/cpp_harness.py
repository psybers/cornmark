"""In-sandbox harness for C++ submissions (runs inside the gVisor container).

Mirrors :mod:`cornmark_runner.c_harness` (ADR 0061) with C++ semantics
(ADR 0062): the same trusted-Python-control-plane / compiled-binary
split, the same stdin argument protocol and tagged-JSON result
encoding, the same ``main``-renaming compile scheme, and the same
review hardening (``-idirafter`` student includes, per-case binary
integrity checks, ``/work/jt`` reclamation).

Language-neutral machinery is imported from ``c_harness``; this module
implements only the C++-specific parts:

- source scanning over ``.cpp``/``.cc``/``.cxx``/``.c++``/``.C`` plus
  C++ header suffixes;
- signature classification for the ADR 0062 subset (arithmetic, bool,
  ``float``/``double``, ``char *``/``const char *``, ``std::string``
  by value or ``const &``, ``const T &`` for supported ``T``);
- per-case overload resolution by argument-literal kinds;
- a ``worker.cpp`` generator (same protocol, ``std::string`` aware);
- a C++ trampoline whose ``main`` signature is generated from the
  entrypoint's detected parameter list.

Supported subset limits (documented in ADR 0062): no namespaces
(definitions inside ``namespace {}`` are at brace depth > 0 and are
not discovered), no classes/templates/typedefs/arrays/function
pointers/``auto``/trailing returns, no mutable ``T &``/``T &&``
parameters, no pass-by-value aggregates.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cornmark_runner import c_harness as _ch
from cornmark_runner import harness as _h
from cornmark_runner import literals

DEFAULT_MAX_OUTPUT = _ch.DEFAULT_MAX_OUTPUT
GXX = "g++"
CPP_STD = "gnu++20"
# Baked GoogleTest layout — shared with the C sandbox image.
GTEST_INCLUDE = _ch.GTEST_INCLUDE
GTEST_LIBDIR = _ch.GTEST_LIBDIR
MAX_ARGS = _ch.MAX_ARGS
MAX_STDIN_PROTOCOL = _ch.MAX_STDIN_PROTOCOL

# Re-exported generic helpers (kept as module-level names so tests and
# readers see one harness surface).
_run = _ch._run
_link_failure = _ch._link_failure
_objects = _ch._objects
_file_digest = _ch._file_digest
_tampered_outcome = _ch._tampered_outcome
_binary_intact = _ch._binary_intact
_obj_for_source = _ch._obj_for_source
_include_args = _ch._include_args
_c_env = _ch._c_env
_gtest_cases = _ch._gtest_cases
_main_symbol = _ch._main_symbol
_strip_c = _ch._strip_c
_split_params = _ch._split_params
_CType = _ch._CType
_Signature = _ch._Signature
_ArgTypeError = _ch._ArgTypeError
_INT_TABLE = _ch._INT_TABLE

# Source-file predicates mirror languages/cpp.py.
_IMPL_EXTS = (".cpp", ".cc", ".cxx", ".c++")
_HEADER_EXTS = (".hpp", ".hh", ".hxx", ".h")


def _is_impl_name(name: str) -> bool:
    lower = name.lower()
    return lower.endswith(_IMPL_EXTS) or name.endswith(".C")


def _is_header_name(name: str) -> bool:
    return name.lower().endswith(_HEADER_EXTS)


# ---------------------------------------------------------------------------
# C++ type classification (ADR 0062 subset)
# ---------------------------------------------------------------------------

_VOID = _CType("void", "void")
_BOOL = _CType("bool", "bool")
_FLOAT = _CType("float", "float")
_DOUBLE = _CType("double", "double")
# ``string`` is std::string (UTF-8 str); ``cstring`` is char*/const char*.
_STRING = _CType("string", "std::string")
# ``char *`` (not ``const char *``) so the worker variable binds to both
# ``char *`` and ``const char *`` parameters — the reverse would be a
# hard compile error in C++.
_CSTRING = _CType("cstring", "char *")

# Keywords that may appear in a declaration prefix/parameter without
# affecting the type. C++ adds constexpr/virtual/friend/etc. — all are
# ignorable for signature purposes. ``const``/``volatile`` are handled
# separately (they decide const-ness of references).
_CPP_QUALIFIERS = _ch._PREFIX_QUALIFIERS | {
    "constexpr",
    "consteval",
    "constinit",
    "virtual",
    "explicit",
    "friend",
    "mutable",
    "thread_local",
}

_TYPE_KEYWORDS = (_ch._TYPE_KEYWORDS | {"bool"}) - {"_Bool", "struct", "union", "enum"}

# Qualified type atoms we recognise. ``std::string`` only — other
# std:: types (vector, string_view, …) are unsupported.
_STRING_ATOMS = {"std::string", "std::basic_string"}

# Tokens: qualified identifiers (``ns::name``), pointers, references.
_CPP_TOKEN_RE = re.compile(r"[A-Za-z_]\w*(?:::[A-Za-z_]\w+)*|&&?|\*+|\.\.\.")


def _cpp_tokens(text: str) -> list[str]:
    return _CPP_TOKEN_RE.findall(text)


def _resolve_base_cpp(specifiers: list[str]) -> _CType | None:
    """Map specifier *multiset* to a supported base type.

    A list (not a set) is required: ``long long`` must stay distinct
    from ``long`` — a set would collapse the repeated specifier.
    """
    spec = list(specifiers)
    # ``int`` is redundant alongside any other specifier (``long int``).
    if "int" in spec and len(spec) > 1:
        spec.remove("int")
    key = tuple(sorted(spec))
    if key == ("void",):
        return _VOID
    if key == ("bool",):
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


# Only plain ``char *``/``const char *`` are supported: the worker
# marshals a ``char *`` buffer, which cannot bind to ``signed char *``
# or ``unsigned char *`` parameters — those report
# ``unsupported_signature`` instead of a worker LinkError.
_CHAR_FAMILIES = {frozenset({"char"})}


def _classify_decl_cpp(tokens: list[str]) -> _CType | None:
    """Classify a (specifier + ptr/ref) token sequence to a supported type.

    Returns ``None`` for anything outside the ADR 0062 subset. Mutable
    references (``T &``) and rvalue references (``T &&``) are unsupported
    because the stdin protocol is input-only; ``const T &`` collapses to
    ``T`` since the worker binds a local lvalue.
    """
    specifiers: list[str] = []
    stars = 0
    has_const = False
    ref = ""  # "", "const&", "mutable&", "rvalue"
    string_atom = False
    for tok in tokens:
        if tok in ("const", "volatile"):
            if tok == "const":
                has_const = True
            continue
        if set(tok) == {"*"}:
            stars += len(tok)
            continue
        if tok == "&":
            if ref:
                return None
            ref = "const&" if has_const else "mutable&"
            continue
        if tok == "&&":
            ref = "rvalue"
            continue
        if tok in _CPP_QUALIFIERS:
            continue
        if "::" in tok:
            if tok in _STRING_ATOMS:
                string_atom = True
                continue
            return None  # other qualified types unsupported
        if tok in _TYPE_KEYWORDS:
            specifiers.append(tok)
            continue
        # Simple identifier that is not a keyword: a typedef/using name
        # or (in parameter position) the parameter name — callers strip
        # the name first, so anything left here is unsupported.
        return None
    if ref in ("mutable&", "rvalue"):
        return None
    if string_atom:
        if stars:
            return None
        # std::string, const std::string &, const std::string && all
        # collapse to the string kind — the worker binds a local
        # std::string lvalue.
        return _STRING
    base = _resolve_base_cpp(specifiers)
    if base is None:
        return None
    if stars == 0:
        return base
    # Only single pointers to char-family types are supported (C
    # strings); const on the pointer or pointee is irrelevant.
    if stars == 1 and frozenset(specifiers) in _CHAR_FAMILIES:
        return _CSTRING
    return None


def _classify_return_cpp(prefix: str) -> _CType | None:
    """Classify a function's return type from its declaration prefix."""
    cleaned = _ch._ATTR_RE.sub(" ", prefix)
    # Drop trailing tokens that cannot be part of a type (e.g. a stray
    # parameter-name-looking identifier is impossible here — the prefix
    # ends at the function name).
    return _classify_decl_cpp(_cpp_tokens(cleaned))


def _strip_default_arg(param_text: str) -> str:
    """Remove a top-level ``= default`` clause from a parameter."""
    depth = 0
    for i, ch in enumerate(param_text):
        if ch in "(<[":
            depth += 1
        elif ch in ")>]}":
            depth -= 1
        elif ch == "=" and depth == 0:
            prev = param_text[i - 1] if i else ""
            nxt = param_text[i + 1] if i + 1 < len(param_text) else ""
            # Skip ==, !=, <=, >=, => — the first *assignment* '=' at
            # top level starts the default argument.
            if prev in "=!<>&|" or nxt == "=":
                continue
            return param_text[:i]
    return param_text


_PARAM_NAME_RE = re.compile(r"[A-Za-z_]\w*")


def _classify_param_cpp(param_text: str) -> _CType | None:
    """Classify one C++ parameter; ``None`` when unsupported."""
    text = _strip_default_arg(param_text)
    if any(c in text for c in "()[]") or "..." in text:
        return None  # function pointer / array / pack unsupported
    tokens = _cpp_tokens(text)
    if not tokens:
        return None
    # The parameter name is the last *simple identifier* when it is not
    # itself a type keyword or part of a qualified type atom. Pointer
    # and reference sigils (``*``, ``&``) are not identifiers, so
    # unnamed parameters like ``const char *`` keep them.
    last = tokens[-1]
    if (
        _PARAM_NAME_RE.fullmatch(last)
        and "::" not in last
        and last not in _TYPE_KEYWORDS
        and last not in _CPP_QUALIFIERS
    ):
        tokens = tokens[:-1]
    ctype = _classify_decl_cpp(tokens)
    if ctype is not None and ctype.kind == "void":
        return None  # void params handled at signature level
    return ctype


def _iter_cpp_files(src_dir: Path, *, headers: bool) -> list[Path]:
    files: list[Path] = []
    for path in sorted(src_dir.rglob("*")):
        if not path.is_file():
            continue
        name = path.name
        if _is_impl_name(name) or (headers and _is_header_name(name)):
            files.append(path)
    return files


@dataclass(frozen=True)
class _Candidate:
    """One classifiable definition of a target name."""

    sig: _Signature
    order: int  # discovery order for deterministic tie-breaking


def _classify_definition(prefix: str, params_text: str, name: str, rel: str) -> _Signature | None:
    ret = _classify_return_cpp(prefix)
    if ret is None:
        return None
    raw_params = _split_params(params_text)
    if len(raw_params) == 1 and raw_params[0].strip() == "void":
        raw_params = []
    params: list[_CType] = []
    for raw in raw_params:
        ctype = _classify_param_cpp(raw)
        if ctype is None:
            return None
        params.append(ctype)
    if len(params) > MAX_ARGS:
        return None
    return _Signature(name=name, ret=ret, params=tuple(params), source_rel=rel)


def _discover_functions_cpp(
    spec: dict[str, Any], name: str
) -> tuple[list[_Candidate] | None, str | None]:
    """Locate definitions of ``name``; returns (candidates, error).

    ``candidates`` holds every definition whose signature is inside the
    supported subset (overloads included); ``None`` + error for
    not-found/unsupported cases. Multiple *identical* signatures are
    collapsed — a true duplicate is an ODR problem the link stage
    reports.
    """
    src_dir = Path(spec["src_dir"])
    found: list[tuple[Path, str, str]] = []
    for path in _iter_cpp_files(src_dir, headers=True):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for prefix, params_text in _function_definitions_cpp(text, name):
            found.append((path, prefix, params_text))
    if not found:
        return None, "function_not_found"
    candidates: list[_Candidate] = []
    seen: set[tuple[Any, ...]] = set()
    for order, (path, prefix, params_text) in enumerate(found):
        rel = path.relative_to(src_dir).as_posix()
        sig = _classify_definition(prefix, params_text, name, rel)
        if sig is None:
            # Definitions outside the supported subset are ignored —
            # overload resolution only considers classifiable
            # candidates (documented in ADR 0062).
            continue
        sig_key = (
            sig.ret.kind,
            sig.ret.decl,
            tuple((p.kind, p.decl) for p in sig.params),
        )
        full_key = (*sig_key, rel)
        if full_key in seen:
            continue
        seen.add(full_key)
        candidates.append(_Candidate(sig=sig, order=order))
    if not candidates:
        return None, "unsupported_signature"
    # The same signature defined in *different* files is not an
    # overload — it is a duplicate/ODR problem we cannot arbitrate.
    rels_by_sig: dict[tuple[Any, ...], set[str]] = {}
    for cand in candidates:
        sig_key = (
            cand.sig.ret.kind,
            cand.sig.ret.decl,
            tuple((p.kind, p.decl) for p in cand.sig.params),
        )
        rels_by_sig.setdefault(sig_key, set()).add(cand.sig.source_rel)
    if any(len(rels) > 1 for rels in rels_by_sig.values()):
        return None, "ambiguous_function"
    return candidates, None


_CPP_POST_PAREN_TOKENS = ("noexcept", "const", "volatile", "override", "final", "&", "&&")


def _function_definitions_cpp(text: str, name: str) -> list[tuple[str, str]]:
    """``(prefix, params_text)`` for each file-scope definition of ``name``.

    Same contract as ``c_harness._function_definitions`` plus the C++
    epilogue tokens that may sit between ``)`` and ``{``: ``noexcept``
    (optionally ``(expr)``), cv-qualifiers, ref-qualifiers, and
    ``override``/``final``.
    """
    stripped = _strip_c(text, cpp=True)
    out: list[tuple[str, str]] = []
    for m in re.finditer(rf"\b{re.escape(name)}\s*\(", stripped):
        open_idx = stripped.index("(", m.start())
        close_idx = _ch._matching_paren(stripped, open_idx)
        if close_idx < 0:
            continue
        depth = stripped.count("{", 0, m.start()) - stripped.count("}", 0, m.start())
        if depth != 0:
            continue
        j = close_idx + 1
        for _ in range(8):
            while j < len(stripped) and stripped[j] in " \t\r\n":
                j += 1
            if stripped.startswith("__attribute__", j) or stripped.startswith("__declspec", j):
                paren = stripped.find("(", j)
                if paren < 0:
                    break
                j = _ch._matching_paren(stripped, paren)
                if j < 0:
                    break
                j += 1
                continue
            matched = False
            for tok in _CPP_POST_PAREN_TOKENS:
                if stripped.startswith(tok, j) and (
                    j + len(tok) >= len(stripped)
                    or not (stripped[j + len(tok)].isalnum() or stripped[j + len(tok)] == "_")
                ):
                    j += len(tok)
                    matched = True
                    break
            if matched and tok == "noexcept":
                # ``noexcept(expr)`` carries a parenthesised operand.
                k = j
                while k < len(stripped) and stripped[k] in " \t\r\n":
                    k += 1
                if k < len(stripped) and stripped[k] == "(":
                    close = _ch._matching_paren(stripped, k)
                    if close < 0:
                        break
                    j = close + 1
            if not matched:
                break
        if j >= len(stripped) or stripped[j] != "{":
            continue
        boundary = max(
            stripped.rfind(";", 0, m.start()),
            stripped.rfind("{", 0, m.start()),
            stripped.rfind("}", 0, m.start()),
        )
        prefix = stripped[boundary + 1 : m.start()]
        params = stripped[open_idx + 1 : close_idx]
        out.append((prefix, params))
    return out


def _defines_main_cpp(text: str) -> bool:
    return bool(_function_definitions_cpp(text, "main"))


def _iter_impl_files(src_dir: Path) -> list[Path]:
    return [p for p in _iter_cpp_files(src_dir, headers=False)]


def _discover_entrypoint_cpp(spec: dict[str, Any]) -> tuple[str | None, str | None]:
    """Find the sole C++ source file defining ``main``; (rel, error)."""
    src_dir = Path(spec["src_dir"])
    mains: list[str] = []
    for path in _iter_impl_files(src_dir):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if _defines_main_cpp(text):
            mains.append(path.relative_to(src_dir).as_posix())
    if not mains:
        return None, "entrypoint_not_found"
    if len(mains) > 1:
        return None, "ambiguous_entrypoint"
    return mains[0], None


def _resolve_entrypoint_cpp(spec: dict[str, Any]) -> tuple[str | None, str | None]:
    """Explicit ``entrypoint`` (a C++ path) or sole-main discovery."""
    explicit = spec.get("entrypoint")
    if explicit:
        ep = str(explicit)
        src_dir = Path(spec["src_dir"])
        candidate = (src_dir / ep).resolve()
        try:
            rel = candidate.relative_to(src_dir.resolve()).as_posix()
        except ValueError:
            return None, "entrypoint_not_found"
        if not _is_impl_name(ep) or "\x00" in ep or "\\" in ep or not candidate.is_file():
            return None, "entrypoint_not_found"
        try:
            text = candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None, "entrypoint_not_found"
        if not _defines_main_cpp(text):
            return None, "entrypoint_not_found"
        return rel, None
    return _discover_entrypoint_cpp(spec)


def _main_params(spec: dict[str, Any], rel: str) -> str | None:
    """Raw parameter text of the entrypoint's ``main`` definition."""
    src_dir = Path(spec["src_dir"])
    try:
        text = (src_dir / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    defs = _function_definitions_cpp(text, "main")
    if not defs:
        return None
    return defs[0][1]


def _trampoline_types(params_text: str | None) -> list[str] | None:
    """Map a ``main`` parameter list to C++ trampoline parameter types.

    ``int`` stays ``int``; anything containing ``char`` becomes
    ``char **`` (covers ``char **argv`` and ``char *argv[]`` idioms).
    Returns ``None`` when a parameter cannot be mapped — the caller
    then reports ``entrypoint_not_found`` rather than emitting a
    trampoline that cannot link.
    """
    if params_text is None:
        return None
    raw = _split_params(params_text)
    if len(raw) == 1 and raw[0].strip() == "void":
        raw = []
    types: list[str] = []
    for p in raw:
        low = p.lower()
        if "char" in low:
            types.append("char **")
        elif "int" in low:
            types.append("int")
        else:
            return None
    if len(types) > 3:
        return None
    return types


# ---------------------------------------------------------------------------
# cli tests
# ---------------------------------------------------------------------------


def _trampoline_source(sym: str, types: list[str]) -> str:
    """C++ trampoline forwarding ``main`` to the renamed entrypoint."""
    decl_params = ", ".join(types)
    call_args = ", ".join(f"a{i}" for i in range(len(types)))
    main_params = ", ".join(f"{t} a{i}" for i, t in enumerate(types))
    return f"int {sym}({decl_params});\nint main({main_params}) {{ return {sym}({call_args}); }}\n"


def _run_cli_cpp(
    spec: dict[str, Any], test: dict[str, Any], timeout: float, max_output: int
) -> dict[str, Any]:
    rel, err = _resolve_entrypoint_cpp(spec)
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
    # per-file symbol; a tiny trampoline supplies the real ``main``.
    sym = _main_symbol(rel)
    types = _trampoline_types(_main_params(spec, rel))
    if types is None:
        return {"error": "entrypoint_not_found", "cases": []}
    trampoline_cpp = jt_dir / "main_trampoline.cpp"
    trampoline_cpp.write_text(_trampoline_source(sym, types), encoding="utf-8")
    trampoline_o = jt_dir / "main_trampoline.o"
    tramp = _run(
        [GXX, "-std=" + CPP_STD, "-O0", "-c", str(trampoline_cpp), "-o", str(trampoline_o)],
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
            GXX,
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
        _trace_cpp_cli(rel, case, case_index, outcome)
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


def _run_unit_test_cpp(
    spec: dict[str, Any], test: dict[str, Any], timeout: float, max_output: int
) -> dict[str, Any]:
    jt_dir = (
        Path(spec["work_dir"]) / "jt" / f"ut-{_h._sanitize_test_id(str(test.get('id') or 'ut'))}"
    )
    jt_dir.mkdir(parents=True, exist_ok=True)
    # The report dir is writable by the test binary itself, so linked
    # project code could plant extra *.xml files and corrupt the
    # displayed per-case detail. Pass/fail is derived from exit_code,
    # not this report, so the exposure is cosmetic (same as Java/C).
    report_dir = jt_dir / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    source = test.get("source") or ""
    test_cpp = jt_dir / "test.cpp"
    test_cpp.write_text(source, encoding="utf-8")
    binary = jt_dir / "tests"
    objects = [str(p) for p in _objects(Path(spec.get("build_dir") or ""))]
    compile_outcome = _run(
        [
            GXX,
            f"-std={CPP_STD}",
            "-O0",
            "-g",
            *_include_args(spec),
            f"-I{GTEST_INCLUDE}",
            str(test_cpp),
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
        # ran RUN_ALL_TESTS — fail loudly rather than scoring an empty
        # pass.
        outcome["exit_code"] = 1
        outcome["stderr"] = (
            outcome.get("stderr", "") + "\n[cornmark] gtest produced no test report; "
            "did main() call RUN_ALL_TESTS()?\n"
        )
    return outcome


# ---------------------------------------------------------------------------
# function tests (generated C++ worker)
# ---------------------------------------------------------------------------


_WORKER_EMIT_CPP = r"""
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
    if (!std::isfinite(v)) {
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

static void cm_emit_stdstr(const std::string &s) {
    if (s.size() > CM_MAX_STR) {
        cm_emit_error("UnsupportedResult", "result string too long");
        return;
    }
    if (!cm_valid_utf8((const unsigned char *)s.data(), s.size())) {
        cm_emit_error("UnsupportedResult", "result string is not valid UTF-8");
        return;
    }
    cm_marker_prefix();
    fputs("{\"ok\":true,\"result\":{\"t\":\"str\",\"v\":", stdout);
    cm_put_json_escaped((const unsigned char *)s.data(), s.size());
    fputs("}}\n", stdout);
    fflush(stdout);
}
"""


def _hex_decode_cpp() -> str:
    """``_hex_decode_c`` with a C++-legal malloc cast (void* → T*)."""
    return _ch._hex_decode_c().replace("= malloc(", "= (unsigned char *)malloc(")


def _worker_source_cpp(sig: _Signature, include_rel: str, src_root: str = "/work/src") -> str:
    """Generate the C++ worker for one function-test signature."""
    parts = [
        "#include <cstdio>",
        "#include <cstdlib>",
        "#include <cstring>",
        "#include <string.h>",
        "#include <cstdint>",
        "#include <cmath>",
        "#include <string>",
        "#include <unistd.h>",
        "#include <sys/wait.h>",
        "#include <signal.h>",
        "",
    ]
    # Include the defining translation unit so static functions and
    # file-local state behave exactly as in the student's build.
    # ``main`` is renamed inside the include so a project entrypoint
    # co-located with the target cannot collide with the worker's own
    # main (same-TU redefinition would be a compile error).
    safe = include_rel.replace("\\", "\\\\").replace('"', '\\"')
    root = src_root.replace("\\", "\\\\").replace('"', '\\"')
    parts.append(f"#define main {_main_symbol(include_rel)}")
    parts.append(f'#include "{root}/{safe}"')
    parts.append("#undef main")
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
        _hex_decode_cpp(),
        _ch._utf8_valid_c(),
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
        _WORKER_EMIT_CPP,
        "static void cm_bad_spec(const char *msg) {",
        '    cm_emit_error("BadSpec", msg);',
        "}",
        "",
        "int main(void) {",
        "    size_t cap = 1 << 16, len = 0;",
        "    char *buf = (char *)malloc(cap + 1);",
        '    if (!buf) { cm_emit_error("ProtocolError", "out of memory"); return 2; }',
        "    size_t r;",
        "    while ((r = fread(buf + len, 1, cap - len, stdin)) > 0) {",
        "        len += r;",
        "        if (len >= CM_MAX_STDIN_PROTOCOL) break;",
        "        if (len == cap) {",
        "            cap *= 2;",
        "            if (cap > CM_MAX_STDIN_PROTOCOL + 1) cap = CM_MAX_STDIN_PROTOCOL + 1;",
        "            char *nb = (char *)realloc(buf, cap + 1);",
        "            if (!nb) { free(buf);",
        '                cm_emit_error("ProtocolError", "out of memory"); return 2; }',
        "            buf = nb;",
        "        }",
        "    }",
        "    buf[len] = 0;",
        "    char *p = buf;",
        "    char *nl = (char *)memchr(p, '\\n', len);",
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
        "    nl = (char *)memchr(p, '\\n', (buf + len) - p);",
        '    if (!nl) { free(buf); cm_bad_spec("missing argument count"); return 2; }',
        "    *nl = 0;",
        "    long nargs = strtol(p, NULL, 10);",
        f"    if (nargs != {len(sig.params)}) {{ free(buf);",
        '        cm_bad_spec("argument count mismatch"); return 2; }',
        "    p = nl + 1;",
        "    static char tags[CM_MAX_ARGS];",
        "    static char *payloads[CM_MAX_ARGS];",
        f"    if ({len(sig.params)} > CM_MAX_ARGS) {{ free(buf);",
        '        cm_bad_spec("too many arguments"); return 2; }',
        "    for (long i = 0; i < nargs; i++) {",
        '        if (p >= buf + len) { free(buf); cm_bad_spec("truncated argument"); return 2; }',
        "        tags[i] = *p++;",
        "        if (*p != '\\t') { free(buf); cm_bad_spec(\"malformed argument\"); return 2; }",
        "        p++;",
        "        nl = (char *)memchr(p, '\\n', (buf + len) - p);",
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
        if ptype.kind == "string":
            parts.append("    std::string " + f"v{i};")
        else:
            parts.append(f"    {ptype.decl} v{i};")
        parts.append("    {")
        parts.append(f"        const char *d{i} = payloads[{i}];")
        if ptype.kind == "int":
            parts.append(
                f"        if (tags[{i}] != 'i' && tags[{i}] != 'u') {{ free(buf);",
            )
            parts.append(
                f'            cm_emit_error("TypeError", "argument {i}: expected integer");'
            )
            parts.append("                return 0; }")
            conv = "strtoull" if ptype.is_unsigned else "strtoll"
            parts.append(f"        v{i} = ({ptype.decl})(tags[{i}] == 'u' ? {conv}(d{i}, NULL, 10)")
            parts.append(f"            : strtoll(d{i}, NULL, 10));")
        elif ptype.kind in ("float", "double"):
            parts.append(
                f"        if (tags[{i}] != 'd' && tags[{i}] != 'i' && tags[{i}] != 'u') {{",
            )
            parts.append(
                '            free(buf); cm_emit_error("TypeError", '
                f'"argument {i}: expected number"); return 0; }}'
            )
            parts.append(f"        v{i} = ({ptype.decl})strtod(d{i}, NULL);")
        elif ptype.kind == "bool":
            parts.append(
                f"        if (tags[{i}] != 'b') {{ free(buf);",
            )
            parts.append(
                f'            cm_emit_error("TypeError", "argument {i}: expected boolean");'
            )
            parts.append("                return 0; }")
            parts.append(f"        v{i} = (d{i}[0] == '1');")
        elif ptype.kind == "string":
            parts.append(f"        if (tags[{i}] == 's') {{")
            parts.append(f"            size_t n{i};")
            parts.append(f"            unsigned char *b{i} = cm_hex_decode(d{i}, &n{i});")
            parts.append(
                f"            if (!b{i}) {{ free(buf);",
            )
            parts.append(
                f'                cm_emit_error("BadLiteral", "argument {i}: malformed string");'
            )
            parts.append("                return 0; }")
            parts.append(f"            v{i} = std::string((const char *)b{i}, n{i});")
            parts.append("        } else {")
            parts.append('            free(buf); cm_emit_error("TypeError",')
            parts.append(f'                "argument {i}: expected string");')
            parts.append("            return 0;")
            parts.append("        }")
        elif ptype.kind == "cstring":
            parts.append(f"        if (tags[{i}] == 'n') {{ v{i} = NULL; }}")
            parts.append(f"        else if (tags[{i}] == 's') {{")
            parts.append(f"            size_t n{i};")
            parts.append(f"            unsigned char *b{i} = cm_hex_decode(d{i}, &n{i});")
            parts.append(
                f"            if (!b{i}) {{ free(buf);",
            )
            parts.append(
                f'                cm_emit_error("BadLiteral", "argument {i}: malformed string");'
            )
            parts.append("                return 0; }")
            parts.append(f"            v{i} = (char *)b{i};")
            parts.append("        } else {")
            parts.append('            free(buf); cm_emit_error("TypeError",')
            parts.append(f'                "argument {i}: expected string");')
            parts.append("            return 0;")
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
    parts += _child_report_cpp(sig, call_args)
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
        "        snprintf(msg, sizeof msg,",
        '                 "student code terminated by signal %d", WTERMSIG(status));',
        '        cm_emit_error("Crash", msg);',
        "    } else if (WIFEXITED(status) && WEXITSTATUS(status) != 0) {",
        '        cm_emit_error("Exit", "student code terminated with a nonzero status");',
        "    }",
        "    return 0;",
        "}",
        "",
    ]
    return "\n".join(parts)


def _child_report_cpp(sig: _Signature, call_args: str) -> list[str]:
    """C++ statements inside the forked child: call + tagged-JSON emit."""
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
        return [f"        cm_emit_stdstr({call});"]
    if ret.kind == "cstring":
        return [f"        cm_emit_cstr({call});"]
    raise AssertionError(f"unsupported return kind {ret.kind}")


# ---------------------------------------------------------------------------
# argument coercion → stdin protocol + overload selection
# ---------------------------------------------------------------------------


def _encode_arg_cpp(ctype: _CType, value: Any) -> tuple[str, str]:
    """Map a decoded literal onto the worker's stdin protocol.

    Same contract as ``c_harness._encode_arg`` with two C++ deltas:
    ``std::string`` parameters reject ``None`` (there is no null
    ``std::string``) while ``cstring`` accepts it as ``nullptr``.
    """
    if ctype.kind == "string":
        if value is None:
            raise _ArgTypeError("expected a string argument")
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
    if ctype.kind == "cstring":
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
    # Arithmetic/bool kinds share the C encoder verbatim.
    return _ch._encode_arg(ctype, value)


def _literal_kind(value: Any) -> str:
    """Coarse literal category for overload scoring."""
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, (str, bytes)):
        return "str"
    if value is None:
        return "none"
    return "other"


def _arg_score(ctype: _CType, value: Any) -> int:
    """Compatibility score of a literal for a parameter kind (0 = no).

    Scores mirror C++ overload preferences: exact literal-kind matches
    beat conversions, so ``int`` literals prefer ``int`` over
    ``float``/``double``, float literals prefer ``double`` over
    ``float``, and string literals prefer ``const char *`` over
    ``std::string`` (exact match vs user-defined conversion).
    """
    kind = _literal_kind(value)
    if ctype.kind == "int":
        return 3 if kind == "int" else 0
    if ctype.kind == "float":
        return 2 if kind in ("int", "float") else 0
    if ctype.kind == "double":
        return 3 if kind == "float" else 2 if kind == "int" else 0
    if ctype.kind == "bool":
        return 3 if kind == "bool" else 0
    if ctype.kind == "string":
        return 2 if kind == "str" else 0
    if ctype.kind == "cstring":
        if kind == "str":
            return 3
        return 1 if kind == "none" else 0
    return 0


def _arg_sources(case: dict[str, Any]) -> list[str]:
    """Extract literal source strings from a case's ``arguments``."""
    return [
        item.get("literal", "") if isinstance(item, dict) else item if isinstance(item, str) else ""
        for item in case.get("arguments") or []
    ]


def _decode_args(arg_sources: list[str]) -> tuple[list[Any] | None, dict[str, Any] | None]:
    """literal_eval every case argument; (values, worker-error)."""
    values: list[Any] = []
    for src in arg_sources:
        try:
            values.append(literals.literal_eval_source(src, where="argument"))
        except literals.LiteralError as exc:
            return None, {"ok": False, "error": {"type": "BadLiteral", "message": str(exc)}}
    return values, None


def _select_signature(
    candidates: list[_Candidate], values: list[Any]
) -> tuple[_Signature | None, dict[str, Any] | None]:
    """Pick the overload matching these argument literals.

    Returns (sig, None) or (None, worker-error dict). A candidate must
    match arity and accept every argument (score > 0); the unique
    highest total score wins — ties are ambiguous.
    """
    viable: list[tuple[int, int, _Signature]] = []
    for cand in candidates:
        sig = cand.sig
        if len(sig.params) != len(values):
            continue
        total = 0
        ok = True
        for ctype, value in zip(sig.params, values, strict=True):
            s = _arg_score(ctype, value)
            if s == 0:
                ok = False
                break
            total += s
        if ok:
            viable.append((total, cand.order, sig))
    if not viable:
        return None, {
            "ok": False,
            "error": {
                "type": "TypeError",
                "message": "no overload of the target function accepts these arguments",
            },
        }
    viable.sort(key=lambda t: (-t[0], t[1]))
    if len(viable) > 1 and viable[0][0] == viable[1][0]:
        return None, {
            "ok": False,
            "error": {
                "type": "AmbiguousFunction",
                "message": "argument types match multiple overloads",
            },
        }
    return viable[0][2], None


def _protocol_bytes_cpp(
    sig: _Signature, values: list[Any], nonce: str
) -> tuple[bytes | None, dict[str, Any] | None]:
    """Build the worker stdin protocol from decoded literals.

    The first line carries a per-case ``nonce`` the worker echoes in
    its result marker; the runner only accepts markers tagged with it,
    so student-spawned processes cannot forge results on stdout.
    """
    lines = [f"nonce {nonce}", str(len(sig.params))]
    for ctype, value in zip(sig.params, values, strict=True):
        try:
            tag, payload = _encode_arg_cpp(ctype, value)
        except _ArgTypeError as exc:
            return None, {"ok": False, "error": {"type": "TypeError", "message": str(exc)}}
        lines.append(f"{tag}\t{payload}")
    data = ("\n".join(lines) + "\n").encode("utf-8")
    if len(data) > MAX_STDIN_PROTOCOL:
        return None, {
            "ok": False,
            "error": {"type": "BadLiteral", "message": "arguments too large"},
        }
    return data, None


# ---------------------------------------------------------------------------
# function runner
# ---------------------------------------------------------------------------


def _build_function_worker_cpp(
    spec: dict[str, Any], sig: _Signature, timeout: float, max_output: int
) -> tuple[Path | None, dict[str, Any] | None, str | None]:
    """Generate + compile + link the worker; returns (binary, error, digest)."""
    sig_key = (sig.name, sig.source_rel, sig.ret.decl, tuple(p.decl for p in sig.params))
    # Stable digest (not Python's randomized hash()) so two overloads
    # can never collide into the same worker directory.
    sig_digest = hashlib.sha256(repr(sig_key).encode()).hexdigest()[:16]
    jt_dir = Path(spec["work_dir"]) / "jt" / f"fn-{_h._sanitize_test_id(sig.name)}-{sig_digest}"
    jt_dir.mkdir(parents=True, exist_ok=True)
    worker_cpp = jt_dir / "worker.cpp"
    worker_cpp.write_text(
        _worker_source_cpp(sig, sig.source_rel, str(spec["src_dir"])), encoding="utf-8"
    )
    worker_o = jt_dir / "worker.o"
    binary = jt_dir / "worker"
    objects = [str(p) for p in _objects(Path(spec.get("build_dir") or ""))]
    defining = _obj_for_source(Path(spec.get("build_dir") or ""), sig.source_rel)
    others = [o for o in objects if Path(o) != defining]
    env = _c_env(spec)
    compile_outcome = _run(
        [
            GXX,
            f"-std={CPP_STD}",
            "-O0",
            "-g",
            *_include_args(spec),
            "-c",
            str(worker_cpp),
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
        [GXX, "-o", str(binary), str(worker_o), *others, "-lm"],
        stdin=None,
        cwd=Path(spec["work_dir"]),
        env=env,
        timeout=min(timeout, 300.0),
        max_output=max_output,
    )
    if link["spawn_error"] or link["timed_out"] or link["exit_code"] != 0:
        return None, _link_failure(link), None
    return binary, None, _file_digest(binary)


def _run_function_cpp(
    spec: dict[str, Any],
    test: dict[str, Any],
    timeout: float,
    max_output: int,
    candidates_cache: dict[str, tuple[list[_Candidate] | None, str | None]],
    worker_cache: dict[
        tuple[str, _Signature], tuple[Path | None, dict[str, Any] | None, str | None]
    ],
) -> dict[str, Any]:
    target = str(test.get("target_function") or "")
    # ``main`` is renamed by the compile stage and calling it from the
    # worker would recurse into the worker's own entrypoint.
    if target == "main":
        return {"error": "function_not_found", "cases": []}
    if target not in candidates_cache:
        candidates_cache[target] = _discover_functions_cpp(spec, target)
    candidates, disc_err = candidates_cache[target]
    if disc_err or not candidates:
        return {"error": disc_err or "function_not_found", "cases": []}

    cases_out = []
    idle_outcome: dict[str, Any] = {
        "exit_code": 0,
        "stdout": "",
        "stderr": "",
        "timed_out": False,
        "output_exceeded": False,
        "spawn_error": None,
        "truncated": False,
    }
    for case_index, case in enumerate(test.get("cases") or []):
        arg_sources = _arg_sources(case)
        sig = candidates[0].sig
        worker: dict[str, Any] | None = None
        outcome: dict[str, Any] | None = None
        stdin_bytes: bytes | None = None

        values, dec_err = _decode_args(arg_sources)
        if dec_err is not None:
            worker = dec_err
        else:
            selected, sel_err = _select_signature(candidates, values or [])
            if sel_err is not None:
                worker = sel_err
            else:
                assert selected is not None and values is not None
                sig = selected
                nonce = secrets.token_hex(16)
                stdin_bytes, proto_err = _protocol_bytes_cpp(sig, values, nonce)
                if proto_err is not None:
                    worker = proto_err
                else:
                    key = (target, sig)
                    if key not in worker_cache:
                        worker_cache[key] = _build_function_worker_cpp(
                            spec, sig, timeout, max_output
                        )
                    binary, build_err, digest = worker_cache[key]
                    if binary is None:
                        err = build_err or {}
                        worker = {
                            "ok": False,
                            "error": {
                                "type": "LinkError",
                                "message": str(err.get("stderr") or "worker build failed")[:2000],
                            },
                        }
                        outcome = {
                            "exit_code": err.get("exit_code"),
                            "stdout": err.get("stdout") or "",
                            "stderr": err.get("stderr") or "",
                            "timed_out": err.get("timed_out", False),
                            "output_exceeded": err.get("output_exceeded", False),
                            "spawn_error": err.get("spawn_error"),
                            "truncated": err.get("truncated", False),
                        }
                    elif _binary_intact(binary, digest):
                        outcome = _run(
                            [str(binary)],
                            stdin=stdin_bytes,
                            cwd=Path(spec["work_dir"]),
                            env=_c_env(spec),
                            timeout=timeout,
                            max_output=max_output,
                            marker_prefix=_h.RESULT_MARKER + nonce + " ",
                        )
                        worker = _ch._extract_worker(outcome, nonce)
                    else:
                        outcome = _tampered_outcome()
                        worker = {
                            "ok": False,
                            "error": {
                                "type": "TamperedBinary",
                                "message": "worker binary was modified after linking",
                            },
                        }
        if outcome is None:
            outcome = idle_outcome
        assert worker is not None
        _trace_cpp_function(sig, target, arg_sources, case_index, outcome, worker)
        cases_out.append(
            {
                "arguments": arg_sources,
                "worker": worker,
                "exit_code": outcome.get("exit_code"),
                "stdout": (outcome.get("stdout") or "")[:2000],
                "stderr": (outcome.get("stderr") or "")[:2000],
                "timed_out": outcome.get("timed_out", False),
                "output_exceeded": outcome.get("output_exceeded", False),
                "spawn_error": outcome.get("spawn_error"),
                "truncated": outcome.get("truncated", False),
            }
        )
    rels = {c.sig.source_rel for c in candidates}
    result: dict[str, Any] = {"cases": cases_out, "target_function": target}
    if len(rels) == 1:
        result["file"] = rels.pop()
    return result


# ---------------------------------------------------------------------------
# tracing + main entry
# ---------------------------------------------------------------------------


def _trace_cpp_unit(test_id: str, outcome: dict[str, Any]) -> None:
    body = [f"exit: {_h._outcome_status(outcome)}"]
    body.extend(_h._output_excerpts(outcome))
    cases = outcome.get("cases") or []
    if cases:
        body.append(f"cases: {len(cases)}")
        for c in cases[:20]:
            body.append(f"  {c.get('name')}: {c.get('status')}")
    _h._trace_block(f"unit test {test_id} (cpp/gtest)", body)


def _trace_cpp_cli(
    entrypoint: str, case: dict[str, Any], index: int, outcome: dict[str, Any]
) -> None:
    body = [
        f"cmd: {entrypoint} {' '.join(str(a) for a in case.get('args') or [])}",
        f"exit: {_h._outcome_status(outcome)}",
    ]
    body.extend(_h._output_excerpts(outcome))
    _h._trace_block(f"cli test case {index}", body)


def _trace_cpp_function(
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


def _freeze_requirements_cpp(spec: dict[str, Any]) -> str:
    """C++ projects have no resolvable dependencies — the frozen set is empty."""
    del spec
    return ""


def run(spec_path: str) -> dict[str, Any]:
    spec = _h._load_spec(spec_path)
    spec["language"] = "cpp"
    max_output = int(spec.get("max_output_bytes") or DEFAULT_MAX_OUTPUT)
    tests = spec.get("tests") or []
    resolved_requirements = _freeze_requirements_cpp(spec)

    candidates_cache: dict[str, tuple[list[_Candidate] | None, str | None]] = {}
    # worker_cache keys are (target, signature) so overloads each get
    # their own generated worker.
    worker_cache: dict[
        tuple[str, _Signature], tuple[Path | None, dict[str, Any] | None, str | None]
    ] = {}
    results: list[dict[str, Any]] = []
    jt_root = Path(spec["work_dir"]) / "jt"

    # ``/work/jt`` is a small tmpfs: count how many tests still need each
    # function target so worker directories can be reclaimed as soon as
    # the last test targeting it finishes.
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
                outcome = _run_unit_test_cpp(spec, test, timeout, max_output)
                _trace_cpp_unit(test_id, outcome)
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
                base.update(_run_cli_cpp(spec, test, timeout, max_output))
            elif kind == "function":
                fn_result = _run_function_cpp(
                    spec, test, timeout, max_output, candidates_cache, worker_cache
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
                # Drop every cached worker for this target (overloads
                # included) and remove their directories.
                for key in [k for k in worker_cache if k[0] == target]:
                    entry = worker_cache.pop(key)
                    if entry[0] is not None:
                        shutil.rmtree(entry[0].parent, ignore_errors=True)
                candidates_cache.pop(target, None)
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
        sys.stderr.write("usage: cpp_harness.py <spec.json>\n")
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
