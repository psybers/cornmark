"""Option-identifier suggestion helpers (template-label OCR)."""

from apps.grouping import option_labels


def test_option_identifier_accepts_common_label_forms() -> None:
    assert option_labels.option_identifier("A. Newton's first law") == "A"
    assert option_labels.option_identifier("b)") == "b"
    assert option_labels.option_identifier("12 Option text") == "12"
    assert option_labels.option_identifier("iv. Option text") == "iv"
    assert option_labels.option_identifier("iv Option text") == "iv"
    assert option_labels.option_identifier("A1 Option text") == "A1"
    assert option_labels.option_identifier("A-B Option text") == "A-B"
    assert option_labels.option_identifier("A-1 Option text") == "A-1"
    # Comma is a common label boundary for identifier-shaped tokens.
    assert option_labels.option_identifier("A, Newton's first law") == "A"
    assert option_labels.option_identifier("1, first option") == "1"
    assert option_labels.option_identifier("iv, fourth option") == "iv"


def test_option_identifier_accepts_whole_line_word_labels() -> None:
    # Word-style option labels are the entire strip content.
    assert option_labels.option_identifier("tainted") == "tainted"
    assert option_labels.option_identifier("untainted") == "untainted"
    assert option_labels.option_identifier("untainted.") == "untainted"
    assert option_labels.option_identifier("(True)") == "True"
    assert option_labels.option_identifier("False") == "False"


def test_option_identifier_rejects_answer_text_and_empty() -> None:
    assert option_labels.option_identifier("") is None
    assert option_labels.option_identifier("   ") is None
    assert option_labels.option_identifier("True statement") is None
    assert option_labels.option_identifier("Option A") is None
    assert option_labels.option_identifier("Statement without a label") is None
    assert option_labels.option_identifier("The answer is correct") is None
    assert option_labels.option_identifier("All of the above") is None
    assert option_labels.option_identifier("Yes we can") is None
    assert option_labels.option_identifier("e.g this example") is None
    # Comma alone does not make a bare word an identifier.
    assert option_labels.option_identifier("Paris, France") is None
    assert option_labels.option_identifier("The, uh, answer") is None
    # Multiple words are not a single-word label.
    assert option_labels.option_identifier("tainted untainted") is None
    assert option_labels.option_identifier("True or false") is None


def test_complete_option_identifiers_fills_gaps_without_collisions() -> None:
    options, detected = option_labels.complete_option_identifiers(["B", None, "b", "D"], 4)
    # The duplicate "b" is treated as undetected; generated "A"/"C"
    # avoid colliding with the surviving "B"/"D".
    assert options == ["B", "A", "C", "D"]
    assert detected == 2


def test_complete_option_identifiers_generates_beyond_letters() -> None:
    options, detected = option_labels.complete_option_identifiers([], 28)
    assert len(options) == 28
    assert detected == 0
    assert options[:26] == [chr(ord("A") + i) for i in range(26)]
    assert options[26:] == ["O27", "O28"]
    assert len(set(option.casefold() for option in options)) == 28
