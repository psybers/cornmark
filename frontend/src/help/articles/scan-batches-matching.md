---
title: Scan batches and verifying matches
description: Uploading scanned exams and confirming which student each packet belongs to.
audience: staff
category: Exam grading
order: 12
---

## Uploading scans

Upload scanned exam PDFs under **Manage Submissions**. Complete packets are split by the template's page count; incomplete batches are rejected. Each packet keeps its source batch and page provenance.

Batches that are still queued/processing — or failed mid-split — block review and export until they resolve. Unconfirmed packets do **not** block those steps: they're simply ignored for grading.

## Verifying matches

On **Verify Matches**, each candidate card shows the name/ID crop images, OCR text, and a suggested roster student. OCR only *suggests* — a human always confirms:

- **Confirm** a correct suggestion, **override** a wrong one, or manually assign an unmatched packet.
- Search the roster to resolve collisions; unresolved duplicate-student conflicts block grading until fixed.
- Bulk confirmation applies to an explicitly identified set of reviewed candidates and skips conflicts.

Scores follow the packet: if an instructor later corrects an identity, results move with it through an audited correction — history is preserved and review/export are invalidated.

Only confirmed packets become gradable submissions.
