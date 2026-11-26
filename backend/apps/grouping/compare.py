"""Conservative answer comparison for similar-answer grouping (P12-01).

Implements the equivalence rules of PLAN.md §3 "Similar-answer grouping"
and docs/answer-grouping-contract.md §4:

- Multiple choice: equivalence is equality of the resolved option set.
- Short answer: exact normalized text, plus mathematical equivalence
  only where exact rational arithmetic establishes it (``1/2`` =
  ``0.5``). Recognized text is parsed as data — it is never executed,
  and anything outside the supported numeric grammar falls back to
  plain normalized-text equality, so domains, units, variables, signs,
  and constraints can never be conflated by the math path.
- No fuzzy similarity and no transitive chaining: grouping partitions
  answers by an identical canonical ``comparison_key``; two answers can
  only share a group when their keys are equal, which is exactly the
  contract's equivalence (not similarity) relation.
"""

import hashlib
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Any

from apps.grouping.models import AnswerKind, CasePolicy

# Provisional blank threshold on the chosen ink-coverage metric
# (fraction of assessed pixels). Calibrated only synthetically so far —
# the labeled benchmark stratum is the Phase 11 follow-up (ADR 0040);
# recorded as a caveat rather than a tuned value.
ANSWER_BLANK_MAX_COVERAGE = 0.002

# Unicode whitespace plus the usual invisible format characters.
_WS_RE = re.compile(r"\s+")


# --- Text normalization ----------------------------------------------------


def normalize_text(text: str, *, case_policy: str = CasePolicy.FOLD) -> str:
    """Documented normalization for short-answer comparison.

    NFKC unicode normalization, whitespace collapse, and — under the
    default ``fold`` policy — case folding. ``preserve`` keeps case so
    case-distinct answers (e.g. ``x`` vs ``X`` as different variables)
    never merge.
    """
    normalized = unicodedata.normalize("NFKC", text or "")
    normalized = _WS_RE.sub(" ", normalized).strip()
    if case_policy != CasePolicy.PRESERVE:
        normalized = normalized.casefold()
    return normalized


# --- Safe math parsing ------------------------------------------------------
#
# A tiny recursive-descent parser for numeric expressions. The grammar
# accepts only: decimal numbers, ``+ - * / ^`` (``^`` = integer power),
# parentheses, and unary minus. Anything else — identifiers, units,
# functions, percent signs, commas — makes the whole expression
# unparseable, in which case the caller falls back to normalized-text
# equality. Values are exact ``Fraction``s, so ``1/2`` and ``0.5``
# produce the identical canonical key while ``1/2`` and ``2`` do not.

_MATH_TOKEN_RE = re.compile(r"\s*(\d+(?:\.\d+)?|\.\d+|[-+*/^()])")
_MATH_ALLOWED_RE = re.compile(r"[0-9+\-*/^().\s]+")

# Bound parser input: pathological digit strings (e.g. a hundreds-of-
# digits number raised to a power) must not turn into giant exact
# rationals. Over-long expressions fall back to normalized-text keys.
_MATH_MAX_INPUT_LENGTH = 200


class _MathParseError(ValueError):
    pass


def _tokenize_math(text: str) -> list[str]:
    tokens: list[str] = []
    pos = 0
    while pos < len(text):
        match = _MATH_TOKEN_RE.match(text, pos)
        if match is None:
            raise _MathParseError("untokenizable")
        token = match.group(1)
        pos = match.end()
        tokens.append(token)
    return tokens


class _MathParser:
    """Recursive descent over the numeric grammar; exact Fraction math."""

    def __init__(self, tokens: list[str]) -> None:
        self._tokens = tokens
        self._pos = 0

    def parse(self) -> Fraction:
        value = self._expr()
        if self._pos != len(self._tokens):
            raise _MathParseError("trailing tokens")
        return value

    def _peek(self) -> str | None:
        return self._tokens[self._pos] if self._pos < len(self._tokens) else None

    def _next(self) -> str:
        token = self._peek()
        if token is None:
            raise _MathParseError("unexpected end")
        self._pos += 1
        return token

    def _expr(self) -> Fraction:
        value = self._term()
        while self._peek() in ("+", "-"):
            op = self._next()
            rhs = self._term()
            value = value + rhs if op == "+" else value - rhs
        return value

    def _term(self) -> Fraction:
        value = self._factor()
        while self._peek() in ("*", "/"):
            op = self._next()
            rhs = self._factor()
            if op == "*":
                value = value * rhs
            else:
                if rhs == 0:
                    raise _MathParseError("division by zero")
                value = value / rhs
        return value

    def _factor(self) -> Fraction:
        return self._power()

    def _power(self) -> Fraction:
        base = self._unary()
        if self._peek() == "^":
            self._next()
            exponent = self._unary()
            # Only non-negative integer exponents are supported; a
            # fractional/negative power is outside the stated
            # assumptions and makes the expression unparseable.
            if exponent.denominator != 1 or exponent < 0:
                raise _MathParseError("unsupported exponent")
            exp = int(exponent)
            if exp > 64:
                raise _MathParseError("exponent too large")
            return base**exp
        return base

    def _unary(self) -> Fraction:
        if self._peek() == "-":
            self._next()
            return -self._unary()
        if self._peek() == "+":
            self._next()
            return self._unary()
        return self._atom()

    def _atom(self) -> Fraction:
        token = self._next()
        if token == "(":
            value = self._expr()
            if self._next() != ")":
                raise _MathParseError("missing close paren")
            return value
        try:
            return Fraction(Decimal(token))
        except (InvalidOperation, ValueError):
            raise _MathParseError(f"not a number: {token!r}") from None


def parse_math(text: str) -> Fraction | None:
    """Parse ``text`` as an exact numeric expression, or None.

    Returns ``None`` for anything outside the supported grammar —
    identifiers, units, percentages, functions — so callers never treat
    unrecognized syntax as a number. Never executes input.
    """
    if not text:
        return None
    if len(text) > _MATH_MAX_INPUT_LENGTH:
        return None
    # The tokenizer must cover the entire string; reject any character
    # outside the numeric grammar up front (letters, %, commas, =, etc.).
    if not _MATH_ALLOWED_RE.fullmatch(text):
        return None
    try:
        tokens = _tokenize_math(text)
        if not tokens:
            return None
        return _MathParser(tokens).parse()
    except _MathParseError:
        return None


def math_key(text: str) -> str | None:
    """Canonical math comparison key, or None when not parseable."""
    value = parse_math(text)
    if value is None:
        return None
    return f"math:{value.numerator}/{value.denominator}"


def stated_answer_text(text: str) -> str:
    """Return the stated final answer when ``text`` ends in ``= <math>``.

    Students often show work and then state the result (``"1/2+1/2 = 1"``,
    ``"... = 0.25"``). ``=`` is outside the math grammar, so the whole
    string would otherwise fall back to a text key that never merges with
    plain answers. When the segment after the last ``=`` parses as math,
    that segment is the comparable answer; anything else returns ``text``
    unchanged.
    """
    if "=" not in text:
        return text
    rhs = text.rsplit("=", 1)[1].strip()
    if rhs and math_key(normalize_text(rhs)) is not None:
        return rhs
    return text


# --- Multiple-choice resolution --------------------------------------------

_CHOICE_TOKEN_RE = re.compile(r"[0-9a-zA-Z]+")


def resolve_choice_set(
    text: str,
    *,
    options: list[str],
    allow_multiple: bool = False,
    case_policy: str = CasePolicy.FOLD,
) -> frozenset[str] | None:
    """Resolve recognized text to a set of option identifiers, or None.

    Conservative by construction: every alphanumeric token in the text
    must resolve to a configured option — stray words, unresolvable
    tokens, or (for single-choice questions) multiple selections all
    return ``None`` (unreadable) rather than a guess. Empty text never
    reaches this function (blank/unreadable are decided earlier).
    """
    if not options:
        return None
    # Map each option's comparison form to its canonical config spelling.
    lookup: dict[str, str] = {}
    for opt in options:
        raw = str(opt).strip()
        if not raw:
            continue
        key = raw if case_policy == CasePolicy.PRESERVE else raw.casefold()
        lookup[key] = raw
    if not lookup:
        return None
    tokens = _CHOICE_TOKEN_RE.findall(text)
    if not tokens:
        return None
    selected: set[str] = set()
    for token in tokens:
        probe = token if case_policy == CasePolicy.PRESERVE else token.casefold()
        canonical = lookup.get(probe)
        if canonical is None:
            return None
        selected.add(canonical)
    if not allow_multiple and len(selected) > 1:
        return None
    return frozenset(selected)


# --- Canonical comparison keys ----------------------------------------------

# ``AnswerRecognition.comparison_key``/``AnswerGroup.machine_key`` are
# CharField(500). Keys are derived from recognized text of unbounded
# length, so oversized keys are replaced by a deterministic digest of
# the full key — still injective for practical purposes (no false
# merges) and always storable.
_MAX_KEY_LENGTH = 500


def bounded_key(key: str) -> str:
    """Public form of the storage bound for caller-built comparison keys."""
    return _bounded_key(key)


def _bounded_key(key: str) -> str:
    if len(key) <= _MAX_KEY_LENGTH:
        return key
    return "sha256:" + hashlib.sha256(key.encode("utf-8")).hexdigest()


def comparison_key_for(
    *,
    answer_kind: str,
    text: str,
    options: list[str] | None = None,
    allow_multiple: bool = False,
    case_policy: str = CasePolicy.FOLD,
) -> tuple[str | None, str]:
    """Return ``(comparison_key, normalized_text)``; key None = not comparable.

    A ``None`` key means the answer was recognized but cannot be
    compared under the conservative rules — the caller records
    ``unreadable``. The key is canonical: identical keys iff the
    contract's equivalence rules say the answers are equivalent, so
    partitioning by key can never produce a false merge from
    similarity or transitivity.
    """
    normalized = normalize_text(text, case_policy=case_policy)
    if answer_kind == AnswerKind.MULTIPLE_CHOICE:
        choice = resolve_choice_set(
            normalized,
            options=list(options or []),
            allow_multiple=allow_multiple,
            case_policy=case_policy,
        )
        if choice is None:
            return None, normalized
        return _bounded_key("mc:" + ",".join(sorted(choice))), normalized
    if answer_kind == AnswerKind.SHORT_ANSWER:
        mkey = math_key(normalized)
        if mkey is not None:
            return _bounded_key(mkey), normalized
        return _bounded_key(f"text:{normalized}"), normalized
    return None, normalized


# --- Recognized-text normalization for storage -------------------------------


def normalize_recognition_text(text: str) -> str:
    """Storage form for recognized answer text (display evidence).

    Lighter than the comparison normalization: whitespace collapsed,
    case preserved — the reviewer sees what the engine read.
    """
    return _WS_RE.sub(" ", (text or "").strip())[:1000]


def strip_print_noise(text: str, noise: frozenset[str]) -> str:
    """Remove printed-form words using the exams noise-subtraction rules.

    Delegates to the identity path's word-level subtraction so printed
    option labels/question text inside an answer region cannot become
    student evidence (the dominant false-merge mode measured in the
    Phase 11 bake-off, ADR 0040).
    """
    from apps.exams.services import _strip_print_noise

    return _strip_print_noise(text, noise)


def assessment_is_blank(assessment: dict[str, Any], *, ink_enhanced: bool) -> bool:
    """Decide blankness from sandbox coverage metrics.

    On ink-enhanced crops the red-ink coverage isolates student marks
    from printed content; on plain crops the dark-pixel coverage is the
    fallback (conservative — printed text can mask a blank, which
    degrades to ``unreadable`` rather than a false ``blank``).
    """
    if assessment.get("error"):
        return False
    metric = assessment.get("red_coverage") if ink_enhanced else assessment.get("dark_coverage")
    if metric is None:
        return False
    return float(metric) < ANSWER_BLANK_MAX_COVERAGE
