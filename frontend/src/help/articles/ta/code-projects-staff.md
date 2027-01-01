---
title: Grading code projects as a TA
description: What TAs can do on code projects — setup, grading, release, and regrade requests — and the instructor-only steps.
category: Code projects
order: 20
---

## Creating and settings

Staff — instructors and TAs — can create and edit code projects: language, schedule, attempt settings, required packages, group submissions, and whether students may add their own dependencies. The **Duplicate / import** button clones a project's settings and tests into a new draft on a chosen assignment in any course where you are staff, but the source list is limited to courses where you are an instructor. You can therefore copy into a course you TA from another course you instruct; if you have no instructor role anywhere, no copy source is available, but package import remains available. Submissions and history are never copied. When the target is an LTI-linked or disconnected course you instruct, the target picker also offers **+ New coursework…**; otherwise choose existing unmapped coursework.

Publishing creates an immutable snapshot and automatically regrades retained attempts; manual scores carry forward for unchanged criteria. Publish and unpublish controls live on the **Settings** tab.

## Tests and criteria

The **Tests** tab authors automated tests and manual criteria. Tests support unit-test source, CLI cases, and function cases depending on the language; each has points, visibility, timeout, and student-output controls. Hidden tests and their details are never exposed to students — before or after release; the server enforces this on every endpoint.

Manual rubric criteria are configured separately. The combined test + criteria total must match the coursework maximum before publishing. See [Project tests and criteria](code-project-tests.md).

## Submissions

The **Submissions** tab tracks upload processing, attempt state, groups, and staff submissions on behalf of students, with student/group search, triage filters, and 50-row pagination for large courses. Submissions run through a sandboxed harness; per-test automated results honor visibility rules. Some infrastructure or dependency failures do not count against attempt limits. Open an attempt to inspect source files, test outcomes, released output, manual scores, comments, and annotations.

When group submissions are enabled, students can form groups up to the configured size. Group members share submissions, attempt limits, cooldowns, and the exported grade. You can create or edit groups from the project's **Submissions** tab, including adding a student who is not in a group yet. The course **Extensions** tab controls extra attempts and later due dates. TAs can always view extensions; they can create, edit, or delete them only when the course extension-management policy allows all staff (not the default). See [Project submissions and groups](code-project-submissions.md).

## Grading

The **Grading** matrix uses the same submission-state/grading-state filters and 50-row pagination as exam and quiz matrices. It has one row per student and columns for automated tests and manual entries. Select a student or test cell to open the whole project; select a manual-entry cell to grade that entry one student at a time with previous/next navigation.

Grade attempts with manual criterion scores and comments, and annotate source ranges in a read-only viewer. Manual saves use revision checks; missing work is never converted to zero. Publishing a new test/rubric version can trigger regrading of existing attempts with progress tracking.

## Review, release, and export

The **Review & export** tab shows completion counts, distributions, per-test and per-criterion statistics, and a total-score histogram whose bucket ranges and counts are rendered as text rows (the bars are decorative). Item statistics show their graded/applicable denominator and appear once that item is graded for every learner with a selected attempt, even when other items remain ungraded. It is also where staff release results, resolve regrade requests, and re-evaluate selected attempts when tests change — see [Project grading, review, and export](code-project-grading.md#review-release-and-export).

**Release grades to learners** publishes grades course-wide so students see outcomes, automated totals, and released feedback. The action requires inline confirmation. Release is permanent, idempotent, and available to TAs when the course grade-release policy allows all staff (the default).

Regrade requests appear after release:

- **Criterion disputes** — uphold or deny directly, or adjust by re-saving the manual score with a revision check.
- **Test disputes** — deny as ineligible, or trigger a forced whole-attempt re-execution under the current version; the request resolves automatically once the new run lands.

Instructors can resolve any regrade request; TAs resolve the items described above within their grading scope.

## What you can't do

- Approve project review totals — always instructor-only. LMS export and grade release are controlled separately by course policy.
- Create, edit, or delete extensions unless the course extension-management policy allows all staff.
- Manage course membership or settings.

See [Coursework for students](code-projects-learner.md) for the student side.
