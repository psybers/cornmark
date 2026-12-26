---
title: Staff permissions matrix
description: Exactly what instructors and TAs can each do, which boundaries are fixed, and which ones instructors can delegate or restrict in course settings.
category: Getting started
order: 2
---

CornMark courses have two staff roles: **instructor** and **TA**. Some boundaries between them are fixed by the product, but several are **configurable per course** — instructors choose whether the action is open to all staff or restricted to instructors, so the default behavior and the possible behavior differ.

## How to read the matrix

| Marker | Meaning |
| --- | --- |
| Yes | Always allowed for that role — a fixed rule, not configurable. |
| No | Never allowed for that role — a fixed rule, not configurable. |
| On | Allowed **by default**; an instructor can restrict it to instructors only in course settings. |
| Off | Not allowed **by default**; an instructor can delegate it to all staff in course settings. |

Only instructors can change these settings — including when a setting is already open to all staff, so TAs can never widen or narrow a permission boundary themselves. The current values are visible to all course staff. The settings live in the **Permissions** tab of the course's **Settings** page; grading-setup editing also has a per-assignment override in each assignment's settings that inherits the course default until changed.

Instructors can always do everything listed below, so the matrix focuses on what TAs can do.

## The configurable settings

| Course setting | Default | What it controls |
| --- | --- | --- |
| Grading setup editing | Off | Editing exam/PDF-assignment outlines and rubrics, copying rubrics, and publishing grading setup. Has a per-assignment override. |
| Grade release | On | Releasing grades and feedback course-wide. |
| LMS grade export | On | Starting exports to the LMS, re-exporting, retrying, and reconciling uncertain outcomes. |
| Extension management | Off | Creating, editing, and deleting extensions — later due dates, extra timed-attempt minutes on quizzes, or extra attempts on code projects. |
| Learner roster updates | On | Editing or deleting student roster rows, marking roster changes reviewed, and manually adding students. |

## Course administration and roster

| Capability | Instructor | TA |
| --- | --- | --- |
| Add, change roles, or remove instructors and TAs | Yes | No |
| Manually add instructors or TAs from the roster | Yes | No |
| Change course settings, including every permission setting | Yes | No |
| Manage the join invite — code, approval mode, rotation | Yes | No |
| Decide student join requests — approve, reject, revoke | Yes | Yes |
| Add observers, edit observer student selections, or revoke manual observer access | Yes | No |
| Manually add students to the roster | Yes | On |
| Edit or delete student roster rows | Yes | On |
| Mark roster changes reviewed after a sync | Yes | On |
| View the roster, job history, and export batch history | Yes | Yes |

Adding staff stays instructor-only even when learner roster updates are open to all staff, because staff rows create login-backed course membership. Observer management is likewise always instructor-only: observer grants reveal student coursework and are never delegated by the learner-roster policy.

## Exam scanning pipeline

| Capability | Instructor | TA |
| --- | --- | --- |
| Create an exam by uploading the initial blank template | Yes | Yes |
| Edit the assignment-level regrade-request window | Yes | Yes |
| Delete an unused exam configuration | Yes | Yes |
| Upload or delete scan batches; reorder pages; run OCR | Yes | Yes |
| Confirm, unconfirm, override, and bulk-confirm packet matches | Yes | Yes |
| Replace templates or manage versions/revisions after setup | Yes | No |
| Mark or change name/ID/answer regions after initial setup | Yes | No |
| Correct a packet's student identity after grading | Yes | No |

The split is deliberate: TAs run the high-volume operational pipeline, but once the structure is set, only instructors change what the template means or move scores between students.

## Grading, review, and export

| Capability | Instructor | TA |
| --- | --- | --- |
| Grade confirmed submissions | Yes | Yes |
| View review totals, statistics, and export previews | Yes | Yes |
| Download review and gradebook-import CSV files | Yes | Yes |
| Run answer grouping and use group grading | Yes | Yes |
| Exclude or include submissions (eligibility) | Yes | No |
| Release grades and feedback course-wide | Yes | On |
| Approve the review state for export | Yes | No |
| Export grades to the LMS; retry or reconcile exports | Yes | On |

Review approval stays instructor-only even where export is open to all staff: the instructor vouches for the exact approved state, and the export actions only ever send that approved state to the LMS. Downloading a gradebook-import CSV is not export — it is a read-only file, so it stays open to every course member.

## Grading setup and assessment authoring

| Capability | Instructor | TA |
| --- | --- | --- |
| Edit exam/PDF-assignment outlines | Yes | Off |
| Edit or copy rubrics | Yes | Off |
| Publish or unpublish grading setup | Yes | Off |
| Manage PDF-assignment fixed templates | Yes | No |
| Create and configure PDF assignments, projects, quizzes | Yes | Yes |
| Author project tests/criteria and quiz questions | Yes | Yes |
| Publish projects and quizzes | Yes | Yes |
| Edit an unlinked assignment's max points | Yes | Projects/quizzes: Yes; exams/PDF assignments: Off |

The grading-setup setting covers the shared outline/rubric pipeline used by scanned exams and direct-upload PDF assignments. It can be overridden per assignment — a course can keep setup instructor-only in general while delegating one assignment's setup to TAs, or vice versa. Quiz questions and code-project tests are separate: those domains are always shared with TAs and are not affected by the setting. Unlinked max-point editing follows the same boundary: shared for quizzes and code projects, but controlled by this grading-setup setting for scanned exams and direct-upload PDF assignments. Edits are pre-work setup corrections; quiz/project learner attempts or exam/PDF grading lock the maximum.

## Extensions and regrade requests

| Capability | Instructor | TA |
| --- | --- | --- |
| Create, edit, or delete extensions — later deadlines, quiz extra time, or project extra attempts | Yes | Off |
| Resolve any regrade request | Yes | No |
| Resolve a regrade request on work they graded themselves | Yes | Yes |
| Re-run automated tests to resolve a test dispute | Yes | Yes |

Regrade resolution is deliberately asymmetric and not configurable: a TA can only resolve items they personally graded most recently, so grading decisions stay accountable to the person who made them. Anything else escalates to an instructor.

## Duplicating assessments

The two rows are the two sides of one copy operation, and the roles are read per course — the role you hold in the target course governs the first row, the role you hold in the source course governs the second.

| Capability | Instructor | TA |
| --- | --- | --- |
| Duplicate into a course (target side) | Yes | Yes |
| Copy out of a course (source side) | Yes | No |

Duplication covers exams, PDF assignments, quizzes, and code projects, and it only ever copies inactive draft configuration — never submissions, grades, scan state, or history. Combining the two sides: a TA can copy an assessment from a course they instruct elsewhere into a course where they TA, but cannot copy material out of a course where they are only a TA. A user who is a TA in every course and an instructor in none therefore has no lawful source and cannot duplicate at all, although the same dialog still offers import from a previously exported package file.

Portable package export/import has a related but distinct split:

| Capability | Instructor | TA |
| --- | --- | --- |
| Export assessment packages from a course | Yes | No |
| Inspect/import packages into a target course | Yes | Yes |
| Apply exported course teaching defaults during import | Yes | No |
| Create a new CornMark-native target assignment during import | Yes | No |

Package export and import live on the course overview, which can export or import a selected subset of a mixed multi-assessment package — select just one assessment to export or import it alone. Imported assessments are unpublished drafts and never include student, roster, submission, attempt, grade, review, extension, credential, or history data.

## LMS connections and sync

| Capability | Instructor | TA |
| --- | --- | --- |
| Connect, reconnect, or own an LMS connection | Yes | No |
| Manually sync course metadata or the roster from the LMS | Yes | No |
| Manage background jobs through the generic job endpoints | Yes | No |
| View job status started by others | Yes | Yes |

LMS connections belong to an instructor-owner, and triggering syncs is instructor work. TAs see the results — synced rosters, assignments, and job status — but cannot start or manage the sync machinery itself.

## Creating your own courses

These boundaries are per-course. A TA in one course can still create their own CornMark-native course — where they become its instructor with full control — and any staff member may be an instructor in one course while assisting as a TA in another. Permissions always follow the role held in the specific course being used.
