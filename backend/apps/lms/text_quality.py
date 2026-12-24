"""Extraction-quality garbage detection for embedded PDF text (LA-01).

Some born-digital PDFs carry a text layer that *extracts* without error
but is not text at all. The observed real-world case: a document whose
body font is a Type3 font whose glyph names are literally ``/0``,
``/1``, ``/2``, ... with no ToUnicode mapping. No extractor can recover
the characters from the text layer alone, so pypdf echoes the glyph
names and the "extracted text" is noise like::

    /0/1 /2 /1/3/4/5/6/2/7/8 /2 /1/3/7/9/10/8/11 ...

Other extractors surface the same failure as control-character soup.
Presenting either confidently as the page's text is worse than honestly
reporting that no text could be recovered — a screen-reader user hears
meaningless noise described as their document.

This module is a conservative pure-function judge. It only condemns
text when the evidence is overwhelming, because a false positive
discards real content and routes the page into the expensive OCR path:

* **Glyph-name echo** — the dominant signal is sequences of ``/`` +
  digits tokens (``/0/1 /2``). Legitimate looks-alikes do not match:
  fractions and dates are digit-first (``1/2``, ``12/31/2024`` — the
  slash is preceded by a digit, which the pattern's lookbehind rejects),
  Unix paths contain letters, and no ordinary prose, math, or code is
  majority slash-digit tokens. The observed real file scores 99.5%
  coverage; the 60% threshold sits far below that and far above any
  plausible legitimate density.
* **Control-character soup** — Unicode category Cc characters other
  than ordinary ASCII whitespace (including the form-feed/vertical-tab
  page separators extractors legitimately emit), lone surrogates (Cs),
  and U+FFFD replacement chars. Real text — English prose, CJK, math,
  code, imperfect OCR — contains essentially none of these (soft
  hyphens and zero-width joiners are Cf and deliberately NOT counted:
  they occur legitimately). Even a few percent is abnormal; the 20%
  density threshold is extreme by construction.

Deliberately not detected: pronounceable-but-meaningless letter salad
(encodings that map to real but wrong characters) — distinguishing that
from real text needs language modeling, and guessing wrong discards
legitimate content. Undetected garbage of that kind remains a known,
documented limitation.
"""

import re
import unicodedata

# A run of glyph-name echo tokens: slash-leading ``/`` + digits chains
# (``/0/1``) whose first slash is NOT preceded by a word character or
# another slash. The lookbehind is what keeps fractions (``1/2``),
# dates (``12/31/2024``), and division-dense math from matching: there
# the slash is always preceded by a digit.
_GLYPH_RUN_RE = re.compile(r"(?<![\w/])/\d+(?:/\d+)*")

_GLYPH_TOKEN_RE = re.compile(r"/\d+")

# Whitespace extractors legitimately emit: ordinary ASCII whitespace
# plus the form-feed/vertical-tab page separators. Everything else in
# Cc (NUL, SOH, control codes, DEL) never appears in real text.
_LEGITIMATE_CC = frozenset(" \t\n\r\x0b\x0c")

# Glyph-echo condemnation: runs must cover at least this fraction of
# the non-whitespace characters. The real Type3 case measures 0.99+;
# 0.6 is far below that and far above anything legitimate text reaches.
GLYPH_ECHO_MIN_RATIO = 0.6

# ...and there must be at least this many ``/N`` tokens, so a short
# string with an incidental slash-number sequence is never condemned.
GLYPH_ECHO_MIN_TOKENS = 12

# Control-soup condemnation: at least this fraction of non-whitespace
# characters are control/garbage characters...
CONTROL_SOUP_MIN_RATIO = 0.2

# ...and at least this many in absolute terms, so a stray control
# character in otherwise-real text can never condemn it.
CONTROL_SOUP_MIN_CHARS = 8

# Shorter than this many non-whitespace characters there is not enough
# evidence to judge at all. (The extraction pipeline also treats text
# this thin as absent and falls back to OCR regardless.)
MIN_EVIDENCE_CHARS = 20


def _garbage_char(c: str) -> bool:
    """Characters that never legitimately appear in extracted text."""
    if c in _LEGITIMATE_CC:
        return False
    category = unicodedata.category(c)
    if category in ("Cc", "Cs"):
        return True
    # U+FFFD REPLACEMENT CHARACTER is what decoders emit for bytes that
    # are not valid characters; real documents essentially never carry
    # it deliberately. Cf (soft hyphen, ZWJ — legitimate in real text)
    # and Co (private-use symbols some real fonts use) are excluded by
    # design: conservatism beats recall here.
    return c == "\ufffd"


def is_garbage_text(text: str) -> bool:
    """True when extracted ``text`` is overwhelmingly not real text.

    Conservative by contract: returns True only when the evidence is
    overwhelming (see module docstring for thresholds), so legitimate
    prose, non-Latin scripts, math, code, and imperfect OCR all pass.
    """
    nonspace = [c for c in text if not c.isspace()]
    if len(nonspace) < MIN_EVIDENCE_CHARS:
        return False

    # Signal 1: glyph-name echo dominates the non-whitespace content.
    covered = sum(len(m.group()) for m in _GLYPH_RUN_RE.finditer(text))
    if covered / len(nonspace) >= GLYPH_ECHO_MIN_RATIO:
        tokens = len(_GLYPH_TOKEN_RE.findall(text))
        if tokens >= GLYPH_ECHO_MIN_TOKENS:
            return True

    # Signal 2: control/garbage characters at extreme density.
    garbage = sum(1 for c in nonspace if _garbage_char(c))
    return garbage >= CONTROL_SOUP_MIN_CHARS and garbage / len(nonspace) >= CONTROL_SOUP_MIN_RATIO
