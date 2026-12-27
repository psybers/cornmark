# ADR 0021: Scan batch splitting into fixed-size packets with provenance

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 (packet splitting, provenance,
  incomplete-batch rejection, deduplication), §4 (bulk PDF work in
  Celery), §6 Phase 3 task 3A; Issue #23 user decisions (2026-11-17):
  packet-boundary correction implemented as editable page order now;
  splitting runs as per-batch processing units under the durable job
  infra (one active course job, one JobItem per batch); [ADR 0017](0017-job-dispatch-and-recovery.md)
  for job semantics; [ADR 0018](0018-pdf-validation-and-private-file-import.md)
  for upload validation; [ADR 0020](0020-server-side-pdf-rendering.md)
  for the render sandbox reused by packet page previews.
- Affected phases: 3 (task 3A, gate); packet records feed 3B/3C matching
  and all later grading/export phases.
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0129](0129-ta-exam-scan-ingestion-and-matching.md) — course TAs share scan-ingestion and packet-matching operational access; template management and post-grading identity correction remain instructor-only.
- Amended by: [ADR 0146](0146-batch-scan-page-correction-and-ignored-pages.md) — batch correction adds explicit ignored pages, staged validated layout saves, correction-held non-divisible uploads, and packet-count-changing re-splits within the same fixed-packet/provenance rules.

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
3. **Correction model.** (a) Batch-level page-order permutation —
   chosen; (b) per-packet-only permutation — rejected because PLAN.md
   §3 and the issue explicitly require boundary correction, and a
   per-packet map cannot move a page across a chunk boundary. The
   batch's ``page_order`` is the single source of truth: packets are
   consecutive fixed-size chunks of it, so any boundary fix is a
   permutation re-chunked at the template page count — packet size and
   source provenance are preserved by construction. The per-packet
   page-order endpoint remains as a constrained convenience (it edits
   only the packet's slice of the batch order).
4. **Scheduling.** (a) Per-batch processing units — chosen by user
   decision; (b) a single opaque per-course job — rejected because
   per-batch units give independent status/error/cancellation per
   upload. Implementation: the durable job infra dedups `create_job`
   by kind+course, so all of a course's batch splits share **one
   active `Job`** whose `JobItem`s are keyed by batch id — each batch
   is still an independent cancellable/error-reporting unit (via its
   `ScanBatch` row and `JobItem`), and `enqueue_batch_split` appends
   items to the active job or starts a fresh one once it goes
   terminal. This is the same fan-out pattern `lms.submission_import`
   uses for per-assignment items.

## Decision

- `ScanBatch`: original upload (private object, sha256, page count,
  per-page dimensions, filename, status `queued → processing → ready /
  failed`, optional `Job` link). Unique `(template, sha256)` enforces
  dedup; a duplicate upload returns the existing batch (HTTP 200). The
  template revision/page count is **pinned at upload**
  (`packet_size` + `split_revision`) so a later template revision
  cannot change packet size while a batch is queued; the split handler
  uses the pinned size, falling back to the current revision only for
  pre-pinning rows.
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
- `ScanBatch.page_order` holds the effective page order (empty =
  identity) with `page_order_history`/`page_order_version` audit.
  `reorder_batch_pages` accepts only a permutation of
  `range(page_count)` on READY batches and re-chunks all packets at the
  fixed size, regenerating only packets whose `page_map` changed;
  `reorder_packet_pages` remains as an in-packet-only convenience that
  edits the packet's slice of the batch order. Both append audit
  history and never modify the original scan bytes.
- Uploads reuse the P03-02 gate: bounded `Content-Length` check before
  multipart parsing, bounded read, ADR-0018 PDF validation, roster-sync
  prerequisite, instructor-only authorization.
- Packet page previews render the stored packet PDF through the same
  sandboxed `render_page_png` path as template pages.

## Consequences

- Packet PDFs are self-contained and content-addressed; provenance is
  explicit via `page_map` → batch page indices, and the batch PDF
  remains the immutable source of truth.
- Corrections are audited at both levels (batch `page_order_history`
  plus per-packet `page_map_history`) and can move pages across packet
  boundaries, but every packet always keeps exactly the template page
  count and `page_map` always records full source-page provenance.
  Arbitrary non-consecutive membership is possible only through an
  explicit audited instructor permutation — the automatic split
  remains consecutive.
- Failed batches retain their stored PDF and error for instructor
  review; re-upload of identical bytes dedupes to the failed batch —
  a corrected scan is a different sha256 and appends as a new batch.
- Per-batch units mean N batches → N `JobItem`s under one active
  course job, giving per-batch cancellation (via `ScanBatch`/item
  state) and status/error reporting without new infra; the `Job`
  itself aggregates progress.
- Extraction cost is one sandboxed pass per batch (~subprocess per
  `extract_packet_pdfs` call); acceptable at exam-batch scale.

## Verification

- 22 tests in `apps/exams/tests/test_batches.py`: creation/dedup/
  divisibility rejection, split provenance and blank-page preservation,
  idempotent re-run, failure marking, job item append on active job,
  batch-level boundary correction (page moved across a chunk boundary,
  fixed size preserved, PDFs regenerated, audit history), in-packet
  reorder constraints, permutation validation, READY-state guard, API
  authorization (instructor-only) and end-to-end upload/detail/reorder.

## Amendment note (ADR 0146)

The original upload-time non-divisible-batch rejection is amended: incompatible scans are now preserved in `page_correction_hold` and staff may explicitly reorder/ignore source pages. The underlying invariant is unchanged — splitting still occurs only when the effective included-page count forms complete fixed-size packets, and incomplete packets/leftover carryover remain prohibited. `page_order` is now explicitly the full source-page permutation, with ignored pages removed only to derive the effective chunking order.
