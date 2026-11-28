---
title: The exam grading workflow
description: End-to-end pipeline from template to Canvas export.
audience: staff
category: Exam grading
order: 10
---

Grading an uploaded exam in CornMark follows a fixed pipeline. The Exams tab lists assignments with exam grading setup or results, including Canvas-imported submissions; instructors use **New exam** to choose an unmapped Canvas assignment and continue to template setup. The assignment navigation shows each pipeline step and whether it's complete.

## 1. Edit Outline

Define the exam's question structure — nested groups down to **leaf questions**, each with a point value. Only leaf questions score. The outline must be valid and its points must total correctly before setup can be published.

## 2. Create Rubric

Configure scoring for every leaf: additive or deductive rubric items, manual scores, or adjustments. Once grading begins, published configuration is locked so results stay comparable — with one exception: rubric items can still be added and titles/descriptions/order edited, while points, grouping, and deletion stay locked.

## 3. Manage Submissions

Upload scanned exam PDFs in batches. CornMark splits each packet using the exam template's page count, preserves page provenance, and tracks batch progress. Canvas-imported submissions skip the scan pipeline entirely.

## 4. Verify Matches (uploaded exams only)

OCR suggests which roster student each packet belongs to — it never confirms identity. The instructor verifies every match, can override suggestions, and resolves unmatched packets. Only **confirmed** packets are gradable; unconfirmed candidates are ignored and don't block review or export.

## 5. Grade Submissions

Grade in the workspace question-by-question. Every saved result is graded on save; graded zero, missing, and excluded are distinct states. See [Grading, review, and export](grading-review-export.md).

## 6. Review Grades

An instructor reviews the current results revision before export. Any later score or identity change invalidates the review. Learners can dispute a released grade per question; disputes appear under **Regrade requests** on the review page for staff to resolve — upheld, denied, or adjusted.

## 7. Export

On explicit instructor action, approved totals are written to the selected existing Canvas assignment. Partial or uncertain outcomes are recorded, never silently retried. If approved totals change after an export (for example, a resolved regrade request), the review page offers a targeted **Re-export changed scores only** that writes just the diverged students.

Deeper dives: [Exam templates and outlines](exam-template-outline.md), [Scan batches and matching](scan-batches-matching.md).
