# ADR 0146: Batch scan page correction and ignored pages

- Status: Accepted.
- Source: User-directed staff-UX correction workflow (2026-12-27); [PLAN.md](../../PLAN.md) §3 fixed-length splitting/provenance rules; staff UX review issue 4; amends [ADR 0021](0021-scan-batch-packet-splitting.md) and interacts with the held-upload flow in [ADR 0082](0082-upload-time-scan-version-detection.md).
- Affected phases: Post-release enhancement on the exam-ingestion track (Phase 3 scan splitting and downstream matching/grading/export eligibility).
- Supersedes: None.
- Superseded by: None.

## Context and problem

The original batch-level correction API already represented packet-boundary fixes as a permutation of all source pages, but the staff UI applied one single-page move per network request. Correcting a scanner-feed problem near the start of a large batch was therefore impractical. Staff also need a way to remove scanner-inserted or otherwise extraneous pages from splitting without editing the immutable source PDF.

PLAN.md keeps fixed-length packets: every gradable packet has exactly the template page count, incomplete packets must never be created, blank pages must not be discarded automatically, and source provenance must remain auditable. A page-count mismatch therefore cannot be fixed by silently dropping trailing pages or creating variable-length packets.

## Options considered

1. **Keep only the existing immediate one-step reorder controls.** Rejected: the network round trip and one-position movement do not scale to real scan batches.
2. **Client-side staged batch layout editor with one validated save (chosen).** Staff can inspect the whole batch as source pages, select ranges, move selected pages to a precise position, mark pages ignored, then save one layout. The server remains authoritative and re-chunks complete fixed-size packets.
3. **Model ignored pages as packet-level exclusion.** Rejected: packet-level exclusion was deliberately removed by ADR 0077, and ignoring a source page is a pre-split provenance/layout decision rather than a judgment that a student packet does not count.
4. **Allow variable-length packets or silently discard leftovers.** Rejected: both violate fixed-length packet and provenance requirements.
5. **Accept page-count-incompatible uploads only as failed split jobs.** Rejected: a predictable correction-needed hold is clearer and avoids running a job whose outcome is known before staff edit the layout.

## Decision

- `ScanBatch.page_order` remains a permutation of every source page index. A new ordered `ignored_pages` list identifies source pages staff explicitly exclude from splitting. The effective split order is `page_order` with ignored pages removed; the original PDF bytes and every source page remain preserved.
- A batch-layout save validates the full permutation, ignored-page set, optimistic `page_order_version`, and that the nonzero effective page count is an exact multiple of the pinned packet size. Only then is the layout committed and packets re-chunked at that fixed size. Invalid layouts are rejected; incomplete packets are never produced.
- Uploads whose raw page count is incompatible with the selected/single exam version are stored as `page_correction_hold` batches instead of being rejected outright. They are not enqueued for splitting. Staff choose any required version first, open the batch-level correction editor, and save a valid layout; that save clears the hold and enqueues the normal Celery split. A version-held upload under ADR 0082 remains version-held until a version is chosen, after which page-correction hold may apply.
- For an already split batch, saving a valid layout rewrites only packets whose chunk changed and creates newly exposed candidate packets. If the effective packet count shrinks, surplus packet rows may be removed only while they are unconfirmed and have no active submission version; otherwise the save is rejected and staff must resolve the match first. This mirrors existing batch-deletion safety. Deleted/rewritten derived OCR/grouping evidence is invalidated or cascaded, while source scan bytes and append-only layout history remain.
- The batch correction UI stages all edits locally. Ignored pages are shown separately from included pages, can be restored, and are never treated as automatically discarded blanks. The legacy per-packet controls remain available for minor in-packet adjustments; the batch editor replaces the prior one-move-per-request batch strip.
- Pre-split correction saves enqueue the normal asynchronous split. Post-split correction saves follow the established synchronous reorder/rebuild path because they rewrite existing derived packet PDFs under the reorder endpoint.
- When an incompatible detected version is later confirmed, re-uploading identical bytes through that same detection path deduplicates to the correction-held batch rather than creating another version-held row. This does not broaden the deliberate per-version deduplication contract for scans explicitly assigned to different versions.
- Failed-split unresolved-work accounting expects packets from the effective included page count, not the immutable raw source page count, so explicitly ignored pages are not treated as missing packets.

## Rationale

This preserves the fixed-packet invariant while acknowledging real scanner output: extra or misordered pages are common, but missing pages cannot be invented by software. Explicit ignored pages let staff remove extraneous source pages without weakening blank-page preservation or provenance. Requiring the effective count to divide exactly keeps the rejection rule at the packet boundary while moving remediation into the product instead of forcing staff to preprocess every imperfect scan externally.

Optimistic concurrency is important because staging increases the time between loading and saving. Validating divisibility server-side prevents client mistakes and concurrent edits from producing incomplete packets.

## Consequences and tradeoffs

- Non-divisible scans can now be uploaded and corrected in CornMark. They still block review/export while held because they remain unresolved scan batches, but no incomplete packet is ever split.
- Ignored pages are still batch source pages and remain inspectable by authorized staff. Under anonymous grading, a page that cannot be mapped to a template page fails closed in page rendering rather than risking identity exposure.
- Reducing the packet count can remove unconfirmed derived packet rows. Their match/OCR/grouping evidence is derived or candidate state; the batch layout history records the correction. Confirmed/active work is protected by rejection.
- Ignored pages cannot compensate for a genuinely missing scan page: the remaining count still must form complete packets. Staff must rescan or upload a corrected replacement when pages are absent.
- The API contract gains batch-layout fields and optional concurrency/ignored-page inputs. OpenAPI and generated TypeScript types must be regenerated.
- Affected documentation includes PLAN.md, ARCHITECTURE.md, TESTING.md, DEVELOPMENT.md scan-ingestion notes, the scan-batch help article, ADR 0021/0082 amendment references, and docs/PROGRESS.md verification evidence.
