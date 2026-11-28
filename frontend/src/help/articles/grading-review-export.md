---
title: Grading, review, and export
description: The grading workspace, review approval, and Canvas export.
audience: staff
category: Exam grading
order: 13
---

## Grading workspace

Open a submission from the grading matrix to grade leaf-by-leaf:

- **Left pane:** the PDF, one page at a time, with zoom/pan/rotate and saved views per question.
- **Right pane:** question picker, rubric items, manual score/adjustment, comments, and per-leaf status.
- **Keyboard:** arrows move between submissions, `PageUp`/`PageDown` turn pages, `,`/`.` switch questions, `1`–`9` toggle rubric items, `z` jumps to the next ungraded submission, `?` shows shortcuts.

Results autosave after a short debounce; every persisted result is graded on save — graded zero, missing, and excluded are distinct.

## Answer groups

For uploaded exams, similar answers can be grouped so one grade applies to every member — with a preview of affected answers and per-member overrides afterward. Instructors and TAs can merge, split, move, and label groups; ungrouped answers are graded individually.

## Review and export

- **Review Grades** records that an instructor reviewed the current results revision. Any later score or identity change invalidates it.
- **Export** is an explicit instructor action that writes approved totals to a selected existing Canvas assignment. Export rechecks eligibility first and records partial/uncertain outcomes; it never silently zeroes missing work or retries ambiguous writes.
- **Regrade requests** lists student disputes filed from the released exam view. Course staff resolve each one — uphold, deny, or adjust the score (with a fresh grading revision check); a denied request can be disputed again.
- If approved totals change after an export — typically because a regrade request was resolved — the review page offers **Re-export changed scores only**, which writes just the students whose approved total differs from Canvas. Export history badges mark re-export batches and the items that changed.

TAs can grade and review but cannot approve review or export.
