---
title: Grading and review
description: The grading workspace, answer groups, learner grade release, and TA regrade-request limits.
category: Exam grading
order: 13
---

## Grading matrix and workspace

Open a submission from the grading matrix to grade leaf-by-leaf. The matrix can filter by submission state (submitted, missing, excluded, import-failed, pending replacement, and so on) and grading result, and its cells distinguish graded, draft, ungraded, and not-applicable answers.

In the workspace:

- **Left pane:** the PDF, one page at a time, with zoom/pan/rotate and saved views per question.
- **Right pane:** question picker, rubric items, manual score/adjustment, comments, and per-leaf status.
- **Keyboard:** arrows move between submissions, `PageUp`/`PageDown` turn pages, `,`/`.` switch questions, `1`–`9` toggle rubric items, `z` jumps to the next ungraded submission, `?` shows shortcuts.

Results autosave after a short debounce; every persisted result is graded on save — graded zero, missing, and excluded are distinct.

## Answer groups

For uploaded exams, run the per-question similar-answer analysis to propose groups of comparable answers. Answers can be grouped, ungrouped, blank, unreadable, unsupported, or failed; staff can merge, split, move, label, create, finalize, and delete groups with revision-checked conflict handling. The grading workspace presents **finalized** groups as one answer unit, and each member keeps an editable result for overrides.

If groups are still unfinalized, the page warns before opening the grading workspace because grading may not reflect the latest grouping.

## Review totals and learner release

**Review totals** summarizes eligible submissions, complete/incomplete/missing/excluded counts, per-question statistics, and a downloadable CSV. Statistics cover only fully graded eligible submissions — missing and incomplete work is never counted as zero. You can view review totals, but approving a revision and exporting to Canvas are instructor-only.

- **Release grades to learners** is available to course staff (instructors and TAs). It exposes each learner's own per-question scores, applied rubric items, and comments on the learner exam view; it does not send anything to Canvas and cannot be undone.
- **Regrade requests** lists student disputes filed from the released exam view. As a TA you can resolve requests for items you last saved — uphold, deny, or adjust through the normal grading path with a fresh revision check. Instructors can resolve any request, and a denied request can be disputed again.

![Grading matrix](images/grading-matrix.png)

![Review totals page](images/review-totals.png)
