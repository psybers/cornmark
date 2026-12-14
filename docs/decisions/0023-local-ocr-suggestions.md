# ADR 0023: Queued local OCR pipeline and explainable roster suggestions

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 (OCR-assisted matching rules,
  Verify Matches workflow), §4 (resource limits, private identity
  data), §6 Phase 3 task 3B; [ARCHITECTURE.md](../../ARCHITECTURE.md)
  uploaded-exams and job-and-storage-lifecycle sections;
  [ADR 0019](0019-local-ocr-engine-and-match-evidence.md) (engine
  selection and evidence model); Issue #25 (P03-05).
- Affected phases: 3 (task 3B, gate); phases 6/9 consume confirmed
  submissions only — suggestions never bypass verification.
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0129](0129-ta-exam-scan-ingestion-and-matching.md) — course TAs share scan-ingestion and packet-matching operational access; template management and post-grading identity correction remain instructor-only.

## Context and problem

Verify Matches needs OCR *suggestions* for candidate packets before
instructors confirm them manually (P03-04 shipped the manual path).
PLAN.md requires: local engine behind a typed adapter, queued
retry-safe processing with per-candidate failures and resource
limits, engine/settings recorded per read, OCR text/confidence
preserved as private evidence, unique-exact institutional-ID
preference with leading zeros, names as supporting evidence only,
conflicts/duplicates/low-confidence/unknowns staying unresolved, and
manual matching fully usable on OCR failure.

Open questions: where OCR results live, how suggestions are computed
and stored, how OCR work is routed relative to routine sync jobs, and
how re-runs stay idempotent.

## Options considered

1. **`IdentityRead` rows + packet suggestion blob (chosen).** Each OCR
   run replaces a packet's `IdentityRead` set wholesale inside one
   transaction; every read records the crop's private object key,
   region, template revision, raw and normalized text, engine
   confidence, engine name/version, and per-crop errors. The packet
   gains `suggested_enrollment` (set only for a unique non-conflicting
   match) and a `suggestion` JSON blob with status
   (`suggested`/`ambiguous`/`unresolved`), basis (`id`/`name`),
   human-readable reasons, and engine provenance.
2. **Suggestion table separate from reads.** Rejected: the suggestion
   is derived state fully recomputed from the reads; a separate table
   adds a join for data already 1:1 with the packet's latest run.
3. **Synchronous OCR in the request.** Rejected: PLAN.md requires
   queued retry-safe jobs with progress/cancellation; inference is
   CPU-bound and must not run in web workers.

## Decision

- **Engine boundary.** RapidOCR (`rapidocr_onnxruntime`, PP-OCRv4 per
  ADR 0019) runs in a resource-limited subprocess
  (`apps.exams.ocr_sandbox`/`ocr_core`), mirroring the ADR-0020 render
  sandbox: `RLIMIT_CPU` + best-effort address-space rlimits inside,
  parent-enforced `EXAM_OCR_TIMEOUT_SECONDS` wall-clock and RSS polling
  against `EXAM_OCR_MAX_MEMORY_BYTES` (defaults 120s / 1.5 GiB). Crop
  PNGs are produced by the existing render sandbox; the OCR sandbox
  receives only image bytes — no Django, no PDFs.
- **Job kind `exams.ocr_match`** is course-scoped like
  `exams.batch_split`: the resolver returns one item per candidate
  packet lacking reads for its template's *current* revision, so a
  template change automatically re-pends packets. `enqueue_ocr`
  dedups on kind+course and `_ensure_keyed_item` covers packets that
  postdate an active job's resolver run. The kind registers
  `queue="heavy"`; a new `jobs.run_job_heavy` task and kind-aware
  `dispatch_job`/sweep route its deliveries to the `heavy` Celery
  queue so inference cannot starve routine sync work (ADR 0017).
- **Matching rules** (`matching.compute_packet_suggestion`): only
  reads at/above `OCR_CONFIDENCE_FLOOR` (0.5) count as evidence;
  below-floor reads are recorded but ignored with an explanatory
  reason. Phase 1 — exact evidence: institutional IDs
  (`sis_user_id`/`login_id`) compare exactly after whitespace/case
  folding (leading zeros significant); names compare
  case/whitespace-insensitively. A unique exact ID match suggests
  (`basis="id"`, name evidence must not contradict); a unique
  name-only match suggests (`basis="name"`). Phase 2 — approximate
  evidence (`basis="approximate"`): only when phase 1 finds *no*
  candidates at all, every active enrollment is scored by combined
  similarity — `0.6 * ID-similarity + 0.4 * name-similarity` (single
  evidence kinds stand alone). ID similarity is the better of
  full-normalized and digit-only string ratios (the digit form maps
  OCR-confusable letters — case-sensitive map (g→9 but G→6, l→1, o→0, s→5, etc.) observed on
  real scans); name similarity is the
  better of full-string ratio and token F1. A candidate is suggested
  only when its score ≥ `APPROX_SCORE_MIN` (0.72) *and* it beats the
  runner-up by ≥ `APPROX_MARGIN_MIN` (0.12) — the pairwise-uniqueness
  check. Ambiguous/conflicting exact outcomes are never
  fuzzy-resolved; multiple candidates, conflicts, and sub-threshold
  scores stay `ambiguous`/`unresolved` with `suggested_enrollment`
  unset. Inactive enrollments never match.
- **API** (instructor-only, course-scoped): `POST .../exam-ocr/`
  enqueues (201 new / 200 deduped active job);
  `GET .../exam-packets/<id>/match-suggestion/` returns the suggestion
  blob plus serialized reads; the packet list exposes
  `suggested_enrollment_id`, `suggested_student_name`, `suggestion`,
  and a `suggestion=` filter (`suggested`/`ambiguous`/`unresolved`/
  `pending`).
- **UI.** Verify Matches gains a "Run OCR" button, an OCR-suggestion
  filter, per-packet suggestion status/basis/reasons with lazy OCR-text
  detail (raw text + confidence per read), and a "Confirm N
  suggestions" bulk action that submits the exact selected set through
  the existing revision-checked bulk endpoint — completing the bulk
  confirmation path deferred from P03-04 for OCR suggestions.

## Rationale

Suggestions-as-derived-state keeps `IdentityRead` the single evidence
record and makes re-runs trivially idempotent (delete + recreate in
one transaction). Per-crop error entries preserve partial evidence
instead of failing whole packets; whole-engine failure fails the job
item while prior reads and the manual path stay intact. Routing OCR to
the heavy queue follows the established queue split and the ADR-0019
consequence note. The suggestion rules encode PLAN.md's evidence
hierarchy directly and keep every non-unique outcome unresolved, so
OCR can assist but never authorize a submission.

## Consequences and tradeoffs

- OCR adds `rapidocr_onnxruntime` + `onnxruntime` (+ transitive
  opencv/shapely) dependencies and ~17 MB of bundled models; inference
  costs ~0.1–0.3 s per crop plus ~1–3 s engine load per packet sandbox.
- `OCR_CONFIDENCE_FLOOR = 0.5` is a conservative PP-OCRv4 line-score
  floor. The real-scan evaluation (72 pages, 2026-11-17 — ADR 0019 /
  PROGRESS.md) measured 36% exact-ID extraction with misreads carrying
  high engine confidence (~0.7–0.97), so the floor does not filter bad
  reads; the exact-match roster rules are what keep them unresolved.
  Handwriting accuracy is genuinely limited — the manual matching path
  is the primary workflow for most real packets, by design.
- ID matching keys on `sis_user_id`/`login_id`; exams whose ID region
  contains a different institutional identifier need instructor manual
  matching (or a future normalization rule).
- Reads store raw OCR text privately with the same course authorization
  as packets; they are excluded from logs and never appear in task
  messages (record IDs only).
- Confirmed/excluded packets are skipped by the handler — OCR only
  processes unresolved candidates; re-confirmation flows are unaffected.

## Verification

- 24 tests in `apps/exams/tests/test_ocr.py`: unique-ID suggestion with
  leading zeros, zero-significance, duplicate-ID ambiguity, name-only
  weak suggestion, name/ID conflict, unknown student, low-confidence
  exclusion, approximate-match suggestion/margin/name-only paths,
  approximate never overriding exact ambiguity, confusable-digit mapping, word-order name similarity, idempotent re-run,
  confirmed-packet skip, engine-failure manual fallback, enqueue
  scoping/dedup, heavy-queue routing, API authz/filters/suggestion
  endpoint, and a real RapidOCR smoke test on a printed-text crop.
- Real-fixture algorithm evaluation (72 private scanned pages,
  2026-11-17): exact+approximate pipeline suggested 53/72 packets —
  **all 53 correct, 0 wrong** (25 exact-ID, 4 exact-name, 24
  approximate); 19 remained unresolved, 0 ambiguous. Thresholds
  (`APPROX_SCORE_MIN`/`APPROX_MARGIN_MIN`) were calibrated on this set;
  recorded in PROGRESS.md.
