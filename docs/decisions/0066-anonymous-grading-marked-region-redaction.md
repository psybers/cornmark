# ADR 0066: Black-box redaction of marked identity regions under anonymous grading

- Status: Accepted
- Source: User request extending ADR 0065 — while anonymous grading is
  enabled, any staff view of a student exam submission must anonymize
  the name/ID regions themselves, not just display names.
- Affected phases: Phase 3 (exam ingestion/matching), Phase 8 (grading),
  Phase 9 (review/export); ADR 0065 contract.
- Supersedes: None.
- Superseded by: None.

## Context and problem

ADR 0065 replaced display names with `XXXX XXXX` identifiers on staff
surfaces, but exam submissions are *scans*: the student's handwritten
name and ID remain readable inside the marked identity regions of every
packet page render, packet PDF, identity-crop preview, and batch scan
page. Serving those pixels to staff defeats the toggle — a grader could
read the name straight off the scan. The OCR pipeline already extracts
the same text into `IdentityRead.raw_text`/`normalized_text`, which the
match-suggestion endpoint returns verbatim — a second deanonymization
channel.

## Options considered

- **Serve-time pixel redaction in the web process** — decode cached
  PNGs/PDFs and paint boxes after retrieval. Rejected for PDFs: the
  raw packet PDF is vector content in *scan* coordinates while regions
  are template-normalized, so correct placement requires the same
  scan→template alignment the render sandbox already performs; and it
  would add unbounded image work to request handlers.
- **Redact inside the render sandbox ops** — extend `render_page_png`,
  `extract_crops`, and the packet-PDF raster op with redact/blackout
  parameters, and fold an `anon` marker into every content-addressed
  cache key. Chosen: all image work stays inside the existing
  resource-limited sandbox, caches stay correct per variant, and the
  `exams.page_warm`/`exams.ink_warm` jobs warm exactly the entries the
  endpoints read because they share the same helpers.
- **Suppress the identity-crop and OCR-read endpoints entirely** —
  simpler, but the verify-matches UI still needs *something* in the
  crop slots, and black boxes preserve layout while making the
  redaction visible. OCR read *metadata* (kind, confidence, engine)
  stays useful evidence; only the text is blanked.

## Decision

While `Course.anonymous_grading` is on, every staff-facing exam
surface that renders marked identity regions (`kind` `name`/`id`)
paints an opaque black box over each region, padded by a small bleed
margin for scan skew:

- **Packet page PNGs** (`…/exam-packets/{id}/pages/{n}/render/`, both
  ink variants): identity rects for the corresponding template page
  are passed to the render op and drawn post-alignment/post-ink.
- **Batch scan page PNGs** (`…/exam-batches/{id}/pages/{n}/render/`):
  anonymous renders always align to the template (plain renders
  normally skip alignment) so template-space rects land correctly;
  pages that cannot be mapped to a template page fail closed with a
  full-page blackout — as do all packet/batch renders and PDF variants
  when the packet has no current template revision (no trustworthy
  marked regions exist to redact against).
- **Packet PDF file** (`…/exam-packets/{id}/file/`): the raw scan PDF
  is never served. `?ink=enhance` returns the ink-enhanced raster with
  black boxes; the plain variant returns an aligned non-ink raster
  with black boxes — both cached content-addressed under keys that
  carry the anon marker. `exams.ink_warm` warms both variants for
  anonymous courses.
- **Submission file download** (`…/courses/{id}/submission-files/{fid}/`):
  this is the grading workspace's *default* PDF URL — `SubmissionFile`
  rows created from a confirmed packet store `object_key` pointing at
  the same raw scan. Under anonymous grading the view serves
  `packet_redacted_pdf` for packet-backed files instead of streaming
  the stored object; Canvas-imported files (no marked regions) are
  unchanged. The decision keys on `source_type == uploaded_exam`, not
  the `exam_packet` FK: that FK is `SET_NULL`, so a reordered-then-
  deleted packet orphans raw scan bytes that can no longer be aligned
  — those files 404 rather than risk serving readable identity.
- **Identity crops** (`…/exam-packets/{id}/crops/`): each crop is
  replaced by a solid black image of the same size, cached under
  `anon`-marked keys.
- **OCR suggestion reads** (`…/exam-packets/{id}/match-suggestion/`):
  `raw_text`/`normalized_text` are blanked; kind/page/region/
  confidence and the aggregate suggestion (which contains no names)
  remain.

Learner-facing surfaces and the OCR/matching pipeline are unaffected —
`_extract_packet_crops` still renders real crops for the recognizer,
and stored `IdentityRead` rows keep their text (they are private audit
evidence, never served raw under anonymous grading).

## Rationale

- Redaction at render time reuses the alignment warp that already makes
  region overlays accurate, so boxes track printed content rather than
  raw scan drift — the same guarantee the grading overlays rely on.
- Content-addressed cache keys include the anon marker plus a
  `_REDACT_PIPELINE_VERSION` pin, so toggling the setting never serves
  a stale readable render, redaction-geometry changes bust anon caches,
  and non-anon caches are preserved (the `packet-enhanced/` prefix and
  non-anon key material are unchanged).
- Failing closed (full-page blackout on unmappable batch pages)
  prefers a useless page over a possible identity leak.
- Padding boxes by `REDACT_PAD` (2% normalized) covers bleed-through
  and slight residual misalignment; the tradeoff is a slightly larger
  black area, which is acceptable since the region contents are hidden
  anyway.

## Consequences and tradeoffs

- Verify Matches loses its visual identity evidence under anonymous
  grading: crops are black boxes and OCR text is blanked, so human
  verification relies on the roster-suggestion match plus the real-name
  roster page (the ADR 0065 exception). Instructors who need to eyeball
  handwriting must toggle the setting off — a deliberate product
  tradeoff of the feature.
- Anonymous packet PDFs are raster re-encodes, not the original vector
  scan — larger files and no text layer, same as the existing
  `?ink=enhance` variant.
- Anonymous batch renders cost alignment even for the plain variant —
  slightly more sandbox work per page; warm jobs cover it.
- The redacted plain PDF variant is warmed by `exams.ink_warm` only for
  anonymous courses; the first request before warming completes renders
  on demand (same behavior as enhance today).
- Any *new* staff surface that renders packet/batch pages, crops, or
  packet PDFs must go through the `cached_*`/`packet_*_pdf` helpers —
  bypassing them would leak identity pixels. Reviewer guidance: route
  through services, never `default_store.open(packet.object_key)`
  directly for display.
- Verification: `apps/exams/tests/test_anonymous_redaction.py` — pixel-
  level assertions that region interiors are uniformly black (page PNGs
  plain+enhance, batch pages, both PDF variants re-rasterized), crops
  are solid black, OCR read text is blanked, the submission-file
  download endpoint serves the redacted raster for packet-backed files,
  unmappable/revision-less renders fail closed to full-page black, the
  batch page-order remap is honored, and cache keys vary with the flag;
  full `apps/exams` + `apps/lms` suites green.
