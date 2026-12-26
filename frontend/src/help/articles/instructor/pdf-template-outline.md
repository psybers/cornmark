---
title: Assignment templates and outlines
description: Fixed-length template PDFs with marked answer regions, and the outline/rubric question structure.
category: Assignments
order: 11
---

## Fixed-length templates

When creating the assignment you choose a **submission length**, which cannot change later:

- **Variable length** (the default) — students upload any PDF and pick the pages for each question themselves.
- **Fixed length** — you supply a blank **template PDF** and students submit copies of exactly that layout.

For a fixed-length assignment, open the **Template** tab (also linked from the settings page's **Fixed-length template** section) and upload the blank template PDF, then drag to mark **where each leaf question's answer appears** — the same region-marking interaction as [exam templates](exam-template-outline.md), but without name/ID regions or exam versions. Dragging is never the only method: the **Add region** button creates a focused default-sized region for the selected question, and every region is keyboard-operable (arrow keys move, Shift + arrow keys resize, Delete or Backspace removes, Escape deselects). Every save creates a new immutable revision; you can also upload a replacement PDF (which starts a fresh revision chain). Regions are also editable as numbers: the list below the viewer exposes each region's question association and page with labelled inputs for page number, x, y, width, and height in normalized page fractions (0–1 from the top-left), plus the page size in points and the revision rotation; invalid entries are rejected in place without losing what you typed. Students see a download link for the blank template and their uploads are **rejected unless the page count and every page size match the template exactly** — page selections do not apply, since the template already fixes each answer's location. Until a template is configured, student uploads are rejected.

Because every answer has a known region, fixed-length assignments support **answer grouping** in the grading matrix, exactly like scanned exams — see [Grading, review, and export](grading-review-export.md#grading-matrix-and-workspace). After grades are released, learners also see their own answer-region crop beside each question's rubric outcome and score. Variable-length assignments have neither feature.

Template upload and region marking are instructor-only; TAs can read the resulting fixed layout while grading.

## Outline and rubric

Assignments reuse the exam outline and rubric machinery: build a nested question tree down to **leaf questions**, each with points and a rubric (additive, deductive, or manual scoring). Only leaf questions score. Publishing requires the leaf total to match the assignment maximum, and setup locks once grading begins — the same rules as [exam outlines](exam-template-outline.md). Unlinked assignment maximums can be corrected in settings before grading begins. Outline and rubric editing is instructor-only by default; you can delegate it to all staff in the course or assignment grading-setup editing policy (see the [staff permissions matrix](staff-permissions.md)). TAs can always read the published structure for grading.

See [Assignments for staff](pdf-assignments-staff.md) for the overall assignment workflow.
