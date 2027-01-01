---
title: Assignments for staff
description: The assignment workflow — creating and configuring, outlines and templates, submissions, grading, and export.
category: Assignments
order: 10
---

Assignments are take-home work where students upload a **PDF** — a problem set, lab report, or scanned worksheet — instead of an in-person exam or a code submission. Behind the scenes, each one is attached to one coursework record; on LMS-linked courses it normally comes from the LMS, while LTI-linked and disconnected courses can also create coursework inline via **+ New coursework…**. Coursework already used by an exam, code project, or another assignment can't be linked again.

A section nav under the course tabs — **Settings**, **Outline**, **Template** for fixed-length assignments, **Submissions**, **Grading**, and **Review & export** — stays visible on every page of the assignment. A filled green check marks completed workflow steps, a blue circle with a white right arrow the current one, and an unfilled blue circle with a blue right arrow a step that is open but not current. **Submissions** shows the blue arrow once outline setup is complete and no learner work exists, then the green check after the first learner submission. **Grading** stays locked until the outline is set up and learner work exists, then remains current until every gradable submission is complete. **Review & export** opens after at least one grade is saved; while grading is partial it shows the available arrow rather than becoming current.

## Creating and configuring

On the course **Assignments** tab, **New assignment** (or the **Assignment** card on unmapped coursework's setup page) attaches to an existing coursework record — or creates new coursework when that option is offered. You can:

- Set optional **open/due overrides** — leave blank to inherit the LMS availability dates.
- Enable **group submissions** with a maximum group size: a group submits one shared PDF and every member receives the group grade.
- Write a Markdown **description** shown to students.
- Choose a **submission length** — variable (the default) or fixed — which cannot change later.

The **Duplicate / import** button copies an assignment's configuration, outline, rubrics, and — for fixed-length assignments — template chain into a new draft on unmapped coursework. Any course where you are an instructor or TA can be the target, but the source list is limited to courses where you are an instructor; if you have no instructor role in any course, no copy source is available, but the dialog still offers import from a CornMark package file. Submissions, groups, grades, and history are never copied. When the target is an LTI-linked or disconnected course you instruct, the target picker also offers **+ New coursework…**; otherwise choose existing unmapped coursework.

New assignments start as **draft** — hidden from students until you **Publish assignment** on the settings page. Publishing uses the same inline confirmation pattern as quizzes and code projects (the outline has its own publish flow); **Unpublish** returns it to draft but is blocked — and the button hidden — once any learner submission exists. The effective open/due window still controls when uploads are accepted after publishing.

The assignment page shows the effective window. Settings can be edited any time; **Delete assignment** is only available while the assignment has no submission work, and removes its outline, groups, and submissions.

![Assignments list](images/pdf-assignments.png)

## Outline and template

Every assignment has a nested question **outline** down to leaf questions, each with points and a rubric; publishing requires the leaf total to match the coursework maximum. **Fixed-length** assignments also need a blank template PDF with marked answer regions before students can upload. See [Assignment templates and outlines](pdf-template-outline.md).

## Submissions

Students upload a single PDF per attempt and can resubmit until the deadline or grade release — the newest attempt is graded automatically. The **Submissions** page tracks every learner or group, manages submission groups, and honors assignment extensions. For variable-length assignments, students also pick which PDF pages answer each question. See [Assignment submissions and page selections](pdf-submissions.md).

## Grading, review, and export

Grading works through the same pipeline as exams — see [Grading, review, and export](grading-review-export.md#grading-matrix-and-workspace):

- **Grading** opens the submission matrix and workspace: PDF on the left, question picker/rubric/comments on the right, autosaving results.
- **Review & export** shows review totals and statistics and records instructor **review approval** bound to the current results revision.
- **Export grades to LMS** is an explicit action by staff authorized under the course grade-export policy that writes approved totals — including group fan-out, so one graded group result exports to every member — to the selected coursework after inline confirmation, with the same partial/uncertain-outcome recording as exams.
- **Release grades to learners** (controlled by the course grade-release policy, all staff by default) permanently opens the assignment's grades course-wide and closes learner uploads/page-selection edits: learners see their own per-question scores, selected rubric items, adjustments, and comments on the assignment page. Release is idempotent and cannot be undone, and is independent of LMS export — a released-but-unexported assignment still shows under the learner's released section. Fixed-length assignments also show learners their own cropped answer image beside each question's feedback.
- **Regrade requests** appear on the **Review & export** page once grades are released. Any current group member may file a dispute on a leaf question; requests pin the attempt at filing and can be re-disputed after resolution. Resolve each as **upheld**, **adjusted** (re-save the result), or **denied** with a student-visible note — resolutions flow through the same transactional grading save as exams and never block review approval or export. A TA may resolve only items they last graded; instructors resolve anything. New requests are accepted only within the regrade-request window set in the assignment's settings (inheriting the course default unless overridden).
- Identity is the roster enrollment (or group) behind the upload — there is no packet matching step.

Review approval and submission exclusions are instructor-only. Course policies control TA LMS export and grade release; TAs grade, view review totals, and resolve regrade requests on items they last graded.

See [Assignments for students](pdf-assignments-learner.md) for the learner side.
