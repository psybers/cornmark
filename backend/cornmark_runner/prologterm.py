"""Prolog term source parsing and canonicalization (ADR 0094).

CornMark's ``prolog`` language carries case arguments and expected
results as *Prolog term source*, not Python literals. Inside the
sandbox, ``swipl`` parses argument terms with ``read_term``/``term_string``
and emits results with ``write_term(quoted(true), ignore_ops(true))``.
Both the authoring side (``apps.projects.case_validation``) and the
runner service need the *same* canonical form to compare an author's
expected term against a student's result term, so canonicalization is
defined once here in Python:

- :func:`canonicalize` parses a single Prolog term and returns a
  deterministic canonical rendering. It is used for ``expected.literal``
  values at authoring time and for observed results service-side.
- :func:`check_source` performs tokenizer-level validation only; it is
  used for case *arguments*, which are parsed for real inside the
  sandbox (full ``read_term`` syntax, including custom operators, is
  allowed there even though this module implements the standard
  operator table only).

Canonical form rules (all deterministic):

- atoms matching ``[a-z][A-Za-z0-9_]*`` print bare; every other atom is
  single-quoted with ``\\`` and ``'`` escaped;
- strings print double-quoted with ``\\``, ``"``, and control characters
  escaped;
- integers print decimal; floats print ``repr``; rationals ``NrD``;
- variables are renumbered ``_G0``, ``_G1``, ... in order of first
  occurrence (anonymous ``_`` is fresh every time), preserving sharing;
- proper lists print ``[a, b]``; improper lists ``[H|T]``;
- every other compound prints prefix ``f(a, b)`` — no operators.

Anything outside this grammar (dicts ``{...}``, backquoted atoms,
cyclic terms, blobs, strings with characters that cannot be escaped)
raises :class:`PrologTermError`; callers treat that as a test/config
error, never a silent pass.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, NoReturn

MAX_TERM_SOURCE_LENGTH = 8000
MAX_TERM_DEPTH = 100
MAX_TERM_NODES = 100_000


class PrologTermError(ValueError):
    """Term source failed parsing or canonicalization."""


# ---------------------------------------------------------------------------
# AST nodes (plain tuples)
# ---------------------------------------------------------------------------
# ("atom", name) ("var", vid) ("num", text) ("str", text)
# ("list", items, tail|None) ("comp", functor, args)

# Nodes are plain tuples of varying arity (see the shapes above);
# ``Term`` is intentionally loose — node access is guarded by the
# ``kind`` checks in the writer/traversal helpers.
Term = tuple[Any, ...]


# ---------------------------------------------------------------------------
# Operator table (SWI-Prolog default user-module operators)
# ---------------------------------------------------------------------------

# name -> (precedence, spec); spec in {xfx, xfy, yfx}
_INFIX: dict[str, tuple[int, str]] = {
    ".": (100, "yfx"),
    ",": (1000, "xfy"),
    "->": (1050, "xfy"),
    "*->": (1050, "xfy"),
    ";": (1100, "xfy"),
    "|": (1105, "xfy"),
    "-->": (1200, "xfx"),
    ":-": (1200, "xfx"),
    "==>": (1200, "xfx"),
    "=>": (1200, "xfx"),
    "**": (200, "xfx"),
    "^": (200, "xfy"),
    "*": (400, "yfx"),
    "/": (400, "yfx"),
    "//": (400, "yfx"),
    "<<": (400, "yfx"),
    ">>": (400, "yfx"),
    "div": (400, "yfx"),
    "mod": (400, "yfx"),
    "rdiv": (400, "yfx"),
    "rem": (400, "yfx"),
    "xor": (400, "yfx"),
    "-": (500, "yfx"),
    "/\\": (500, "yfx"),
    "\\/": (500, "yfx"),
    "+": (500, "yfx"),
    ":": (600, "xfy"),
    ":<": (700, "xfx"),
    "@<": (700, "xfx"),
    "@=<": (700, "xfx"),
    "@>": (700, "xfx"),
    "@>=": (700, "xfx"),
    "\\=": (700, "xfx"),
    "\\=@=": (700, "xfx"),
    "\\==": (700, "xfx"),
    "<": (700, "xfx"),
    "=": (700, "xfx"),
    "=:=": (700, "xfx"),
    "=..": (700, "xfx"),
    "=@=": (700, "xfx"),
    "=\\=": (700, "xfx"),
    "=<": (700, "xfx"),
    "==": (700, "xfx"),
    ">": (700, "xfx"),
    ">:<": (700, "xfx"),
    ">=": (700, "xfx"),
    "as": (700, "xfx"),
    "is": (700, "xfx"),
    ":=": (800, "xfx"),
    # Word operators above are atoms; symbolic ones are graphic tokens.
}

# name -> (precedence, spec); spec in {fx, fy}
_PREFIX: dict[str, tuple[int, str]] = {
    "-": (200, "fy"),
    "\\": (200, "fy"),
    "+": (200, "fy"),
    "\\+": (900, "fy"),
    "?-": (1200, "fx"),
    ":-": (1200, "fx"),  # directive position; infix handled separately
    # fx directive words (rarely data, kept for completeness)
    "discontiguous": (1150, "fx"),
    "dynamic": (1150, "fx"),
    "initialization": (1150, "fx"),
    "meta_predicate": (1150, "fx"),
    "module_transparent": (1150, "fx"),
    "multifile": (1150, "fx"),
    "public": (1150, "fx"),
    "table": (1150, "fx"),
    "thread_initialization": (1150, "fx"),
    "thread_local": (1150, "fx"),
    "volatile": (1150, "fx"),
}

# Chars that may appear in a "symbolic" (graphic) atom token. SWI-Prolog
# additionally treats ';' and '!' as graphic characters.
_GRAPHIC_CHARS = frozenset("#$&*+-./:<=>?@^~\\;!")
# Solo-character tokens (not graphic atoms).
_SOLO = frozenset("()[]{},|")

_IDENT_RE = re.compile(r"[a-z][A-Za-z0-9_]*")
_VAR_RE = re.compile(r"[A-Z_][A-Za-z0-9_]*")
_BARE_ATOM_RE = re.compile(r"[a-z][A-Za-z0-9_]*\Z")

# Signs are never part of a number token: '-4' parses as the prefix
# operator applied to 4, matching read_term (which displays '-(4)' as -4).
_INT_RE = re.compile(r"\d+")
# Exponent notation is valid with or without a decimal point
# (``1e10``, ``2E5`` — verified against swipl number_string/2).
_FLOAT_RE = re.compile(r"\d+\.\d+(?:[eE][+-]?\d+)?|\d+\.\d*[eE][+-]?\d+|\d+[eE][+-]?\d+")
_HEX_RE = re.compile(r"0[xX][0-9a-fA-F]+")
_OCT_RE = re.compile(r"0[oO][0-7]+")
_BIN_RE = re.compile(r"0[bB][01]+")
_CHARCODE_RE = re.compile(r"0'(?:\\.|[^\\])")
_RATIONAL_RE = re.compile(r"(\d+)r(\d+)")


# ---------------------------------------------------------------------------
# Tokenizer
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Tok:
    kind: str  # var | atom | num | str | lp | rp | lb | rb | bar | comma | end
    text: str = ""


def _fail(message: str) -> NoReturn:
    raise PrologTermError(message)


def _is_layout(ch: str) -> bool:
    return ch in " \t\r\n"


def _tokenize(text: str) -> list[_Tok]:
    toks: list[_Tok] = []
    i, n = 0, len(text)
    # Whether the next token may start an operand. '-4' is a negative
    # number literal only in operand position; after an operand '-' is
    # always an operator (verified against swipl read_term).
    expect_operand = True
    while i < n:
        c = text[i]
        if _is_layout(c):
            i += 1
            continue
        if c == "%":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if c in "([":
            toks.append(_Tok("lp" if c == "(" else "lb"))
            expect_operand = True
            i += 1
            continue
        if c in ")]":
            toks.append(_Tok("rp" if c == ")" else "rb"))
            expect_operand = False
            i += 1
            continue
        if c == "{":
            _fail("dict terms ({...}) are not supported.")
        if c == "`":
            _fail("backquoted atoms are not supported.")
        if c == ",":
            toks.append(_Tok("comma", ","))
            expect_operand = True
            i += 1
            continue
        if c == "|":
            toks.append(_Tok("bar", "|"))
            expect_operand = True
            i += 1
            continue
        if c == "." and (i + 1 >= n or _is_layout(text[i + 1]) or text[i + 1] == "%"):
            toks.append(_Tok("end", "."))
            i += 1
            continue
        if c == "-" and expect_operand and i + 1 < n and text[i + 1].isdigit():
            m = _match_signed_number(text, i)
            if m is not None:
                raw, end = m
                toks.append(_Tok("num", raw))
                expect_operand = False
                i = end
                continue
        if c == '"':
            j = i + 1
            buf: list[str] = []
            while True:
                if j >= n:
                    _fail("unterminated string literal.")
                ch = text[j]
                if ch == '"':
                    break
                if ch == "\\":
                    if j + 1 >= n:
                        _fail("unterminated escape in string literal.")
                    buf.append(_decode_escape(text, j))
                    j += _escape_len(text, j)
                    continue
                buf.append(ch)
                j += 1
            toks.append(_Tok("str", "".join(buf)))
            expect_operand = False
            i = j + 1
            continue
        if c == "'":
            j = i + 1
            buf = []
            while True:
                if j >= n:
                    _fail("unterminated quoted atom.")
                ch = text[j]
                if ch == "'":
                    if j + 1 < n and text[j + 1] == "'":
                        buf.append("'")
                        j += 2
                        continue
                    break
                if ch == "\\":
                    if j + 1 >= n:
                        _fail("unterminated escape in quoted atom.")
                    buf.append(_decode_escape(text, j))
                    j += _escape_len(text, j)
                    continue
                buf.append(ch)
                j += 1
            # Quoted atoms are never operators.
            toks.append(_Tok("atom", "".join(buf)))
            expect_operand = False
            i = j + 1
            continue
        if c.isdigit():
            num_match = _match_number(text, i)
            if num_match is None:
                _fail(f"invalid number at offset {i}.")
            toks.append(_Tok("num", num_match.group(0)))
            expect_operand = False
            i = num_match.end()
            continue
        if c.isalpha() or c == "_":
            j = i
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            word = text[i:j]
            if _VAR_RE.fullmatch(word):
                toks.append(_Tok("var", word))
                expect_operand = False
            else:
                toks.append(_Tok("atom", word))
                # Operator atoms are followed by an operand; plain atoms
                # are operands themselves. (Word operators only appear
                # in operator position in valid terms.)
                expect_operand = word in _INFIX or word in _PREFIX
            i = j
            continue
        # Graphic (symbolic) atom run.
        if c in _GRAPHIC_CHARS:
            j = i
            while j < n:
                ch = text[j]
                if ch == "." and (j + 1 >= n or _is_layout(text[j + 1]) or text[j + 1] == "%"):
                    break
                if ch not in _GRAPHIC_CHARS:
                    break
                j += 1
            if j == i:
                _fail(f"unexpected character {c!r} at offset {i}.")
            word = text[i:j]
            toks.append(_Tok("atom", word))
            expect_operand = word in _INFIX or word in _PREFIX
            i = j
            continue
        _fail(f"unexpected character {c!r} at offset {i}.")
    toks.append(_Tok("end", ""))
    return toks


_ESCAPES = {
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "\\": "\\",
    '"': '"',
    "'": "'",
}


def _hex_digits(text: str, i: int, limit: int) -> int:
    j = i
    while j < len(text) and j - i < limit and text[j] in "0123456789abcdefABCDEF":
        j += 1
    return j - i


def _escape_len(text: str, i: int) -> int:
    """Length of the escape sequence starting at ``text[i] == '\\\\'``."""
    n = len(text)
    if i + 1 >= n:
        return n - i
    c = text[i + 1]
    if c == "x":
        return 2 + _hex_digits(text, i + 2, 2)
    if c in "uU":
        return 2 + _hex_digits(text, i + 2, 4 if c == "u" else 8)
    return 2


def _decode_escape(text: str, i: int) -> str:
    """Decode the escape at ``text[i] == '\\\\'`` to its character."""
    n = len(text)
    c = text[i + 1] if i + 1 < n else ""
    if c in _ESCAPES:
        return _ESCAPES[c]
    if c == "x":
        j = i + 2
        digits = ""
        while j < n and len(digits) < 2 and text[j] in "0123456789abcdefABCDEF":
            digits += text[j]
            j += 1
        if digits:
            return chr(int(digits, 16))
    if c in "uU":
        width = 4 if c == "u" else 8
        j = i + 2
        digits = ""
        while j < n and len(digits) < width and text[j] in "0123456789abcdefABCDEF":
            digits += text[j]
            j += 1
        if len(digits) == width:
            return chr(int(digits, 16))
    # Unknown escape: the backslash quotes the character itself.
    return c


def _match_number(text: str, i: int) -> re.Match[str] | None:
    for rx in (_CHARCODE_RE, _HEX_RE, _OCT_RE, _BIN_RE, _RATIONAL_RE, _FLOAT_RE, _INT_RE):
        m = rx.match(text, i)
        if m is not None:
            return m
    return None


def _match_signed_number(text: str, i: int) -> tuple[str, int] | None:
    """Match ``-`` + decimal int/float/rational at ``text[i] == '-'``.

    Only decimal numbers take a sign; bases (0x/0o/0b), char codes
    (0'c) and anything else fall through to the operator path.
    Returns ``(raw_token_text, end_offset)``.
    """
    j = i + 1
    if j < len(text) and text[j] == "0" and j + 1 < len(text) and text[j + 1] in "xXoObB'":
        return None
    for rx in (_FLOAT_RE, _RATIONAL_RE, _INT_RE):
        m = rx.match(text, j)
        if m is not None:
            return "-" + m.group(0), m.end()
    return None


# ---------------------------------------------------------------------------
# Number canonicalization
# ---------------------------------------------------------------------------


def _canonical_number(raw: str) -> str:
    sign = ""
    if raw.startswith("-"):
        sign, raw = "-", raw[1:]
    if _CHARCODE_RE.fullmatch(raw):
        body = raw[2:]
        if body.startswith("\\"):
            return str(ord(_decode_escape(body, 0)))
        return str(ord(body))
    if _HEX_RE.fullmatch(raw):
        return str(int(raw, 16))
    if _OCT_RE.fullmatch(raw):
        return str(int(raw, 8))
    if _BIN_RE.fullmatch(raw):
        return str(int(raw, 2))
    m = _RATIONAL_RE.fullmatch(raw)
    if m is not None:
        num, den = int(m.group(1)), int(m.group(2))
        if den == 0:
            _fail("rational with zero denominator.")
        return sign + f"{num}r{den}"
    if "." in raw or "e" in raw or "E" in raw:
        try:
            value = float(raw)
        except ValueError:
            _fail(f"invalid float {raw!r}.")
        if value != value or value in (float("inf"), float("-inf")):
            _fail("non-finite numbers are not supported.")
        return sign + repr(value)
    try:
        return sign + str(int(raw, 10))
    except ValueError:
        _fail(f"invalid number {raw!r}.")


# ---------------------------------------------------------------------------
# Parser (precedence climbing)
# ---------------------------------------------------------------------------


class _Parser:
    def __init__(self, text: str):
        if not isinstance(text, str) or not text.strip():
            _fail("expected a non-empty term.")
        if len(text) > MAX_TERM_SOURCE_LENGTH:
            _fail("term source is too long.")
        self._toks = _tokenize(text)
        self._pos = 0
        self._vars: dict[str, int] = {}
        self._next_var = 0
        self._nodes = 0

    # -- token helpers ----------------------------------------------------

    def _peek(self) -> _Tok:
        return self._toks[self._pos]

    def _next(self) -> _Tok:
        tok = self._toks[self._pos]
        self._pos += 1
        return tok

    def _node(self, node: Term) -> Term:
        self._nodes += 1
        if self._nodes > MAX_TERM_NODES:
            _fail("term is too large.")
        return node

    def _var_id(self, name: str) -> int:
        # Anonymous '_' is fresh at every occurrence; named variables
        # (including '_Foo') share by name. All variables draw from one
        # counter so canonical '_G<n>' names never collide.
        if name == "_":
            vid = self._next_var
            self._next_var += 1
            return vid
        if name not in self._vars:
            self._vars[name] = self._next_var
            self._next_var += 1
        return self._vars[name]

    # -- grammar ----------------------------------------------------------

    def parse(self) -> Term:
        node = self._expr(1200, stops=frozenset())
        tok = self._peek()
        if tok.kind == "end" and tok.text == ".":
            # Explicit '.' clause terminator; only EOF may follow.
            self._next()
            tok = self._peek()
        if tok.kind != "end":
            _fail(f"unexpected {tok.text or tok.kind!r} after term.")
        return node

    def _expr(self, max_prec: int, *, stops: frozenset[str]) -> Term:
        """Parse an expression.

        ``max_prec`` is the loosest operator precedence (largest
        precedence number) allowed here: Prolog binds *tighter* at
        smaller numbers, so an infix operator is consumed only when its
        precedence is <= ``max_prec``. ``stops`` names operator tokens
        that terminate the expression instead (',' and '|' separators
        inside argument lists and list literals).
        """
        lhs = self._operand()
        depth = 1
        last_prec: int | None = None
        last_xfx = False
        while True:
            tok = self._peek()
            op = self._infix_name(tok)
            if op is None or op in stops:
                return lhs
            prec, spec = _INFIX[op]
            if prec > max_prec:
                return lhs
            # xfx operators are non-associative: 'a=b=c' is a priority
            # clash in Prolog, not a left-nested term.
            if last_xfx and prec == last_prec:
                _fail(f"operator priority clash at {op!r}.")
            self._next()
            # xfy is right-associative (same precedence allowed on the
            # right); xfx/yfx require the right side to bind tighter.
            rhs_max = prec if spec == "xfy" else prec - 1
            rhs = self._expr(rhs_max, stops=stops)
            lhs = self._node(("comp", op, [lhs, rhs]))
            last_prec, last_xfx = prec, spec == "xfx"
            depth += 1
            if depth > MAX_TERM_DEPTH:
                _fail("term is too deeply nested.")

    @staticmethod
    def _infix_name(tok: _Tok) -> str | None:
        if tok.kind == "comma":
            return ","
        if tok.kind == "bar":
            return "|"
        if tok.kind == "atom":
            return tok.text if tok.text in _INFIX else None
        return None

    def _operand(self) -> Term:
        tok = self._next()
        if tok.kind == "var":
            return self._node(("var", self._var_id(tok.text)))
        if tok.kind == "str":
            return self._node(("str", tok.text))
        if tok.kind == "num":
            return self._node(("num", _canonical_number(tok.text)))
        if tok.kind == "atom":
            name = tok.text
            # Compound: atom (word or symbolic) immediately followed by '('.
            if self._peek().kind == "lp":
                self._next()
                args = self._args()
                return self._node(("comp", name, args))
            # Prefix operator (graphic '-'/'+ '/'\\'/'\\+'/'?-'/':-' or a
            # directive word). fy allows the same precedence inside;
            # fx requires tighter binding.
            if name in _PREFIX:
                prec, spec = _PREFIX[name]
                arg_max = prec if spec == "fy" else prec - 1
                arg = self._expr(arg_max, stops=frozenset())
                return self._node(("comp", name, [arg]))
            # Infix-only operators cannot start a term.
            if name in _INFIX:
                _fail(f"operator {name!r} needs a left operand.")
            return self._node(("atom", name))
        if tok.kind == "lp":
            node = self._expr(1200, stops=frozenset())
            self._expect("rp", "')'")
            return node
        if tok.kind == "lb":
            return self._list()
        if tok.kind == "end":
            _fail("unexpected end of term.")
        _fail(f"unexpected {tok.text or tok.kind!r}.")

    def _args(self) -> list[Term]:
        """Parse ``a, b, ...)`` argument list inside compound parens."""
        args: list[Term] = []
        if self._peek().kind == "rp":
            self._next()
            return args
        while True:
            # ',' is the argument separator; '|' stays an operator here
            # (f(a|b) is f/1 with '|'(a,b), verified against swipl).
            args.append(self._expr(1200, stops=frozenset({","})))
            tok = self._peek()
            if tok.kind == "comma":
                self._next()
                continue
            if tok.kind == "rp":
                self._next()
                return args
            _fail(f"expected ',' or ')' in argument list, got {tok.text or tok.kind!r}.")

    def _list(self) -> Term:
        items: list[Term] = []
        tail: Term | None = None
        if self._peek().kind == "rb":
            self._next()
            return self._node(("list", items, None))
        while True:
            items.append(self._expr(1200, stops=frozenset({",", "|"})))
            tok = self._peek()
            if tok.kind == "comma":
                self._next()
                continue
            if tok.kind == "bar":
                self._next()
                tail = self._expr(1200, stops=frozenset({",", "|"}))
                if self._peek().kind != "rb":
                    _fail("expected ']' after list tail.")
                self._next()
                return self._node(("list", items, tail))
            if tok.kind == "rb":
                self._next()
                return self._node(("list", items, None))
            _fail(f"expected ',', '|' or ']' in list, got {tok.text or tok.kind!r}.")

    def _expect(self, kind: str, what: str) -> None:
        if self._peek().kind != kind:
            tok = self._peek()
            _fail(f"expected {what}, got {tok.text or tok.kind!r}.")
        self._next()


# Prefix operator lookup covers both graphic atoms ('-', '\+', ...)
# and directive words; the operand parser consults _PREFIX before
# treating an atom as a plain atom.


# ---------------------------------------------------------------------------
# Canonical writer
# ---------------------------------------------------------------------------


def _quote_atom(name: str) -> str:
    if _BARE_ATOM_RE.fullmatch(name):
        return name
    # Symbolic atoms may print bare only when they consist solely of
    # graphic chars and cannot be confused with punctuation. ',' and '|'
    # are solo chars (never in _GRAPHIC_CHARS), so they quote naturally.
    if name and all(c in _GRAPHIC_CHARS for c in name) and not name.endswith("."):
        return name
    out = ["'"]
    for ch in name:
        if ch == "'":
            out.append("''")
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif 32 <= ord(ch) < 127:
            out.append(ch)
        elif ord(ch) < 256:
            out.append(f"\\x{ord(ch):02x}")
        elif ord(ch) < 0x10000:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(f"\\U{ord(ch):08x}")
    out.append("'")
    return "".join(out)


def _quote_string(text: str) -> str:
    out = ['"']
    for ch in text:
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif 32 <= ord(ch) < 127:
            out.append(ch)
        elif ord(ch) < 256:
            out.append(f"\\x{ord(ch):02x}")
        elif ord(ch) < 0x10000:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(f"\\U{ord(ch):08x}")
    out.append('"')
    return "".join(out)


def _write(node: Term, *, depth: int = 0) -> str:
    if depth > MAX_TERM_DEPTH:
        _fail("term is too deeply nested.")
    kind = node[0]
    if kind == "atom":
        return _quote_atom(node[1])
    if kind == "var":
        return f"_G{node[1]}"
    if kind == "num":
        return str(node[1])
    if kind == "str":
        return _quote_string(node[1])
    if kind == "list":
        # SWI treats every cons cell uniformly: [a|[b,c]] is the same
        # term as [a,b,c], so canonical form flattens list tails that
        # are themselves lists — including tails written with the
        # explicit '[|]'/2 cons functor. A non-list tail stays improper.
        items, tail = list(node[1]), node[2]
        while isinstance(tail, tuple):
            if tail[0] == "list":
                items.extend(tail[1])
                tail = tail[2]
            elif tail[0] == "comp" and tail[1] == "[|]" and len(tail[2]) == 2:
                items.append(tail[2][0])
                tail = tail[2][1]
            else:
                break
        body = ", ".join(_write(item, depth=depth + 1) for item in items)
        if tail is not None:
            tail_text = _write(tail, depth=depth + 1)
            body = body + " | " + tail_text if body else "| " + tail_text
        return "[" + body + "]"
    if kind == "comp":
        functor, args = node[1], node[2]
        # '[|]'/2 is the list cons functor — the same term as [H|T].
        if functor == "[|]" and len(args) == 2:
            return _write(("list", [args[0]], args[1]), depth=depth + 1)
        if not args:
            return _quote_atom(functor)
        return (
            _quote_atom(functor)
            + "("
            + ", ".join(_write(arg, depth=depth + 1) for arg in args)
            + ")"
        )
    _fail(f"internal: unknown term node {kind!r}.")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def parse_term(text: str) -> Term:
    """Parse a single Prolog term; returns the internal AST."""
    return _Parser(text).parse()


def canonicalize(text: str) -> str:
    """Parse ``text`` and return its canonical rendering.

    Raises :class:`PrologTermError` for invalid or unsupported terms.
    """
    return _write(parse_term(text))


def check_source(text: str) -> None:
    """Tokenizer-level validation for case *argument* terms.

    Arguments are parsed by ``swipl`` inside the sandbox with full
    ``read_term`` syntax, so this check is deliberately shallow: it
    rejects malformed quoting/escapes and unsupported token classes but
    does not require the standard operator table to cover the source.
    Raises :class:`PrologTermError` on failure.
    """
    if not isinstance(text, str) or not text.strip():
        _fail("expected a non-empty term.")
    if len(text) > MAX_TERM_SOURCE_LENGTH:
        _fail("term source is too long.")
    _tokenize(text)


def is_ground(node: Term) -> bool:
    """True when the parsed term contains no variables."""
    kind = node[0]
    if kind == "var":
        return False
    if kind in ("atom", "num", "str"):
        return True
    if kind == "list":
        return all(is_ground(i) for i in node[1]) and (node[2] is None or is_ground(node[2]))
    if kind == "comp":
        return all(is_ground(a) for a in node[2])
    return False
