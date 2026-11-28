---
title: Grading, review, and export
description: The grading workspace, answer groups, review approval, learner release, and Canvas export.
audience: staff
category: Exam grading
order: 13
---

## Grading matrix and workspace

Open a submission from the grading matrix to grade leaf-by-leaf. The matrix can filter by submission state (submitted, missing, excluded, import-failed, pending replacement, and so on) and grading result, and its cells distinguish graded, draft, ungraded, and not-applicable answers. Instructors can acknowledge pending replacement attempts and reinstate excluded submissions from the matrix.

In the workspace:

- **Left pane:** the PDF, one page at a time, with zoom/pan/rotate and saved views per question.
- **Right pane:** question picker, rubric items, manual score/adjustment, comments, and per-leaf status.
- **Keyboard:** arrows move between submissions, `PageUp`/`PageDown` turn pages, `,`/`.` switch questions, `1`–`9` toggle rubric items, `z` jumps to the next ungraded submission, `?` shows shortcuts.

Results autosave after a short debounce; every persisted result is graded on save — graded zero, missing, and excluded are distinct.

## Answer groups

For uploaded exams, run the per-question similar-answer analysis to propose groups of comparable answers. Answers can be grouped, ungrouped, blank, unreadable, unsupported, or failed; staff can merge, split, move, label, create, finalize, and delete groups with revision-checked conflict handling. The grading workspace presents **finalized** groups as one answer unit, and each member keeps an editable result for overrides.

If groups are still unfinalized, the page warns before opening the grading workspace because grading may not reflect the latest grouping.

## Review and learner release

**Review totals** summarizes eligible submissions, complete/incomplete/missing/excluded counts, per-question statistics, and a downloadable CSV. Statistics cover only fully graded eligible submissions — missing and incomplete work is never counted as zero.

- **Review approval** records that an instructor reviewed the current results revision. Any later score or identity change makes it stale. Unresolved exam-match issues block approval.
- **Release grades to learners** is a separate, permanent action available to course staff (instructors and TAs). It exposes each learner's own per-question scores, applied rubric items, and comments on the learner exam view; it does not send anything to Canvas and cannot be undone.
- **Export approved totals** is an explicit instructor action that writes approved totals only — no comments — to the selected existing Canvas assignment. Export rechecks eligibility first and records partial/uncertain outcomes; it never silently zeroes missing work or retries ambiguous writes. Export history shows batch status, per-student outcomes, re-export badges, and changed-score markers; instructors can reconcile uncertain outcomes or retry failed items.
- If approved totals change after an export — typically because a regrade request was resolved — the review page offers **Re-export changed scores only**, which writes just the students whose approved total differs from Canvas.
- **Regrade requests** lists student disputes filed from the released exam view. Instructors can resolve any request; a TA can resolve only items they last saved or graded. Resolutions can uphold, deny, or adjust the grade through the normal grading path with a fresh revision check, and a denied request can be disputed again.

![Grading matrix](images/grading-matrix.png)

TAs can grade, review, and release learner grades, but cannot approve review or export.

![Review totals page](images/review-totals.png)
