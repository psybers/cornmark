---
title: Scan batches and verifying matches
description: Uploading scanned exams and confirming which student each packet belongs to.
category: Exam grading
order: 12
---

## Uploading scans

Upload scanned exam PDFs from the assignment's **Batches** page — no version selection is needed up front. Before you choose a file, the page shows the current server's maximum file size and page count plus the fixed packet size for each exam version. Every upload must end at a complete-packet boundary; for a large scan, split it into packet-aligned files or reduce the scan resolution. CornMark preflights size and page count when the browser can read the PDF, then shows a persistent uploading state while the file transfers; validation and packet splitting begin after the upload completes. The server remains the authoritative validator.

When the exam has multiple template versions, CornMark reads the version marker during upload: a unique match that fits the scan starts splitting immediately, while an ambiguous, missing, or page-count-incompatible match creates a held batch. Open the batch and choose a version to start splitting; the batch version can still be changed before packets exist. The batch version locks once packets exist, but batch and packet page order can still be corrected before matching.

Batches that are still queued/processing — or failed mid-split — block review and export until they resolve. Unconfirmed packets do **not** block those steps: they're simply ignored for grading. For a transient failure with an unchanged scan, re-uploading the identical PDF retries that failed batch. A corrected scan has different bytes and creates a new batch, so delete the original failed batch once the replacement is in place; if deletion is refused because packets were confirmed, unconfirm those packets first. Opening a batch stores its database identifier in the page URL as `?batch=<id>`, so staff can share a direct link to that batch detail.

![Scan batches page](images/scan-batches.png)

## Verifying matches

On **Verify Matches**, each candidate card shows the name/ID crop images, OCR text, and a suggested roster student. Use the visible **Batch** filter and **Packet number** jump to narrow the list; both are encoded in the page URL together with status, OCR, student-search filters, and the current result page so staff can share exactly the same filtered view. Batch numbers are system record identifiers (database IDs) rather than upload-order positions, while packet numbers are the one-based positions staff see within each batch. Under anonymous grading, the identity crops/text are redacted and packet labels use random identifiers, while the roster picker remains the real-name identity reference. OCR only *suggests* — a human always confirms:

- **Confirm** a correct suggestion, **override** a wrong one, or manually assign an unmatched packet.
- **Unconfirm** returns a confirmed packet to unmatched; its prior submission work is preserved but no longer gradable under that match.
- Search the roster to resolve collisions; unresolved duplicate-student conflicts block grading until fixed.
- Packet selection is review staging only: use **Select visible packets** or **Select visible packets with suggestions** for the current filtered page, or tick individual cards. Selections persist while you move across pages or change filters; the selection bar shows the total and current-page counts, and its review list identifies each staged packet by packet number and batch with per-packet removal plus **Clear selection**.
- Bulk confirmation still requires an explicit confirm action. CornMark rechecks each packet's expected match version; conflicting or failed packets remain selected for review/retry while successful packets leave the selection.

Scores follow the packet: if an instructor later corrects an identity after grading, results move with it through an audited instructor-only correction — history is preserved and review/export are invalidated.

Only confirmed packets become gradable submissions.

![Verify Matches page](images/verify-matches.png)
