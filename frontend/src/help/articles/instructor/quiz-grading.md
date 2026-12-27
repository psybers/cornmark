---
title: Quiz grading, review, and export
description: The per-question grading matrix, answer groups, learner release, regrade requests, and LMS export.
category: Quizzes
order: 13
---

## Grading

**Grading** is a per-question matrix showing grading progress across attempts. Like the other grading matrices, it has visible-student search, predictable A–Z/Z–A sorting, separate submission-state and grading-state filters, and pages large rosters 50 submissions at a time.

Per attempt and question, staff set a manual score, comment, or exclusion through a revision-checked editor. Auto-gradable types (short answer, numeric, choice, ordering, matching, T/F) are scored automatically on save; essay and file-upload questions — and any manual override — stay staff-graded. Under **anonymous grading**, staff surfaces show random identifiers instead of learner names.

![Quiz grading matrix](images/quiz-grading.png)

## Answer groups

Selecting a question opens its **answer groups**: students with identical answers are grouped so you can apply a shared score/comment/exclusion to the whole group or to selected members — each member keeps an individual grade underneath.

## Review, release, and export

**Review & export** holds three controls:

- **Release grades** (controlled by the course grade-release policy, all staff by default) permanently publishes each learner's per-question scores, comments, and configured answer keys for auto-gradable questions. Until release, learners see no scores or keys anywhere. Release also closes quiz starts, answer edits, and submissions, leaving any unfinished attempt read-only. Release is permanent and idempotent.
- **Regrade requests** lists learner disputes filed after release; instructors can resolve any request as upheld, adjusted, or denied — an adjusted resolution re-saves the grade through the normal path. TAs can resolve only items where they saved the latest grade. New requests are accepted only within the regrade-request window set in the quiz's settings (inheriting the course default unless overridden).
- **LMS export** follows the course grade-export policy (all staff by default): it writes each released, fully-graded learner total to the linked LMS assignment, with batch history, per-student outcomes, a needs-action filter for failed/uncertain/changed rows, direct grading-row links, and reconcile/retry for partial or uncertain results. Export requires grades to be released first. **Download responses CSV** is available to all course staff.

On a disconnected course, the review page omits LMS export actions and batch history; grade release, regrade requests, and the responses CSV download remain available.

![Quiz review and export](images/quiz-review.png)

See [Quizzes for staff](quizzes-staff.md) for the overall quiz workflow.
