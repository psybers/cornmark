---
title: Quizzes as a TA
description: What TAs can do on quizzes — authoring, grading, learner release, and regrade limits — and the instructor-only export.
category: Quizzes
order: 10
---

Quizzes are timed assessments linked to LMS assignments, with auto-grading plus staff review. The M5 broadening gives TAs the same configuration rights as instructors on this domain — you can create and edit quizzes, author the whole question tree, and manage the publish lifecycle.

## What you can do

- **Create and configure quizzes** on the course **Quizzes** tab — link an existing LMS assignment, set open/due overrides and an optional per-attempt time limit, and write the student-facing description. **Preview as student** shows the learner view.
- **Author questions** on the Outline page: groups and leaf questions in all eight types (short answer, essay, numeric, file upload, multiple choice, ordering, matching, true/false), expected-answer configuration, points, Markdown bodies, and private images. File-upload questions can restrict accepted file types to a subset of the supported set via removable chips — learners only see and can upload those types. Publishing requires the leaf total to match the LMS maximum; the tree locks while published and permanently once attempts exist.
- **Review attempts** on Submissions — every learner's responses, including file uploads. On timed quizzes you can also **grant extra time** per attempt: it extends that learner's deadline (possibly past the due date) and re-opens a submitted attempt — the clock starts when they reopen it, with the granted minutes only. Enter a negative number to **revoke** minutes; revoking the whole grant on a re-opened attempt closes it again.
- **Grade** on the Grading page: the matrix uses the same submission-state/grading-state filters and 50-row pagination as exam and project matrices. Per-question answer groups let you apply one score/comment/exclusion to students who gave the same answer, and per-attempt manual scores, comments, and exclusions use revision-checked saves. Auto-gradable types score themselves on save; essay and file-upload questions are always manual.
- **Release grades to learners** — a course-staff action that permanently shows learners their per-question scores and comments.
- **Download the responses CSV** and inspect export batches.

![Quiz grading matrix](images/quiz-grading.png)

## What you can't do

- **Trigger, reconcile, or retry LMS export** — starting an export batch is instructor-only (you can still view batch history).
- **Resolve regrade requests outside your scope** — instructors resolve any dispute; as a TA you can resolve only items where you saved the latest grade.
- Manage course membership, exam templates, post-grading identity corrections, or review approval for exams (unchanged TA limits).

See [Quizzes for students](quizzes-learner.md) for the learner side.
