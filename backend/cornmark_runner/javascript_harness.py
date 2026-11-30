"""In-sandbox harness for JavaScript (Node.js) submissions.

Mirrors :mod:`cornmark_runner.java_harness`: a trusted Python control
plane drives the Node.js toolchain; student code only ever executes as
``node`` child processes — this module itself is trusted runner tooling
(it runs under the image's python3, like the CPython harness under
CPython).

- ``unit_test`` — the submitted source is written to ``/work/jt`` as a
  ``.test.mjs`` file and run directly under Node's built-in
  ``node:test`` runner with the TAP reporter; per-case outcomes are
  parsed from the top-level ``ok``/``not ok`` lines.
- ``cli`` — the entrypoint is an archive-relative ``.js``/``.mjs``/
  ``.cjs`` path (explicit ``entrypoint`` or the sole file containing a
  ``require.main === module`` guard); each case is a fresh
  ``node <file> <args>`` subprocess with the case's stdin payload.
- ``function`` — a file exporting the target name is located by static
  source scan (ESM ``export`` forms and CommonJS ``module.exports``/
  ``exports`` forms), then each case is a ``node worker.mjs``
  subprocess that parses the Python-literal argument sources, invokes
  the export (awaiting thenables), and emits the shared
  ``__CORNMARK_RESULT__`` marker protocol with the tagged-JSON result
  encoding from ``cornmark_runner.literals``.

Module format for ``.js`` files follows Node's own rule: the nearest
``package.json`` ``"type"`` field walking up from the file (a
student-shipped ``package.json`` in the archive is honored); ``.mjs``
is always ESM and ``.cjs`` always CommonJS.
"""

from __future__ import annotations

import json
import re
import secrets
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any

from cornmark_runner import harness as _h

DEFAULT_MAX_OUTPUT = _h.DEFAULT_MAX_OUTPUT
NODE_BIN = "node"
_JSHARNESS = Path(__file__).parent / "jsharness"
WORKER_MJS = str(_JSHARNESS / "worker.mjs")
TOOLS_MJS = str(_JSHARNESS / "tools.mjs")

_SOURCE_EXTS = (".js", ".mjs", ".cjs")

# Env-image project deps committed at image build, exposed through the
# /node_modules symlink; per-run deps live at /work/node_modules.
_ENV_DEPS_DIR = "/opt/cornmark-node/node_modules"


# --- JS source scanning (comments/strings blanked before matching) ---------


# A ``/`` starts a regex literal (rather than division) when the previous
# significant token cannot end an expression: start of file, an operator/
# opener, ``}`` (block boundary), or one of these keywords.
_REGEX_AFTER_CHARS = frozenset("([{=,:;!&|?+-*%^~<>")
_REGEX_AFTER_WORDS = frozenset(
    {
        "return",
        "typeof",
        "case",
        "delete",
        "void",
        "in",
        "of",
        "new",
        "instanceof",
        "yield",
        "await",
        "else",
        "do",
        "throw",
    }
)


def _scan_regex(text: str, start: int) -> int | None:
    """Index of the ``/`` closing the regex literal at ``start``, or None.

    Handles ``\\`` escapes and ``[...]`` character classes; a newline
    before the closer means this was division after all.
    """
    i = start + 1
    n = len(text)
    in_class = False
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "\n":
            return None
        if in_class:
            if ch == "]":
                in_class = False
        elif ch == "[":
            in_class = True
        elif ch == "/":
            return i
        i += 1
    return None


def _js_code(text: str) -> str:
    """Blank comments, string/template, and regex-literal contents.

    Export scanning only needs code structure; replacing literal
    contents with spaces keeps offsets stable and prevents keywords,
    braces, or quotes inside literals from spoofing declarations.
    Template literals are treated as opaque (``${}`` expressions cannot
    contain export declarations anyway). Regex-vs-division uses the
    standard previous-token heuristic — ``x / y`` stays code while
    ``return /re/`` is blanked — so exotic cases (``)``/ASI edges)
    can still leak a regex body; that is a documented limitation.
    """
    out = list(text)
    i = 0
    n = len(text)
    state = "code"  # code | line_comment | block_comment | sq | dq | tpl
    prev_sig = ""  # last significant code char (literals count as operands)
    cur_word = ""
    last_word = ""
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state == "code":
            if ch == "/" and nxt == "/":
                state = "line_comment"
                out[i] = out[i + 1] = " "
                i += 2
                continue
            if ch == "/" and nxt == "*":
                state = "block_comment"
                out[i] = out[i + 1] = " "
                i += 2
                continue
            if ch == "/" and (
                prev_sig == ""
                or prev_sig in _REGEX_AFTER_CHARS
                or ((prev_sig.isalnum() or prev_sig in "_$") and last_word in _REGEX_AFTER_WORDS)
            ):
                close = _scan_regex(text, i)
                if close is not None:
                    # Blank the literal plus its flag letters.
                    k = close + 1
                    while k < n and (text[k].isalnum() or text[k] in "_$"):
                        k += 1
                    for p in range(i, k):
                        if out[p] != "\n":
                            out[p] = " "
                    i = k
                    prev_sig = ")"  # a regex literal is a primary expression
                    cur_word = last_word = ""
                    continue
                # No closer → division operator; fall through.
            if ch in "'\"`":
                state = {"'": "sq", '"': "dq", "`": "tpl"}[ch]
                prev_sig = ch  # a string/template literal is an operand
                cur_word = last_word = ""
                i += 1
                continue
            if ch in " \t\r\n":
                if cur_word:
                    last_word = cur_word
                    cur_word = ""
                i += 1
                continue
            if ch.isalnum() or ch in "_$":
                cur_word += ch
                prev_sig = ch
            else:
                if cur_word:
                    last_word = cur_word
                    cur_word = ""
                prev_sig = ch
            i += 1
            continue
        if state == "line_comment":
            if ch == "\n":
                state = "code"
            else:
                out[i] = " "
            i += 1
            continue
        if state == "block_comment":
            if ch == "*" and nxt == "/":
                state = "code"
                out[i] = out[i + 1] = " "
                i += 2
            else:
                if ch != "\n":
                    out[i] = " "
                i += 1
            continue
        quote = {"sq": "'", "dq": '"', "tpl": "`"}[state]
        if ch == "\\":
            if text[i + 1 : i + 2] not in ("", "\n"):
                out[i] = out[i + 1] = " "
                i += 2
            else:
                out[i] = " "
                i += 1
        elif ch == quote:
            state = "code"
            i += 1
        else:
            if ch != "\n":
                out[i] = " "
            i += 1
    return "".join(out)


_IDENT = r"[A-Za-z_$][A-Za-z0-9_$]*"

_EXPORT_FN_RE = re.compile(rf"\bexport\s+(?:async\s+)?function\s+({_IDENT})\b")
# ``export default function name`` — the worker resolves the default
# export by its declared name, so discovery counts it too.
_EXPORT_DEFAULT_FN_RE = re.compile(rf"\bexport\s+default\s+(?:async\s+)?function\s+({_IDENT})\b")
# ``export default name`` where the default is a bare identifier
# (``function add(){}; export default add``). The lookahead keeps
# ``export default add()``/``add.x`` from counting — those export a
# different value than the named binding.
_EXPORT_DEFAULT_IDENT_RE = re.compile(
    rf"\bexport\s+default\s+({_IDENT})(?=\s*(?:;|/\*|//|$))", re.M
)
_EXPORT_LIST_RE = re.compile(r"\bexport\s*\{")
_CJS_MEMBER_RE = re.compile(rf"\b(?:module\.exports|exports)\s*\.\s*({_IDENT})\s*=")
# Structural prefix only — the quoted export name is blanked by
# _js_code, so the name itself is recovered from the raw text.
_CJS_DEFINE_PREFIX_RE = re.compile(
    r"\bObject\s*\.\s*defineProperty\s*\(\s*(?:module\.exports|exports)\s*,\s*"
)
_CJS_WHOLE_RE = re.compile(r"\bmodule\.exports\s*=\s*(?=[^\s=])")
_CJS_IDENT_RE = re.compile(rf"^({_IDENT})$")
_MAIN_GUARD_RE = re.compile(r"\brequire\s*\.\s*main\s*={2,3}\s*module\b")

_GROUP_PAIRS = {"(": ")", "[": "]", "{": "}"}
_GROUP_CLOSES = frozenset(")]}")


def _match_group(text: str, start: int) -> int:
    """Index just past the group opened at ``start`` (any bracket type).

    Stack-based so ``[{...}]`` nests correctly; returns ``len(text)``
    on unbalanced input.
    """
    stack = [_GROUP_PAIRS[text[start]]]
    i = start + 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in _GROUP_PAIRS:
            stack.append(_GROUP_PAIRS[ch])
        elif ch in _GROUP_CLOSES:
            if ch != stack[-1]:
                return n
            stack.pop()
            if not stack:
                return i + 1
        i += 1
    return n


def _match_brace(code: str, start: int) -> int:
    """Index just past the ``}`` matching the ``{`` at ``start``."""
    return _match_group(code, start)


def _export_list_names(code: str) -> set[str]:
    """Exported names from ``export { a, b as c }`` clauses."""
    names: set[str] = set()
    for match in _EXPORT_LIST_RE.finditer(code):
        open_brace = code.find("{", match.start())
        end = _match_brace(code, open_brace)
        body = code[open_brace + 1 : end - 1]
        # Top-level commas only (strings/comments already blanked, but
        # nested braces can still appear in re-exported expressions —
        # rare; split on commas not inside braces).
        depth = 0
        current = ""
        parts = []
        for ch in body:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            if ch == "," and depth == 0:
                parts.append(current)
                current = ""
            else:
                current += ch
        if current.strip():
            parts.append(current)
        for part in parts:
            # ``name`` or ``name as alias`` → exported name is the alias.
            ids = re.findall(_IDENT, part)
            if ids:
                names.add(ids[-1])
    return names


def _split_top_commas(segment: str) -> list[str]:
    """Split on commas at bracket depth 0 (literals already blanked)."""
    parts: list[str] = []
    depth = 0
    current = ""
    for ch in segment:
        if ch in _GROUP_PAIRS:
            depth += 1
        elif ch in _GROUP_CLOSES:
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += ch
    if current.strip():
        parts.append(current)
    return parts


def _top_level_index(segment: str, targets: str) -> int:
    """First index of a ``targets`` char at bracket depth 0, else -1."""
    depth = 0
    i = 0
    n = len(segment)
    while i < n:
        ch = segment[i]
        if ch in _GROUP_PAIRS:
            depth += 1
        elif ch in _GROUP_CLOSES:
            depth -= 1
        elif depth == 0 and ch in targets:
            return i
        i += 1
    return -1


def _binding_target(segment: str) -> str:
    """Strip a destructuring default (``= expr``) at top level."""
    idx = _top_level_index(segment, "=")
    # ``=`` inside ``=>``/``==`` belongs to the default expression only
    # when it is the FIRST top-level ``=``; the left side never contains
    # one, so the first hit is the assignment.
    if idx >= 0:
        return segment[:idx]
    return segment


def _binding_names(segment: str) -> set[str]:
    """Bound identifiers inside a destructuring pattern.

    ``{ a, b: c, d = f(x), ...rest }`` binds a, c, d, rest — property
    names before ``:`` and default-value expressions are not bindings.
    ``[x, , {y}]`` binds x and y. Best-effort: computed keys and
    pathological defaults may add noise, which only affects discovery.
    """
    segment = segment.strip()
    if not segment:
        return set()
    names: set[str] = set()
    if segment[0] in "{[":
        end = _match_group(segment, 0)
        inner = segment[1 : end - 1] if end <= len(segment) else segment[1:]
        for part in _split_top_commas(inner):
            part = _binding_target(part).strip()
            if not part:
                continue
            if part.startswith("..."):
                part = part[3:].strip()
            colon = _top_level_index(part, ":")
            if segment[0] == "{" and colon >= 0:
                # ``key: binding`` — only the right side binds.
                names.update(_binding_names(part[colon + 1 :]))
            elif part[0] in "{[":
                names.update(_binding_names(part))
            else:
                ident = re.match(_IDENT, part)
                if ident:
                    names.add(ident.group(0))
        return names
    ident = re.match(_IDENT, segment)
    return {ident.group(0)} if ident else set()


def _declared_names(code: str, keyword: str) -> set[str]:
    """All identifiers declared by ``export const|let|var`` clauses.

    Handles multi-declarator exports (``export const a = 1, b = 2``)
    and destructuring patterns (``export const { a } = obj``).
    """
    names: set[str] = set()
    pattern = re.compile(rf"\bexport\s+(?:{keyword})\s+", re.M)
    for match in pattern.finditer(code):
        i = match.end()
        n = len(code)
        while True:
            # Skip whitespace, then read one declarator.
            while i < n and code[i] in " \t\n":
                i += 1
            if i < n and code[i] in "{[":
                end = _match_group(code, i)
                names.update(_binding_names(code[i:end]))
                i = end
            else:
                name_match = re.match(_IDENT, code[i:])
                if not name_match:
                    break
                names.add(name_match.group(0))
                i += name_match.end()
            # Skip the initializer/declarator up to ',' or ';' at
            # paren/brace/bracket depth 0 (strings already blanked).
            depth = 0
            while i < n:
                ch = code[i]
                if ch in "([{":
                    depth += 1
                elif ch in ")]}":
                    depth -= 1
                elif depth == 0 and ch in ",;":
                    break
                i += 1
            if i >= n or code[i] != ",":
                break
            i += 1
    return names


_QUOTED_KEY_RE = re.compile(r"(['\"])\s*\1\s*[:(]")

# Reserved words can match the ``name(`` method pattern (``key: function()``)
# but can never be a callable export target.
_JS_RESERVED = frozenset(
    {
        "arguments",
        "await",
        "break",
        "case",
        "catch",
        "class",
        "const",
        "continue",
        "debugger",
        "default",
        "delete",
        "do",
        "else",
        "enum",
        "eval",
        "export",
        "extends",
        "false",
        "finally",
        "for",
        "function",
        "if",
        "implements",
        "import",
        "in",
        "instanceof",
        "interface",
        "let",
        "new",
        "null",
        "package",
        "private",
        "protected",
        "public",
        "return",
        "static",
        "super",
        "switch",
        "this",
        "throw",
        "true",
        "try",
        "typeof",
        "undefined",
        "var",
        "void",
        "while",
        "with",
        "yield",
    }
)


def _quoted_key_name(raw: str, pos: int) -> str | None:
    """Unescaped contents of the string literal opening at ``pos``."""
    quote = raw[pos]
    j = pos + 1
    n = len(raw)
    while j < n:
        if raw[j] == "\\":
            j += 2
            continue
        if raw[j] == quote:
            return raw[pos + 1 : j]
        j += 1
    return None


def _object_literal_keys(code: str, raw: str, start: int) -> set[str]:
    """Top-level keys of an object literal starting at ``{`` index.

    ``code`` is the blanked scan text; ``raw`` is the original source at
    the same offsets (needed because quoted keys are blanked in ``code``).
    """
    end = _match_group(code, start)
    body = code[start + 1 : end - 1]
    raw_body = raw[start + 1 : end - 1]
    keys: set[str] = set()
    # Depth-1 members: ``key: value``, shorthand ``name``, and methods
    # ``name(``. ``in_value`` tracks the run after a ``key:`` colon so
    # value identifiers (``{a: f}``) are not mistaken for shorthand keys.
    depth = 0
    in_value = False
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if ch in "([{":
            depth += 1
            i += 1
            continue
        if ch in ")]}":
            depth -= 1
            i += 1
            continue
        if depth == 0 and ch == ",":
            in_value = False
            i += 1
            continue
        if depth == 0 and not in_value:
            if ch in "'\"":
                qm = _QUOTED_KEY_RE.match(body, i)
                if qm:
                    name = _quoted_key_name(raw_body, i)
                    if name is not None:
                        keys.add(name)
                    # Rewind a consumed ``(`` so method params stay at
                    # depth > 0 and are not mistaken for keys.
                    last = body[qm.end() - 1]
                    in_value = in_value or last == ":"
                    i = qm.end() - (1 if last == "(" else 0)
                    continue
            m = re.match(rf"({_IDENT})\s*([:,)(]|$)", body[i:])
            if m:
                if m.group(1) not in _JS_RESERVED:
                    keys.add(m.group(1))
                last = body[i + m.end() - 1]
                in_value = in_value or last == ":"
                i += m.end() - (1 if last == "(" else 0)
                continue
        i += 1
    return keys


def _cjs_define_names(code: str, raw: str) -> set[str]:
    """Export names from ``Object.defineProperty(exports, 'name', …)``.

    The quoted name is blanked in ``code``; recover it from ``raw`` at
    the same offset (``_js_code`` preserves layout).
    """
    names: set[str] = set()
    for match in _CJS_DEFINE_PREFIX_RE.finditer(code):
        qm = re.match(r"(['\"])", raw[match.end() :])
        if not qm:
            continue
        name = _quoted_key_name(raw, match.end())
        if name:
            names.add(name)
    return names


def _js_export_names(text: str) -> set[str]:
    """Best-effort set of names a JS module exports (ESM + CJS forms)."""
    code = _js_code(text)
    names: set[str] = set()
    names.update(m.group(1) for m in _EXPORT_FN_RE.finditer(code))
    names.update(m.group(1) for m in _EXPORT_DEFAULT_FN_RE.finditer(code))
    names.update(m.group(1) for m in _EXPORT_DEFAULT_IDENT_RE.finditer(code))
    names.update(_declared_names(code, "const"))
    names.update(_declared_names(code, "let"))
    names.update(_declared_names(code, "var"))
    names.update(_export_list_names(code))
    # CommonJS forms.
    names.update(m.group(1) for m in _CJS_MEMBER_RE.finditer(code))
    names.update(_cjs_define_names(code, text))
    # module.exports = { ... } / module.exports = function name /
    # module.exports = name
    for match in _CJS_WHOLE_RE.finditer(code):
        rest = code[match.end() :].lstrip()
        if rest.startswith("{"):
            brace_at = code.index("{", match.end())
            names.update(_object_literal_keys(code, text, brace_at))
        else:
            ident = _CJS_IDENT_RE.match(rest)
            if ident:
                names.add(ident.group(1))
            fn = re.match(rf"(?:async\s+)?function\s+({_IDENT})", rest)
            if fn:
                names.add(fn.group(1))
    return names


def _iter_js_files(src_dir: Path) -> list[Path]:
    files: list[Path] = []
    for ext in _SOURCE_EXTS:
        for path in sorted(src_dir.rglob(f"*{ext}")):
            # Skip vendored dependencies shipped inside the archive —
            # they are not submission source and would only add noise
            # (and possible ambiguous_function hits) to discovery.
            if path.is_file() and "node_modules" not in path.relative_to(src_dir).parts:
                files.append(path)
    # Case-insensitive extras (.JS/.MJS) — Node treats them like .js.
    seen = {p.resolve() for p in files}
    for path in sorted(src_dir.rglob("*")):
        if (
            path.is_file()
            and path.suffix.lower() in _SOURCE_EXTS
            and path.resolve() not in seen
            and "node_modules" not in path.relative_to(src_dir).parts
        ):
            files.append(path)
    return sorted(files, key=lambda p: str(p))


def _discover_function_js(spec: dict[str, Any], name: str) -> tuple[str | None, str | None]:
    """Locate the file exporting ``name``; returns (relpath, error)."""
    src_dir = Path(spec["src_dir"])
    candidates: list[str] = []
    for path in _iter_js_files(src_dir):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if name in _js_export_names(text):
            candidates.append(str(path.relative_to(src_dir)))
    if not candidates:
        return None, "function_not_found"
    if len(candidates) > 1:
        return None, "ambiguous_function"
    return candidates[0], None


def _discover_entrypoint_js(spec: dict[str, Any]) -> tuple[str | None, str | None]:
    """Find the sole ``require.main === module``-guarded file."""
    src_dir = Path(spec["src_dir"])
    guarded: list[str] = []
    for path in _iter_js_files(src_dir):
        # ``require`` does not exist in ESM — a guard in an .mjs file is
        # dead text, not an entrypoint signal.
        if path.suffix.lower() == ".mjs":
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if _MAIN_GUARD_RE.search(_js_code(text)):
            guarded.append(str(path.relative_to(src_dir)))
    if len(guarded) == 1:
        return guarded[0], None
    if not guarded:
        return None, "entrypoint_not_found"
    return None, "ambiguous_entrypoint"


# --- unit tests (node:test via TAP reporter) ---------------------------------

_TAP_CASE_RE = re.compile(r"^(not )?ok\s+\d+\s+-\s+(.*)$")
_MAX_UNIT_CASES = 1000


def _tap_cases(stdout: str) -> list[dict[str, str]]:
    """Parse ``node --test`` TAP output into per-case {name, status}.

    Only column-0 ``ok``/``not ok`` lines count — subtests are indented
    and ``# Subtest:``/diagnostic lines are ignored. ``# SKIP``/``# TODO``
    directives map to ``skipped``.
    """
    cases: list[dict[str, str]] = []
    for line in stdout.splitlines():
        match = _TAP_CASE_RE.match(line)
        if not match:
            continue
        negated, rest = match.groups()
        directive = ""
        name = rest
        hash_at = rest.find(" # ")
        if hash_at >= 0:
            name = rest[:hash_at]
            directive = rest[hash_at:].upper()
        if "SKIP" in directive or "TODO" in directive:
            status = "skipped"
        elif negated:
            status = "failed"
        else:
            status = "passed"
        cases.append({"name": name.strip()[:200] or "(unnamed)", "status": status})
        if len(cases) >= _MAX_UNIT_CASES:
            break
    return cases


def _run_unit_test_js(
    spec: dict[str, Any], test: dict[str, Any], timeout: float, max_output: int
) -> dict[str, Any]:
    jt_dir = Path(spec["work_dir"]) / "jt"
    jt_dir.mkdir(parents=True, exist_ok=True)
    jt_path = jt_dir / f"{_h._sanitize_test_id(test['id'])}.test.mjs"
    source = test.get("source") or ""
    jt_path.write_text(source, encoding="utf-8")
    try:
        # ``node --test <file>`` wraps the file itself as a subtest, so
        # per-test lines come out indented. Running the file directly
        # with ``--test-reporter=tap`` executes the node:test suite it
        # imports and emits each test as a top-level TAP line.
        outcome = _h._run_limited(
            [NODE_BIN, "--test-reporter=tap", str(jt_path)],
            stdin_bytes=None,
            cwd=Path(spec["src_dir"]),
            env=_js_env(spec),
            timeout=timeout,
            max_output=max_output,
        )
        outcome["cases"] = _tap_cases(outcome["stdout"])
        outcome["jt_source"] = source
        return outcome
    finally:
        with suppress(OSError):
            jt_path.unlink()


# --- freeze ------------------------------------------------------------------


def _freeze_requirements_js(spec: dict[str, Any]) -> str | None:
    """List installed top-level packages (per-run + env-image deps)."""
    outcome = _h._run_limited(
        [NODE_BIN, TOOLS_MJS, "freeze", "/work/node_modules", _ENV_DEPS_DIR],
        stdin_bytes=None,
        cwd=Path(spec["work_dir"]),
        env=_js_env(spec),
        timeout=60,
        max_output=262144,
    )
    if outcome["spawn_error"] or outcome["timed_out"] or outcome["exit_code"] != 0:
        return None
    text = outcome["stdout"].strip()
    return text or ""


# --- tracing wrappers ---------------------------------------------------------


def _js_env(spec: dict[str, Any]) -> dict[str, str]:
    # Same PYTHONPATH discipline as the other harnesses: the trusted
    # /opt/cornmark path only; nothing student-controlled on it.
    return _h._worker_env(spec)


def _trace_js_unit(test_id: str, outcome: dict[str, Any]) -> None:
    body = [f"exit: {_h._outcome_status(outcome)}"]
    body.extend(_h._output_excerpts(outcome))
    cases = outcome.get("cases") or []
    if cases:
        body.append(f"cases: {len(cases)}")
        for c in cases[:20]:
            body.append(f"  {c.get('name')}: {c.get('status')}")
    _h._trace_block(f"unit test {test_id} (javascript/node:test)", body)


def _trace_js_function(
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


def _trace_js_cli(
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
    spec["language"] = "javascript"
    src_dir = Path(spec["src_dir"])
    max_output = int(spec.get("max_output_bytes") or DEFAULT_MAX_OUTPUT)
    tests = spec.get("tests") or []
    resolved_requirements = _freeze_requirements_js(spec)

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
                outcome = _run_unit_test_js(spec, test, timeout, max_output)
                _trace_js_unit(test_id, outcome)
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
                    entrypoint, entry_err = str(explicit), None
                    src_root = Path(spec["src_dir"])
                    entry_path = src_root / entrypoint
                    if (
                        not entrypoint.lower().endswith(_SOURCE_EXTS)
                        or not entry_path.is_file()
                        or not entry_path.resolve().is_relative_to(src_root.resolve())
                    ):
                        entry_err = "entrypoint_not_found"
                else:
                    if entrypoint_cache is None:
                        entrypoint_cache = _discover_entrypoint_js(spec)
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
                            NODE_BIN,
                            str(src_dir / entrypoint),
                            *[str(a) for a in case.get("args") or []],
                        ]
                        stdin_text = case.get("stdin") or ""
                        outcome = _h._run_limited(
                            cmd,
                            stdin_bytes=stdin_text.encode("utf-8"),
                            cwd=src_dir,
                            env=_js_env(spec),
                            timeout=timeout,
                            max_output=max_output,
                        )
                        _trace_js_cli(entrypoint, case, case_index, outcome)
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
                    function_cache[target] = _discover_function_js(spec, target)
                relpath, disc_err = function_cache[target]
                if disc_err or not relpath:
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
                                "file": str(src_dir / relpath),
                                "src_dir": str(src_dir),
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
                            env=_js_env(spec),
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
                        _trace_js_function(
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
        sys.stderr.write("usage: javascript_harness.py <spec.json>\n")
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
