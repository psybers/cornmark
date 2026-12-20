---
title: Assignments as a TA
description: What TAs can do on assignments — configuration, groups, grading, and learner release — and the instructor-only steps.
category: Assignments
order: 10
---

Assignments let students upload a PDF for staff grading — the take-home counterpart to scanned exams and code projects. Unlike exams, there is no scan ingestion or packet matching: submissions arrive directly from learners, and the newest attempt is graded automatically.

## Creating and configuring

TAs have the same assignment configuration rights as instructors on this domain. On the course **Assignments** tab, you can create and edit assignments — link an existing course assignment, set open/due overrides, enable group submissions, and write the student-facing description.

New assignments start as drafts hidden from students. You can publish and unpublish them, although unpublish is blocked once submissions exist. You can delete an assignment while it has no submission work.

## Fixed-length assignments

Fixed-length assignments use an instructor-supplied blank template PDF with marked answer regions. Students must upload PDFs whose page count and page sizes match the template exactly; fixed-length assignments do not use learner page selections and can use answer grouping like scanned exams.

Uploading or replacing the template PDF and marking question regions is instructor-only. TAs can read the resulting fixed layout while grading.

## Outline and rubric

Assignments reuse the exam outline and rubric machinery: a nested question tree down to leaf questions, each with points and a rubric. Publishing requires the leaf total to match the assignment maximum, and setup locks once grading begins.

Outline and rubric editing is instructor-only. TAs can read the published structure for grading.

## Submissions

Students upload a single PDF per attempt and can resubmit until the deadline or grade release. The newest attempt becomes active automatically, and every attempt remains in history. The **Submissions** page lists every individual learner or shared group with its state, attempt count, and last attempt.

When group submissions are enabled, you can manage groups from this page — create groups, replace member rosters, delete groups with no submission work, and add students who are not in a group yet. Unsubmitted subjects appear as missing after the due date, and excluded work is distinct from graded zero.

![Assignment submissions](images/pdf-submissions.png)

## Question page selections

For variable-length assignments, students pick which PDF pages belong to each leaf question. You can view and override those selections; staff overrides are audited. Selections are navigation metadata only — they never affect scoring, review totals, or export. Fixed-length assignments do not use them because the template fixes each answer's location.

## Grading, review, and export

You can grade through the same matrix and workspace as exams — see [Grading and review](grading-review-export.md#grading-matrix-and-workspace). Results autosave with revision checks, and missing work is never silently converted to zero.

On **Review & export** you can view review totals and statistics, download CSVs, release grades to learners, and resolve regrade requests on items you last graded. Release is permanent and course-wide; learners then see their scores and can file regrade requests. Fixed-length assignments also show learners their own cropped answer image beside each question's feedback.

## What you can't do

- **Edit the outline or rubric** — question structure and rubric configuration are instructor-only.
- **Manage fixed-length templates** — uploading or replacing the template PDF and marking question regions is instructor-only.
- **Approve review totals or export to the LMS** — both are instructor-only.
- **Exclude or reinstate submissions** — eligibility changes require an instructor.

See [Assignments for students](pdf-assignments-learner.md) for the learner side.
