---
title: Assignments for staff
description: Creating assignments, outlines and rubrics, groups, submissions, page selections, grading, and export.
category: Assignments
order: 10
---

Assignments are take-home work where students upload a **PDF** — a problem set, lab report, or scanned worksheet — instead of an in-person exam or a code submission. Behind the scenes, each one is attached to one course assignment record; on LMS-linked courses it normally comes from the LMS, while LTI-linked and disconnected courses can also create a CornMark assignment inline via **+ New CornMark assignment…**. An assignment already used by an exam, code project, or another direct-upload assignment can't be linked again.

## Creating and configuring

On the course **Assignments** tab, **New assignment** (or the **Assignment** card on an unmapped assignment's setup page) attaches to an existing course assignment record — or creates a new CornMark assignment when that option is offered. You can:

- Set optional **open/due overrides** — leave blank to inherit the LMS availability dates.
- Enable **group submissions** with a maximum group size: a group submits one shared PDF and every member receives the group grade.
- Write a Markdown **description** shown to students.

New assignments start as **draft** — hidden from students until you **Publish assignment** on the settings page. Publishing uses the same inline confirmation pattern as quizzes and code projects (the outline has its own publish flow); **Unpublish** returns it to draft but is blocked — and the button hidden — once any learner submission exists. The effective open/due window still controls when uploads are accepted after publishing.

The assignment page shows the effective window. A section nav under the course tabs — **Settings**, **Outline**, **Template** for fixed-length assignments, **Submissions**, **Grading**, and **Review & export** — stays visible on every page of the assignment, and (when groups are on) a **Groups** panel where staff create/edit groups and add missing students. Settings can be edited any time; **Delete assignment** is only available while the assignment has no submission work, and removes its outline, groups, and submissions.

![Assignments list](images/pdf-assignments.png)

## Fixed-length assignments

When creating the assignment you choose a **submission length**, which cannot change later:

- **Variable length** (the default) — students upload any PDF and pick the pages for each question themselves.
- **Fixed length** — you supply a blank **template PDF** and students submit copies of exactly that layout.

For a fixed-length assignment, open the **Template** tab (also linked from the settings page's **Fixed-length template** section) and upload the blank template PDF, then drag to mark **where each leaf question's answer appears** — the same region-marking interaction as [exam templates](exam-template-outline.md), but without name/ID regions or exam versions. Every save creates a new immutable revision; you can also upload a replacement PDF (which starts a fresh revision chain). Students see a download link for the blank template and their uploads are **rejected unless the page count and every page size match the template exactly** — page selections do not apply, since the template already fixes each answer's location. Until a template is configured, student uploads are rejected.

Because every answer has a known region, fixed-length assignments support **answer grouping** in the grading matrix, exactly like scanned exams — see [Grading, review, and export](grading-review-export.md#grading-matrix-and-workspace). After grades are released, learners also see their own answer-region crop beside each question's rubric outcome and score. Variable-length assignments have neither feature.

## Outline and rubric

Assignments reuse the exam outline and rubric machinery: build a nested question tree down to **leaf questions**, each with points and a rubric (additive, deductive, or manual scoring). Only leaf questions score. Publishing requires the leaf total to match the LMS assignment maximum, and setup locks once grading begins — the same rules as [exam outlines](exam-template-outline.md). Outline and rubric editing is instructor-only; TAs can read the published structure for grading.

## Submissions

Students upload a single PDF per attempt and can **resubmit as often as they like** until the deadline or grade release, whichever comes first — the newest attempt is the one that gets graded, and every attempt is kept in the history. The **Submissions** page lists every subject (individual learners and shared groups) with its state, attempt count, and last attempt; open one to see each attempt's files and page selections. When group submissions are enabled, the page also includes the **Groups** editor for creating groups, replacing member rosters, deleting groups that have no submission work, and adding students who are not in a group yet.

- The newest attempt becomes active automatically — there is no acknowledgment step.
- Grading is allowed after the due date; unsubmitted subjects appear as **missing** and excluded work is distinct from graded zero.
- To give a student (or a whole submission group) more time, create an **assignment extension** on the course **Extensions** tab — it sets a later absolute deadline for that scope only; the upload window, page selections, and learner view all honor it.
- **Excluding or reinstating a submission** (with a required reason) is instructor-only.

![Assignment submissions](images/pdf-submissions.png)

## Question page selections

After uploading, students pick which PDF pages belong to each leaf question — a per-attempt, per-question page selection shown as thumbnails. Selections are editable until the effective due time or grade release on the active attempt and freeze on superseded attempts. Staff can view and override any selection (changes are audited); an empty selection means the whole document. Selections are navigation metadata only — they never affect scoring, review totals, or export.

## Grading, review, and export

Grading works through the same pipeline as exams — see [Grading, review, and export](grading-review-export.md#grading-matrix-and-workspace):

- **Grading** opens the submission matrix and workspace: PDF on the left, question picker/rubric/comments on the right, autosaving results.
- **Review & export** shows review totals and statistics and records instructor **review approval** bound to the current results revision.
- **Export grades to LMS** is an explicit instructor action that writes approved totals — including group fan-out, so one graded group result exports to every member — to the selected LMS assignment after inline confirmation, with the same partial/uncertain-outcome recording as exams.
- **Release grades to learners** (any course member, instructor or TA) permanently opens the assignment's grades course-wide and closes learner uploads/page-selection edits: learners see their own per-question scores, selected rubric items, adjustments, and comments on the assignment page. Release is idempotent and cannot be undone, and is independent of LMS export — a released-but-unexported assignment still shows under the learner's released section.
- **Regrade requests** appear on the **Review & export** page once grades are released. Any current group member may file a dispute on a leaf question; requests pin the attempt at filing and can be re-disputed after resolution. Resolve each as **upheld**, **adjusted** (re-save the result), or **denied** with a student-visible note — resolutions flow through the same transactional grading save as exams and never block review approval or export. A TA may resolve only items they last graded; instructors resolve anything. New requests are accepted only within the regrade-request window set in the assignment's settings (inheriting the course default unless overridden).
- Identity is the roster enrollment (or group) behind the upload — there is no packet matching step.

Review approval, LMS export, and submission exclusions are instructor-only; TAs grade, view review totals, release grades, and resolve regrade requests on items they last graded.
