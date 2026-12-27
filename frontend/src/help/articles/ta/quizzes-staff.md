---
title: Quizzes as a TA
description: What TAs can do on quizzes — authoring, grading, learner release, and regrade limits — and the policy-controlled export.
category: Quizzes
order: 10
---

Quizzes are timed assessments linked to course assignments, with auto-grading plus staff review. TAs have the same configuration rights as instructors on this domain — you can create and edit quizzes, author the whole question tree, and manage the publish lifecycle.

## Creating and settings

On the course **Quizzes** tab, **New quiz** links an unmapped assignment. You can set open/due overrides and an optional per-attempt time limit, choose pagination/shuffling behavior, publish or unpublish the quiz, and write the student-facing Markdown description. **Preview as student** shows the learner view.

You can use **Duplicate / import** to copy a quiz's settings and question tree into a new draft in this course when its source belongs to a course where you are an instructor. Courses where you are only a TA do not appear as sources, and no copy source is available if you have no instructor role anywhere, but package import remains available. Attempts, responses, grades, releases, and history never carry over. When the target is an LTI-linked or disconnected course you instruct, the target picker also offers **+ New CornMark assignment…**; otherwise choose an existing unmapped assignment.

When LMS assignment metadata changes, review prompts on the quizzes page let you adopt the LMS value, keep an override, or dismiss the prompt.

## Questions

The **Outline** page authors groups and leaf questions in all eight types: short answer, essay, numeric, file upload, multiple choice, ordering, matching, and true/false. Leaves carry expected-answer configuration where the type supports one, points, Markdown bodies, and private images. Publishing requires the leaf total to match the assignment maximum; the tree locks while published and permanently once attempts exist. See [Quiz questions and the outline](quiz-questions.md).

## Attempts and submissions

Learners get one autosaving attempt per quiz; timed attempts auto-submit at their deadline. **Submissions** lists every attempt with per-question responses, including file uploads, and shows timing information read-only. Staff can search visible learner names, filter submission state, and page large courses 50 attempts at a time.

Staff authorized by the course extension-management policy can create a **quiz extension** on the course **Extensions** tab with extra timed-attempt minutes and/or a later due date. Extra minutes extend that learner's timed deadline (possibly past the due date); increasing the total after submission re-opens the attempt, and the clock starts when they reopen it with the extension minutes only. Reducing or removing the grant never re-opens an attempt; removing the whole grant during an active re-opened window closes it again as submitted. TAs can always view extensions; they can manage them only when the course allows all staff (not the default). See [Quiz attempts and submissions](quiz-submissions.md).

## Grading

The Grading page is a per-question matrix using the same submission-state/grading-state filters and 50-row pagination as exam and project matrices. Per-question answer groups let you apply one score/comment/exclusion to students who gave the same answer, while each member keeps an individual grade underneath.

Per attempt and question, staff set manual scores, comments, and exclusions through revision-checked editors. Auto-gradable types score themselves on save; essay and file-upload questions — and any manual override — stay staff-graded. Under **anonymous grading**, staff surfaces show random identifiers instead of learner names.

![Quiz grading matrix](images/quiz-grading.png)

## Review, release, and export

**Review & export** is where you inspect review outcomes, release grades, and handle regrade requests — see [Quiz grading, review, and export](quiz-grading.md#review-release-and-export). Its readiness panel summarizes active roster scope, submitted and fully graded attempts, manual-grading work, in-progress attempts, learners without attempts, and open regrade requests before permanent release or export; counts link to the filtered grading, submissions, or regrade surface.

- **Release grades to learners** — available to TAs when the course grade-release policy allows all staff (the default); it permanently shows learners their per-question scores, comments, and released answer keys. Release also closes quiz starts, answer edits, and submissions.
- **Regrade requests** — instructors can resolve any dispute; as a TA you can resolve only items where you saved the latest grade.
- **Responses CSV and export history** — you can download the responses CSV and inspect export batches.

## What you can't do

- **Trigger, reconcile, or retry LMS export when restricted** — these mutations follow the course grade-export policy: all staff by default, instructor-only if the instructor restricts them.
- **Resolve regrade requests outside your scope** — instructors resolve any dispute.
- Manage course membership, exam templates, post-grading identity corrections, or review approval for exams (unchanged TA limits).

See [Quizzes for students](quizzes-learner.md) for the learner side.
