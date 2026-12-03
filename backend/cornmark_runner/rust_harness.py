"""In-sandbox harness for Rust submissions (runs inside gVisor).

Mirrors :mod:`cornmark_runner.haskell_harness`: a trusted Python control
plane generates a Cargo project and drives ``cargo``; student code only
ever executes as compiled Rust binaries/tests under the same isolation
(ADR 0108).

- Project — ``/work/home/proj`` is generated once per run: student
  ``.rs`` files are copied under ``src/`` preserving archive-relative
  paths, ``Cargo.toml`` carries the normalized ``dependencies.txt``
  entries verbatim under ``[dependencies]``, the package-stage
  ``Cargo.lock`` seeds resolution, and (only when a ``unit_test`` exists)
  ``src/cornmark_lib.rs`` declares one ``#[path]`` ``pub mod`` per member
  so integration tests can ``use cornmark_student::<module>::…``.
- ``unit_test`` — the instructor source lands at
  ``tests/cm_ut_<id>.rs`` and runs via
  ``cargo test --offline --test cm_ut_<id>``; ``test NAME ... STATUS``
  lines map to harness case dicts.
- ``cli`` — the entrypoint ``.rs`` (explicit or sole file-scope
  ``fn main``) becomes ``src/bin/cm_cli_<id>.rs`` containing only
  ``include!("../<entrypoint>")``, so the file is the bin's crate root
  and ``mod``/``crate::`` resolution matches a real Cargo binary. The
  built binary runs once per case.
- ``function`` — a file-scope ``fn`` with a supported signature subset
  is discovered by source scanning; a generated bin
  ``src/bin/cm_fn_<id>.rs`` ``include!``s the defining file inside
  ``mod inner`` (private items callable), re-declares every member as a
  ``#[path]`` module so ``crate::`` paths resolve, and contains a
  std-only JSON codec + typed shim that reads ``{nonce, arguments}`` on
  stdin, converts tagged-JSON literals to the signature's Rust types,
  calls the function under ``catch_unwind``, and emits the shared
  nonce-tagged ``__CORNMARK_RESULT__`` marker.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from cornmark_runner import harness as _h
from cornmark_runner import literals

DEFAULT_MAX_OUTPUT = _h.DEFAULT_MAX_OUTPUT
RESULT_MARKER = _h.RESULT_MARKER
CARGO = "cargo"

# Cargo state lives on the run-environment bind (exec_env sets these;
# _worker_env inherits the process environment).
_LOCK_FILE = "cornmark.lock"
_DEPS_FILE = "dependencies.txt"


# ---------------------------------------------------------------------------
# env / subprocess helpers (same shape as the other compiled harnesses)
# ---------------------------------------------------------------------------


def _rust_env(spec: dict[str, Any]) -> dict[str, str]:
    env = _h._worker_env(spec)
    # Cargo writes CARGO_HOME/target outside the project; pin them under
    # the run's writable home so builds land where _built_binary looks
    # even when the caller did not export the production exec_env vars.
    home = Path(spec["work_dir"]) / "home"
    env.setdefault("CARGO_HOME", str(home / "cargo"))
    env.setdefault("CARGO_TARGET_DIR", str(home / "target"))
    return env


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


# ---------------------------------------------------------------------------
# Rust source scanning
# ---------------------------------------------------------------------------

_IDENT_START = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_")
_IDENT_PART = _IDENT_START | set("0123456789")

_RUST_KEYWORDS = {
    "as",
    "async",
    "await",
    "break",
    "const",
    "continue",
    "crate",
    "dyn",
    "else",
    "enum",
    "extern",
    "false",
    "fn",
    "for",
    "if",
    "impl",
    "in",
    "let",
    "loop",
    "match",
    "mod",
    "move",
    "mut",
    "pub",
    "ref",
    "return",
    "self",
    "Self",
    "static",
    "struct",
    "super",
    "trait",
    "true",
    "try",
    "type",
    "unsafe",
    "use",
    "where",
    "while",
    "abstract",
    "become",
    "box",
    "do",
    "final",
    "macro",
    "override",
    "priv",
    "typeof",
    "unsized",
    "virtual",
    "yield",
}


def _strip_rs(text: str) -> str:
    """Blank comments/strings/chars while preserving newlines and length.

    Handles ``//`` line comments, *nested* ``/* */`` block comments,
    normal/byte strings, raw strings (``r"…"``, ``r#"…"#``, ``br##"…"##``),
    and char literals vs lifetimes (``'a`` is not a char literal).
    """
    out = list(text)
    i, n = 0, len(text)

    def blank(j: int) -> None:
        if text[j] != "\n":
            out[j] = " "

    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        # line comment
        if c == "/" and nxt == "/":
            j = i
            while j < n and text[j] != "\n":
                blank(j)
                j += 1
            i = j
            continue
        # block comment (nested)
        if c == "/" and nxt == "*":
            depth = 1
            blank(i)
            blank(i + 1)
            i += 2
            while i < n and depth:
                if text[i] == "/" and i + 1 < n and text[i + 1] == "*":
                    depth += 1
                    blank(i)
                    blank(i + 1)
                    i += 2
                elif text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    depth -= 1
                    blank(i)
                    blank(i + 1)
                    i += 2
                else:
                    blank(i)
                    i += 1
            continue
        # raw string: optional b, r, then #* then "
        if c in "rb" and nxt in '"#':
            j = i + 1
            hashes = 0
            if text[j] == "r" and j + 1 < n and (text[j + 1] == '"' or text[j + 1] == "#"):
                j += 1
                while j < n and text[j] == "#":
                    hashes += 1
                    j += 1
                if j < n and text[j] == '"':
                    # blank through closing "#*hashes
                    k = j + 1
                    close = '"' + "#" * hashes
                    end = text.find(close, k)
                    stop = n if end < 0 else end + len(close)
                    while i < stop:
                        blank(i)
                        i += 1
                    continue
            # not a raw string — fall through to normal handling
        if c == '"':
            blank(i)
            i += 1
            while i < n:
                if text[i] == "\\" and i + 1 < n:
                    blank(i)
                    blank(i + 1)
                    i += 2
                    continue
                if text[i] == '"':
                    blank(i)
                    i += 1
                    break
                blank(i)
                i += 1
            continue
        if c == "'":
            # char literal: '\<esc>' or '<c>' ; otherwise a lifetime/label
            j = i + 1
            is_char = False
            if j < n and text[j] == "\\":
                # '\n', '\u{...}', '\\' … scan to closing quote
                k = j + 1
                while k < n and text[k] != "'" and text[k] != "\n":
                    k += 1
                if k < n and text[k] == "'":
                    is_char = True
                    end = k + 1
            elif j + 1 < n and text[j + 1] == "'" and text[j] != "\n":
                is_char = True
                end = j + 2
            if is_char:
                while i < end:
                    blank(i)
                    i += 1
                continue
            # lifetime/label — leave text (contains no braces)
            i += 1
            continue
        i += 1
    return "".join(out)


def _iter_rs_files(src_dir: Path) -> list[Path]:
    # Intake accepts any ``.rs`` casing via ``name.lower().endswith``;
    # ``Path.suffix`` is empty for a dotfile named exactly ``.rs``, so
    # match on the full name to see the same set.
    return sorted(p for p in src_dir.rglob("*") if p.is_file() and p.name.lower().endswith(".rs"))


def _module_name_for(rel: str, taken: set[str]) -> str:
    """Deterministic crate-module name for an archive-relative ``.rs`` path.

    File stem sanitized to a Rust ident; keywords get a trailing ``_``;
    collisions (``foo-bar.rs`` vs ``foo_bar.rs``, or same stem in
    different dirs) get ``_2``, ``_3``… suffixes in sorted-path order.
    """
    stem = Path(rel).stem
    name = re.sub(r"[^A-Za-z0-9_]", "_", stem) or "x"
    if name[0].isdigit():
        name = "_" + name
    if name in _RUST_KEYWORDS:
        name += "_"
    candidate = name
    k = 2
    while candidate in taken:
        candidate = f"{name}_{k}"
        k += 1
    taken.add(candidate)
    return candidate


def _member_modules(src_dir: Path) -> list[tuple[str, str, Path]]:
    """``(relpath, module_name, path)`` for every submitted ``.rs`` file."""
    files = _iter_rs_files(src_dir)
    taken: set[str] = set()
    out = []
    for path in files:
        rel = str(path.relative_to(src_dir))
        out.append((rel, _module_name_for(rel, taken), path))
    return out


# --- file-scope fn discovery ----------------------------------------------


@dataclass(frozen=True)
class RsType:
    """A validated subset type; ``kind`` drives codegen."""

    kind: str  # bool|int|uint|isize|usize|float|string|str|option|vec|unit
    bits: int = 0
    inner: RsType | None = field(default=None, compare=True)

    def dedupe_key(self) -> str:
        if self.kind in ("option", "vec") and self.inner is not None:
            return f"{self.kind}<{self.inner.dedupe_key()}>"
        if self.kind in ("int", "uint", "float"):
            return f"{self.kind}{self.bits}"
        return self.kind


_INT_TYPES = {
    "i8": ("int", 8),
    "i16": ("int", 16),
    "i32": ("int", 32),
    "i64": ("int", 64),
    "isize": ("isize", 64),
    "u8": ("uint", 8),
    "u16": ("uint", 16),
    "u32": ("uint", 32),
    "u64": ("uint", 64),
    "usize": ("usize", 64),
}
_FLOAT_TYPES = {"f32": 32, "f64": 64}
_PRIMITIVE_NAMES = set(_INT_TYPES) | set(_FLOAT_TYPES) | {"bool", "String"}
_COMPOSITE_NAMES = {"Option", "Vec"}
_MAX_TYPE_DEPTH = 4


def _last_segment(path: str) -> str:
    return path.rsplit("::", 1)[-1].strip()


def _supported_type_base(base: str) -> bool:
    """Only bare names or ``std``/``alloc``/``core`` paths may denote the
    supported subset types — ``mycrate::Vec`` is a different type and
    must surface as ``unsupported_signature``, not a compile error."""
    if "::" not in base:
        return True
    root = base.lstrip(":").split("::", 1)[0]
    return root in {"std", "alloc", "core"}


def _parse_rs_type(text: str, *, allow_borrow: bool, depth: int = 0) -> RsType | None:
    """Parse the documented signature-subset type grammar.

    Accepts primitives, ``bool``, ``String``, ``Option<T>``/``Vec<T>``
    (qualified ``std::``/``alloc::`` paths allowed), ``&str``/lifetimed
    ``&'a str`` (parameters only), and ``()``. Everything else —
    generics beyond one arg, tuples, arrays, slices, other idents —
    returns ``None`` (→ ``unsupported_signature``).
    """
    s = text.strip()
    if not s:
        return None
    if s == "()":
        return RsType("unit")
    if s.startswith("&"):
        if not allow_borrow:
            return None
        rest = s[1:].strip()
        m = re.match(r"^'[A-Za-z_][A-Za-z0-9_]*\s+", rest)
        if m:
            rest = rest[m.end() :].strip()
        # Only plain `str` (optionally lifetime-qualified) is accepted —
        # `&String`, `&Vec`, `&&str`, references to user types are out.
        if rest == "str":
            return RsType("str")
        return None
    # Split optional generic argument list at top level.
    base = s
    arg_text: str | None = None
    depth_angle = 0
    for idx, ch in enumerate(s):
        if ch == "<":
            if depth_angle == 0:
                base = s[:idx]
                # find matching '>' — must be the final char
                d = 0
                for j in range(idx, len(s)):
                    if s[j] == "<":
                        d += 1
                    elif s[j] == ">":
                        d -= 1
                        if d == 0:
                            if s[j + 1 :].strip():
                                return None
                            arg_text = s[idx + 1 : j]
                            break
                else:
                    return None
                break
        elif ch in ")]}":
            return None
    if not _supported_type_base(base):
        return None
    name = _last_segment(base)
    if arg_text is None:
        if name in _INT_TYPES:
            kind, bits = _INT_TYPES[name]
            return RsType(kind, bits)
        if name in _FLOAT_TYPES:
            return RsType("float", _FLOAT_TYPES[name])
        if name == "bool":
            return RsType("bool")
        if name == "String":
            return RsType("string")
        if name == "str":
            return None  # unsized bare str
        return None
    # composite: exactly one type argument, depth-capped
    if depth + 1 > _MAX_TYPE_DEPTH:
        return None
    inner = _parse_rs_type(arg_text, allow_borrow=False, depth=depth + 1)
    if inner is None:
        return None
    if name == "Option":
        return RsType("option", inner=inner)
    if name == "Vec":
        return RsType("vec", inner=inner)
    return None


def _type_rust_name(t: RsType) -> str:
    """Rust spelling used in generated decoder/encoder signatures."""
    if t.kind == "bool":
        return "bool"
    if t.kind in ("int", "uint", "isize", "usize"):
        return (
            {8: "i8", 16: "i16", 32: "i32", 64: "i64"}.get(t.bits, "i64")
            if t.kind == "int"
            else (
                {8: "u8", 16: "u16", 32: "u32", 64: "u64"}.get(t.bits, "u64")
                if t.kind == "uint"
                else ("isize" if t.kind == "isize" else "usize")
            )
        )
    if t.kind == "float":
        return "f32" if t.bits == 32 else "f64"
    if t.kind in ("string", "str"):
        return "String"
    if t.kind == "unit":
        return "()"
    inner = _type_rust_name(t.inner)  # type: ignore[arg-type]
    return f"Option<{inner}>" if t.kind == "option" else f"Vec<{inner}>"


def _rs_str(s: str) -> str:
    """Escape a path for embedding in a generated Rust string literal."""
    return s.replace("\\", "\\\\").replace('"', '\\"')


# --- signature scanner -----------------------------------------------------

_QUALIFIER_RE = re.compile(r"\b(unsafe|extern|const|async)\b")
_ITEM_BOUNDARY = set(";{}")
_FORBIDDEN_PREV = set("=,:(&*<")


def _fn_items(text: str) -> list[tuple[int, str, int]]:
    """``(pos, name, header_end)`` for ``fn name`` items at brace/paren/
    bracket depth 0 in *stripped* source. ``header_end`` is the index of
    the first ``{`` or ``;`` after the signature."""
    items: list[tuple[int, str, int]] = []
    brace = paren = bracket = 0
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "{":
            brace += 1
        elif ch == "}":
            brace = max(0, brace - 1)
        elif ch == "(":
            paren += 1
        elif ch == ")":
            paren = max(0, paren - 1)
        elif ch == "[":
            bracket += 1
        elif ch == "]":
            bracket = max(0, bracket - 1)
        elif (
            ch == "f"
            and text.startswith("fn", i)
            and (i == 0 or text[i - 1] not in _IDENT_PART)
            and brace == 0
            and paren == 0
            and bracket == 0
        ):
            j = i + 2
            while j < n and text[j] in " \t\r\n":
                j += 1
            m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", text[j:])
            if m:
                # ensure 'fn' isn't part of a longer ident (e.g. 'afn')
                name = m.group(0)
                items.append((i, name, j + len(name)))
                i = j + len(name)
                continue
        i += 1
    # header_end: first '{' or ';' after the params close — computed by
    # caller via _parse_fn_header; store name-end position instead.
    return [(pos, name, end) for pos, name, end in items]


@dataclass(frozen=True)
class RsParam:
    name: str
    ty: RsType
    orig: str  # original type spelling


@dataclass(frozen=True)
class RsFunction:
    name: str
    module: str
    relpath: str
    params: list[RsParam]
    ret: RsType  # unit kind when no return type
    ret_orig: str


def _parse_fn_header(code: str, name_end: int) -> tuple[list[RsParam], RsType, str] | None:
    """Parse ``(params) [-> ret]`` starting just after the fn name.

    Returns (params, return_type, return_orig) or None when the header
    is outside the supported subset (generics, where, self, patterns,
    unsupported types, declarations without a body handled by caller).
    """
    n = len(code)
    i = name_end
    # generic parameter list -> unsupported
    while i < n and code[i] in " \t\r\n":
        i += 1
    if i < n and code[i] == "<":
        return None
    if i >= n or code[i] != "(":
        return None
    # find matching close paren
    depth = 0
    j = i
    while j < n:
        if code[j] == "(":
            depth += 1
        elif code[j] == ")":
            depth -= 1
            if depth == 0:
                break
        j += 1
    if j >= n:
        return None
    params_text = code[i + 1 : j]
    i = j + 1
    # return type / where / body-start
    k = i
    while k < n and code[k] in " \t\r\n":
        k += 1
    ret_ty = RsType("unit")
    ret_orig = "()"
    if code.startswith("->", k):
        k += 2
        # capture until top-level '{' or ';' or ' where'
        start = k
        d_angle = d_paren = 0
        end = n
        while k < n:
            ch = code[k]
            if ch == "<":
                d_angle += 1
            elif ch == ">":
                d_angle = max(0, d_angle - 1)
            elif ch == "(":
                d_paren += 1
            elif ch == ")":
                d_paren = max(0, d_paren - 1)
            elif ch in "{;" and d_angle == 0 and d_paren == 0:
                end = k
                break
            k += 1
        seg = code[start:end].strip()
        if " where" in f" {seg} " or seg.startswith("where"):
            return None
        ret_ty_p = _parse_rs_type(seg, allow_borrow=False)
        if ret_ty_p is None:
            return None
        ret_ty = ret_ty_p
        ret_orig = seg
        i = end
    else:
        i = k
    # body must follow ('{' or ';' — ';' declarations are unusable)
    while i < n and code[i] in " \t\r\n":
        i += 1
    if i >= n or code[i] != "{":
        return None
    # params
    params: list[RsParam] = []
    if params_text.strip():
        for raw in _split_top_commas(params_text):
            p = raw.strip()
            if not p:
                return None
            m = re.match(r"^(?:mut\s+|ref\s+)*([A-Za-z_][A-Za-z0-9_]*|_)\s*:\s*(.+)$", p, re.S)
            if not m:
                return None
            pname, ptype = m.group(1), m.group(2).strip()
            ty = _parse_rs_type(ptype, allow_borrow=True)
            if ty is None:
                return None
            params.append(RsParam(name=pname, ty=ty, orig=ptype))
    return params, ret_ty, ret_orig


def _split_top_commas(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    cur: list[str] = []
    for ch in text:
        if ch in "(<[":
            depth += 1
        elif ch in ")>]":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return parts


def _classify_fn(code: str, pos: int, name_end: int) -> tuple[list[RsParam], RsType, str] | None:
    """Return the parsed signature, or None when unsupported.

    Distinguishes item fns from fn-pointer types via the preceding
    character and qualifier scan of the current item's header segment.
    """
    # previous non-ws char must not suggest a type/expression context
    j = pos - 1
    while j >= 0 and code[j] in " \t\r\n":
        j -= 1
    if j >= 0 and code[j] in _FORBIDDEN_PREV:
        return None
    # qualifiers: scan the current top-level item segment for
    # unsafe/extern/const/async — boundary is the last ; { } before pos
    b = pos - 1
    while b >= 0 and code[b] not in _ITEM_BOUNDARY:
        b -= 1
    segment = code[b + 1 : pos]
    if _QUALIFIER_RE.search(segment):
        return None
    parsed = _parse_fn_header(code, name_end)
    if parsed is None:
        return None
    return parsed


def _discover_function(spec: dict[str, Any], name: str) -> tuple[RsFunction | None, str | None]:
    src_root = Path(spec["src_dir"])
    target_module = None
    fname = name
    if "::" in name:
        target_module, _, fname = name.partition("::")
    members = _member_modules(src_root)
    # Count same-name file-scope ``fn`` items before classifying: two
    # modules can each define ``fn add`` where only one has a supported
    # signature, and a bare ``add`` target is still ambiguous — the
    # caller must qualify with ``module::name``.
    candidates = 0
    in_scope: list[tuple[str, str, Path, str]] = []
    for rel, mod, path in members:
        if target_module is not None and mod != target_module:
            continue
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        code = _strip_rs(raw)
        in_scope.append((rel, mod, path, code))
        for _pos, fmatch, _end in _fn_items(code):
            if fmatch == fname:
                candidates += 1
    if candidates > 1:
        return None, "ambiguous_function"
    found: list[RsFunction] = []
    saw_bad = False
    for rel, mod, _path, code in in_scope:
        for pos, fmatch, name_end in _fn_items(code):
            if fmatch != fname:
                continue
            classified = _classify_fn(code, pos, name_end)
            if classified is None:
                saw_bad = True
                continue
            params, ret_ty, ret_orig = classified
            found.append(
                RsFunction(
                    name=fname,
                    module=mod,
                    relpath=rel,
                    params=params,
                    ret=ret_ty,
                    ret_orig=ret_orig,
                )
            )
    if len(found) == 1:
        return found[0], None
    if target_module is not None and not any(mod == target_module for _, mod, _ in members):
        return None, "function_not_found"
    return None, "unsupported_signature" if saw_bad else "function_not_found"


def _has_file_scope_fn(text: str, name: str) -> bool:
    code = _strip_rs(text)
    for pos, fname, name_end in _fn_items(code):
        if fname == name and _classify_fn(code, pos, name_end) is not None:
            return True
    # a `fn main` with an exotic-but-legal signature (e.g. -> Result)
    # still counts as an entrypoint; fall back to an unclassified match.
    for pos, fname, _ in _fn_items(code):
        if fname == name:
            j = pos - 1
            while j >= 0 and code[j] in " \t\r\n":
                j -= 1
            if j < 0 or code[j] not in _FORBIDDEN_PREV:
                return True
    return False


# ---------------------------------------------------------------------------
# generated Cargo project
# ---------------------------------------------------------------------------

_PROJ = "proj"

_CARGO_TOML_LIB = """\
[package]
name = "cornmark_student"
version = "0.0.0"
edition = "2021"

[lib]
name = "cornmark_student"
path = "src/{lib_name}"

[dependencies]
"""

_CARGO_TOML_NOLIB = """\
[package]
name = "cornmark_student"
version = "0.0.0"
edition = "2021"

[dependencies]
"""


def _ensure_project(spec: dict[str, Any], state: dict[str, Any]) -> tuple[Path | None, str | None]:
    """Generate ``/work/home/proj`` once per run; cached in ``state``."""
    if "proj" in state:
        return state["proj"], state.get("proj_error")
    work = Path(spec["work_dir"])
    home = work / "home"
    proj = home / _PROJ
    src = Path(spec["src_dir"])
    try:
        if proj.exists():
            shutil.rmtree(proj)
        src_out = proj / "src"
        src_out.mkdir(parents=True)
        members = _member_modules(src)
        for _rel, _mod, path in members:
            rel = path.relative_to(src)
            dst = src_out / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dst)
        has_unit = any(t.get("kind") == "unit_test" for t in spec.get("tests") or [])
        deps = ""
        dep_file = home / _DEPS_FILE
        if dep_file.is_file():
            deps = dep_file.read_text(encoding="utf-8", errors="replace")[:65536]
        lib_name = "cornmark_lib.rs"
        if has_unit:
            # A submitted top-level cornmark_lib.rs would collide with
            # the generated lib (self-referential module); pick a free
            # generated name instead.
            member_rels = {str(path.relative_to(src)) for _r, _m, path in members}
            while lib_name in member_rels:
                lib_name = lib_name.replace(".rs", "_gen.rs")
        header = _CARGO_TOML_LIB.format(lib_name=lib_name) if has_unit else _CARGO_TOML_NOLIB
        (proj / "Cargo.toml").write_text(header + deps, encoding="utf-8")
        if has_unit:
            lib_lines = [
                "// Generated by cornmark_runner.rust_harness — one module per",
                "// submitted .rs member so integration tests can reach",
                "// cornmark_student::<module>::<item>.",
            ]
            for mrel, mmod, _mpath in members:
                lib_lines.append(f'#[path = "{mrel}"] pub mod {mmod};')
            (src_out / lib_name).write_text("\n".join(lib_lines) + "\n", encoding="utf-8")
        lock = home / _LOCK_FILE
        if lock.is_file():
            shutil.copy2(lock, proj / "Cargo.lock")
        state["proj"] = proj
        return proj, None
    except OSError as exc:
        state["proj"] = None
        state["proj_error"] = f"project setup failed: {exc}"
        return None, state["proj_error"]


def _cargo_target_dir(spec: dict[str, Any]) -> Path:
    import os

    env_dir = os.environ.get("CARGO_TARGET_DIR")
    if env_dir:
        return Path(env_dir)
    return Path(spec["work_dir"]) / "home" / "target"


def _built_binary(spec: dict[str, Any], name: str) -> Path:
    return _cargo_target_dir(spec) / "debug" / name


# ---------------------------------------------------------------------------
# generated worker source (std-only JSON codec + typed shim)
# ---------------------------------------------------------------------------

_RS_CODEC = r"""
#[derive(Clone, Debug)]
enum J { Null, Bool(bool), Num(String), Str(String), Arr(Vec<J>), Obj(Vec<(String, J)>) }

struct P<'a> { b: &'a [u8], i: usize }

impl<'a> P<'a> {
    fn ws(&mut self) {
        while self.i < self.b.len() && matches!(self.b[self.i], b' ' | b'\t' | b'\n' | b'\r') { self.i += 1; }
    }
    fn peek(&self) -> Option<u8> { self.b.get(self.i).copied() }
    fn value(&mut self) -> Result<J, String> {
        self.ws();
        match self.peek() {
            Some(b'{') => self.obj(),
            Some(b'[') => self.arr(),
            Some(b'"') => Ok(J::Str(self.string()?)),
            Some(b't') => { self.lit("true")?; Ok(J::Bool(true)) }
            Some(b'f') => { self.lit("false")?; Ok(J::Bool(false)) }
            Some(b'n') => { self.lit("null")?; Ok(J::Null) }
            Some(_) => self.number(),
            None => Err("unexpected end".into()),
        }
    }
    fn lit(&mut self, w: &str) -> Result<(), String> {
        if self.b[self.i..].starts_with(w.as_bytes()) { self.i += w.len(); Ok(()) } else { Err("bad literal".into()) }
    }
    fn obj(&mut self) -> Result<J, String> {
        self.i += 1;
        let mut out = Vec::new();
        self.ws();
        if self.peek() == Some(b'}') { self.i += 1; return Ok(J::Obj(out)); }
        loop {
            self.ws();
            let k = self.string()?;
            self.ws();
            if self.peek() != Some(b':') { return Err("expected ':'".into()); }
            self.i += 1;
            let v = self.value()?;
            out.push((k, v));
            self.ws();
            match self.peek() {
                Some(b',') => { self.i += 1; }
                Some(b'}') => { self.i += 1; return Ok(J::Obj(out)); }
                _ => return Err("expected ',' or '}'".into()),
            }
        }
    }
    fn arr(&mut self) -> Result<J, String> {
        self.i += 1;
        let mut out = Vec::new();
        self.ws();
        if self.peek() == Some(b']') { self.i += 1; return Ok(J::Arr(out)); }
        loop {
            out.push(self.value()?);
            self.ws();
            match self.peek() {
                Some(b',') => { self.i += 1; }
                Some(b']') => { self.i += 1; return Ok(J::Arr(out)); }
                _ => return Err("expected ',' or ']'".into()),
            }
        }
    }
    fn hex4(&mut self) -> Result<u32, String> {
        if self.i + 4 > self.b.len() { return Err("bad \\u escape".into()); }
        let s = std::str::from_utf8(&self.b[self.i..self.i + 4]).map_err(|_| "bad \\u".to_string())?;
        let v = u32::from_str_radix(s, 16).map_err(|_| "bad \\u".to_string())?;
        self.i += 4;
        Ok(v)
    }
    fn string(&mut self) -> Result<String, String> {
        if self.peek() != Some(b'"') { return Err("expected string".into()); }
        self.i += 1;
        let mut out = String::new();
        loop {
            let c = self.peek().ok_or("unterminated string")?;
            self.i += 1;
            match c {
                b'"' => return Ok(out),
                b'\\' => {
                    let e = self.peek().ok_or("bad escape")?;
                    self.i += 1;
                    match e {
                        b'"' => out.push('"'),
                        b'\\' => out.push('\\'),
                        b'/' => out.push('/'),
                        b'b' => out.push('\u{8}'),
                        b'f' => out.push('\u{c}'),
                        b'n' => out.push('\n'),
                        b'r' => out.push('\r'),
                        b't' => out.push('\t'),
                        b'u' => {
                            let mut cp = self.hex4()?;
                            if (0xD800..0xDC00).contains(&cp) {
                                if self.peek() == Some(b'\\') {
                                    self.i += 1;
                                    if self.peek() == Some(b'u') {
                                        self.i += 1;
                                        let lo = self.hex4()?;
                                        if (0xDC00..0xE000).contains(&lo) {
                                            cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                                        } else { return Err("bad surrogate".into()); }
                                    } else { return Err("bad surrogate".into()); }
                                } else { return Err("bad surrogate".into()); }
                            }
                            out.push(char::from_u32(cp).ok_or("bad \\u")?);
                        }
                        _ => return Err("bad escape".into()),
                    }
                }
                _ => {
                    // collect UTF-8 sequence
                    let start = self.i - 1;
                    let len = utf8_len(c);
                    let end = (start + len).min(self.b.len());
                    let s = std::str::from_utf8(&self.b[start..end]).map_err(|_| "bad utf8")?;
                    out.push_str(s);
                    self.i = end;
                }
            }
        }
    }
    fn number(&mut self) -> Result<J, String> {
        let start = self.i;
        while let Some(c) = self.peek() {
            if matches!(c, b'0'..=b'9' | b'-' | b'+' | b'.' | b'e' | b'E') { self.i += 1; } else { break; }
        }
        let s = std::str::from_utf8(&self.b[start..self.i]).map_err(|_| "bad number")?;
        if s.is_empty() { return Err("bad number".into()); }
        Ok(J::Num(s.to_string()))
    }
}

fn utf8_len(b: u8) -> usize {
    if b < 0x80 { 1 } else if b >> 5 == 0b110 { 2 } else if b >> 4 == 0b1110 { 3 } else { 4 }
}

fn cm_parse(input: &str) -> Result<J, String> {
    let mut p = P { b: input.as_bytes(), i: 0 };
    let v = p.value()?;
    p.ws();
    if p.i != p.b.len() { return Err("trailing data".into()); }
    Ok(v)
}

fn cm_jget<'a>(o: &'a J, key: &str) -> Option<&'a J> {
    if let J::Obj(m) = o { m.iter().find(|(k, _)| k == key).map(|(_, v)| v) } else { None }
}
fn cm_tag(j: &J) -> &str {
    match cm_jget(j, "t") { Some(J::Str(s)) => s.as_str(), _ => "" }
}
fn cm_val(j: &J) -> Option<&J> { cm_jget(j, "v") }
fn cm_num(j: &J) -> Option<&str> {
    match cm_val(j) { Some(J::Num(n)) => Some(n.as_str()), _ => None }
}
fn cm_q(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}
fn cm_tagged(tag: &str, v: String) -> String {
    format!("{{\"t\":{},\"v\":{}}}", cm_q(tag), v)
}
fn cm_emit(nonce: &str, payload: &str) {
    println!("__CORNMARK_RESULT__ {} {}", nonce, payload);
}
fn cm_emit_ok(nonce: &str, result_json: &str) {
    cm_emit(nonce, &format!("{{\"ok\":true,\"result\":{}}}", result_json));
}
fn cm_emit_err(nonce: &str, typ: &str, msg: &str) {
    let m: String = msg.chars().take(2000).collect();
    cm_emit(nonce, &format!("{{\"ok\":false,\"error\":{{\"type\":{},\"message\":{}}}}}", cm_q(typ), cm_q(&m)));
}
"""


# ---------------------------------------------------------------------------
# typed codec generation
# ---------------------------------------------------------------------------


@dataclass
class _TypeNode:
    ty: RsType
    idx: int
    dec_name: str
    enc_name: str


def _type_nodes(fn_: RsFunction) -> list[_TypeNode]:
    """Unique type nodes (deduped by structural key) needing codecs."""
    seen: dict[str, _TypeNode] = {}
    order: list[_TypeNode] = []

    def add(t: RsType) -> _TypeNode:
        if t.inner is not None:
            add(t.inner)
        key = t.dedupe_key()
        node = seen.get(key)
        if node is None:
            idx = len(order)
            node = _TypeNode(t, idx, f"cm_d{idx}", f"cm_e{idx}")
            seen[key] = node
            order.append(node)
        return node

    for p in fn_.params:
        add(p.ty)
    add(fn_.ret)
    return order


def _emit_decoder(node: _TypeNode) -> str:
    t = node.ty
    name = node.dec_name
    rust = _type_rust_name(t)
    if t.kind in ("int", "uint", "isize", "usize"):
        ty_name = _type_rust_name(t)
        bounds = {
            ("int", 8): ("i8::MIN as i128", "i8::MAX as i128"),
            ("int", 16): ("i16::MIN as i128", "i16::MAX as i128"),
            ("int", 32): ("i32::MIN as i128", "i32::MAX as i128"),
            ("int", 64): ("i64::MIN as i128", "i64::MAX as i128"),
            ("uint", 8): ("0", "u8::MAX as i128"),
            ("uint", 16): ("0", "u16::MAX as i128"),
            ("uint", 32): ("0", "u32::MAX as i128"),
            ("uint", 64): ("0", "u64::MAX as i128"),
            ("isize", 64): ("isize::MIN as i128", "isize::MAX as i128"),
            ("usize", 64): ("0", "usize::MAX as i128"),
        }[(t.kind, t.bits)]
        lo, hi = bounds
        return f"""fn {name}(j: &J) -> Option<{rust}> {{
    if cm_tag(j) != "int" {{ return None; }}
    let raw = cm_num(j)?;
    let v: i128 = raw.parse().ok()?;
    if v < {lo} || v > {hi} {{ return None; }}
    Some(v as {ty_name})
}}"""
    if t.kind == "float":
        ty_name = _type_rust_name(t)
        cast = "" if t.bits == 64 else " as f32"
        return f"""fn {name}(j: &J) -> Option<{rust}> {{
    match cm_tag(j) {{
        "float" => {{
            let raw = cm_num(j)?;
            let v: f64 = raw.parse().ok()?;
            Some(v{cast})
        }}
        "int" => {{
            let raw = cm_num(j)?;
            let v: i128 = raw.parse().ok()?;
            Some((v as f64){cast})
        }}
        _ => None,
    }}
}}"""
    if t.kind == "bool":
        return f"""fn {name}(j: &J) -> Option<bool> {{
    if cm_tag(j) == "bool" {{
        if let Some(J::Bool(b)) = cm_val(j) {{ return Some(*b); }}
    }}
    None
}}"""
    if t.kind in ("string", "str"):
        return f"""fn {name}(j: &J) -> Option<String> {{
    if cm_tag(j) == "str" {{
        if let Some(J::Str(s)) = cm_val(j) {{ return Some(s.clone()); }}
    }}
    None
}}"""
    if t.kind == "unit":
        return f"""fn {name}(j: &J) -> Option<()> {{
    if cm_tag(j) == "none" {{ Some(()) }} else {{ None }}
}}"""
    if t.kind == "option":
        inner = _type_nodes_inner(node)
        inner_dec = inner.dec_name
        inner_rust = _type_rust_name(inner.ty)
        return f"""fn {name}(j: &J) -> Option<Option<{inner_rust}>> {{
    if cm_tag(j) == "none" {{ return Some(None); }}
    {inner_dec}(j).map(Some)
}}"""
    if t.kind == "vec":
        inner = _type_nodes_inner(node)
        inner_dec = inner.dec_name
        inner_rust = _type_rust_name(inner.ty)
        return f"""fn {name}(j: &J) -> Option<Vec<{inner_rust}>> {{
    if cm_tag(j) != "list" {{ return None; }}
    if let Some(J::Arr(items)) = cm_val(j) {{
        let mut out = Vec::with_capacity(items.len());
        for it in items {{
            out.push({inner_dec}(it)?);
        }}
        return Some(out);
    }}
    None
}}"""
    raise AssertionError(t.kind)


def _type_nodes_inner(node: _TypeNode) -> _TypeNode:
    """Look up the codec node for ``node.ty.inner`` — nodes are indexed
    in creation order so inner types always precede their parents."""
    assert node.ty.inner is not None
    # Nodes are stored on the function-level list; the caller guarantees
    # inner nodes were created first, so the shared map attached to the
    # node via attribute set in _worker_source resolves it directly.
    return cast("_TypeNode", node.inner_node)  # type: ignore[attr-defined]


def _emit_encoder(node: _TypeNode) -> str:
    t = node.ty
    name = node.enc_name
    rust = _type_rust_name(t)
    if t.kind in ("int", "uint", "isize", "usize"):
        return f"""fn {name}(v: &{rust}) -> String {{
    cm_tagged("int", format!("{{}}", *v as i128))
}}"""
    if t.kind == "float":
        if t.bits == 32:
            body = 'if v.is_finite() { format!("{}", *v) } else { "null".to_string() }'
        else:
            body = 'if v.is_finite() { format!("{}", *v) } else { "null".to_string() }'
        return f"""fn {name}(v: &{rust}) -> String {{
    let n = {body};
    cm_tagged("float", n)
}}"""
    if t.kind == "bool":
        return f"""fn {name}(v: &bool) -> String {{
    cm_tagged("bool", if *v {{ "true".to_string() }} else {{ "false".to_string() }})
}}"""
    if t.kind in ("string", "str"):
        return f"""fn {name}(v: &String) -> String {{
    cm_tagged("str", cm_q(v))
}}"""
    if t.kind == "unit":
        return f"""fn {name}(_v: &()) -> String {{
    "{{\\"t\\":\\"none\\",\\"v\\":null}}".to_string()
}}"""
    if t.kind == "option":
        inner = _type_nodes_inner(node)
        inner_enc = inner.enc_name
        inner_rust = _type_rust_name(inner.ty)
        return f"""fn {name}(v: &Option<{inner_rust}>) -> String {{
    match v {{
        None => "{{\\"t\\":\\"none\\",\\"v\\":null}}".to_string(),
        Some(x) => {inner_enc}(x),
    }}
}}"""
    if t.kind == "vec":
        inner = _type_nodes_inner(node)
        inner_enc = inner.enc_name
        inner_rust = _type_rust_name(inner.ty)
        return f"""fn {name}(v: &Vec<{inner_rust}>) -> String {{
    let mut parts = String::new();
    for (i, x) in v.iter().enumerate() {{
        if i > 0 {{ parts.push(','); }}
        parts.push_str(&{inner_enc}(x));
    }}
    cm_tagged("list", format!("[{{}}]", parts))
}}"""
    raise AssertionError(t.kind)


def _worker_source(fn_: RsFunction, members: list[tuple[str, str, Path]]) -> str:
    nodes = _type_nodes(fn_)
    # link inner nodes for codegen lookups
    by_key = {n.ty.dedupe_key(): n for n in nodes}
    for n in nodes:
        if n.ty.inner is not None:
            n.inner_node = by_key[n.ty.inner.dedupe_key()]  # type: ignore[attr-defined]

    codec_fns = "\n\n".join([_emit_decoder(n) for n in nodes] + [_emit_encoder(n) for n in nodes])
    # path mods for every member so `crate::<module>::…` resolves inside
    # the included file exactly like the generated lib layout.
    mod_decls = "\n".join(
        f'#[path = "../{_rs_str(rel)}"] pub mod {mod};' for rel, mod, _ in members
    )
    params = fn_.params
    n_params = len(params)
    invoke_params = []
    inner_call_args = []
    outer_call_args = []
    dec_lines = []
    for i, p in enumerate(params):
        # The shim carries decoded values in canonical Rust types
        # (``String`` for both ``String`` and ``&str`` parameters) and
        # re-borrows ``&str`` at the student call site.
        rust_ty = _type_rust_name(p.ty)
        invoke_params.append(f"p{i}: {rust_ty}")
        node = by_key[p.ty.dedupe_key()]
        dec_lines.append(
            f"    let p{i} = match {node.dec_name}(&args[{i}]) {{\n"
            f"        Some(v) => v,\n"
            f'        None => {{ cm_emit_err(&nonce, "TypeError", "argument type mismatch"); return; }}\n'
            f"    }};"
        )
        outer_call_args.append(f"p{i}")
        inner_call_args.append(f"p{i}.as_str()" if p.ty.kind == "str" else f"p{i}")
    ret_node = by_key[fn_.ret.dedupe_key()]
    ret_rust = _type_rust_name(fn_.ret)
    inner_call = ", ".join(inner_call_args)
    outer_call = ", ".join(outer_call_args)
    worker = f"""{_RS_CODEC}

{codec_fns}

{mod_decls}

mod inner {{
    include!("../{_rs_str(fn_.relpath)}");

    pub fn __cornmark_invoke({", ".join(invoke_params)}) -> {ret_rust} {{
        {fn_.name}({inner_call})
    }}
}}

fn main() {{
    let mut input = String::new();
    let _ = std::io::Read::read_to_string(&mut std::io::stdin(), &mut input);
    let doc = match cm_parse(&input) {{
        Ok(d) => d,
        Err(_) => {{ cm_emit_err("", "BadSpec", "worker input is not JSON"); return; }}
    }};
    let (nonce, args) = match (cm_jget(&doc, "nonce"), cm_jget(&doc, "arguments")) {{
        (Some(J::Str(n)), Some(J::Arr(a))) => (n.clone(), a.clone()),
        _ => {{ cm_emit_err("", "BadSpec", "worker input missing nonce/arguments"); return; }}
    }};
    if args.len() != {n_params} {{
        cm_emit_err(&nonce, "TypeError", "wrong argument count");
        return;
    }}
{chr(10).join(dec_lines)}
    let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| inner::__cornmark_invoke({outer_call})));
    match r {{
        Ok(v) => cm_emit_ok(&nonce, &{ret_node.enc_name}(&v)),
        Err(e) => {{
            let msg = if let Some(s) = e.downcast_ref::<&str>() {{ *s }}
                else if let Some(s) = e.downcast_ref::<String>() {{ s.as_str() }}
                else {{ "panic" }};
            cm_emit_err(&nonce, "Panic", msg);
        }}
    }}
}}
"""
    return worker


# ---------------------------------------------------------------------------
# test kind implementations
# ---------------------------------------------------------------------------


def _freeze_requirements(spec: dict[str, Any]) -> str | None:
    lock = Path(spec["work_dir"]) / "home" / _LOCK_FILE
    try:
        if lock.is_file():
            return lock.read_text(encoding="utf-8", errors="replace")[:262144] or ""
    except OSError:
        pass
    return ""


def _trace_rust_unit(test_id: str, outcome: dict[str, Any]) -> None:
    body = [f"exit: {_h._outcome_status(outcome)}"]
    body.extend(_h._output_excerpts(outcome))
    cases = outcome.get("cases") or []
    if cases:
        body.append(f"cases: {len(cases)}")
        for c in cases[:20]:
            body.append(f"  {c.get('name')}: {c.get('status')}")
    _h._trace_block(f"unit test {test_id} (rust/cargo-test)", body)


def _trace_rust_function(
    name: str, arg_sources: list[str], index: int, outcome: dict[str, Any], worker: dict[str, Any]
) -> None:
    body = [
        f"call: {name}({', '.join(arg_sources)})",
        f"exit: {_h._outcome_status(outcome)}",
    ]
    if worker.get("ok"):
        body.append(f"returned: {json.dumps(worker.get('result'))[:500]}")
    else:
        err = worker.get("error") or {}
        body.append(f"raised: {err.get('type')}: {str(err.get('message'))[:300]}")
    body.extend(_h._output_excerpts(outcome))
    _h._trace_block(f"function test case {index}", body)


def _trace_rust_cli(
    entrypoint: str, case: dict[str, Any], index: int, outcome: dict[str, Any]
) -> None:
    body = [
        f"cmd: {entrypoint} {' '.join(str(a) for a in case.get('args') or [])}",
        f"exit: {_h._outcome_status(outcome)}",
    ]
    body.extend(_h._output_excerpts(outcome))
    _h._trace_block(f"cli test case {index}", body)


_TEST_LINE_RE = re.compile(r"^test\s+(.+?)\s+\.\.\.\s+(ok|FAILED|ignored)\b")


def _cargo_test_cases(stdout: str) -> list[dict[str, str]]:
    cases: list[dict[str, str]] = []
    for line in stdout.splitlines():
        m = _TEST_LINE_RE.match(line.strip())
        if not m:
            continue
        status = {"ok": "passed", "FAILED": "failed", "ignored": "skipped"}[m.group(2)]
        cases.append({"name": m.group(1), "status": status, "detail": ""})
    return cases


def _compile_bin(
    spec: dict[str, Any],
    proj: Path,
    *,
    kind: str,
    test_id: str,
    timeout: float,
    max_output: int,
) -> dict[str, Any]:
    name = f"cm_{kind}_{_h._sanitize_test_id(test_id)}"
    if kind == "ut":
        cmd = [CARGO, "test", "--offline", "--test", name]
    else:
        cmd = [CARGO, "build", "--offline", "--bin", name]
    return _run(
        cmd,
        stdin=None,
        cwd=proj,
        env=_rust_env(spec),
        timeout=timeout,
        max_output=max_output,
    )


def _run_unit_test(
    spec: dict[str, Any],
    test: dict[str, Any],
    proj: Path | None,
    timeout: float,
    max_output: int,
    state: dict[str, Any],
) -> dict[str, Any]:
    if proj is None:
        return {"error": state.get("proj_error") or "project_setup", "cases": []}
    test_id = str(test.get("id") or "test")
    san = _h._sanitize_test_id(test_id)
    tests_dir = proj / "tests"
    tests_dir.mkdir(exist_ok=True)
    (tests_dir / f"cm_ut_{san}.rs").write_text(test.get("source") or "", encoding="utf-8")
    out = _compile_bin(
        spec, proj, kind="ut", test_id=test_id, timeout=timeout, max_output=max_output
    )
    if out["spawn_error"] or out["timed_out"] or out.get("output_exceeded"):
        out["cases"] = []
        out["jt_source"] = test.get("source") or ""
        return out
    out["cases"] = _cargo_test_cases(out["stdout"])
    out["jt_source"] = test.get("source") or ""
    return out


_UNSET = object()


def _resolve_entrypoint(spec: dict[str, Any]) -> tuple[str | None, str | None]:
    src_root = Path(spec["src_dir"])
    explicit = spec.get("entrypoint")
    if explicit:
        rel = str(explicit).lstrip("/")
        path = src_root / rel
        if not path.is_file() or not rel.lower().endswith(".rs"):
            return None, "entrypoint_not_found"
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None, "entrypoint_not_found"
        if not _has_file_scope_fn(text, "main"):
            return None, "entrypoint_not_found"
        return rel, None
    mains: list[str] = []
    for path in _iter_rs_files(src_root):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if _has_file_scope_fn(text, "main"):
            mains.append(str(path.relative_to(src_root)))
    if len(mains) == 1:
        return mains[0], None
    if not mains:
        return None, "entrypoint_not_found"
    return None, "ambiguous_entrypoint"


def _run_cli_test(
    spec: dict[str, Any],
    test: dict[str, Any],
    proj: Path | None,
    timeout: float,
    max_output: int,
    state: dict[str, Any],
    entrypoint_cache: list[Any],
) -> tuple[dict[str, Any], str | None]:
    if proj is None:
        return {"error": state.get("proj_error") or "project_setup", "cases": []}, None
    if entrypoint_cache[0] is _UNSET:
        entrypoint_cache[0] = _resolve_entrypoint(spec)
    entrypoint, err = entrypoint_cache[0]
    if err or not entrypoint:
        return {"error": err or "entrypoint_not_found", "cases": []}, None
    test_id = str(test.get("id") or "cli")
    san = _h._sanitize_test_id(test_id)
    bin_name = f"cm_cli_{san}"
    bin_dir = proj / "src" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    rel = entrypoint.replace("\\", "/")
    (bin_dir / f"{bin_name}.rs").write_text(f'include!("../{_rs_str(rel)}");\n', encoding="utf-8")
    compile_out = _compile_bin(
        spec, proj, kind="cli", test_id=test_id, timeout=timeout, max_output=max_output
    )
    if compile_out["spawn_error"] or compile_out["timed_out"] or compile_out.get("output_exceeded"):
        compile_out["cases"] = []
        return compile_out, entrypoint
    if compile_out.get("exit_code") != 0 or not _built_binary(spec, bin_name).is_file():
        # Student code failed to compile: report each expected case as a
        # student failure carrying the compiler output rather than a
        # harness error, mirroring the Haskell CLI path.
        fail_cases = [
            {
                "args": [str(a) for a in case.get("args") or []],
                "stdin": (case.get("stdin") or "")[:2000],
                "exit_code": compile_out.get("exit_code")
                if compile_out.get("exit_code") is not None
                else 1,
                "stdout": "",
                "stderr": (compile_out.get("stderr") or "")[-4000:],
                "timed_out": bool(compile_out.get("timed_out")),
                "output_exceeded": bool(compile_out.get("output_exceeded")),
                "spawn_error": compile_out.get("spawn_error"),
                "truncated": bool(compile_out.get("truncated")),
            }
            for case in test.get("cases") or []
        ]
        return {"cases": fail_cases, "entrypoint": entrypoint}, entrypoint
    binary = _built_binary(spec, bin_name)
    cases_out: list[dict[str, Any]] = []
    for case in test.get("cases") or []:
        stdin_text = case.get("stdin") or ""
        outcome = _run(
            [str(binary), *[str(a) for a in case.get("args") or []]],
            stdin=stdin_text.encode("utf-8"),
            cwd=proj,
            env=_rust_env(spec),
            timeout=timeout,
            max_output=max_output,
        )
        _trace_rust_cli(entrypoint, case, len(cases_out), outcome)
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
    return {"cases": cases_out, "entrypoint": entrypoint}, entrypoint


def _literal_args(case: dict[str, Any]) -> tuple[list[Any] | None, str | None]:
    values: list[Any] = []
    for item in case.get("arguments") or []:
        source = item.get("literal", "") if isinstance(item, dict) else str(item)
        try:
            values.append(literals.literal_eval_source(source, where="argument"))
        except literals.LiteralError as exc:
            return None, str(exc)
    return values, None


def _worker_error_payload(exc_type: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"type": exc_type, "message": message[:2000]}}


def _run_function_test(
    spec: dict[str, Any],
    test: dict[str, Any],
    proj: Path | None,
    timeout: float,
    max_output: int,
    state: dict[str, Any],
    function_cache: dict[str, tuple[RsFunction | None, str | None]],
) -> dict[str, Any]:
    if proj is None:
        return {"error": state.get("proj_error") or "project_setup", "cases": []}
    target_name = str(test.get("target_function") or "")
    if target_name not in function_cache:
        function_cache[target_name] = _discover_function(spec, target_name)
    target, disc_err = function_cache[target_name]
    if disc_err or target is None:
        return {"error": disc_err or "function_not_found", "cases": []}
    test_id = str(test.get("id") or "fn")
    san = _h._sanitize_test_id(test_id)
    bin_name = f"cm_fn_{san}"
    bin_dir = proj / "src" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    members = _member_modules(Path(spec["src_dir"]))
    worker_path = bin_dir / f"{bin_name}.rs"
    worker_path.write_text(_worker_source(target, members), encoding="utf-8")
    compile_out = _compile_bin(
        spec, proj, kind="fn", test_id=test_id, timeout=timeout, max_output=max_output
    )
    if compile_out["spawn_error"] or compile_out["timed_out"] or compile_out.get("output_exceeded"):
        worker = _worker_error_payload(
            "CompileError", compile_out.get("stderr") or "compile failed"
        )
        cases_out = [
            {
                "arguments": [
                    item.get("literal", "") if isinstance(item, dict) else str(item)
                    for item in case.get("arguments") or []
                ],
                "exit_code": 0,
                "stdout": "",
                "stderr": "",
                "timed_out": False,
                "output_exceeded": False,
                "spawn_error": None,
                "truncated": False,
                "worker": worker,
            }
            for case in test.get("cases") or []
        ]
        return {"cases": cases_out, "file": target.relpath, "target_function": target_name}
    binary = _built_binary(spec, bin_name)
    if not binary.is_file():
        worker = _worker_error_payload("CompileError", "worker binary missing after build")
        return {
            "cases": [
                {
                    "arguments": [
                        item.get("literal", "") if isinstance(item, dict) else str(item)
                        for item in case.get("arguments") or []
                    ],
                    "exit_code": 0,
                    "stdout": "",
                    "stderr": "",
                    "timed_out": False,
                    "output_exceeded": False,
                    "spawn_error": None,
                    "truncated": False,
                    "worker": worker,
                }
                for case in test.get("cases") or []
            ],
            "file": target.relpath,
            "target_function": target_name,
        }
    cases_out = []
    for case_index, case in enumerate(test.get("cases") or []):
        arg_sources = [
            item.get("literal", "") if isinstance(item, dict) else str(item)
            for item in case.get("arguments") or []
        ]
        values, lit_err = _literal_args(case)
        nonce = secrets.token_hex(16)
        outcome: dict[str, Any]
        if lit_err is not None or values is None:
            worker = _worker_error_payload("BadLiteral", lit_err or "bad argument")
            outcome = {
                "exit_code": 0,
                "stdout": "",
                "stderr": "",
                "timed_out": False,
                "output_exceeded": False,
                "spawn_error": None,
                "truncated": False,
                "marker": None,
            }
        else:
            try:
                encoded = [literals.encode_result(v) for v in values]
            except literals.UnsupportedValueError as exc:
                worker = _worker_error_payload("BadLiteral", str(exc))
                outcome = {
                    "exit_code": 0,
                    "stdout": "",
                    "stderr": "",
                    "timed_out": False,
                    "output_exceeded": False,
                    "spawn_error": None,
                    "truncated": False,
                    "marker": None,
                }
            else:
                worker_spec = json.dumps({"nonce": nonce, "arguments": encoded}).encode("utf-8")
                outcome = _run(
                    [str(binary)],
                    stdin=worker_spec,
                    cwd=Path(spec["work_dir"]),
                    env=_rust_env(spec),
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
        _trace_rust_function(target_name, arg_sources, case_index, outcome, worker)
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
    return {"cases": cases_out, "file": target.relpath, "target_function": target_name}


# --- main entry -------------------------------------------------------------


def run(spec_path: str) -> dict[str, Any]:
    spec = _h._load_spec(spec_path)
    spec["language"] = "rust"
    max_output = int(spec.get("max_output_bytes") or DEFAULT_MAX_OUTPUT)
    tests = spec.get("tests") or []
    resolved_requirements = _freeze_requirements(spec)

    state: dict[str, Any] = {}
    proj: Path | None = None
    proj_error: str | None = None
    # Lazily build the Cargo project on first use so cli-only and
    # function-only runs never pay for (or fail on) the lib target.
    function_cache: dict[str, tuple[RsFunction | None, str | None]] = {}
    entrypoint_cache: list[Any] = [_UNSET]
    results: list[dict[str, Any]] = []

    for test in tests:
        test_id = str(test.get("id") or "")
        kind = test.get("kind")
        timeout = float(test.get("timeout_seconds") or 60)
        base: dict[str, Any] = {"id": test_id, "kind": kind}
        try:
            if (
                kind in ("unit_test", "cli", "function")
                and proj is None
                and proj_error is None
                and "proj" not in state
            ):
                proj, proj_error = _ensure_project(spec, state)
                if proj is not None:
                    state["proj"] = proj
            if kind == "unit_test":
                outcome = _run_unit_test(spec, test, proj, timeout, max_output, state)
                _trace_rust_unit(test_id, outcome)
                if outcome.get("error"):
                    base.update({"error": outcome["error"], "cases": []})
                else:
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
                cli_result, _entry = _run_cli_test(
                    spec, test, proj, timeout, max_output, state, entrypoint_cache
                )
                if cli_result.get("error") and not cli_result.get("cases"):
                    base.update({"error": cli_result["error"], "cases": []})
                    _h._trace_block(
                        f"cli test {test_id}: entrypoint discovery failed ({cli_result['error']})",
                        [],
                    )
                else:
                    base.update(
                        {
                            "cases": cli_result.get("cases") or [],
                            "entrypoint": cli_result.get("entrypoint"),
                        }
                    )
            elif kind == "function":
                fn_result = _run_function_test(
                    spec, test, proj, timeout, max_output, state, function_cache
                )
                if fn_result.get("error"):
                    base.update({"error": fn_result["error"], "cases": []})
                    _h._trace_block(
                        "function test "
                        f"{test_id}: target {test.get('target_function')!r} — "
                        f"{fn_result['error']}",
                        [],
                    )
                else:
                    base.update(fn_result)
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
        sys.stderr.write("usage: rust_harness.py <spec.json>\n")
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
