---
title: Code projects for staff
description: The code project workflow — creating and settings, tests, submissions, grading, release, and export.
category: Code projects
order: 20
---

Code projects are programming assignments with automated tests, linked to a course assignment — students submit code, a sandboxed harness runs it, and staff review automated and manual results. Each project links to one assignment; an assignment already used by an exam, direct-upload assignment, quiz, or another code project can't be linked again.

The project page shows section tabs for **Settings**, **Tests**, **Submissions**, **Grading**, and **Review & export** that stay visible under the course tabs on every project page.

## Creating and settings

Instructors and TAs create code projects linked to a course assignment. On LMS-linked courses the assignment normally comes from the LMS; on LTI-linked or disconnected courses the create form also offers **+ New CornMark assignment…** to create the assignment inline. Choose an enabled language — Python, Java, Kotlin, C, C++, JavaScript, TypeScript, Haskell, Racket, Prolog (SWI-Prolog), Go, Swift, or Rust (fixed at creation) — set open/due dates, attempt limit, cooldown, required packages where the language supports dependencies, a Markdown description, and optional group submissions with a maximum size. Where the language supports dependencies, **Allow students to add dependencies** controls whether learners can specify extra packages — when off, the submission form hides the field and any packages listed in an upload's manifest are rejected, so only the required packages are installed. The projects list shows draft/published state, configured-vs-LMS points, attempt settings, and submission progress.

Publishing creates an immutable project-version snapshot and automatically regrades retained attempts; manual scores carry forward for unchanged criteria. Publish and unpublish controls live on the **Settings** tab, matching quizzes and direct-upload assignments; the **Tests** tab focuses on test/criteria authoring and points readiness. Unpublishing keeps version history, and deletion is only available while the project has no retained submission history.

The **Duplicate / import** button copies an existing project's settings — schedule, limits, packages, description, group rules, language, tests, and manual criteria — into a new draft project on an assignment you choose. Any course where you are an instructor or TA can be the target, but the source list is limited to courses where you are an instructor; if you have no instructor role in any course, no copy source is available, but the dialog still offers import from a CornMark package file. Submissions, grades, and version history are never copied; points may need rebalancing before the copy can publish. When the target is an LTI-linked or disconnected course you instruct, the target picker also offers **+ New CornMark assignment…**; otherwise choose an existing unmapped assignment.

![Code projects list](images/code-projects.png)

## Tests and criteria

The **Tests** tab authors automated tests — unit-test source, CLI cases, and function cases — plus manual rubric criteria, with per-language dependency support. Hidden tests are never exposed to students. The combined total must match the assignment maximum before publishing. See [Project tests and criteria](code-project-tests.md).

## Submissions

The **Submissions** tab tracks upload processing, attempt state, and staff submissions on behalf of students, with student/group search, triage filters, and 50-row pagination for large courses; group submissions share attempts, limits, and the exported grade, and staff authorized by the course extension-management policy can grant extra attempts or later due dates through course extensions. See [Project submissions and groups](code-project-submissions.md).

## Grading

The **Grading** tab is a roster matrix of automated-test outcomes and manual-criterion progress, with a focused one-student-at-a-time form for manual entries and source-range annotations in the read-only viewer. See [Project grading, review, and export](code-project-grading.md).

## Review, release, and export

The **Review & export** tab shows score distributions and per-test statistics, and is where staff release results (permanent and course-wide), resolve regrade requests, re-evaluate attempts after test changes, approve revisions, and export approved totals to the LMS. See [Project grading, review, and export](code-project-grading.md#review-release-and-export).

Review approval remains instructor-only. Course policies control TA LMS export, grade release, and extension management. For regrade requests, instructors can resolve any item, while TAs resolve criterion items they last graded and automated-test disputes by re-running or denying them as ineligible.

See [Code projects for students](code-projects-learner.md) for the student side.
