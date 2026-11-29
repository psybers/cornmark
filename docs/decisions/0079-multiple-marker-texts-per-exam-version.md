# ADR 0079: Multiple accepted marker texts per exam version

- Status: Accepted (implemented on branch `feature/version-marker-alternates`).
- Source: User feature request (2026-11-29); amends the marker-text semantics of [ADR 0058](0058-multi-version-exam-templates.md).
- Affected phases: Post-release enhancement on the exam-ingestion track (Phases 3–9 subsystems: template versions, scan-batch version suggestion).
- Supersedes: None.
- Superseded by: None.

## Context and problem

ADR 0058 made each `TemplateVersion` carry a single expected `marker_text`, OCR-matched at scan-batch upload to suggest which printable form a batch belongs to. A common real-world arrangement breaks that assumption: several printed forms are identical except for the version letter (e.g. forms A, C, and D share layout, page order, regions, and question set; only B reorders pages). Modeling A/C/D as three versions forces three UI entries, three marker setups, and per-version batch segregation for forms that are grading-equivalent — while modeling them as one version was impossible because a single `marker_text` could not accept "Version A", "Version C", and "Version D".

## Options considered

- **Keep one `marker_text` per version; create A/C/D as separate versions.** Rejected: duplicates an identical grading path, triples marker maintenance, and segregates batches that need no segregation.
- **Pattern/regex marker matching.** Rejected: unbounded expressiveness for a bounded need; normalized exact-match stays predictable and auditable.
- **`marker_texts` list per version; match on ANY entry.** Selected: minimal semantic change — one version remains one UI entry, one revision chain, one applicable-question set, one grading denominator. The OCR suggestion contract (exactly-one-match → suggest, multiple → ambiguous) is unchanged.

## Decision

`TemplateVersion.marker_text` (single `CharField`) is replaced by `marker_texts` (`JSONField` list of normalized strings; migration `exams.0008` carries existing values forward as one-element lists). Each entry is normalized with the existing lowercase-alphanumeric rule; empties are dropped and duplicates removed on write (`services.normalize_marker_texts`). Version suggestion matches when the normalized OCR read equals ANY entry. The API accepts `marker_texts` (list) on version create (JSON and multipart paths) and PATCH; a legacy `marker_text` string is still accepted as a one-item expectation for compatibility. The version-settings UI and creation wizard accept comma-separated marker texts.

## Rationale

The printed version letter is the only difference between the grouped forms, so the marker region — which already frames exactly that ink — can legitimately match several labels. Keeping them as one version preserves ADR 0058's guarantees (per-version revisions, applicable-question sets, batch segregation by *grading-relevant* form) without inventing a second grouping concept; B, which genuinely differs, stays its own version.

## Consequences and tradeoffs

- Identical forms sharing a version cannot be distinguished in batch provenance — acceptable because they share regions, questions, and grading; the printed letter carries no grading meaning.
- Marker OCR must still disambiguate *between versions*; if two versions' accepted text sets overlap, suggestion reports ambiguity and the instructor confirms manually (unchanged behavior).
- `marker_texts` entries beyond the first are display-only in list views (joined in the version summary line).
- Data migration is lossless for existing single-text rows; rollback backfills the retained `marker_text` column with the first entry (the column is kept by a state-only removal so unapply cannot hit a NOT NULL column-add failure).
- Affects: `apps/exams` models/services/api, generated API contract, `ExamTemplatePage` version UI, ADR 0058 marker semantics (amended, not superseded).
