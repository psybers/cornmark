---
title: Grading exams as a TA
description: What TAs can do in the exam pipeline — scan ingestion, matching, grading, review, learner release, and regrade requests.
category: Exam grading
order: 10
---

As a TA you work inside the same exam pipeline instructors use — **Outline → Template → Batches → Matches → Grading → Review**. You can create an exam for an existing assignment by uploading its initial blank PDF, edit its regrade-request window, delete the configuration while it has no scan batches or learner submission work, upload scan batches, inspect and correct packet/page order, review OCR suggestions, verify or override student matches, grade, review totals, and download CSVs. Later template replacement/region/version management, post-grading identity correction, and review approval remain instructor-only. LMS export depends on the course grade-export policy. In the section navigation, a filled green check marks completed steps, a blue circle with a white right arrow marks the current step, and an unfilled blue circle with a blue right arrow marks a step that is already open but not current. Grading remains current until every gradable submission is complete. Review opens after the first grade; while grading is partial it uses the available arrow rather than becoming current. Steps whose prerequisite output does not exist yet stay disabled with a lock.

Exam rows show the same textual attention counts instructors see, including unverified matches, grading completion, approval currency, and export reconciliation. The **Next:** link is a navigation shortcut only: it never grants approval or export permission that the course policy or your role does not already allow. When approval or export is outside your permissions, the link text says which instructor or export-permitted staff step is needed instead of directing you to perform it.

## Settings

The **Settings** tab holds coursework-level exam settings, including the regrade-request window. Instructors and TAs can edit that window and delete an unused exam configuration after any scan batches have been removed; later structural/template changes remain instructor-only.

You can also use **Duplicate / import** to copy an exam into this course when the source exam belongs to another course where you are an instructor. Courses where you are only a TA do not appear as sources, and no copy source is available if you have no instructor role anywhere, but package import remains available. The copy is an unpublished draft only: scan batches, packet matches, grades, and history never carry over. When the target is an LTI-linked or disconnected course you instruct, the target picker also offers **+ New coursework…**; otherwise choose existing unmapped coursework.

## Scan batches and matching

Upload scanned exam PDFs from **Batches**. If a batch is held for a version choice, select the matching template version; before packets exist the version can be changed. You can inspect rendered batch and packet pages, correct page order, and delete a batch when CornMark permits it — deletion is refused while processing or once confirmed grading provenance exists. For a transient split failure with an unchanged scan, re-uploading the identical PDF retries that batch; a corrected replacement scan creates a new batch, so delete the original failed batch (unconfirming any confirmed packets first when required) or it continues to block review approval. OCR runs automatically after a batch splits.

On **Verify matches**, OCR only suggests identity. Confirm correct suggestions, override incorrect ones, manually resolve unmatched packets, or unconfirm a mistaken match before grading. Packet selections persist across pages and filters so you can stage work with the visible-page selection controls, review the exact staged packet/batch list, and remove mistakes before explicitly confirming anything; failed bulk items remain selected for recovery. Confirmed packets become gradable submissions; unconfirmed candidates stay out of grading, review approval, and export.

## Grading

Open submissions from the grading matrix and grade leaf-by-leaf in the workspace. For written answers, the answer-groups page can group similar responses so one grade applies to a finalized group while preserving per-member overrides. Every saved result is graded on save; graded zero, missing, and excluded are distinct states. See [Grading and review](grading-review-export.md#grading-matrix-and-workspace).

![Grading workspace](images/grading-workspace.png)

## Review and learner release

**Review & export** summarizes the current results revision — eligible submissions, per-question statistics, and downloadable review/gradebook-import CSV files. You can view it and download either CSV at any time, but only an instructor can approve a revision for export. Starting or repairing the LMS export itself depends on the course grade-export policy.

When the course grade-release policy allows all staff (the default), you can **release grades to learners**, permanently opening the course-wide released exam view. Active matched work and acknowledged-version state determine whether a learner sees their own per-question scores, rubric selections, and comments; see [Review, release, and export](grading-review-export.md) for the precise visibility rules. Release cannot be undone.

## Regrade requests

Once grades are released, learners can dispute a question. Disputes appear under **Regrade requests**: you can resolve requests for items you last saved — uphold, deny, or adjust through the normal grading path. Instructors can resolve any request.

## What you can't do

- Edit course settings or non-exam assignment structure.
- Edit the outline or rubric setup — by default; instructors can delegate grading-setup editing to all staff per course or per assignment (see the [staff permissions matrix](staff-permissions.md)).
- Replace the blank template or edit template regions/revisions/versions after creation, or perform post-grading identity corrections.
- Approve review results. LMS export and grade release are controlled by course policy.
- Manage course membership or settings.

Deeper dives: [Exam templates and outlines](exam-template-outline.md), [Scan batches and matching](scan-batches-matching.md).
