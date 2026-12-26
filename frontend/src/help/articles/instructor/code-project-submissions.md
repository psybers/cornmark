---
title: Project submissions and groups
description: Upload intake and attempt state, inspecting attempts, submission groups, and project extensions.
category: Code projects
order: 22
---

## Submissions

The **Submissions** tab tracks upload processing, attempt state, groups, and staff submissions on behalf of students. The attempts table identifies the attempt currently selected for grading, whether automated results are still pending, whether a selected attempt needs manual grading, and the automated/manual/combined totals when those components are complete. Missing automated runs or manual scores are never treated as zero. Staff-submitted attempts, staff-retried attempts that do not consume a student attempt, late-penalty waivers, and group membership are shown on the row. Use the student/group search plus processing-state and grading-state filters to triage selected attempts, failed or pending processing, automated regrades, selected attempts that need manual grading, fully graded work, or non-gradable attempts; filtering never deletes or conflates retained attempt history. Large histories are paged 50 attempts at a time.

Upload intake stores a canonical archive: wrapper folders are normalized and language-specific disposable noise (OS metadata, caches, virtual environments, dependency directories, and build artifacts) is omitted. Submissions run through a sandboxed harness; per-test automated results honor visibility rules. Some infrastructure or dependency failures do not count against attempt limits.

![Project submissions](images/code-project-submissions.png)

## Inspecting an attempt

Open an attempt to inspect source files in the read-only viewer, per-test outcomes, released output, manual scores, comments, and source-range annotations. Staff can also submit on behalf of students from the **Submissions** tab when needed.

Create an annotation either by selecting source text or by opening **Add annotation by exact range** and entering 1-based start/end line and character numbers; the end character is included. Annotation drafts and exact-range input belong to the file where they were started: changing files cancels an open draft or edit and clears pending exact-range input, with a status message while focus remains on the file control. The source viewer is keyboard-focusable and scrollable, annotated ranges expose their details on keyboard focus as well as hover, overlapping annotations are included together, tooltip content remains available across source scrolling and can itself be hovered, Escape dismisses it, and each annotation card has explicit show-in-source, edit, and delete buttons.

## Groups and extensions

When **Group submissions** is enabled, students can form groups up to the configured size. Group members share submissions, attempt limits, cooldowns, and the exported grade; staff can also create or edit groups from the project's **Submissions** tab — including a **Not in a group** list that adds a missing student to an existing group in one step. Membership changes invalidate review approval and exports.

The course **Extensions** tab lets instructors grant accommodations on one assignment: extra attempts and/or a later absolute due date on a code project, a later due date on a direct-upload assignment, and extra timed-attempt minutes and/or a later due date on a quiz. Extra attempts add to the project limit, and due overrides can only move the deadline later. Assignment and quiz extensions target a single student (or an assignment submission group, which applies to the whole group); quiz extensions are enrollment-only. If that student is in a project group, the extension applies to the whole group; otherwise it applies to that student's individual scope. TAs can always view extensions; course settings control whether they can also create, edit, or delete them (instructor-only by default).

See [Code projects for staff](code-projects-staff.md) for the overall project workflow.
