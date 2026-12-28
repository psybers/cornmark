---
title: Scan batches and verifying matches
description: Uploading scanned exams and confirming which student each packet belongs to.
category: Exam grading
order: 12
---

## Uploading scans

Upload scanned exam PDFs from the assignment's **Batches** page — no version selection is needed up front. Before you choose a file, the page shows the current server's maximum file size and page count plus the fixed packet size for each exam version. For a large scan, split it into packet-aligned files or reduce the scan resolution. CornMark preflights size and page count when the browser can read the PDF, then shows a persistent uploading state while the file transfers; validation begins after the upload completes. If the page count cannot form complete packets, the batch is held for correction instead of being rejected. The server remains the authoritative validator.

When the exam has multiple template versions, CornMark reads the version marker during upload: a unique match that fits the scan starts splitting immediately, while an ambiguous, missing, or page-count-incompatible match creates a version-held batch. Open the batch and choose a version first; the batch version can still be changed before packets exist. After a version is known, a page-count-incompatible scan enters page-correction hold. The batch version locks once packets exist, but batch and packet page order can still be corrected before matching.

## Correcting the batch PDF

Open a batch and expand **Batch PDF correction** to work across the whole scan rather than one packet at a time. Included pages appear in split order with source-page numbers; ignored pages appear separately. Use range selection and a numeric target position to move many pages as one block, or select pages and choose **Ignore selected pages** for scanner-inserted/extraneous pages. Selection checkboxes also support range selection: select one page, then Shift+click another to select — or deselect — everything between them. Restoring ignored pages inserts them back in their original scan order rather than at the end. Choose any page thumbnail to open the scan viewer, which zooms in/out, rotates the page, steps through the batch's pages with the arrow keys like the packet PDF viewer, and can stage ignore/restore for the page being viewed. Ignored pages remain preserved in the original batch PDF and can be restored; they are never treated as automatically discarded blank pages.

Changes are staged locally until you choose **Save layout and re-split batch** (or **Save layout and split batch** for a correction-held upload). CornMark saves only when the included pages form complete fixed-size packets, then re-chunks packet boundaries around the corrected order. **Discard changes** abandons the staged edit. If another staff member saves first, CornMark reports a version conflict so you can reload rather than silently overwriting their correction. Missing pages cannot be invented by ignoring pages — rescan or upload corrected bytes when the scan is incomplete.

The per-packet controls remain available for smaller in-packet order fixes. Corrections that would remove confirmed packets or active learner work are rejected until those matches are resolved.

Batches that are still queued/processing — or failed mid-split — block review and export until they resolve. Unconfirmed packets do **not** block those steps: they're simply ignored for grading. For a transient failure with an unchanged scan, re-uploading the identical PDF retries that failed batch. A corrected scan has different bytes and creates a new batch, so delete the original failed batch once the replacement is in place; if deletion is refused because packets were confirmed, unconfirm those packets first. Opening a batch stores its database identifier in the page URL as `?batch=<id>`, so staff can share a direct link to that batch detail.

![Scan batches page](images/scan-batches.png)

## Verifying matches

On **Verify Matches**, each candidate card shows enlarged name/ID crop images, OCR evidence, and a suggested roster student. Each crop is a keyboard-operable zoom control that opens the corresponding packet page already enlarged in the zoomable PDF viewer with the source region outlined, and **Show packet pages** renders thumbnails for every page rather than truncating later pages. Use the visible **Batch** filter and **Packet number** jump to narrow the list; both are encoded in the page URL together with status, OCR, student-search filters, and the current result page so staff can share exactly the same filtered view. Batch numbers are system record identifiers (database IDs) rather than upload-order positions, while packet numbers are the one-based positions staff see within each batch. Under anonymous grading, the identity crops/text are redacted and packet labels use random identifiers, while the roster picker remains the real-name identity reference. OCR only *suggests* — a human always confirms:

- When a unique OCR suggestion exists, the card shows a direct **Confirm suggested match** action beside the suggested student's name, login ID, SIS ID, provider ID, section, manual/provider origin, enrollment state, and match basis. Compare the available identity evidence before confirming; inactive suggestions are not directly confirmable.
- **Confirm** a correct suggestion, **override** a wrong one, or manually assign an unmatched packet.
- **Unconfirm** returns a confirmed packet to unmatched; its prior submission work is preserved but no longer gradable under that match.
- Search the roster to resolve collisions; results update automatically as you type (with **Search** still available to run immediately) and show the same login ID, SIS ID, provider ID, section, origin, and state evidence used for high-confidence identity comparison. Unresolved duplicate-student conflicts block grading until fixed.
- Packet selection is review staging only: use **Select visible packets** or **Select visible packets with suggestions** for the current filtered page, or tick individual cards. Selections persist while you move across pages or change filters; the selection bar shows the total and current-page counts, and its review list identifies each staged packet by packet number and batch with per-packet removal plus **Clear selection**.
- Bulk confirmation still requires an explicit confirm action. CornMark rechecks each packet's expected match version; conflicting or failed packets remain selected for review/retry while successful packets leave the selection.

Scores follow the packet: if an instructor later corrects an identity after grading, results move with it through an audited instructor-only correction — history is preserved and review/export are invalidated.

Only confirmed packets become gradable submissions.

![Verify Matches page](images/verify-matches.png)
