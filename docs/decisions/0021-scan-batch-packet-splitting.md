# ADR 0021: Scan batch splitting into fixed-size packets with provenance

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 (packet splitting, provenance,
  incomplete-batch rejection, deduplication), §4 (bulk PDF work in
  Celery), §6 Phase 3 task 3A; Issue #23 user decisions (2026-11-17):
  packet-boundary correction implemented as editable page order now;
  splitting runs as one Celery job per uploaded batch (deduplicated
  per course through the existing job infra); [ADR 0017](0017-job-dispatch-and-recovery.md)
  for job semantics; [ADR 0018](0018-pdf-validation-and-private-file-import.md)
  for upload validation; [ADR 0020](0020-server-side-pdf-rendering.md)
  for the render sandbox reused by packet page previews.
- Affected phases: 3 (task 3A, gate); packet records feed 3B/3C matching
  and all later grading/export phases.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Uploaded scan PDFs arrive as multi-exam batches (e.g. a stack of 30
front-to-back scans). Each exam occupies exactly the template's page
count, in order. The system must produce candidate exam packets that:

- preserve the original scan bytes and ordered source-page provenance;
- keep blank pages and page order intact;
- reject non-divisible/incomplete batches without carrying leftover
  pages into another batch;
- deduplicate re-uploads without silently overwriting;
- allow instructors to preview and correct packet page order;
- run bulk PDF work in Celery with cancellation and error reporting.

Open questions resolved here: where packets live (derived PDFs vs.
virtual page lists), how page-order correction is represented, and how
splitting is scheduled.

## Options considered

1. **Derived packet PDFs (chosen).** Extract each packet's pages into
   a new private PDF stored content-addressed (`sha256` object key),
   with `page_map` recording source-page indices into the batch PDF.
   Correction rebuilds the packet PDF from the batch source.
2. **Virtual packets (page references only).** Store `page_map` and
   render/crop on demand from the batch PDF. Simpler storage, but every
   downstream consumer (OCR, grading, export) must re-implement
   multi-source PDF assembly; packet bytes would not be independently
   verifiable.
3. **Correction model.** (a) Editable page order permutation — chosen;
   (b) editable packet boundaries — deferred; boundaries are fixed by
   the template page count per PLAN.md, and "correction" in the issue
   covers page order within a packet.
4. **Scheduling.** (a) One Celery job per batch — chosen by user
   decision; (b) one job per course resolving all queued batches —
   rejected because per-batch jobs give independent status/error/
   cancellation per upload. Implementation detail: `create_job` dedups
   by kind+course, so concurrent uploads share one active job whose
   item set grows via `JobItem` appends; each item key is a batch id.

## Decision

- `ScanBatch`: original upload (private object, sha256, page count,
  per-page dimensions, filename, status `queued → processing → ready /
  failed`, optional `Job` link). Unique `(template, sha256)` enforces
  dedup; a duplicate upload returns the existing batch (HTTP 200).
- `ExamPacket`: derived private PDF per `(batch, packet_index)` with
  `page_map` (source page indices), `page_map_history` (append-only
  audit of every reorder), `page_order_version`, content-addressed
  `object_key`/`sha256`. `get_or_create` per packet index makes the
  split handler idempotent under redelivery/retry.
- Split handler `exams.batch_split` runs in Celery via the durable job
  system: validates divisibility at upload, extracts packet PDFs in
  the ADR-0020 render sandbox (`extract_packet_pdfs`), checks
  cancellation between packets, marks the batch READY or FAILED with a
  sanitized error, and re-raises so the job item records the failure.
- `reorder_packet_pages` accepts only a permutation of the current
  `page_map` (same pages, new order — pages can never be added,
  removed, or borrowed across packets), rebuilds the packet PDF from
  the batch source, bumps `page_order_version`, and appends the prior
  map to `page_map_history`.
- Uploads reuse the P03-02 gate: bounded `Content-Length` check before
  multipart parsing, bounded read, ADR-0018 PDF validation, roster-sync
  prerequisite, instructor-only authorization.
- Packet page previews render the stored packet PDF through the same
  sandboxed `render_page_png` path as template pages.

## Consequences

- Packet PDFs are self-contained and content-addressed; provenance is
  explicit via `page_map` → batch page indices, and the batch PDF
  remains the immutable source of truth.
- Reordering is audited (history + version) and cannot change packet
  membership; true boundary correction (moving a page to a different
  packet) is not supported — rejected as a PLAN.md scope change if
  requested later.
- Failed batches retain their stored PDF and error for instructor
  review; re-upload of identical bytes dedupes to the failed batch —
  a corrected scan is a different sha256 and appends as a new batch.
- Per-item jobs mean N batches → N job items (one active job per
  course), giving per-batch cancellation and status without new infra.
- Extraction cost is one sandboxed pass per batch (~subprocess per
  `extract_packet_pdfs` call); acceptable at exam-batch scale.

## Verification

- 17 tests in `apps/exams/tests/test_batches.py`: creation/dedup/
  divisibility rejection, split provenance and blank-page preservation,
  idempotent re-run, failure marking, job item append on active job,
  reorder permutation validation + PDF regeneration + history, API
  authorization (instructor-only) and end-to-end upload/detail/reorder.
