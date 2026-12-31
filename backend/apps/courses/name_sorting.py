"""Visible student-name ordering/display helpers.

Provider roster rows carry one free-form display name rather than structured
given/family-name fields. These helpers normalize the two staff-selected
ordering representations without changing the stored/provider name:
``first last`` compares the leading/given portion first, while
``last, first`` compares the trailing/family portion first. Names already
written with a comma are interpreted as ``family, given`` for both modes.
"""

import re

_WHITESPACE_RE = re.compile(r"\s+")


def _clean_name(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", value).strip()


def split_display_name(name: str) -> tuple[str, str]:
    """Return a best-effort ``(given portion, family portion)`` pair.

    This is intentionally only an ordering heuristic. Multiword family
    names, suffixes, mononyms, group labels, and anonymous identifiers cannot
    be represented perfectly by the single provider display-name field.
    """
    cleaned = _clean_name(name)
    if not cleaned:
        return "", ""

    if "," in cleaned:
        family_part, given_part = cleaned.split(",", 1)
        family = _clean_name(family_part)
        given = _clean_name(given_part.replace(",", " "))
        if family and given:
            return given, family

    parts = cleaned.split(" ")
    if len(parts) == 1:
        return cleaned, ""
    return " ".join(parts[:-1]), parts[-1]


def display_name_ordering_value(name: str, name_format: str) -> str:
    """Return the normalized value compared for one name-ordering format."""
    given, family = split_display_name(name)
    if not family:
        return given
    if name_format == "last_first":
        return f"{family}, {given}"
    return f"{given} {family}"


def display_name_sort_key(name: str, name_format: str) -> tuple[str, str]:
    """Case-insensitive ordering key with the original label as tiebreaker."""
    ordering = display_name_ordering_value(name, name_format)
    return ordering.casefold(), _clean_name(name).casefold()


_NON_PERSON_LABEL_RE = re.compile(r"^(?:Group \d+|Learner #\d+|[A-Z0-9]{4} [A-Z0-9]{4})$")


def display_name_table_label(name: str, name_format: str) -> str:
    """Return the staff-table label for one name format.

    Machine-generated group, fallback learner, and anonymous identifiers are
    labels rather than person names, so last-first display leaves them intact.
    """
    if name_format == "first_last" or _NON_PERSON_LABEL_RE.fullmatch(_clean_name(name)) is not None:
        return name
    return display_name_ordering_value(name, "last_first")
