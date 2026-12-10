# ADR 0119: Fixed-length PDF assignment templates

- Status: Accepted.
- Source: User feature request (2026-12-09); PLAN.md §3 "Fixed-length PDF assignments" (M9 / Phases 30–33).
- Affected phases: Phases 30–33 (new milestone M9); extends the M7 PDF-assignment domain (Phases 20–24) and reuses the Phase 3 template-region contract.
- Supersedes: None.
- Superseded by: None.

## Context and problem

M7 direct-upload PDF assignments accept arbitrary learner-produced
PDFs; the learner then marks which pages are relevant to each leaf
question (ADR 0074). Many real assignments instead have a fixed form —
every student answers on the same layout — where page selection is
meaningless and per-question answer regions can be marked once on an
instructor-supplied template, exactly like exam template question
regions. The request asks for a second submission format on
`PdfAssignment`: `variable` (existing) and `fixed`, where the
instructor uploads a template PDF, marks question regions (no name/ID
regions, no versions, no name matching), learners download the
template and upload matching PDFs, and grading reuses the existing
pipeline.

## Options considered

- **A `submission_format` flag on `PdfAssignment` plus dedicated
  template models in `apps.pdfassignments`** vs reusing the exam
  `ExamTemplate`/`TemplateVersion`/`TemplateRevision` machinery. The
  exam models are bound to `Assignment` via a OneToOne profile and
  carry identity/marker/version concepts that do not apply; a PDF
  assignment cannot also be an exam. Reuse would couple two
  lifecycles. Chosen: dedicated models sharing the region JSON
  contract (`{kind: "question", page, rect, question_id}`).
- **Immutable template revisions** vs a single mutable region set.
  Revisions pin exactly which layout/regions each upload matched and
  which regions a grouping run analyzed; mutable state would make
  provenance ambiguous once submissions exist. Chosen: immutable
  revisions, mirroring exam `TemplateRevision` minus versions.
- **Match rule: page count + per-page MediaBox dimensions** vs
  page-count-only or accept-and-flag. Page geometry is what makes
  normalized regions meaningful; a same-page-count PDF with different
  page sizes would misplace every region. Content-level verification
  (render diffing) is disproportionate. Chosen: exact page-count and
  per-page dimension equality at intake, rejected before a version is
  created.
- **Record the matched revision on each `SubmissionVersion`** vs
  resolving "current template" at read time. Per-attempt pinning
  mirrors the exam packet→version→revision resolution and keeps
  grading/grouping interpretable after later template edits.
  Chosen: nullable `template_revision` FK set at upload.

## Decision

- `PdfAssignment.submission_format`: `variable` (default, unchanged
  M7 behavior) or `fixed`.
- New `PdfTemplate` (OneToOne on `PdfAssignment`) and
  `PdfTemplateRevision` models: immutable rows carrying the template
  PDF `object_key`/`sha256`, `page_count`, per-page `page_dimensions`
  (MediaBox, points), `regions` restricted to `kind="question"`
  entries with validated leaf `question_id`s, `settings`
  (e.g. `rotation_degrees`), and `processing_version`. No
  `TemplateVersion` rows, no name/ID/marker region kinds.
- Upload intake for `fixed` assignments additionally requires the
  submission PDF's page count and per-page MediaBox dimensions to
  equal the current template revision's; mismatches are explicit
  rejections before any `SubmissionVersion` is created. The accepted
  version records the matched revision.
- Learners can download the current template PDF through an
  authenticated endpoint; the template is private storage like all
  course PDFs.
- `QuestionPageSelection` does not apply to `fixed` assignments;
  selection endpoints/UI are variable-only.
- Template management — upload, revision edits, replacement PDFs, and
  even staff reads of the template chain — is **instructor-only**,
  matching exam template management (PLAN.md: template/ingestion
  setup does not follow the M7 TA broadening). TAs grade fixed-length
  submissions like any other but cannot configure the template chain.
- All other M7 behavior — group submissions, staff on-behalf uploads
  (same match rule), late submissions, grading/review/regrade/release/
  export — is unchanged.

## Rationale

Fixed-layout assignments are common; marking regions once on a
template removes per-attempt page selection and enables answer
grouping (ADR 0120). Immutable revisions preserve the same
provenance guarantees exams rely on without inheriting version,
identity, or OCR-matching machinery the workflow explicitly excludes.

## Consequences and tradeoffs

- Template edits create new revisions; accepted submissions keep the
  revision they matched, so later edits never silently re-interpret
  graded work. Staleness of grouping runs on revision change follows
  the existing run-pinning rules (ADR 0120).
- Students must produce PDFs on the exact template geometry;
  mismatches are rejected rather than silently accepted, which is
  stricter than `variable` but is the contract that makes marked
  regions valid.
- An assignment cannot switch formats after submissions exist
  without an explicit migration decision — format is set at creation
  and immutable thereafter (enforced in the service layer).
- No name/ID capture means fixed-length submissions carry no
  identity evidence; grading relies on the authenticated upload
  account exactly like `variable` student uploads.
- Affects PLAN.md §3/§6/§7/§8 (M9), `apps.pdfassignments`, the PDF
  validation sandbox (geometry output), generated API types, and the
  staff/learner UI. Gates: Phases 30–33.
