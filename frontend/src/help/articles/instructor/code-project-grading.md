---
title: Project grading, review, and export
description: The grading matrix, manual criterion scoring and annotations, release, regrade requests, and LMS export.
category: Code projects
order: 23
---

## The grading matrix

The **Grading** tab shows a roster matrix with the same submission-state/grading-state filters and 50-row pagination used by exam and quiz matrices: rows are students, automated-test columns show current-version outcomes, and manual-criterion columns show grading progress. Select a student or automated-test cell to inspect and grade the student's whole project.

Publishing a new test/rubric version can trigger regrading of existing attempts with progress tracking.

## Manual grading and annotations

Select a manual-entry cell in the matrix for a focused one-student-at-a-time grading form with previous/next navigation. Manual scores use revision checks, and missing work is never converted to zero. Instructors and TAs can also annotate source ranges in the whole-project read-only viewer.

## Review, release, and export

The **Review & export** tab shows completion counts, total/automated/manual distributions, per-test and per-criterion statistics, and a total-score histogram whose bucket ranges and counts are rendered as text rows (the bars are decorative). Total distributions include only complete selected work. Each test or criterion shows its graded/applicable denominator, and its distribution appears once that item is graded for every learner with a selected attempt, even when other items remain ungraded. It is also where staff release results, resolve regrade requests, re-evaluate selected attempts when tests change, approve the current grading revision, and export or re-export approved totals. On a disconnected course, the LMS destination warning, export/re-export actions, batch history, and export-eligibility column are omitted while review, release, approval, re-evaluation, and regrade-request workflows remain available.

- **Release grades to learners** publishes grades course-wide so students see outcomes, automated totals, and released feedback. The action requires inline confirmation and follows the course grade-release policy (all staff by default). Release also closes learner submissions even if time or attempts would otherwise remain. Release is permanent and idempotent.
- **Regrade requests** on the review page lists learner disputes. Criterion disputes are upheld or denied directly, or adjusted by re-saving the manual score with a revision check; test disputes can be denied directly or trigger a forced whole-attempt re-execution under the current version, resolving automatically once the new run lands. New requests are accepted only within the regrade-request window set in the project's settings (inheriting the course default unless overridden).
- **Export grades to LMS** writes approved grade totals after inline confirmation. Expanded batches can filter to failed, uncertain, or changed rows, and student names link back to the selected submission for reconciliation. If approved totals change after an export, the review offers a targeted re-export action that writes only the students whose totals differ from the LMS, also after confirmation.
- Review approval remains instructor-only. Course policies control TA LMS export, grade release, and extension management. For regrade requests, instructors can resolve any item, while TAs resolve criterion items they last graded and automated-test disputes by re-running or denying them as ineligible.

See [Code projects for staff](code-projects-staff.md) for the overall project workflow.
