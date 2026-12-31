---
title: Assignments as a TA
description: What TAs can do on assignments — configuration, groups, grading, and learner release — and the instructor-only steps.
category: Assignments
order: 10
---

Assignments let students upload a PDF for staff grading — the take-home counterpart to scanned exams and code projects. Unlike exams, there is no scan ingestion or packet matching: submissions arrive directly from learners, and the newest attempt is graded automatically. In the section navigation, a filled green check marks completed workflow steps, a blue circle with a white right arrow the current one, and an unfilled blue circle with a blue right arrow a step that is open but not current. **Submissions** shows the blue arrow once outline setup is complete and no learner work exists, then the green check after the first learner submission. **Grading** stays locked until the outline is set up and learner work exists, then remains current until every gradable submission is complete. **Review & export** opens after at least one grade is saved; while grading is partial it shows the available arrow rather than becoming current.

## Creating and configuring

TAs have the same assignment configuration rights as instructors on this domain. On the course **Assignments** tab, you can create and edit assignments — link an existing coursework, set open/due overrides, enable group submissions, and write the student-facing description.

New assignments start as drafts hidden from students. You can publish and unpublish them, although unpublish is blocked once submissions exist. You can delete an assignment while it has no submission work.

You can use **Duplicate / import** to copy an assignment's configuration, outline, rubrics, and fixed-length template chain into this course when the source belongs to another course where you are an instructor. Courses where you are only a TA do not appear as sources, and no copy source is available if you have no instructor role anywhere, but package import remains available. Submissions, groups, grades, and history never carry over. When the target is an LTI-linked or disconnected course you instruct, the target picker also offers **+ New coursework…**; otherwise choose existing unmapped coursework.

## Outline and template

Assignments reuse the exam outline and rubric machinery: a nested question tree down to leaf questions, each with points and a rubric. Publishing requires the leaf total to match the coursework maximum, and setup locks once grading begins. **Fixed-length** assignments use an instructor-supplied blank template PDF with marked answer regions; students must upload PDFs whose page count and page sizes match the template exactly. Fixed-length assignments do not use learner page selections and can use answer grouping like scanned exams. See [Assignment templates and outlines](pdf-template-outline.md).

Template upload and region marking are instructor-only. Outline and rubric editing is instructor-only by default, but instructors can delegate grading-setup editing to all staff per course or per assignment (see the [staff permissions matrix](staff-permissions.md)). TAs can always read the published structure and fixed layout while grading.

## Submissions

Students upload a single PDF per attempt and can resubmit until the deadline or grade release. The newest attempt becomes active automatically, and every attempt remains in history. The **Submissions** page lists every individual learner or shared group with its state, attempt count, and last attempt. Staff can search by visible student/group name, filter by subject type or submission state, and page through large tables 50 subjects at a time.

When group submissions are enabled, you can manage groups from this page — create groups, replace member rosters, delete groups with no submission work, and add students who are not in a group yet. Unsubmitted subjects appear as missing after the due date, and excluded work is distinct from graded zero.

For variable-length assignments, students pick which PDF pages belong to each leaf question. You can view and override those selections; staff overrides are audited. Selections are navigation metadata only — they never affect scoring, review totals, or export. See [Assignment submissions and page selections](pdf-submissions.md).

![Assignment submissions](images/pdf-submissions.png)

## Grading, review, and export

You can grade through the same matrix and workspace as exams — see [Grading and review](grading-review-export.md#grading-matrix-and-workspace). Results autosave with revision checks, and missing work is never silently converted to zero.

On **Review & export** you can view review totals and statistics, download CSVs, and resolve regrade requests on items you last graded. When the course grade-release policy allows all staff (the default), you can also release grades to learners. Release is permanent and course-wide; learners then see their scores and can file regrade requests. Fixed-length assignments also show learners their own cropped answer image beside each question's feedback.

## What you can't do

- **Edit the outline or rubric** — instructor-only by default, unless the course or assignment grading-setup editing policy delegates it to all staff.
- **Manage fixed-length templates** — uploading or replacing the template PDF and marking question regions is instructor-only.
- **Approve review totals** — always instructor-only. LMS export depends on the course grade-export policy.
- **Exclude or reinstate submissions** — eligibility changes require an instructor.

See [Assignments for students](pdf-assignments-learner.md) for the learner side.
