---
title: Quizzes for staff
description: Creating quizzes, authoring questions, grading attempts, releasing scores, and LMS export.
category: Quizzes
order: 10
---

Quizzes are timed, auto-graded assessments linked to a course assignment — the in-app counterpart to assignments and code projects. Each quiz links to one assignment, inherits its availability dates unless you override them, and has its own publish lifecycle. On LMS-linked courses the assignment normally comes from the LMS; on LTI-linked or disconnected courses you can also pick **+ New CornMark assignment…** in the create form to make the assignment inline. An assignment already used by an exam, code project, direct-upload assignment, or another quiz can't be linked.

## Creating and settings

On the course **Quizzes** tab, **New quiz** links an unmapped assignment and prefills the open/due window from the LMS when the assignment has one. The quiz page shows the effective window, points, and state (**draft** or **published**), plus section tabs for **Settings**, **Outline**, **Submissions**, **Grading**, and **Review & export** that stay visible under the course tabs on every quiz page. Settings let you publish or unpublish the quiz, override the open/due dates, and write a Markdown description shown to students. **Paginate by outline group** (off by default) splits the quiz into one page per top-level outline group while learners take it — ungrouped questions render on the preceding group's page (a leading run gets its own page) — with previous/next controls and a jump list; the student preview shows the same pagination. **Shuffle top-level questions** (off by default) gives each learner a stable shuffled order of top-level questions and groups while questions inside a group keep their authored order. **Time limit in minutes** (optional) auto-submits each attempt that many minutes after the learner starts — the clock never runs past the due date, so a late start gets a shorter limit, and learners see a live countdown while taking the quiz. **Preview as student** renders exactly what learners see.

When LMS assignment metadata changes (dates or points), a **LMS changes to review** prompt appears on the quizzes page: **Use LMS …** adopts the LMS value for a date override, **Keep override** retains yours, and **Dismiss** closes the prompt; a points change instead offers **Open quiz**/**Dismiss** since quiz points live on questions.

![Quizzes list](images/quizzes.png)

## Questions (the Outline page)

The question editor builds a nested tree of **groups** and **leaf questions** — only leaves carry points and types. Eight question types are supported:

- **Short answer** — accepted strings with normalization flags (strip spaces, ignore case); optionally enable regular expressions to treat each line as an anchored whole-answer pattern. Patterns are validated and resource-bounded.
- **Numeric** — expected value plus tolerance.
- **Multiple choice** — single- or multi-select options with a randomize-order option.
- **Ordering** — items sequenced into the correct order.
- **Matching** — left/right pairs.
- **True/False** — a fixed key.
- **Essay** and **File upload** — always manually graded; file answers upload through private storage. File-upload questions can restrict accepted file types to a subset of the supported set (PDF, images, CSV, text/Markdown, Office docs) via removable chips — learners only see and can upload those types.

Each leaf has a point value, Markdown body, and an expected-answer configuration where the type supports one. You can upload private images (PNG/JPEG/GIF/WebP) and insert them into question text. The header shows the **leaf total vs. LMS maximum** — publishing is blocked until they match. Once published, the question tree is read-only until you **Unpublish** from the **Settings** tab; after the first learner attempt, unpublish and delete are permanently blocked (attempts are retained academic records).

![Quiz question editor](images/quiz-rubric.png)

## Taking the quiz (what learners do)

Learners get one attempt per quiz. They start it from their coursework list inside the open window; answers **autosave** as they work and the server freezes them at the deadline — the due time, or the per-attempt time limit for timed quizzes (which also auto-submits the attempt). They submit explicitly to finalize — after submitting, answers can't change. File-upload answers go through validated private storage. Unsubmitted attempts stay visible to staff as in-progress work.

## Submissions

**Submissions** lists every learner attempt with per-question responses (Markdown, images, ordering/matching displays, file downloads). On a quiz with a **time limit**, each attempt also shows an **Extra time** row: enter minutes and **Grant extra time** to extend that learner's deadline — grants add up, can run past the due date for that attempt, and granting to a submitted attempt re-opens it. A re-opened attempt's clock starts when the learner next opens it, and they get the granted minutes only to revise and resubmit. Enter a **negative** number and **Revoke** to take minutes back — revoking the full grant on a re-opened attempt closes it again as submitted.

To give a learner more calendar time instead, create a **quiz extension** on the course **Extensions** tab — a later absolute due date for that learner only, which also feeds the timed-attempt deadline clamp. Quiz extensions are separate from the per-attempt extra-time grants above.

## Grading

**Grading** is a per-question matrix showing grading progress across attempts. Like the other grading matrices, it has separate submission-state and grading-state filters and pages large rosters 50 submissions at a time. Selecting a question opens its **answer groups**: students with identical answers are grouped so you can apply a shared score/comment/exclusion to the whole group or to selected members — each member keeps an individual grade underneath.

- Per attempt and question, staff set a manual score, comment, or exclusion through a revision-checked editor. Auto-gradable types (short answer, numeric, choice, ordering, matching, T/F) are scored automatically on save; essay and file-upload questions — and any manual override — stay staff-graded.
- Under **anonymous grading**, staff surfaces show random identifiers instead of learner names.

![Quiz grading matrix](images/quiz-grading.png)

## Review, release, and export

**Review & export** holds three controls:

- **Release grades** (course staff — instructors and TAs) permanently publishes each learner's per-question scores, comments, and configured answer keys for auto-gradable questions. Until release, learners see no scores or keys anywhere. Release also closes quiz starts, answer edits, and submissions, leaving any unfinished attempt read-only. Release is permanent and idempotent.
- **Regrade requests** lists learner disputes filed after release; instructors can resolve any request as upheld, adjusted, or denied — an adjusted resolution re-saves the grade through the normal path. New requests are accepted only within the regrade-request window set in the quiz's settings (inheriting the course default unless overridden).
- **LMS export** is instructor-only: it writes each released, fully-graded learner total to the linked LMS assignment, with batch history, per-student outcomes, and reconcile/retry for partial or uncertain results. Export requires grades to be released first. **Download responses CSV** is available to all course staff.

![Quiz review and export](images/quiz-review.png)

See [Quizzes for students](quizzes-learner.md) for the learner side.
