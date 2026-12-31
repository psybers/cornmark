---
title: Grading and review
description: The grading workspace, answer groups, learner grade release, and TA regrade-request limits.
category: Exam grading
order: 13
---

## Grading matrix and workspace

This pipeline also grades **assignments** — same matrix, workspace, review results, learner grade release/regrade requests, and LMS export, minus packet matching. See [Assignments as a TA](pdf-assignments-staff.md).

Open a submission from the grading matrix to grade leaf-by-leaf. The matrix can filter by submission state (submitted, missing, excluded, import-failed, pending replacement, and so on) and grading result, and its cells show compact earned/maximum point values (`5/10`) for graded answers or `-/10` when no score is recorded, alongside graded, draft, ungraded, and not-applicable statuses. The student column and question headings stay visible while wide or long matrices scroll. **Student search** looks across all matrix pages using only the visible student, group, or anonymous label; the **Student** column header provides separate buttons for A–Z/Z–A direction and first-last/last-first ordering and table display, the **Status** column header sorts rows by graded completion, each question title sorts rows by that question’s awarded score ascending or descending (rows without a value remain last), and **Jump to question** scrolls directly to a question column without scanning sideways.

In the workspace:

- **Left pane:** the PDF, one page at a time, with zoom/pan/rotate and saved views per question. Beneath the viewer, **Text transcript of the PDF** opens a plain-text alternative to the PDF pages — the embedded text layer for born-digital pages, best-effort OCR otherwise. OCR of handwriting is approximate and its reading order is unreliable, so it is labelled as such; extraction takes a moment the first time and the transcript appears when ready. Under anonymous grading, pages whose template page carries the marked name/ID regions are withheld from the transcript because the recognized text would reveal the student's handwritten identity — the transcript says so honestly instead of showing a gap.
- **Right pane:** question picker, rubric items, manual score/adjustment, comments, and per-leaf status.
- **Keyboard:** arrows move between submissions, `PageUp`/`PageDown` turn pages, `,`/`.` switch questions, `1`–`9` toggle rubric items, `z` jumps to the next ungraded submission, `?` shows shortcuts. With the PDF viewer focused, `0` zooms to the current question region. The single-character shortcuts (`,`, `.`, `1`–`9`, `z`, `?`) can be turned off in Settings → Keyboard shortcuts; the arrow/page keys and the visible buttons always work.

Results autosave after a short debounce; every persisted result is graded on save — graded zero, missing, and excluded are distinct. The adjustment field is a signed point value: positive values add points and negative values subtract them after rubric or manual scoring. Inline text beside the field states the question's negative/over-maximum bounds. Choosing a recent comment appends it on a new line instead of replacing text already in the comment box.

## Multi-grader work

Several staff can grade the same assignment at once:

- The matrix's **Next ungraded →** button searches the whole assignment, regardless of the rows currently shown by search or filters. That button and each question column's explicit **Next ungraded** button first return unfinished work actively claimed by you — even if another grader also claimed it — then the first unfinished cell without another grader’s active claim. In the workspace, `z` or the **Next ungraded** button preserves forward movement through the current question and can resume your unfinished claimed work when the cyclic scan wraps. While you have a question open, CornMark holds a five-minute soft claim that is renewed automatically. Next-ungraded skips ungraded cells currently claimed only by other graders and reports when only claimed ungraded work remains. Claims are advisory coordination only — they never lock direct grading, and revision conflicts still protect simultaneous saves. The matrix shows “… currently grading” above the relevant question column for unexpired claims as of the last matrix load while applicable ungraded answers remain, so staff can see who recently opened work in each question before choosing manual work. Once every applicable answer for a question is graded, its claims are released and the markers clear instead of waiting for the lease to expire.
- Each saved result shows who graded it last. If a teammate saves the same result while you have unsaved edits, a conflict panel compares your edits field-by-field against the server version — choose **Use server version**, **Reapply my edits**, or **Keep editing**. Nothing is silently overwritten and your local edits are preserved.
- Every result keeps an append-only save history (who saved what, when) that course staff can open from the grading controls.

## Answer groups

For uploaded exams, run the per-question similar-answer analysis to propose groups of comparable answers. Instructors and TAs can start, cancel, or retry an analysis run; retrying creates a new pinned run while preserving the old one. Answers can be grouped, ungrouped, blank, unreadable, unsupported, or failed; staff can merge, split, move, label, create, finalize, and delete groups with revision-checked conflict handling. The grading workspace presents **finalized** groups as one answer unit, and each member keeps an editable result for overrides. Applying a grade to the group writes members whose grade differs or is missing; a member already carrying exactly that grade does not gain another history entry.

If groups are still unfinalized, the page warns before opening the grading workspace because grading may not reflect the latest grouping.

![Answer groups](images/answer-groups.png)

## Review, learner release, and export

**Review & export** summarizes eligible submissions, complete/incomplete/missing/excluded counts, per-question statistics, and downloadable review/gradebook-import CSV files. The student-totals table supports visible-name search, complete/incomplete filtering, student-name direction/format sorting from the **Student** column header, total high/low sorting from the **Total** column header, and 50-row pagination. Total-score statistics cover only fully graded eligible submissions — missing and incomplete work is never counted as zero. Per-question statistics appear once that question is graded for every eligible submission where it applies; the table shows each question's graded/applicable denominator and leaves partial question distributions blank. You can view review results and download either CSV. The statistical evidence and student totals appear before the action panels, followed by a **Release and export readiness** checklist with current counts, approval/blocker state, export destination, revision currency, and approved-total count. If unresolved exam-match issues appear, each blocker names the relevant batch or packet, links directly to its scan-batch detail or filtered Verify Matches view, and states the next step. Approving a revision is always instructor-only; writing grades to the LMS depends on the course grade-export policy — TAs can export when the course allows all staff, otherwise only instructors can. On a disconnected course, LMS export and its preview/history are not shown; grade release, review information, regrade requests, and both CSV downloads remain available.

- **Release grades to learners** is available to TAs when the course grade-release policy allows all staff (the default); otherwise it is instructor-only. It is a permanent course-wide action that does not send anything to the LMS. For scanned exams, only learners with active matched work can open the grade view. Where an active acknowledged version exists, currently graded per-question scores, rubric selections, and comments are visible; a replacement awaiting staff acknowledgement can leave the view ungraded until acknowledged. Learners with missing or excluded work, or no active matched work, receive no grade view. For assignments, approved learners can open the published assignment's released grade page even without eligible submitted work. Active individual or group attempts expose currently graded per-question scores, rubric selections, and comments to the learner or group members; learners with missing or excluded work, or no active submitted work, see no attempt, score, or feedback. Incomplete visible work can be partially graded, ungraded questions remain ungraded, and nothing is zero-filled.
- **Export grades to LMS**, when available to you, states its current approved-total count before confirmation. Active-incomplete, missing, and excluded counts are counted omissions, not an exhaustive omission breakdown: writes are limited to approved fully graded rows, and other omissions can include learners without submissions, work without an active version, excused work, and otherwise ineligible work. Omitted work is never zero-filled.
- **Regrade requests** lists student disputes filed from the released exam view. As a TA you can resolve requests for items you last saved — uphold, deny, or adjust through the normal grading path with a fresh revision check. Instructors can resolve any request, and any resolved request can be disputed again.

![Grading matrix](images/grading-matrix.png)

![Review & export page](images/review-totals.png)
