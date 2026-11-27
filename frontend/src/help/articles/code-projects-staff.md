---
title: Code projects for staff
description: Creating projects, authoring tests, grading attempts, and releasing results.
audience: staff
category: Code projects
order: 20
---

## Projects

Instructors create code projects linked to an existing Canvas assignment: availability/due dates, retry limits and cooldowns, common package requirements, and a Markdown description students see at the top of the project page. Projects move through a draft/publish lifecycle. The projects list shows submission progress — how many enrolled students have submitted at least once — with a progress bar per project.

## Tests and criteria

Versioned tests combine unit-test source with structured input/output cases — literal arguments and expected results, matcher expressions, per-test timeouts, and per-test visibility. Hidden tests and their details are never exposed to students before release; the server enforces this on every endpoint.

Manual rubric criteria are configured separately for instructor-graded aspects.

## Attempts and grading

- Submissions run through a sandboxed harness; per-test automated results honor visibility rules.
- Instructors and TAs grade attempts with manual criterion scores and comments, and annotate source ranges in a read-only viewer.
- Publishing a new test/rubric version can trigger regrading of existing attempts with progress tracking.
- **Release** publishes results course-wide (per-student or all at once) so students see outcomes, automated totals, and released feedback.
- Review approval and Canvas export remain instructor-only.

See [Code projects for students](code-projects-learner.md) for the student side.
