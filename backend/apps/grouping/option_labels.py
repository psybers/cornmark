"""Option-identifier suggestions for MC auto-detection (template-only).

The mark detector finds the option boxes; these helpers turn the OCR
text read from each box's label strip into conservative option
identifiers and complete any gaps with generated placeholders. Nothing
here persists or authorizes anything — callers still review and save
the suggested configuration explicitly.
"""

import re
import unicodedata
from collections.abc import Sequence

# First alphanumeric run (Unicode-aware), allowing one internal
# ``.``/``-`` joiner so values like ``A-1`` stay intact while trailing
# punctuation is not consumed.
_IDENTIFIER_RE = re.compile(r"[^\W_]+(?:[.\-][^\W_]+)*", re.UNICODE)

# Identifier suggestions are labels, not answer text: keep them short.
# Longer tokens are accepted only when followed by explicit label
# punctuation (``Alpha.``, ``iv)``) or have identifier-like structure
# (digits, roman numerals, ``A-1``-style joins); bare words are rejected
# so an OCR read of answer text cannot become an option identifier.
_MAX_IDENTIFIER_LENGTH = 8
_MAX_PUNCTUATED_IDENTIFIER_LENGTH = 6
_MAX_DIGIT_IDENTIFIER_LENGTH = 4
_MAX_WHOLE_LINE_IDENTIFIER_LENGTH = 24
_LABEL_PUNCTUATION = ".)]}:;-"
# Characters that may surround a label without being part of it.
_LINE_EDGE_CHARS = " \t\r\n.,;:!?()[]{}<>\"'"


_ROMAN_NUMERALS = {
    "i",
    "ii",
    "iii",
    "iv",
    "v",
    "vi",
    "vii",
    "viii",
    "ix",
    "x",
    "xi",
    "xii",
}


def _compact_identifier(token: str) -> bool:
    """Bare multi-character token shaped like an option identifier."""
    has_joiner = "-" in token or "." in token
    return (
        any(ch.isdigit() for ch in token)
        or token.casefold() in _ROMAN_NUMERALS
        or (has_joiner and not token.islower())
    )


def option_identifier(text: str) -> str | None:
    """Extract a conservative option identifier from one OCR line.

    Returns ``None`` when the line does not start with a plausible
    identifier token. The token may be followed by whitespace, the end
    of the line, or label punctuation; bare words without identifier
    structure are rejected.
    """
    normalized = unicodedata.normalize("NFKC", text or "").strip()
    if not normalized:
        return None
    match = _IDENTIFIER_RE.search(normalized)
    if match is None:
        return None
    token = match.group(0).strip(".,;:!?()[]{}<>\"'")
    if not token or not any(ch.isalnum() for ch in token):
        return None
    # A strip containing nothing but one word is a word-style option
    # label (``tainted``, ``True``, ``untainted.``) — accept it even
    # without identifier punctuation or compact structure. Multi-word
    # lines still go through the conservative paths below so answer
    # text cannot become an identifier.
    if (
        len(token) <= _MAX_WHOLE_LINE_IDENTIFIER_LENGTH
        and normalized.strip(_LINE_EDGE_CHARS) == token
    ):
        return token
    if len(token) > _MAX_IDENTIFIER_LENGTH:
        return None
    end = match.end()
    followed_by_space_or_end = end == len(normalized) or normalized[end].isspace()
    followed_by_punctuation = end < len(normalized) and normalized[end] in _LABEL_PUNCTUATION
    # A comma is a common label boundary (``A, …``/``1, …``) but is not
    # label punctuation for the bare-word path — ``Paris, France`` must
    # not become an identifier while ``Alpha.`` still may.
    followed_by_comma = end < len(normalized) and normalized[end] == ","
    if not (followed_by_space_or_end or followed_by_punctuation or followed_by_comma):
        return None
    if len(token) == 1:
        return token
    if token.isdigit() and len(token) <= _MAX_DIGIT_IDENTIFIER_LENGTH:
        return token
    if _compact_identifier(token):
        return token
    if followed_by_punctuation and len(token) <= _MAX_PUNCTUATED_IDENTIFIER_LENGTH:
        return token
    return None


def complete_option_identifiers(
    detected: Sequence[str | None], count: int
) -> tuple[list[str], int]:
    """Align OCR identifiers to regions and fill gaps with placeholders.

    ``detected`` is indexed like the detected regions; ``None``/blank
    entries become generated identifiers (``A``…``Z``, then ``O27``…)
    that do not collide with any detected identifier. Duplicate OCR
    identifiers keep their first occurrence; later duplicates are
    treated as undetected. Returns ``(options, detected_count)``.
    """
    result: list[str | None] = []
    used: set[str] = set()
    detected_count = 0
    for index in range(count):
        candidate = detected[index] if index < len(detected) else None
        cleaned = str(candidate or "").strip()
        key = cleaned.casefold()
        if cleaned and key not in used:
            result.append(cleaned)
            used.add(key)
            detected_count += 1
        else:
            result.append(None)

    fallback_index = 0
    for index, option in enumerate(result):
        if option is not None:
            continue
        while True:
            if fallback_index < 26:
                fallback = chr(ord("A") + fallback_index)
            else:
                fallback = f"O{fallback_index + 1}"
            fallback_index += 1
            if fallback.casefold() not in used:
                break
        result[index] = fallback
        used.add(fallback.casefold())

    return [str(option) for option in result], detected_count
