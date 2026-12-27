# ADR 0082: Upload-time scan version detection with held batches

- Status: Accepted (implemented on branch `feat/auto-detect-batch-version`).
- Source: User feature request (2026-11-29); amends the upload-time version-selection flow established by [ADR 0058](0058-multi-version-exam-templates.md) and [ADR 0079](0079-multiple-marker-texts-per-exam-version.md).
- Affected phases: Post-release enhancement on the exam-ingestion track (Phases 3–9 subsystems: scan-batch upload, version suggestion, packet splitting).
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0146](0146-batch-scan-page-correction-and-ignored-pages.md) — after version confirmation, page-count-incompatible scans may enter page-correction hold rather than being rejected; version holds themselves are unchanged.

## Context and problem

The scan-batch page previously made instructors choose an exam version and run a separate marker-OCR suggestion before uploading. That added a pre-upload decision even though the marker read is only a suggestion: instructors still need an override path when OCR is ambiguous, missing, or wrong. The desired flow is to upload the PDF directly, let the backend attempt detection, split immediately when one version is identified, and otherwise keep the scan available for an explicit version choice.

## Options considered

- **Keep the pre-upload version picker and Detect button.** Rejected: it asks for a decision the upload flow can make automatically and duplicates the marker read as a separate step.
- **Upload without detection and always require manual version selection for multi-version exams.** Rejected: it discards a reliable signal and makes every multi-version upload slower to process.
- **Detect during `POST /exam-batches/`; split on a unique match and hold ambiguous/missing/failed detection for instructor confirmation.** Selected: the upload is still one action, detection evidence is persisted with the batch, and the existing pre-split version endpoint becomes the confirmation/override path.

## Decision

For templates with more than one `TemplateVersion`, batch upload runs the existing marker-region suggestion while creating the batch unless the caller supplies an explicit `version_id` (the override path). A unique marker match pins that version and enqueues splitting normally. When detection is ambiguous, finds no match, fails unexpectedly, or matches a version whose current revision page count does not divide the scan, the batch is stored with `version_hold=True`, `version=None`, and a small `version_detection` summary (including an `incompatible` status for the page-count case); it is not enqueued for splitting. Held batches deduplicate by `(template, sha256)` and are excluded from split-job resolution and packet splitting. `PUT .../exam-batches/<id>/version/` clears the hold, validates that the chosen version's current revision divides the batch page count, pins `packet_size`/`split_revision`, records the choice as manual detection, and enqueues the split. Single-version templates keep the existing direct-upload behavior.

## Rationale

Marker OCR remains advisory, so a unique match can safely start the normal split path while every non-actionable outcome preserves the uploaded scan and gives the instructor a concrete choice instead of rejecting the upload. Persisting only the detection status/summary avoids storing per-version OCR candidate details on every batch; the detailed suggestion remains available from the suggestion service/endpoint. Holding rather than rejecting also covers detection failures without losing the uploaded PDF.

## Consequences and tradeoffs

- Multi-version uploads perform bounded marker-crop OCR synchronously before batch creation; this is narrower than full identity OCR but can still add request latency when many versions are configured.
- Held batches remain `queued` for verification/blocking purposes but carry no job item until a version is confirmed; UI polling excludes them because no split progress is expected.
- A held batch can be confirmed only to a version whose page count divides the scan; an incompatible choice returns a validation error and the batch stays held.
- A unique marker match that is page-count incompatible is held with `status="incompatible"` rather than rejected, so the instructor can still choose a fitting version from the batch detail.
- Re-upload dedup is now per-version for versioned batches and per-template for held batches, preventing duplicate held scans without changing the existing per-version dedup contract.
- Affects: `apps/exams` models/services/api, migration `exams.0010`, generated API contract, `ScanBatchesPage` upload/detail UI, and the scan-batch help article.

## Amendment note (ADR 0146)

The original version-fit rule above is amended for the post-version-correction workflow: once staff explicitly choose a version, a page-count-incompatible batch no longer stays version-held or returns a validation error solely for divisibility. The choice is accepted, `packet_size`/`split_revision` are pinned, and the batch enters `page_correction_hold` without a split job. Staff must then save a valid batch layout whose included pages form complete packets. The upload-time `incompatible` marker outcome still uses `version_hold` because a detected version whose packet size cannot fit the scan is evidence that the marker may belong to the wrong version; the manual version choice is the point at which correction hold begins. If staff confirm that same incompatible detected version, a later identical upload following the same detection path deduplicates to the confirmed correction-held batch instead of creating a duplicate version-held row.
