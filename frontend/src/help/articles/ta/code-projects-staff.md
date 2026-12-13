---
title: Grading code projects as a TA
description: Reviewing attempts, releasing results, and handling regrade requests — without setup or export controls.
category: Code projects
order: 20
---

## Projects and tests

Staff — instructors and TAs — can create and edit code projects (language — Python, Java, Kotlin, C, C++, JavaScript, TypeScript, Haskell, Racket, Prolog, Go, Swift, or Rust — schedule, attempt settings, group submissions, and whether students may add their own dependencies), author tests and manual criteria, and publish or unpublish versions from either the **Settings** or **Tests** tab. The **Duplicate** button clones any project's settings and tests into a new draft on a chosen assignment in any course you belong to — submissions and history are never copied. Publishing creates an immutable snapshot and automatically regrades retained attempts; manual scores carry forward for unchanged criteria. Open a project's **Submissions** tab to inspect attempts and groups, its **Grading** tab for the matrix and manual-entry workflow, and its **Review & export** tab for statistics, release, and regrade queues.

Two areas stay instructor-only: the course **Extensions** tab (extra attempts / later due dates on projects, PDF assignments, and quizzes — viewable but not editable by TAs), and review approval, LMS export, and grade re-export.

Hidden tests and their details are never exposed to students — before or after release; the server enforces this on every endpoint.

## Grading attempts

- Submissions run through a sandboxed harness; per-test automated results honor visibility rules. Some infrastructure or dependency failures do not count against attempt limits.
- The **Grading** matrix uses the same submission-state/grading-state filters and 50-row pagination as exam and quiz matrices. It has one row per student and columns for automated tests and manual entries. Select a student or test cell to open the whole project; select a manual-entry cell to grade that entry one student at a time with previous/next navigation.
- Grade attempts with manual criterion scores and comments, and annotate source ranges in a read-only viewer. Manual saves use revision checks; missing work is never converted to zero.
- **Release grades to learners** on the **Review & export** tab publishes grades course-wide so students see outcomes, automated totals, and released feedback. The action requires inline confirmation. Release is permanent, idempotent, and available to course staff including TAs.

## Regrade requests

The **Review & export** tab lists learner disputes once grades are released:

- **Criterion disputes** — uphold or deny directly, or adjust by re-saving the manual score with a revision check.
- **Test disputes** — deny as ineligible, or trigger a forced whole-attempt re-execution under the current version; the request resolves automatically once the new run lands.

Instructors can resolve any regrade request; TAs resolve the items described above within their grading scope.

## What you can't do

- Approve project review totals or export grades to the LMS.
- Create, edit, or delete extensions.
- Manage course membership or settings.

See [Coursework for students](code-projects-learner.md) for the student side.
