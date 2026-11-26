# ADR 0056: Key short-answer groups on the stated post-"=" result

- Status: Accepted.
- Source: P2-S-5 inspection on the labeled benchmark — students who
  show work and state the result (``"1/2+1/2 = 1"``, ``"... = 0.25"``)
  produced whole-string text keys that never merged with plain
  answers, even when the stated result was correct.
  Builds on [ADR 0052](0052-masked-line-recognition-for-short-answers.md)
  (the masked+line pipeline these reads come from) and the
  `grouping-v3` pipeline pin mechanism.
- Affected phases: 12 (answer grouping comparison semantics).
- Supersedes: None.
- Superseded by: None.

## Context and problem

`comparison_key_for` parses recognized text as math only when the
*entire* normalized string fits the numeric grammar. `=` is outside
that grammar, so any answer containing shown work plus a stated
result — a common pattern on "evaluate/simplify" short-answer
questions — fell back to `text:` equality. Two students writing the
same derivation ending in `= 1` grouped together only if their work
text matched exactly; neither merged with students who wrote plain
`1`.

A scan of the 1,000 labeled short-answer benchmark crops found 6
recognized texts containing `=`; 4 recovered a correct math key from
the post-`=` segment (`聚=1` → `math:1/1`, `213+01=1` → `math:1/1`,
`12=.5` → `math:1/2`, `1/2=.5` → `math:1/2`), and the 2 degenerate
cases (`2=`, `#=`) keep their text keys.

Alternatives considered: full fraction-structure reconstruction
(vinculum detection + region OCR — prototyped; structure detection
works but numerator/denominator fragment recognition is the same
wall as the base OCR problem) and pix2tex LaTeX-OCR (prototyped on
the same crops; hallucinates on tiny handwriting, unusable without
domain fine-tuning).

## Decision

For `grouping-v4`-pinned runs, short-answer comparison keys derive
from `compare.stated_answer_text(clean_text)`: when the recognized
text contains `=` and the segment after the *last* `=` parses as an
exact rational, that segment is the comparable answer; otherwise the
whole text is used unchanged. `comparison_key_for` itself is
unchanged — the service layer selects the key source, gated on
`pins["processing_version"]` so runs pinned to `grouping-v3` or
earlier keep the whole-text keys their pin records.

## Consequences

- "Show work, then `= answer`" reads group with plain answers of the
  same value — a recall win concentrated exactly on the
  fraction-work population that motivated the investigation.
- Only the post-`=` segment must parse as math; non-math RHS
  (`"note = hello"`) and empty RHS (`"2="`) pass through unchanged,
  preserving today's text-key behavior.
- `normalized_text` stores the stated result (e.g. `"1"`), while
  `raw_text` keeps the full recognized string; the evidence UI
  prefers the normalized form, so worked answers display their
  stated result with the crop still available for the full read.
- Risk accepted: a student who writes a *wrong* stated result keys
  on that wrong value — but that is the answer they claimed, which
  is what grouping should reflect; `raw_text` preserves the full
  recognized string.
- New runs pin `grouping-v4`; existing runs are unaffected.
