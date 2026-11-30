"""Tests for cornmark_runner.prologterm (ADR 0091).

Canonical outputs were verified against SWI-Prolog's
``write_canonical/1`` for the same inputs (see ADR 0091).
"""

from __future__ import annotations

import pytest

from cornmark_runner import prologterm
from cornmark_runner.prologterm import PrologTermError


@pytest.mark.parametrize(
    "source,expected",
    [
        ("f(a,b)", "f(a, b)"),
        ("f()", "f"),
        ("atom", "atom"),
        ("'quo ted atom'", "'quo ted atom'"),
        ("'it''s'", "'it''s'"),
        ("5", "5"),
        ("-4", "-4"),
        ("1.5", "1.5"),
        ("1.5e3", "1500.0"),
        ("0x1f", "31"),
        ("0o17", "15"),
        ("0b101", "5"),
        ("0'A", "65"),
        ("0'\\n", "10"),
        ("1r3", "1r3"),
        ('"hello"', '"hello"'),
        ('"a\\nb"', '"a\\nb"'),
        ("[1,2,3]", "[1, 2, 3]"),
        ("[]", "[]"),
        ("[a|b]", "[a | b]"),
        ("[H|T]", "[_G0 | _G1]"),
        ("f(g(h(x)))", "f(g(h(x)))"),
        # Operators render in prefix functor notation.
        ("a+b", "+(a, b)"),
        ("a-b-c", "-(-(a, b), c)"),
        ("a^b^c", "^(a, ^(b, c))"),
        ("a,b;c", ";(','(a, b), c)"),
        ("a;b;c", ";(a, ;(b, c))"),
        ("a=b;c", ";(=(a, b), c)"),
        ("a=b,c", "','(=(a, b), c)"),
        ("a,b=c", "','(a, =(b, c))"),
        ("a->b->c", "->(a, ->(b, c))"),
        ("m:f(x)", ":(m, f(x))"),
        ("a:b:c", ":(a, :(b, c))"),
        ("X is 1+2*3", "is(_G0, +(1, *(2, 3)))"),
        ("-4", "-4"),
        ("- 4", "-(4)"),
        ("a-4", "-(a, 4)"),
        ("a- -4", "-(a, -4)"),
        ("f(-4)", "f(-4)"),
        ("f(- 4)", "f(-(4))"),
        ("[-4,- 4]", "[-4, -(4)]"),
        ("\\+ fail", "\\+(fail)"),
        ("f(a;b,c)", "f(;(a, b), c)"),
        ("f(a,b;c)", "f(a, ;(b, c))"),
        ("f(a|b)", "f('|'(a, b))"),
        ("f(a,b|c)", "f(a, '|'(b, c))"),
        ("[a;b,c]", "[;(a, b), c]"),
        ("[a,b|T]", "[a, b | _G0]"),
        ("f(X,Y) :- g(X,Y)", ":-(f(_G0, _G1), g(_G0, _G1))"),
        ("a.b.c", "'.'('.'(a, b), c)"),
        # Variables: sharing preserved, anonymous fresh.
        ("X=f(Y,Y)", "=(_G0, f(_G1, _G1))"),
        ("X= f(a,_,_)", "=(_G0, f(a, _G1, _G2))"),
        ("f(X,X)", "f(_G0, _G0)"),
        # Quoted/odd atoms.
        ("'=..'(X,Y)", "'=..'(_G0, _G1)"),
        ("A=..[f,1]", "'=..'(_G0, [f, 1])"),
        # Trailing '.' terminator tolerated.
        ("f(a).", "f(a)"),
        ("f(a) . ", "f(a)"),
        # Operator words are also legal compound functors.
        ("is(X)", "is(_G0)"),
        # '.' is the yfx100 cons operator: 1.2.3 == '.'(1.2,3).
        ("1.2.3", "'.'(1.2, 3)"),
        # Exponent floats canonicalize through float repr.
        ("1e10", "10000000000.0"),
        ("1e+10", "10000000000.0"),
        ("1E5", "100000.0"),
        ("1e16", "1e+16"),
        ("2.5e-3", "0.0025"),
        ("-1.5e2", "-150.0"),
        # '[|]'/2 is the cons functor — identical to [H|T] syntax, and
        # list tails that are themselves lists flatten like swipl.
        ("'[|]'(a, b)", "[a | b]"),
        ("f('[|]'(x, y))", "f([x | y])"),
        ("[a|[b,c]]", "[a, b, c]"),
        ("[a|[]]", "[a]"),
        # Comments.
        ("f(a) % comment\n", "f(a)"),
    ],
)
def test_canonicalize(source: str, expected: str) -> None:
    assert prologterm.canonicalize(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "",
        "   ",
        "f(a",  # unclosed paren
        "f(a))",
        "[a,b",
        "'unterminated",
        '"unterminated',
        "{a:1}",  # dicts unsupported
        "`abc`",  # backquote unsupported
        "a=b=c",  # xfx priority clash
        "a=b<c",
        "2**3**2",
        "a**b^c",
        "a*-4",  # '*-' graphic run is not an operator
        "a/-4",
        "a=b=c=d",
        "f(a b)",  # two operands
        "f(a,)",  # trailing comma
        "[a|b,c]",  # comma after list tail (swipl syntax error)
        "[a|b|[]]",  # bar after list tail (swipl syntax error)
        "=",  # operator without operands
        "is X",  # 'is' cannot start a term
        "f(a)).",
        "a b",
        "X=",  # dangling operator
    ],
)
def test_canonicalize_rejects(source: str) -> None:
    with pytest.raises(PrologTermError):
        prologterm.canonicalize(source)


def test_check_source_accepts_operator_syntax() -> None:
    # Arguments only need tokenizer-level validity; full parse is not
    # required (custom operators are legal inside the sandbox).
    prologterm.check_source("f(a, custom_op(b))")
    prologterm.check_source("a;b->c")


def test_check_source_rejects_malformed() -> None:
    with pytest.raises(PrologTermError):
        prologterm.check_source("'unterminated")
    with pytest.raises(PrologTermError):
        prologterm.check_source("")
    with pytest.raises(PrologTermError):
        prologterm.check_source("{a:1}")


def test_is_ground() -> None:
    assert prologterm.is_ground(prologterm.parse_term("f(a,[1,2])"))
    assert not prologterm.is_ground(prologterm.parse_term("f(X)"))
    assert not prologterm.is_ground(prologterm.parse_term("[a|T]"))
