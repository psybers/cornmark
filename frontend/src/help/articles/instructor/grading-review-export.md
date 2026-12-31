---
title: Grading, review, and export
description: The grading workspace, answer groups, review approval, learner release, and LMS export.
category: Exam grading
order: 13
---

## Grading matrix and workspace

This pipeline also grades **assignments** — same matrix, workspace, review results, learner grade release/regrade requests, and LMS export, minus packet matching. See [Assignments for staff](pdf-assignments-staff.md).

Open a submission from the grading matrix to grade leaf-by-leaf. The matrix can filter by submission state (submitted, missing, excluded, import-failed, pending replacement, and so on) and grading result, and its cells distinguish graded, draft, ungraded, and not-applicable answers. The student column stays visible while wide matrices scroll horizontally. **Student search** looks across all matrix pages using only the visible student, group, or anonymous label; **Sort names by** chooses first-last or last-first ordering and table display, clicking the **Student** column header toggles A–Z/Z–A within that ordering with an arrow showing the current direction, and **Jump to question** scrolls directly to a question column without scanning sideways. Instructors can acknowledge pending replacement attempts and reinstate excluded submissions from the matrix.

In the workspace:

- **Left pane:** the PDF, one page at a time, with zoom/pan/rotate and saved views per question. Beneath the viewer, **Text transcript of the PDF** opens a plain-text alternative to the PDF pages — the embedded text layer for born-digital pages, best-effort OCR otherwise. OCR of handwriting is approximate and its reading order is unreliable, so it is labelled as such; extraction takes a moment the first time and the transcript appears when ready. Under anonymous grading, pages whose template page carries the marked name/ID regions are withheld from the transcript because the recognized text would reveal the student's handwritten identity — the transcript says so honestly instead of showing a gap.
- **Right pane:** question picker, rubric items, manual score/adjustment, comments, and per-leaf status.
- **Keyboard:** arrows move between submissions, `PageUp`/`PageDown` turn pages, `,`/`.` switch questions, `1`–`9` toggle rubric items, `z` jumps to the next ungraded submission, `?` shows shortcuts. The single-character shortcuts (`,`, `.`, `1`–`9`, `z`, `?`) can be turned off in Settings → Keyboard shortcuts; the arrow/page keys and the visible buttons always work.

Results autosave after a short debounce; every persisted result is graded on save — graded zero, missing, and excluded are distinct. The adjustment field is a signed point value: positive values add points and negative values subtract them after rubric or manual scoring. Inline text beside the field states the question's negative/over-maximum bounds. Choosing a recent comment appends it on a new line instead of replacing text already in the comment box.

## Multi-grader work

Several staff can grade the same assignment at once:

- The matrix's **Next ungraded →** button searches the whole assignment, regardless of the rows currently shown by search or filters. That button and each question column's explicit **Next ungraded** button first return unfinished work actively claimed by you — even if another grader also claimed it — then the first unfinished cell without another grader’s active claim. In the workspace, `z` or the **Next ungraded** button preserves forward movement through the current question and can resume your unfinished claimed work when the cyclic scan wraps. While you have a question open, CornMark holds a five-minute soft claim that is renewed automatically. Next-ungraded skips ungraded cells currently claimed only by other graders and reports when only claimed ungraded work remains. Claims are advisory coordination only — they never lock direct grading, and revision conflicts still protect simultaneous saves. Matrix question columns show “… currently grading” for unexpired claims as of the last matrix load while applicable ungraded answers remain, so staff can see who recently opened work in that question before choosing manual work. Once every applicable answer for a question is graded, its claims are released and the markers clear instead of waiting for the lease to expire.
- Each saved result shows who graded it last. If a teammate saves the same result while you have unsaved edits, a conflict panel compares your edits field-by-field against the server version — choose **Use server version**, **Reapply my edits**, or **Keep editing**. Nothing is silently overwritten and your local edits are preserved.
- Every result keeps an append-only save history (who saved what, when) that course staff can open from the grading controls.

## Answer groups

For uploaded exams, run the per-question similar-answer analysis to propose groups of comparable answers. Instructors and TAs can start, cancel, or retry an analysis run; retrying creates a new pinned run while preserving the old one. Answers can be grouped, ungrouped, blank, unreadable, unsupported, or failed; staff can merge, split, move, label, create, finalize, and delete groups with revision-checked conflict handling. The grading workspace presents **finalized** groups as one answer unit, and each member keeps an editable result for overrides.

If groups are still unfinalized, the page warns before opening the grading workspace because grading may not reflect the latest grouping.

For **multiple-choice** questions, the answer configuration's option mark regions can be auto-detected or marked by dragging, but dragging is never the only method: **Add region** creates a focused default region, every region is keyboard-operable (arrow keys move, Shift + arrow keys resize, Delete or Backspace removes, Escape deselects), and each region in the order list exposes numeric x/y/width/height inputs in normalized fractions of the question-region image plus full-size reorder and remove buttons. Array order always maps to option order.

![Answer groups](images/answer-groups.png)

## Review, learner release, and export

**Review & export** summarizes eligible submissions, complete/incomplete/missing/excluded counts, per-question statistics, and downloadable review/gradebook-import CSV files. The student-totals table supports visible-name search, complete/incomplete filtering, four student-name ordering/display modes or total high/low sorting, and 50-row pagination. Statistics cover only fully graded eligible submissions — missing and incomplete work is never counted as zero. Course staff, including TAs, may download either CSV. The statistics, histogram, per-question breakdown, and student totals appear before the action panels so staff review the evidence first; a **Release and export readiness** checklist then restates the current counts, approval/blocker state, export destination, revision currency, and approved-total count. On a disconnected course, the checklist is release-focused and the LMS destination, export preview, export action, re-export action, and export history are omitted; grade release, review approval, regrade requests, and both CSV downloads remain available.

- **Review approval** records that an instructor reviewed the current results revision. Any later score or identity change makes it stale. Unresolved exam-match issues block approval; each blocker names the relevant batch or packet, links directly to its scan-batch detail or filtered Verify Matches view, and states the next step staff should take.
- **Release grades to learners** is a separate, permanent course-wide action controlled by the course grade-release policy (all staff by default); it does not send anything to the LMS and cannot be undone. For scanned exams, only learners with active matched work can open the grade view. Where an active acknowledged version exists, currently graded per-question scores, rubric selections, and comments are visible; a replacement awaiting staff acknowledgement can leave the view ungraded until acknowledged. Learners with missing or excluded work, or no active matched work, receive no grade view. For assignments, approved learners can open the published assignment's released grade page even without eligible submitted work. Active individual or group attempts expose currently graded per-question scores, rubric selections, and comments to the learner or group members; learners with missing or excluded work, or no active submitted work, see no attempt, score, or feedback. Incomplete visible work can be partially graded, ungraded questions remain ungraded, and nothing is zero-filled.
- **Export grades to LMS** is an explicit staff action controlled by the course grade-export policy (all staff by default) that writes approved grade totals only — no comments — to the selected existing coursework. The preview and confirmation state the current approved-total count and label active-incomplete, missing, and excluded counts as counted omissions, not an exhaustive omission breakdown. Writes are limited to approved fully graded rows; other omissions can include learners without submissions, work without an active version, excused work, and otherwise ineligible work. Export rechecks eligibility first and records partial/uncertain outcomes; it never zeroes omitted work or retries ambiguous writes. Export history shows batch status, per-student outcomes, re-export badges, and changed-grade markers. Use **Show only items needing action** inside a batch to isolate failed, uncertain, or changed rows; student names link back to the exported grading version when available. Authorized staff can reconcile uncertain outcomes or retry failed items.
- If approved totals change after an export — typically because a regrade request was resolved — the review page offers **Re-export N changed grades**, which writes just the students whose approved total differs from the LMS after confirmation.
- **Regrade requests** lists student disputes filed from the released exam view. Instructors can resolve any request; a TA can resolve only items they last saved. Resolutions can uphold, deny, or adjust the grade through the normal grading path with a fresh revision check, and any resolved request can be disputed again. New requests are accepted only within the regrade-request window — set course-wide in course settings (default 14 days after release, 0 disables) and overridable per assignment on its setup page.

![Grading matrix](images/grading-matrix.png)

TAs can grade, review, and download CSVs. Course policies control TA grade release and LMS export; TAs can never approve review or change those policies.

![Review & export page](images/review-totals.png)
