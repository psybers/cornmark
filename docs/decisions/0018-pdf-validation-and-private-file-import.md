# ADR 0018: PDF validation library, file limits, and private file import

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3/§4 (submission files, security/privacy, Phase 2 gate); [ARCHITECTURE.md](../../ARCHITECTURE.md) job/storage lifecycle and open decisions; issue [#18 (P02-06)](https://github.com/psybers/cornmark/issues/18); [ADR 0004](0004-file-storage.md); [ADR 0017](0017-job-dispatch-and-recovery.md).
- Affected phases: 2 (submission file caching/serving); 3+ (PDF/OCR processing consumes the same validation).
- Supersedes: None.
- Superseded by: None.

## Context and problem

LMS submission metadata carries no checksums and its download URLs expire, so P02-06 must download bytes into private storage, validate them as real PDFs, record immutable checksums, and serve them through authorized endpoints. The issue requires selecting a Python PDF processing library and configured byte/page limits before validation work. `CanvasAdapter.get_file` resolves download URLs only after `list_submissions` runs on the same adapter instance, which constrains job granularity.

## Options considered

- **pypdf** — chosen: pure-Python, mature, already the de-facto standard; parses page trees (`len(reader.pages)`), reports `is_encrypted`, and raises typed errors on corrupt input. Adds one dependency.
- **pdfminer.six / PyMuPDF (fitz)** — heavier or binding-dependent; pdfminer is slower and does not expose a simpler validation surface for this need; PyMuPDF adds native binaries to the worker image.
- **Hand-rolled structural checks (magic bytes + xref scan)** — rejected: cannot reliably detect encryption, page counts, or subtle corruption; the fixture generator already proved minimal hand-rolled PDFs are easy to produce but hard to validate.
- **Per-file job items** — rejected: each item would need its own `list_submissions` pass to populate the Canvas adapter's URL map (O(files × pages) provider calls). Per-assignment items perform one listing pass then download all pending files for that assignment.

## Decision

- `validate_pdf_bytes` (`apps/lms/pdf.py`) checks `LMS_MAX_FILE_BYTES` and the `%PDF-` signature in-process, then delegates all pypdf parsing to the sandboxed `apps/lms/pdf_core.parse_pdf_page_count`: `is_encrypted` rejection, `LMS_MAX_FILE_PAGES` (default 200, `CORNMARK_LMS_MAX_FILE_PAGES`), non-empty page tree, and corrupt/unreadable rejection. It returns the page count persisted on `SubmissionFile.page_count`.
- The byte cap is enforced **during download, before buffering**: `LMSAdapter.get_file` accepts `max_bytes`; the Canvas adapter streams the body (`client.send(stream=True)` + `iter_bytes`) and aborts with `LMSFileTooLargeError` once the cap is exceeded — with a `Content-Length` pre-check that fails before any body bytes are read — while the fake adapter applies the same check. The file-import handler passes `settings.LMS_MAX_FILE_BYTES`, so at most ~cap+chunk bytes are ever held in worker memory.
- The page cap is enforced **before the page-tree walk where possible**: `validate_pdf_bytes` first reads the page tree's declared `/Count` (O(1), no flattening) and rejects documents declaring more pages than the limit; the flattened `len(reader.pages)` remains the authoritative check so an understated `/Count` cannot bypass it.
- **All pypdf work runs in a resource-limited subprocess** (`apps/lms/pdf_sandbox` via pure-pypdf `apps/lms/pdf_core`): the parent streams the PDF over stdin, polls the child's RSS every 200 ms and kills it past `LMS_PDF_MAX_MEMORY_BYTES` (default 1 GiB), enforces `LMS_PDF_TIMEOUT_SECONDS` (default 60 s) wall-clock, and the child applies `RLIMIT_CPU` plus best-effort `RLIMIT_AS`/`RLIMIT_DATA` (enforced on Linux; RSS polling covers macOS, which rejects those rlimits). A subprocess is used rather than `multiprocessing` because Celery prefork workers are daemonic and cannot have multiprocessing children; `subprocess` is unaffected. Results return as a single JSON line; timeouts/OOM/nonzero exits map to `PdfValidationError` (permanent `FAILED`), never a hung or crashed worker. Baseline interpreter+pypdf RSS (~50–100 MiB) counts against the memory figure, which is why the default is generous.
- `lms.file_import` is a course-scoped job kind with one `JobItem` per assignment that has `PENDING` files. Each item lists the assignment's submissions once (populating provider file URLs), then downloads each pending file via `get_file`, validates, stores bytes atomically under `imports/<course>/<assignment>/<file>.pdf` in `PRIVATE_FILE_ROOT` via `apps/storage` (`LocalPrivateFileStore`, validated relative keys, temp+rename), and records `object_key`, `sha256`, actual `size_bytes`, `page_count`, and `IMPORTED` status.
- Failure semantics: provider-not-found and PDF validation failures mark the file `FAILED` with a sanitized `import_error`; transient `LMSProviderError`s leave the file `PENDING` with the last error so later runs retry; auth failures revoke the connection and rate limits propagate for item retry. `IMPORTED` artifacts are immutable — re-imports and re-runs never rewrite `object_key`/`sha256`/bytes.
- `sync_submission_import` auto-creates a deduped `lms.file_import` job when pending files exist (user-approved), so PDFs become servable without a second manual trigger; the jobs API can also create the kind explicitly.
- `GET /api/v1/courses/<id>/submission-files/<file_id>/` streams the stored PDF to any course member (instructor or TA) with `Content-Type: application/pdf`, `Content-Disposition: inline` (server-generated filename), `Cache-Control: private, no-store`, and `X-Content-Type-Options: nosniff`. Non-members, cross-course IDs, non-`IMPORTED` statuses, missing objects, and unsafe `object_key`s all return 404.

## Rationale

- Serving from private storage — never the LMS — is what makes cached PDFs survive source-URL expiry (Phase 2 gate) and keeps credential-bearing provider URLs out of the serving path entirely.
- Per-assignment items bound provider calls and match the existing `assignment:<pk>` item convention; the URL-map constraint makes finer granularity strictly more expensive.
- Distinguishing permanent (`FAILED`) from transient (`PENDING` + error) outcomes keeps retry-safe semantics honest: bad bytes are data, provider outages are retryable.
- pypdf covers every required check (signature, encryption, page count, corruption) in one maintained dependency; limits are settings-bounded per PLAN's "configured byte/page limits".

## Consequences and tradeoffs

- Parsing is bounded per file, not just per worker: each validation spawns a fresh interpreter (~0.2 s overhead), so bulk imports pay a small per-file cost in exchange for hard isolation — a pathological PDF can consume at most `LMS_PDF_MAX_MEMORY_BYTES` RSS and `LMS_PDF_TIMEOUT_SECONDS` before being killed and marked `FAILED`.
- `get_file` still returns whole `bytes` to callers, which is fine at the configured cap but means the protocol cannot express larger files — revisiting it would require a streaming contract change.
- A declared `/Count` larger than the page limit rejects the file even if the real tree were smaller (a PDF lying about its page count is treated as pathological); the flattened count remains authoritative in the other direction.
- Worker-level concurrency/time limits for Celery tasks remain future infrastructure ("Task execution settings"); this ADR's bounds are per-parse and independent of them.
- Canvas file URLs resolved during `list_submissions` may not cover older attempt versions if the provider only returns latest-attempt files; such files fail `get_file` with not-found → `FAILED` (explicit, not silent). Live-Canvas coverage of multi-attempt history is unverified.
- `size_bytes` is overwritten with the actual downloaded length on cache; provider re-imports may refresh it back to the provider-reported value — both describe the same artifact within provider drift.
- `apps/storage` currently has only the local-volume implementation; the interface (`put`/`open`/`exists`) is the seam for a future object-store backend per ADR 0004.
- New dependency `pypdf` must be tracked for the Phase 3 PDF/OCR pipeline, which can reuse `validate_pdf_bytes`.
- Open decision resolved: ARCHITECTURE.md's "Python PDF library" row is updated; byte/page defaults are documented in `.env.example` and DEVELOPMENT.md.
