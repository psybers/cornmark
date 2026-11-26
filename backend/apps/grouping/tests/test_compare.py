"""P12-01 comparator tests: conservative equivalence, no fuzzy merges."""

from fractions import Fraction

import pytest

from apps.grouping import compare
from apps.grouping.models import AnswerKind, CasePolicy

# --- text normalization -----------------------------------------------------


def test_normalize_text_nfkc_and_casefold() -> None:
    # Full-width letters (U+FF21..) normalize under NFKC; case folds.
    assert compare.normalize_text("ＡＢＣ") == "abc"  # noqa: RUF001
    assert compare.normalize_text("  Hello\t World  ") == "hello world"


def test_normalize_text_preserve_case() -> None:
    assert compare.normalize_text("AbC", case_policy=CasePolicy.PRESERVE) == "AbC"
    assert compare.normalize_text("AbC", case_policy=CasePolicy.FOLD) == "abc"


# --- safe math parsing --------------------------------------------------------


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("1/2", "0.5"),
        ("0.50", "1/2"),
        ("(1+1)/4", "0.5"),
        ("3/2", "1.5"),
        ("2^3", "8"),
        ("-3", "-(3)"),
        ("1+2*3", "7"),
        ("10/4", "2.5"),
    ],
)
def test_math_equivalent_pairs_share_key(a: str, b: str) -> None:
    assert compare.math_key(a) == compare.math_key(b)
    assert compare.math_key(a) is not None


def test_math_inequivalent_pairs_differ() -> None:
    assert compare.math_key("1/2") != compare.math_key("2")
    assert compare.math_key("1/2") != compare.math_key("1/3")
    assert compare.math_key("-1/2") != compare.math_key("1/2")


@pytest.mark.parametrize(
    "text",
    [
        "5 cm",
        "50%",
        "x + 1",
        "1,000",
        "1/0",
        "2^0.5",
        "2^-1",
        "sin(1)",
        "",
        "1/2 = 0.5",
        "1..2",
        "(",
        "1 +",
    ],
)
def test_math_rejects_out_of_grammar(text: str) -> None:
    """Anything outside the numeric grammar is not a number — never a guess."""
    assert compare.math_key(text) is None


def test_math_exponent_bound() -> None:
    assert compare.math_key("2^65") is None
    assert compare.math_key("2^64") == f"math:{2**64}/1"


def test_parse_math_returns_exact_fraction() -> None:
    value = compare.parse_math("1/3")
    assert value == Fraction(1, 3)


# --- multiple-choice resolution -----------------------------------------------


def test_mc_single_option_resolves() -> None:
    key, _ = compare.comparison_key_for(
        answer_kind=AnswerKind.MULTIPLE_CHOICE,
        text="b",
        options=["A", "B", "C", "D"],
    )
    assert key == "mc:B"


def test_mc_case_policy_preserve() -> None:
    key, _ = compare.comparison_key_for(
        answer_kind=AnswerKind.MULTIPLE_CHOICE,
        text="b",
        options=["A", "B", "C", "D"],
        case_policy=CasePolicy.PRESERVE,
    )
    # "b" is not a configured option under case preservation.
    assert key is None


def test_mc_multiple_selections_single_choice_rejected() -> None:
    key, _ = compare.comparison_key_for(
        answer_kind=AnswerKind.MULTIPLE_CHOICE,
        text="B C",
        options=["A", "B", "C", "D"],
    )
    assert key is None


def test_mc_multiple_selections_allowed() -> None:
    key, _ = compare.comparison_key_for(
        answer_kind=AnswerKind.MULTIPLE_CHOICE,
        text="B C",
        options=["A", "B", "C", "D"],
        allow_multiple=True,
    )
    assert key == "mc:B,C"
    # Order-independent: same set, same key.
    key2, _ = compare.comparison_key_for(
        answer_kind=AnswerKind.MULTIPLE_CHOICE,
        text="C B",
        options=["A", "B", "C", "D"],
        allow_multiple=True,
    )
    assert key2 == key


def test_mc_stray_token_rejected() -> None:
    """Unresolvable tokens make the answer unreadable, never guessed."""
    key, _ = compare.comparison_key_for(
        answer_kind=AnswerKind.MULTIPLE_CHOICE,
        text="B or maybe D",
        options=["A", "B", "C", "D"],
    )
    assert key is None


def test_mc_empty_options_unresolvable() -> None:
    key, _ = compare.comparison_key_for(
        answer_kind=AnswerKind.MULTIPLE_CHOICE,
        text="B",
        options=[],
    )
    assert key is None


# --- short-answer keys ---------------------------------------------------------


def test_short_answer_math_equivalence() -> None:
    k1, _ = compare.comparison_key_for(answer_kind=AnswerKind.SHORT_ANSWER, text="1/2")
    k2, _ = compare.comparison_key_for(answer_kind=AnswerKind.SHORT_ANSWER, text="0.5")
    assert k1 == k2 == "math:1/2"


def test_short_answer_text_key() -> None:
    key, normalized = compare.comparison_key_for(
        answer_kind=AnswerKind.SHORT_ANSWER, text="  Mitochondria "
    )
    assert key == "text:mitochondria"
    assert normalized == "mitochondria"


def test_short_answer_domains_never_merge() -> None:
    """math:path only fires inside the grammar; units stay distinct text."""
    k1, _ = compare.comparison_key_for(answer_kind=AnswerKind.SHORT_ANSWER, text="5 cm")
    k2, _ = compare.comparison_key_for(answer_kind=AnswerKind.SHORT_ANSWER, text="5 m")
    assert k1 != k2
    k3, _ = compare.comparison_key_for(answer_kind=AnswerKind.SHORT_ANSWER, text="5")
    assert k3 == "math:5/1"
    assert k1 != k3 and k2 != k3


def test_unknown_answer_kind_uncomparable() -> None:
    key, _ = compare.comparison_key_for(answer_kind="bogus", text="x")
    assert key is None


def test_long_text_key_is_bounded_and_still_exact() -> None:
    """Keys must fit CharField(500); distinct long answers never merge."""
    long_a = "x" * 600 + "alpha"
    long_b = "x" * 600 + "beta"
    same_a = "x" * 600 + "alpha"
    key_a, _ = compare.comparison_key_for(answer_kind=AnswerKind.SHORT_ANSWER, text=long_a)
    key_b, _ = compare.comparison_key_for(answer_kind=AnswerKind.SHORT_ANSWER, text=long_b)
    key_same, _ = compare.comparison_key_for(answer_kind=AnswerKind.SHORT_ANSWER, text=same_a)
    assert key_a is not None and key_a.startswith("sha256:")
    assert len(key_a) <= 500
    assert key_a == key_same
    assert key_a != key_b


def test_math_parser_input_bounded() -> None:
    """Pathological-length numeric input falls back to text equality."""
    huge = "9" * 500
    assert compare.math_key(huge) is None
    key, _ = compare.comparison_key_for(answer_kind=AnswerKind.SHORT_ANSWER, text=huge)
    assert key is not None and key.startswith("sha256:")


# --- stated final answer (post-"=") --------------------------------------------


def test_stated_answer_text_extracts_math_rhs() -> None:
    assert compare.stated_answer_text("1/2+1/2 = 1") == "1"
    assert compare.stated_answer_text("work... = 0.25") == "0.25"
    assert compare.stated_answer_text("x = 1/2") == "1/2"


def test_stated_answer_text_uses_last_equals() -> None:
    assert compare.stated_answer_text("1=1/2=0.5") == "0.5"


def test_stated_answer_text_passthrough_cases() -> None:
    # No "=", empty RHS, or non-math RHS all keep the original text.
    assert compare.stated_answer_text("plain 5") == "plain 5"
    assert compare.stated_answer_text("2=") == "2="
    assert compare.stated_answer_text("note = hello") == "note = hello"


def test_comparison_key_uses_stated_answer_only_when_asked() -> None:
    # comparison_key_for itself is unchanged: "=" still yields a text key.
    key, normalized = compare.comparison_key_for(
        answer_kind=AnswerKind.SHORT_ANSWER, text="1/2+1/2 = 1"
    )
    assert key is not None and key.startswith("text:")
    assert normalized == "1/2+1/2 = 1"
    # The service layer passes stated_answer_text output instead.
    key2, normalized2 = compare.comparison_key_for(
        answer_kind=AnswerKind.SHORT_ANSWER,
        text=compare.stated_answer_text("1/2+1/2 = 1"),
    )
    assert key2 == "math:1/1"
    assert normalized2 == "1"


# --- blank assessment -----------------------------------------------------------


def test_assessment_is_blank_threshold() -> None:
    assert compare.assessment_is_blank(
        {"dark_coverage": 0.0, "red_coverage": 0.0}, ink_enhanced=False
    )
    assert not compare.assessment_is_blank(
        {"dark_coverage": 0.01, "red_coverage": 0.0}, ink_enhanced=False
    )
    # Ink-enhanced crops judge on red ink only: printed dark text must
    # not count as a response.
    assert compare.assessment_is_blank(
        {"dark_coverage": 0.5, "red_coverage": 0.0}, ink_enhanced=True
    )
    assert not compare.assessment_is_blank(
        {"dark_coverage": 0.5, "red_coverage": 0.01}, ink_enhanced=True
    )


def test_assessment_error_is_not_blank() -> None:
    """An assessment failure degrades to non-blank (unreadable path)."""
    assert not compare.assessment_is_blank({"error": "x"}, ink_enhanced=False)
