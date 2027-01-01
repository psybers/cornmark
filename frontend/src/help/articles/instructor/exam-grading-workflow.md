---
title: The exam grading workflow
description: End-to-end pipeline from outline and template to learner release and LMS export.
category: Exam grading
order: 10
---

Grading an uploaded exam in CornMark follows the exam's section links: **Settings**, **Outline**, **Exam template**, **Scan batches**, **Verify matches**, **Grading**, and **Review & export**. The Exams tab lists coursework with exam grading setup or results, including LMS-imported submissions; instructors and TAs use **New exam** to choose unmapped existing coursework and continue to setup. Instructors may alternatively create new coursework inline on LTI-linked and disconnected courses. Later steps unlock as earlier requirements are met: a filled green check marks completed steps, a blue circle with a white right arrow marks the current step, an unfilled blue circle with a blue right arrow marks a step that is already open but not current, and unavailable steps stay disabled with a lock until their prerequisite output exists (the same gating the Exams tab stepper shows). Grading remains current until every gradable submission is complete. Review & export opens after the first grade; while grading is partial it uses the available arrow rather than becoming current.

Each exam row also summarizes actionable work in text: scan batches awaiting processing or failed, unverified packet matches, eligible submissions fully graded, missing or stale review approval, and export outcomes that need retry, reconciliation, or re-export. The row's **Next:** link goes to the earliest stage requiring attention; the exam name still opens the furthest available workflow stage.

The **Duplicate / import** button copies an existing exam's outline (questions, points, and rubrics) and its exam template — every version's current layout, marked regions, and applicable-question sets — onto unmapped coursework as an unpublished draft. Any course where you are an instructor or TA can be the target, but the source list is limited to courses where you are an instructor; if you have no instructor role in any course, no copy source is available, but the dialog still offers import from a CornMark package file. Scan batches, packet matches, grades, and history are never copied; the target course's roster must already be synced, and the copy still needs publication and its own scan uploads. When the target is an LTI-linked or disconnected course you instruct, the target picker also offers **+ New coursework…**; otherwise choose existing unmapped coursework.

## Settings

The **Settings** tab configures coursework-level exam settings, including the regrade-request window, and allows staff to delete an unused exam configuration after any scan batches have been removed. Availability still comes from the coursework itself. Linked coursework points remain LMS-managed; for unlinked coursework, staff who can edit grading setup can change the maximum points here before grading begins.

## 1. Outline

Build the exam's nested question structure down to **leaf questions**, each with a point value. Only leaf questions score. Each leaf has a rubric panel for additive, deductive, or manual scoring, rubric items/groups, point values, descriptions, and ordering.

The leaf total must match the coursework maximum before **Publish grading setup** is allowed. Once published, the outline is locked; after grading begins, instructors can still add rubric items and edit titles, descriptions, and ordering, but points, grouping, deletion, and outline changes stay locked.

## 2. Exam template

Upload the blank exam PDF and configure the physical layout used to split scans and frame answer regions: page versions, name/ID regions, version markers, applicable questions, and crop alignment. See [Exam templates and outlines](exam-template-outline.md).

## 3. Scan batches

Upload scanned exam PDFs and split them into packets using the template's page count. CornMark preserves batch/page provenance, supports multiple template versions, and tracks queued/processing/failed batches. LMS-imported submissions skip this scan pipeline entirely.

## 4. Verify matches

OCR suggests which roster student each packet belongs to — it never confirms identity. Instructors and TAs verify every match, can override suggestions, resolve unmatched packets, and correct packet page order or batch version before packets exist. Only **confirmed** packets are gradable; unconfirmed candidates are ignored and don't block review or export.

## 5. Grading

Open submissions from the grading matrix and grade leaf-by-leaf in the workspace. For written answers, the answer-groups page can group similar responses so one grade applies to a finalized group while preserving per-member overrides. Every saved result is graded on save; graded zero, missing, and excluded are distinct states. See [Grading, review, and export](grading-review-export.md#grading-matrix-and-workspace).

![Grading workspace](images/grading-workspace.png)

## 6. Review & export

**Review & export** summarizes the current results revision. An instructor approves that exact revision before LMS export; any later score or identity change invalidates the approval, and unresolved match issues block it.

Separately, policy-authorized staff can **release grades to learners**, permanently opening the course-wide released exam view. Active matched work and acknowledged-version state determine whether a learner sees their own per-question scores, rubric selections, and comments; see [Review, release, and export](grading-review-export.md) for the precise visibility rules. Learners can then dispute a released grade per question; disputes appear under **Regrade requests** for staff to resolve — upheld, denied, or adjusted.

## 7. Export

On explicit action by staff authorized under the course grade-export policy, approved totals are written to the selected existing coursework through **Export grades to LMS** and its inline confirmation. Partial or uncertain outcomes are recorded, never silently retried. If approved totals change after an export (for example, a resolved regrade request), the review page offers a targeted re-export action that writes just the diverged students after confirmation.

Deeper dives: [Exam templates and outlines](exam-template-outline.md), [Scan batches and matching](scan-batches-matching.md).
