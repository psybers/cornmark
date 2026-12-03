"""In-sandbox harness for Swift submissions (runs inside the gVisor
container only).

Mirrors :mod:`cornmark_runner.haskell_harness`: a trusted Python
control plane drives ``swiftc``; student code only ever executes as
compiled binaries under the same isolation. There is no service-level
compile stage artifact — the service runs a ``swiftc -typecheck`` pass
for early ``compile_error`` reporting, and this harness compiles the
real per-test binaries inside the bounded execution container:

- ``function`` — the target ``func`` signature is discovered by a
  stripped-source scanner (top-level declarations only); one worker
  binary is compiled per test from every submitted ``.swift`` source
  plus :mod:`cornmark_runner.swift_support` (JSON parser + tagged
  literal codec) and a generated ``@main`` driver. Case arguments
  travel over stdin as tagged-JSON documents; the result returns as
  the shared ``__CORNMARK_RESULT__ <nonce> <json>`` marker.
- ``unit_test`` — every ``.swift`` source plus the instructor's test
  source and a generated ``XCTMain`` runner compile into ONE module
  (``-parse-as-library``), so test code sees internal symbols
  directly. ``Test Case '...'`` lines map to passed/failed/skipped.
- ``cli`` — all sources compile to one executable (the student's own
  ``main.swift`` top-level code or ``@main`` type is the entry point)
  and run once per case.

Function/unit compiles use ``-parse-as-library`` and compile
rewritten copies of any source carrying an ``@main`` attribute (the
attribute is blanked so it cannot collide with the generated driver);
submissions whose only entry point is top-level ``main.swift`` code
fail those compiles with a clear diagnostic — the same constraint
SwiftPM packages have.
"""

from __future__ import annotations

import bisect
import contextlib
import json
import re
import secrets
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cornmark_runner import harness as _h
from cornmark_runner import literals

DEFAULT_MAX_OUTPUT = _h.DEFAULT_MAX_OUTPUT
RESULT_MARKER = _h.RESULT_MARKER
SWIFTC = "swiftc"
MAX_STDIN_PROTOCOL = 8 * 1024 * 1024
MAX_SOURCE_FILES = 400

_SUPPORT_PATH = Path(__file__).resolve().with_name("swift_support.swift")

# swiftc writes module caches under this shared path; per-compile
# ``-module-cache-path`` values would each cost ~17MB of the 64m /work/jt
# tmpfs (XCTest/Foundation caches are the large ones).
_MODULE_CACHE = "/tmp/cm-mc"


# ---------------------------------------------------------------------------
# source scanning (comments/strings blanked; positions preserved)
# ---------------------------------------------------------------------------


def _strip_swift(text: str) -> str:
    """Return ``text`` with comments and string literals blanked to
    spaces (newlines kept, so offsets still line up with the original).

    Handles ``//`` line comments, *nested* ``/* ... */`` block comments
    (legal in Swift), ``"..."``/``\"\"\"...\"\"\"`` strings with ``\\``
    escapes, ``\\(...)`` interpolation (whose contents are code and may
    nest strings/comments), and ``#"..."#`` raw strings with ``\\#(...)``
    interpolation. Regex literals (``/.../ ``) are not recognized —
    they can only cause a missed or extra candidate, never a forged
    result (generated code still has to compile).
    """
    res = list(text)
    n = len(text)

    def blank(a: int, b: int) -> None:
        for j in range(a, b):
            if res[j] != "\n":
                res[j] = " "

    def scan_string(i: int, multiline: bool, hashes: int) -> int:
        # ``i`` is just past the opening quote run; ``hashes`` is the raw
        # string ``#`` count (0 for normal strings). Returns the index
        # just past the closing delimiter.
        while i < n:
            c = text[i]
            if c == "\\":
                # Escape/interpolation marker: ``\\`` + ``hashes`` '#'
                # + payload char. For normal strings hashes == 0 so any
                # ``\\x`` escapes and ``\\(...)`` interpolates.
                k = i + 1
                h = 0
                while h < hashes and k < n and text[k] == "#":
                    h += 1
                    k += 1
                if h == hashes and k < n:
                    i = scan_interp(k + 1) if text[k] == "(" else k + 1
                    continue
                i += 1
                continue
            if c == '"':
                if multiline:
                    if text.startswith('"""', i):
                        k = i + 3
                        h = 0
                        while h < hashes and k < n and text[k] == "#":
                            h += 1
                            k += 1
                        if h == hashes:
                            return k
                        i += 1
                        continue
                    i += 1
                    continue
                k = i + 1
                h = 0
                while h < hashes and k < n and text[k] == "#":
                    h += 1
                    k += 1
                if h == hashes:
                    return k
                i += 1
                continue
            i += 1
        return n

    def scan_interp(i: int) -> int:
        # ``i`` just after ``\\(`` (or ``\\#(``); scan code until the
        # matching ``)`` at paren depth 0. Inner comments/strings are
        # blanked so their text cannot confuse the outer scan; the
        # interpolation code itself is real code and stays.
        depth = 0
        while i < n:
            c = text[i]
            if c == "(":
                depth += 1
            elif c == ")":
                if depth == 0:
                    return i + 1
                depth -= 1
            elif text.startswith("//", i):
                j = text.find("\n", i)
                j = n if j < 0 else j
                blank(i, j)
                i = j
                continue
            elif text.startswith("/*", i):
                j = scan_block_comment(i)
                blank(i, j)
                i = j
                continue
            elif text.startswith('"""', i):
                j = scan_string(i + 3, True, 0)
                blank(i, j)
                i = j
                continue
            elif c == '"':
                j = scan_string(i + 1, False, 0)
                blank(i, j)
                i = j
                continue
            i += 1
        return n

    def scan_block_comment(i: int) -> int:
        # ``i`` at ``/*``; Swift block comments nest.
        depth = 1
        j = i + 2
        while j < n and depth:
            if text.startswith("/*", j):
                depth += 1
                j += 2
            elif text.startswith("*/", j):
                depth -= 1
                j += 2
            else:
                j += 1
        return j

    def raw_string_start(i: int) -> tuple[int, int] | None:
        # At ``i`` possibly ``#*"`` or ``#*\"\"\"``; returns (quote_pos,
        # hash_count) when a raw string opens here.
        k = i
        h = 0
        while k < n and text[k] == "#":
            h += 1
            k += 1
        if h == 0 or k >= n or text[k] != '"':
            return None
        return k, h

    i = 0
    while i < n:
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
            continue
        if text.startswith("/*", i):
            j = scan_block_comment(i)
            blank(i, j)
            i = j
            continue
        raw = raw_string_start(i)
        if raw is not None:
            q, h = raw
            if text.startswith('"""', q):
                j = scan_string(q + 3, True, h)
            else:
                j = scan_string(q + 1, False, h)
            blank(i, j)
            i = j
            continue
        if text.startswith('"""', i):
            j = scan_string(i + 3, True, 0)
            blank(i, j)
            i = j
            continue
        if text[i] == '"':
            j = scan_string(i + 1, False, 0)
            blank(i, j)
            i = j
            continue
        i += 1
    return "".join(res)


def _brace_positions(code: str) -> tuple[list[int], list[int]]:
    opens = [m.start() for m in re.finditer(r"\{", code)]
    closes = [m.start() for m in re.finditer(r"\}", code)]
    return opens, closes


def _depth_at(opens: list[int], closes: list[int], pos: int) -> int:
    return bisect.bisect_left(opens, pos) - bisect.bisect_left(closes, pos)


# ---------------------------------------------------------------------------
# type mapping: Swift type text -> literal kind
# ---------------------------------------------------------------------------

_SCALAR_TYPES = {
    "Int": "int",
    "Double": "double",
    "Float": "float",
    "Bool": "bool",
    "String": "string",
    "Character": "char",
    "Void": "void",
}

# Type-position tokens with no literal mapping: ownership/parameter
# packs, opaque/existential types, function types, variadics, and
# attributes. ``->`` also rules out function types.
_TYPE_BANNED = re.compile(
    r"@|\.\.\.|->|\b(?:inout|consuming|borrowing|__shared|__owned|each|some|any"
    r"|isolated|repeat|throws|rethrows|async)\b"
)


def _find_top(text: str, targets: str) -> int:
    """First index of any char in ``targets`` at bracket depth 0."""
    depth = 0
    for i, ch in enumerate(text):
        if ch in "([{<":
            depth += 1
        elif ch in ")]}>":
            depth = max(0, depth - 1)
        elif depth == 0 and ch in targets:
            return i
    return -1


def _split_top_once(text: str, sep: str) -> tuple[str, str, str]:
    """Split ``text`` at the first ``sep`` char at bracket depth 0."""
    idx = _find_top(text, sep)
    if idx < 0:
        return text, "", ""
    return text[:idx], sep, text[idx + 1 :]


def _generic_inner(text: str, name: str) -> str | None:
    """Inner text of ``Name<...>`` when ``text`` is exactly that form."""
    m = re.match(rf"^{re.escape(name)}\s*<", text)
    if not m:
        return None
    depth = 0
    for i in range(m.end() - 1, len(text)):
        ch = text[i]
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
            if depth == 0:
                if text[i + 1 :].strip():
                    return None
                return text[m.end() : i]
    return None


def _swift_type_kind(text: str) -> str | None:
    """Map a Swift type annotation to a literal kind, or ``None``.

    Kinds: ``int``/``double``/``float``/``bool``/``string``/``char``/
    ``void``, ``list:<k>``, ``dict:<k>``, ``set:<k>``, ``optional:<k>``.
    Only ``[String: V]``/``Dictionary<String, V>`` dictionaries map —
    non-String keys have no tagged-literal form.
    """
    t = " ".join(text.split()).strip()
    while t.startswith("Swift."):
        t = t[len("Swift.") :]
    if not t:
        return None
    if t == "()":
        return "void"
    if t.endswith("!") or _TYPE_BANNED.search(t):
        return None
    if t.endswith("?"):
        inner = _swift_type_kind(t[:-1])
        return f"optional:{inner}" if inner else None
    for name, wrap in (("Optional", "optional"), ("Array", "list"), ("Set", "set")):
        inner = _generic_inner(t, name)
        if inner is not None:
            ik = _swift_type_kind(inner)
            return f"{wrap}:{ik}" if ik else None
    inner = _generic_inner(t, "Dictionary")
    if inner is not None:
        key, sep, val = _split_top_once(inner, ",")
        if not sep:
            return None
        kk = _swift_type_kind(key)
        vv = _swift_type_kind(val)
        if kk == "string" and vv:
            return f"dict:{vv}"
        return None
    if t.startswith("[") and t.endswith("]"):
        inner = t[1:-1].strip()
        key, sep, val = _split_top_once(inner, ":")
        if sep:
            kk = _swift_type_kind(key)
            vv = _swift_type_kind(val)
            if kk == "string" and vv:
                return f"dict:{vv}"
            return None
        ik = _swift_type_kind(inner)
        return f"list:{ik}" if ik else None
    return _SCALAR_TYPES.get(t)


_SCALAR_SWIFT_NAMES = {
    "int": "Int",
    "double": "Double",
    "float": "Float",
    "bool": "Bool",
    "string": "String",
    "char": "Character",
}


def _swift_type_name(kind: str) -> str:
    if kind.startswith("optional:"):
        return _swift_type_name(kind[len("optional:") :]) + "?"
    if kind.startswith("list:"):
        return "[" + _swift_type_name(kind[len("list:") :]) + "]"
    if kind.startswith("dict:"):
        return "[String: " + _swift_type_name(kind[len("dict:") :]) + "]"
    if kind.startswith("set:"):
        return "Set<" + _swift_type_name(kind[len("set:") :]) + ">"
    return _SCALAR_SWIFT_NAMES[kind]


# ---------------------------------------------------------------------------
# function discovery
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SwiftFunction:
    name: str
    params: list[tuple[str | None, str]]  # (argument label, kind)
    ret: str  # literal kind, "void" for no return
    throws: bool
    relpath: str


_IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
_FUNC_RE = re.compile(rf"\bfunc\s+(`?{_IDENT}`?)")


def _skip_ws(code: str, i: int) -> int:
    while i < len(code) and code[i].isspace():
        i += 1
    return i


def _match_parens(code: str, open_pos: int) -> int:
    """Index just past the ``)`` matching ``code[open_pos] == '('``."""
    depth = 0
    for i in range(open_pos, len(code)):
        ch = code[i]
        if ch in "([{<":
            depth += 1
        elif ch in ")]>":
            depth -= 1
            if depth == 0:
                return i + 1
    return -1


def _prev_word(code: str, pos: int) -> str:
    """Identifier ending just before ``pos`` (skipping whitespace)."""
    i = pos - 1
    while i >= 0 and code[i].isspace():
        i -= 1
    j = i
    while j >= 0 and (code[j].isalnum() or code[j] == "_"):
        j -= 1
    return code[j + 1 : i + 1] if i >= 0 else ""


def _scan_func_decl(
    code: str, match: re.Match[str]
) -> tuple[str, list[tuple[str | None, str]], str, bool] | None:
    """Parse one ``func`` declaration; ``None`` when unparsable.

    Returns ``(name, params, ret_kind, throws)`` or ``None`` for
    declarations outside the supported subset (generics, async,
    closures/function types, inout, unbalanced text). The caller maps
    ``None`` onto ``unsupported_signature``.
    """
    name = match.group(1)
    if name.startswith("`"):
        return None
    i = _skip_ws(code, match.end())
    if i < len(code) and code[i] == "<":
        # Generic function — no literal mapping for type parameters.
        return None
    if i >= len(code) or code[i] != "(":
        return None
    close = _match_parens(code, i)
    if close < 0:
        return None
    params_text = code[i + 1 : close - 1]
    params: list[tuple[str | None, str]] = []
    for piece in _split_params(params_text):
        parsed = _parse_swift_param(piece)
        if parsed is None:
            return None
        params.append(parsed)
    # Access-level check: file-scope ``private``/``fileprivate`` is
    # invisible to the generated worker file.
    if _prev_word(code, match.start()) in ("private", "fileprivate"):
        return None
    i = _skip_ws(code, close)
    throws = False
    ret_kind = "void"
    saw_arrow = False
    # Declaration modifiers between ')' and body/'{'.
    while i < len(code):
        m = re.match(r"(async|rethrows|throws)\b", code[i:])
        if m:
            word = m.group(1)
            if word == "async":
                return None
            throws = True
            i = _skip_ws(code, i + len(word))
            continue
        if code.startswith("->", i):
            saw_arrow = True
            j = _skip_ws(code, i + 2)
            # Return type runs to the body '{' or end of file.
            end = len(code)
            depth = 0
            k = j
            while k < len(code):
                ch = code[k]
                if ch == "{" and depth == 0:
                    end = k
                    break
                if ch in "([{":
                    depth += 1
                elif ch in ")]>":
                    depth = max(0, depth - 1)
                k += 1
            ret_text = code[j:end].strip()
            if " where " in f" {ret_text} ":
                return None
            ret_kind = _swift_type_kind(ret_text) or ""
            if not ret_kind:
                return None
            i = end
            break
        break
    if not saw_arrow:
        ret_kind = "void"
    return name, params, ret_kind, throws


def _split_params(text: str) -> list[str]:
    """Split a parameter clause on top-level commas."""
    parts: list[str] = []
    depth = 0
    start = 0
    for i, ch in enumerate(text):
        if ch in "([{<":
            depth += 1
        elif ch in ")]>":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    tail = text[start:]
    if tail.strip() or parts:
        parts.append(tail)
    return [p for p in parts if p.strip()]


def _parse_swift_param(piece: str) -> tuple[str | None, str] | None:
    """One parameter -> ``(argument label, kind)``; ``None`` unsupported."""
    idx = _find_top(piece, ":")
    if idx < 0:
        return None
    namepart = piece[:idx].strip()
    typetext = piece[idx + 1 :]
    eq = _find_top(typetext, "=")
    if eq >= 0:
        typetext = typetext[:eq]
    tokens = namepart.split()
    label: str | None
    if len(tokens) in (1, 2):
        label = None if tokens[0] == "_" else tokens[0]
    else:
        return None
    kind = _swift_type_kind(typetext)
    if kind is None or kind == "void":
        return None
    return label, kind


def _iter_swift_files(src_dir: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(src_dir.rglob("*")):
        if path.is_file() and path.suffix.lower() == ".swift":
            files.append(path)
    return files[:MAX_SOURCE_FILES]


def _source_files_abs(spec: dict[str, Any]) -> list[str]:
    cached = spec.get("_swift_files")
    if isinstance(cached, list):
        return cached
    src_dir = Path(spec["src_dir"])
    files = [str(p) for p in _iter_swift_files(src_dir)]
    spec["_swift_files"] = files
    return files


def _library_source_paths(spec: dict[str, Any]) -> list[str]:
    """Student sources safe for ``-parse-as-library`` compiles.

    A student ``@main`` attribute generates its own ``main`` entry
    symbol, which collides with the generated function/unit drivers.
    ``/work/src`` is read-only, so files containing ``@main`` are
    rewritten under ``jt/`` with the attribute blanked to spaces
    (``_strip_swift`` keeps offsets aligned, so strings/comments are
    untouched). The ``static func main()`` inside the type remains a
    plain method. All other files compile in place.
    """
    cached = spec.get("_swift_lib_sources")
    if isinstance(cached, list):
        return cached
    jt = Path(spec["work_dir"]) / "jt"
    out: list[str] = []
    n = 0
    for src in _source_files_abs(spec):
        path = Path(src)
        try:
            raw = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            out.append(src)
            continue
        code = _strip_swift(raw)
        if not _MAIN_SWIFT_RE.search(code):
            out.append(src)
            continue
        chars = list(raw)
        for m in _MAIN_SWIFT_RE.finditer(code):
            for k in range(m.start(), m.end()):
                if chars[k] != "\n":
                    chars[k] = " "
        dest = jt / "libsrc" / f"{n:03d}" / path.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("".join(chars), encoding="utf-8")
        out.append(str(dest))
        n += 1
    spec["_swift_lib_sources"] = out
    return out


def _scan_function_file(path: Path, src_root: Path, name: str) -> tuple[SwiftFunction | None, bool]:
    """``(function, saw_bad)`` — saw_bad marks a same-named declaration
    outside the supported subset."""
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None, False
    code = _strip_swift(raw)
    opens, closes = _brace_positions(code)
    rel = str(path.relative_to(src_root))
    found: SwiftFunction | None = None
    saw_bad = False
    for match in _FUNC_RE.finditer(code):
        if _depth_at(opens, closes, match.start()) != 0:
            continue
        if match.group(1).strip("`") != name:
            continue
        parsed = _scan_func_decl(code, match)
        if parsed is None:
            saw_bad = True
            continue
        fn_name, params, ret, throws = parsed
        if found is not None:
            # Same file declaring the name twice — ambiguous upstream.
            return None, True
        found = SwiftFunction(name=fn_name, params=params, ret=ret, throws=throws, relpath=rel)
    return found, saw_bad


def _discover_function_swift(
    spec: dict[str, Any], name: str
) -> tuple[SwiftFunction | None, str | None]:
    src_root = Path(spec["src_dir"])
    found: list[SwiftFunction] = []
    saw_bad = False
    for path in _iter_swift_files(src_root):
        target, bad = _scan_function_file(path, src_root, name)
        saw_bad = saw_bad or bad
        if target is not None:
            found.append(target)
    if len(found) == 1:
        return found[0], None
    if len(found) > 1:
        return None, "ambiguous_function"
    return None, "unsupported_signature" if saw_bad else "function_not_found"


# ---------------------------------------------------------------------------
# entrypoint resolution (cli)
# ---------------------------------------------------------------------------

_MAIN_SWIFT_RE = re.compile(r"@main\b")


def _has_entry_marker(path: Path) -> bool:
    """``main.swift`` basename (top-level code) or an ``@main`` type."""
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    if path.name == "main.swift":
        return True
    return bool(_MAIN_SWIFT_RE.search(_strip_swift(raw)))


def _resolve_entrypoint_swift(spec: dict[str, Any]) -> tuple[str | None, str | None]:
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
            "\x00" in ep
            or "\\" in ep
            or candidate.suffix.lower() != ".swift"
            or not candidate.is_file()
            or not _has_entry_marker(candidate)
        ):
            return None, "entrypoint_not_found"
        return ep, None
    mains: list[str] = []
    for path in _iter_swift_files(src_dir):
        if _has_entry_marker(path):
            mains.append(path.relative_to(src_dir).as_posix())
    if not mains:
        return None, "entrypoint_not_found"
    if len(mains) > 1:
        return None, "ambiguous_entrypoint"
    return mains[0], None


# ---------------------------------------------------------------------------
# XCTest discovery (unit_test)
# ---------------------------------------------------------------------------

_CLASS_RE = re.compile(rf"\bclass\s+({_IDENT})")
_FUNC_DECL_RE = re.compile(rf"\bfunc\s+({re.escape('test')}[A-Za-z0-9_]*)\s*\(")

_DECL_MODIFIERS = {"public", "open", "internal", "final"}


def _is_file_private_decl(code: str, pos: int) -> bool:
    """True when ``private``/``fileprivate`` modifies the decl at ``pos``.

    Scans backwards over adjacent modifier words (``final``, access
    levels) and stops at anything else, so ``private final class`` and
    ``final private class`` both count.
    """
    i = pos
    while True:
        j = i - 1
        while j >= 0 and code[j].isspace():
            j -= 1
        k = j
        while k >= 0 and (code[k].isalnum() or code[k] == "_"):
            k -= 1
        word = code[k + 1 : j + 1] if j >= 0 else ""
        if word in ("private", "fileprivate"):
            return True
        if word not in _DECL_MODIFIERS:
            return False
        i = k + 1


def _class_body_end(code: str, open_pos: int) -> int:
    depth = 0
    for i in range(open_pos, len(code)):
        if code[i] == "{":
            depth += 1
        elif code[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    return len(code)


def _discover_xctests(
    source: str,
) -> tuple[list[tuple[str, str]], int]:
    """``([(class, method)], skipped_async)`` from instructor source.

    Finds top-level ``class`` declarations whose inheritance clause
    names ``XCTestCase`` (or another discovered test class), then
    ``test*`` instance methods directly inside the class body.
    ``async`` methods are counted as skipped — the generated
    ``XCTMain`` entries only accept synchronous ``() throws -> Void``.
    """
    code = _strip_swift(source)
    opens, closes = _brace_positions(code)
    classes: dict[str, tuple[int, int]] = {}  # name -> (body_open, body_end)
    inherits: dict[str, str] = {}
    for match in _CLASS_RE.finditer(code):
        # ``.class`` member access and ```class`` identifiers are not decls.
        prev = code[match.start() - 1] if match.start() > 0 else ""
        if prev in ".`":
            continue
        # ``private``/``fileprivate`` classes are invisible to the
        # generated ``XCTMain`` in another file — discovering them would
        # only produce an unexplained compile error.
        if _is_file_private_decl(code, match.start()):
            continue
        if _depth_at(opens, closes, match.start()) != 0:
            continue
        name = match.group(1)
        i = _skip_ws(code, match.end())
        # Generic parameter clause may sit between name and ':'.
        if i < len(code) and code[i] == "<":
            depth = 0
            j = i
            while j < len(code):
                if code[j] == "<":
                    depth += 1
                elif code[j] == ">":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            i = _skip_ws(code, j + 1)
        body_open = code.find("{", i)
        if body_open < 0:
            continue
        inherits[name] = code[i:body_open]
        classes[name] = (body_open, _class_body_end(code, body_open))

    test_classes: set[str] = set()
    changed = True
    while changed:
        changed = False
        for name, clause in inherits.items():
            if name in test_classes:
                continue
            if re.search(r"\bXCTestCase\b", clause) or any(
                re.search(rf"\b{re.escape(base)}\b", clause) for base in test_classes
            ):
                test_classes.add(name)
                changed = True

    entries: list[tuple[str, str]] = []
    skipped_async = 0
    for cls in sorted(test_classes):
        body_open, body_end = classes[cls]
        body_depth = _depth_at(opens, closes, body_open) + 1
        for match in _FUNC_DECL_RE.finditer(code, body_open, body_end):
            if _depth_at(opens, closes, match.start()) != body_depth:
                continue
            method = match.group(1)
            prev = _prev_word(code, match.start())
            if prev in ("private", "fileprivate", "static", "class"):
                continue
            # Parameter clause must be empty for XCTest.
            popen = match.end() - 1
            pend = _match_parens(code, popen)
            if pend < 0 or code[popen + 1 : pend - 1].strip():
                continue
            # Signature tail up to the body brace: async is unsupported;
            # a non-Void return type is not an XCTest entry.
            brace = code.find("{", pend)
            if brace < 0 or brace > body_end:
                continue
            sig_tail = code[pend:brace]
            if re.search(r"\basync\b", sig_tail):
                skipped_async += 1
                continue
            arrow = sig_tail.find("->")
            if arrow >= 0 and _swift_type_kind(sig_tail[arrow + 2 :]) != "void":
                continue
            entries.append((cls, method))
    return entries, skipped_async


def _xctest_main_source(entries: list[tuple[str, str]]) -> str:
    by_class: dict[str, list[str]] = {}
    for cls, method in entries:
        by_class.setdefault(cls, []).append(method)
    lines = ["import XCTest", "", "@main enum CornMarkTestMain {", "    static func main() {"]
    if by_class:
        lines.append("        XCTMain([")
        for cls in sorted(by_class):
            pairs = ", ".join(f'("{m}", {cls}.{m})' for m in by_class[cls])
            lines.append(f"            testCase([{pairs}]),")
        lines.append("        ])")
    else:
        lines.append("        XCTMain([])")
    lines.append("    }")
    lines.append("}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# compile helper
# ---------------------------------------------------------------------------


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


def _swift_env(spec: dict[str, Any]) -> dict[str, str]:
    env = _h._worker_env(spec)
    # swiftc/swiftpm want a writable HOME for caches; /tmp is the exec
    # tmpfs. TMPDIR likewise (module cache is pinned separately).
    env["HOME"] = "/tmp/cmhome"
    env["TMPDIR"] = "/tmp"
    env["XDG_CACHE_HOME"] = "/tmp/cmhome/.cache"
    return env


def _compile_name(kind: str, test_id: str) -> str:
    return f"{kind}-{_h._sanitize_test_id(test_id)}"


def _compiled_binary(jt: Path, compile_name: str) -> Path:
    return jt / f"bin-{_h._sanitize_test_id(compile_name)}"


def _compile_swift(
    spec: dict[str, Any],
    *,
    name: str,
    sources: list[str],
    extra_sources: list[str],
    parse_as_library: bool,
    timeout: float,
    max_output: int,
) -> dict[str, Any]:
    jt = Path(spec["work_dir"]) / "jt"
    jt.mkdir(parents=True, exist_ok=True)
    binary = _compiled_binary(jt, name)
    cmd = [
        SWIFTC,
        "-swift-version",
        "5",
        "-module-cache-path",
        _MODULE_CACHE,
        "-o",
        str(binary),
    ]
    if parse_as_library:
        cmd.append("-parse-as-library")
    cmd += [str(s) for s in sources]
    cmd += [str(s) for s in extra_sources]
    return _run(
        cmd,
        stdin=None,
        cwd=Path(spec["work_dir"]),
        env=_swift_env(spec),
        timeout=timeout,
        max_output=max_output,
    )


# ---------------------------------------------------------------------------
# generated worker source (function tests)
# ---------------------------------------------------------------------------

_WORKER_TEMPLATE = """\
@main enum CornMarkFnDriver {
    static func main() {
        guard let line = readLine() else {
            cmEmitError(nonce: "", type: "BadSpec", message: "no stdin")
            return
        }
        let spec: CmJSON
        do {
            spec = try CmJSONParser.parse(line)
        } catch {
            cmEmitError(nonce: "", type: "BadSpec", message: "stdin is not valid JSON")
            return
        }
        var nonce = ""
        var vals: [CmJSON] = []
        var wellFormed = false
        if case .object(let obj) = spec,
           case .string(let n)? = obj["nonce"],
           case .array(let a)? = obj["arguments"] {
            nonce = n
            vals = a
            wellFormed = true
        }
        guard wellFormed else {
            cmEmitError(nonce: "", type: "BadSpec", message: "worker spec missing nonce/arguments")
            return
        }
        guard vals.count == @NARGS@ else {
            cmEmitError(nonce: nonce, type: "TypeError", message: "wrong argument count")
            return
        }
        do {
@DECLS@
@BODY@
        } catch let e as CmTagError {
            switch e {
            case .badLiteral(let message):
                cmEmitError(nonce: nonce, type: "TypeError", message: message)
            case .badResult(let message):
                cmEmitError(nonce: nonce, type: "BadResult", message: message)
            }
        } catch {
            cmEmitError(nonce: nonce, type: "Error", message: String(describing: error))
        }
    }
}
"""


def _worker_source_swift(target: SwiftFunction) -> str:
    decls = []
    for i, (_label, kind) in enumerate(target.params):
        decls.append(f"            let a{i} = try {_swift_type_name(kind)}.cmFrom(vals[{i}])")
    call_args = ", ".join(
        f"{label}: a{i}" if label else f"a{i}" for i, (label, _kind) in enumerate(target.params)
    )
    call = f"{target.name}({call_args})"
    if target.throws:
        call = f"try {call}"
    if target.ret == "void":
        body = [
            f"            {call}",
            '            cmEmitOK(nonce: nonce, resultTagged: "{\\"t\\":\\"none\\",\\"v\\":null}")',
        ]
    else:
        body = [
            f"            let r = {call}",
            "            cmEmitOK(nonce: nonce, resultTagged: try r.cmTagged())",
        ]
    return (
        _WORKER_TEMPLATE.replace("@NARGS@", str(len(target.params)))
        .replace("@DECLS@", "\n".join(decls) if decls else "            // no arguments")
        .replace("@BODY@", "\n".join(body))
    )


# ---------------------------------------------------------------------------
# test kind implementations
# ---------------------------------------------------------------------------


def _xctest_cases(stdout: str) -> list[dict[str, str]]:
    cases: list[dict[str, str]] = []
    for line in stdout.splitlines():
        m = re.match(r"Test Case '([^']+)' (passed|failed|skipped|error)\b", line)
        if not m:
            continue
        status = m.group(2)
        cases.append(
            {
                "name": m.group(1)[:200],
                "status": status if status in ("passed", "failed", "skipped") else "error",
            }
        )
    return cases


def _run_unit_test_swift(
    spec: dict[str, Any], test: dict[str, Any], timeout: float, max_output: int
) -> dict[str, Any]:
    test_id = str(test.get("id") or "ut")
    jt = Path(spec["work_dir"]) / "jt"
    jt.mkdir(parents=True, exist_ok=True)
    source = test.get("source") or ""
    test_path = jt / f"ut-{_h._sanitize_test_id(test_id)}.swift"
    test_path.write_text(source, encoding="utf-8")
    entries, skipped_async = _discover_xctests(source)
    main_path = jt / f"xctmain-{_h._sanitize_test_id(test_id)}.swift"
    main_path.write_text(_xctest_main_source(entries), encoding="utf-8")
    compile_name = _compile_name("ut", test_id)
    sources = _library_source_paths(spec)
    compile_out = _compile_swift(
        spec,
        name=compile_name,
        sources=sources,
        extra_sources=[str(test_path), str(main_path)],
        parse_as_library=True,
        timeout=timeout,
        max_output=max_output,
    )
    if (
        compile_out.get("spawn_error")
        or compile_out.get("timed_out")
        or compile_out.get("exit_code") != 0
    ):
        compile_out["cases"] = []
        compile_out["jt_source"] = source
        return compile_out
    binary = _compiled_binary(jt, compile_name)
    run_out = _run(
        [str(binary)],
        stdin=None,
        cwd=Path(spec["work_dir"]),
        env=_swift_env(spec),
        timeout=timeout,
        max_output=max_output,
    )
    run_out["cases"] = _xctest_cases(run_out["stdout"])
    run_out["jt_source"] = source
    if skipped_async:
        run_out["stderr"] = (
            str(run_out.get("stderr") or "")
            + f"\n[cornmark] {skipped_async} async test method(s) were not run "
            "(async tests are not supported)\n"
        )
    if not run_out["cases"]:
        run_out["exit_code"] = 1 if run_out.get("exit_code") == 0 else run_out.get("exit_code")
        run_out["stderr"] = (
            str(run_out.get("stderr") or "")
            + "\n[cornmark] no XCTest test cases found; test classes must inherit "
            "XCTestCase and methods must be named test* with no parameters\n"
        )
    return run_out


def _compile_cli_swift(
    spec: dict[str, Any],
    test: dict[str, Any],
    timeout: float,
    max_output: int,
) -> tuple[Path | dict[str, Any] | None, str | None]:
    sources = _source_files_abs(spec)
    if not sources:
        return None, "entrypoint_not_found"
    compile_name = _compile_name("cli", str(test.get("id") or "cli"))
    out = _compile_swift(
        spec,
        name=compile_name,
        sources=sources,
        extra_sources=[],
        parse_as_library=False,
        timeout=timeout,
        max_output=max_output,
    )
    if out.get("spawn_error") or out.get("timed_out") or out.get("exit_code") != 0:
        return out, None
    return _compiled_binary(Path(spec["work_dir"]) / "jt", compile_name), None


def _run_cli_test_swift(
    spec: dict[str, Any],
    test: dict[str, Any],
    timeout: float,
    max_output: int,
    entrypoint_cache: list[Any],
) -> tuple[dict[str, Any], str | None]:
    if entrypoint_cache[0] is _UNSET:
        entrypoint_cache[0] = _resolve_entrypoint_swift(spec)
    entrypoint, err = entrypoint_cache[0]
    if err or not entrypoint:
        return {"error": err or "entrypoint_not_found", "cases": []}, None
    binary, comp_err = _compile_cli_swift(spec, test, timeout, max_output)
    if comp_err:
        return {"error": comp_err, "cases": []}, entrypoint
    if binary is None:
        return {"error": "compile_error", "cases": []}, entrypoint
    if not isinstance(binary, Path):
        # Compilation failed: report each expected case as a student
        # failure carrying the compiler output (mirrors Haskell).
        compile_out = binary
        cases_out = []
        for case in test.get("cases") or []:
            cases_out.append(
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
            )
        return {"cases": cases_out, "entrypoint": entrypoint}, entrypoint
    cases_out = []
    for case_index, case in enumerate(test.get("cases") or []):
        argv = [str(a) for a in case.get("args") or []]
        stdin_text = case.get("stdin") or ""
        outcome = _run(
            [str(binary), *argv],
            stdin=stdin_text.encode("utf-8"),
            cwd=Path(spec["work_dir"]),
            env=_swift_env(spec),
            timeout=timeout,
            max_output=max_output,
        )
        _trace_cli(entrypoint, case, case_index, outcome)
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


def _run_function_test_swift(
    spec: dict[str, Any],
    test: dict[str, Any],
    timeout: float,
    max_output: int,
    function_cache: dict[str, tuple[SwiftFunction | None, str | None]],
) -> dict[str, Any]:
    target_name = str(test.get("target_function") or "")
    if target_name not in function_cache:
        function_cache[target_name] = _discover_function_swift(spec, target_name)
    target, disc_err = function_cache[target_name]
    if disc_err or target is None:
        return {"error": disc_err or "function_not_found", "cases": []}
    test_id = str(test.get("id") or "fn")
    jt = Path(spec["work_dir"]) / "jt"
    jt.mkdir(parents=True, exist_ok=True)
    worker_path = jt / f"cmfn-{_h._sanitize_test_id(test_id)}.swift"
    worker_path.write_text(_worker_source_swift(target), encoding="utf-8")
    compile_name = _compile_name("fn", test_id)
    compile_out = _compile_swift(
        spec,
        name=compile_name,
        sources=_library_source_paths(spec),
        extra_sources=[str(_SUPPORT_PATH), str(worker_path)],
        parse_as_library=True,
        timeout=timeout,
        max_output=max_output,
    )
    if (
        compile_out.get("spawn_error")
        or compile_out.get("timed_out")
        or compile_out.get("exit_code") != 0
    ):
        worker = _worker_error_payload(
            "CompileError", compile_out.get("stderr") or "compile failed"
        )
        cases_out = []
        for case in test.get("cases") or []:
            cases_out.append(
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
            )
        return {"cases": cases_out, "file": target.relpath, "target_function": target_name}
    binary = _compiled_binary(jt, compile_name)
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
                stdin_bytes = json.dumps({"nonce": nonce, "arguments": encoded}).encode("utf-8")
                if len(stdin_bytes) > MAX_STDIN_PROTOCOL:
                    worker = _worker_error_payload("BadLiteral", "arguments too large")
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
                    outcome = _run(
                        [str(binary)],
                        stdin=stdin_bytes,
                        cwd=Path(spec["work_dir"]),
                        env=_swift_env(spec),
                        timeout=timeout,
                        max_output=max_output,
                        marker_prefix=RESULT_MARKER + nonce + " ",
                    )
                    marker = outcome.get("marker")
                    worker = (
                        _h._parse_worker_payload(marker)
                        if marker is not None
                        else _h._extract_worker_result_nonce(outcome["stdout"], nonce)
                    )
        _trace_function(target_name, arg_sources, case_index, outcome, worker)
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


# ---------------------------------------------------------------------------
# tracing (mirrors prolog_harness/haskell_harness)
# ---------------------------------------------------------------------------


def _trace_unit(test_id: str, outcome: dict[str, Any]) -> None:
    body = [f"exit: {_h._outcome_status(outcome)}"]
    body.extend(_h._output_excerpts(outcome))
    cases = outcome.get("cases") or []
    if cases:
        body.append(f"cases: {len(cases)}")
        for c in cases[:20]:
            body.append(f"  {c.get('name')}: {c.get('status')}")
    _h._trace_block(f"unit test {test_id} (swift/xctest)", body)


def _trace_cli(entrypoint: str, case: dict[str, Any], index: int, outcome: dict[str, Any]) -> None:
    body = [
        f"cmd: {entrypoint} {' '.join(str(a) for a in case.get('args') or [])}",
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
        body.append(f"returned: {json.dumps(worker.get('result'))[:500]}")
    else:
        err = worker.get("error") or {}
        body.append(f"raised: {err.get('type')}: {str(err.get('message'))[:300]}")
    body.extend(_h._output_excerpts(outcome))
    _h._trace_block(f"function test case {index}", body)


# ---------------------------------------------------------------------------
# main entry
# ---------------------------------------------------------------------------


def _freeze_requirements(spec: dict[str, Any]) -> str:
    """Swift projects have no resolvable dependencies — the frozen set
    is empty (stdlib + XCTest ship inside the toolchain image)."""
    del spec
    return ""


_UNSET = object()


def run(spec_path: str) -> dict[str, Any]:
    spec = _h._load_spec(spec_path)
    spec["language"] = "swift"
    max_output = int(spec.get("max_output_bytes") or DEFAULT_MAX_OUTPUT)
    tests = spec.get("tests") or []
    resolved_requirements = _freeze_requirements(spec)

    # swiftc needs a writable HOME under /tmp for its caches.
    home = Path("/tmp/cmhome")
    with contextlib.suppress(OSError):
        home.mkdir(parents=True, exist_ok=True)

    function_cache: dict[str, tuple[SwiftFunction | None, str | None]] = {}
    entrypoint_cache: list[Any] = [_UNSET]
    results: list[dict[str, Any]] = []

    for test in tests:
        test_id = str(test.get("id") or "")
        kind = test.get("kind")
        timeout = float(test.get("timeout_seconds") or 60)
        base: dict[str, Any] = {"id": test_id, "kind": kind}
        try:
            if kind == "unit_test":
                outcome = _run_unit_test_swift(spec, test, timeout, max_output)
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
                cli_result, _entry = _run_cli_test_swift(
                    spec, test, timeout, max_output, entrypoint_cache
                )
                if cli_result.get("error"):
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
                fn_result = _run_function_test_swift(
                    spec, test, timeout, max_output, function_cache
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
        sys.stderr.write("usage: swift_harness.py <spec.json>\n")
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
