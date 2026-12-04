---
title: Grading code projects as a TA
description: Reviewing attempts, releasing results, and handling regrade requests — without setup or export controls.
category: Code projects
order: 20
---

## Projects and tests

Staff — instructors and TAs — can create and edit code projects (language — Python, Java, Kotlin, C, C++, JavaScript, TypeScript, Haskell, Racket, Prolog, Go, Swift, or Rust — schedule, attempt settings, group submissions, and whether students may add their own dependencies), author tests and manual criteria, and publish or unpublish versions. The **Duplicate** button clones any project's settings and tests into a new draft on a chosen assignment in any course you belong to — submissions and history are never copied. Publishing creates an immutable snapshot and automatically regrades retained attempts; manual scores carry forward for unchanged criteria. Open a project's **Submissions & review** page to see attempts, per-test automated results, and manual criteria.

Two areas stay instructor-only: the course **Extensions** tab (extra attempts / later due dates on projects, PDF assignments, and quizzes — viewable but not editable by TAs), and review approval, LMS export, and grade re-export.

Hidden tests and their details are never exposed to students — before or after release; the server enforces this on every endpoint.

## Grading attempts

- Submissions run through a sandboxed harness; per-test automated results honor visibility rules. Some infrastructure or dependency failures do not count against attempt limits.
- Grade attempts with manual criterion scores and comments, and annotate source ranges in a read-only viewer.
- **Release results to students** publishes results course-wide so students see outcomes, automated totals, and released feedback. Release is permanent, idempotent, and available to course staff including TAs.

## Regrade requests

The submissions page lists learner disputes once results are released:

- **Criterion disputes** — uphold or deny directly, or adjust by re-saving the manual score with a revision check.
- **Test disputes** — deny as ineligible, or trigger a forced whole-attempt re-execution under the current version; the request resolves automatically once the new run lands.

Instructors can resolve any regrade request; TAs resolve the items described above within their grading scope.

## What you can't do

- Approve project review totals or export grades to the LMS.
- Create, edit, or delete extensions.
- Manage course membership or settings.

See [Coursework for students](code-projects-learner.md) for the student side.
