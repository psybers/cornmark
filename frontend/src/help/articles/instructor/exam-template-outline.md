---
title: Exam templates and outlines
description: Blank template PDFs, versioned layouts, name/ID regions, and question structure.
category: Exam grading
order: 11
---

## Exam templates

An **exam template** describes the physical layout of your blank exam so CornMark can split scanned packets and frame answer regions:

- Upload the blank template PDF first, then add a template version. Version creation can reuse the same pages reordered (regions auto-map), copy regions onto a new PDF by page, copy regions onto a new PDF via a declared page permutation, or mark a new PDF from scratch.
- Mark the **name/ID regions** used for student matching, the **version-marker** region, and which questions are applicable to that version.
- Set a version label and expected marker texts when an exam has multiple versions; preview alignment/crops before saving.

Each layout save creates an immutable template revision; corrections produce a new revision rather than editing history. Version labels, expected marker texts, and applicable-question sets can be updated separately, and inapplicable questions appear as N/A in grading totals.

Regions can be marked by dragging on the page image, but dragging is never the only method: the **Add region** button creates a default-sized region of the currently selected kind (and question, for question regions) that is immediately focused and editable. Every region is fully keyboard-operable — Tab to a region, then use **arrow keys to move** it, **Shift + arrow keys to resize** it, **Delete or Backspace to remove** it, and **Escape to deselect** it — and every region is also fully editable as numbers: the region list below the page viewer exposes each region's type, question association, and page, with labelled inputs for **page number, x, y, width, and height**. Coordinates are normalized fractions of the page (0–1, measured from the top-left corner), the page size in points and the revision rotation are shown above the viewer, and invalid input is rejected in place with an explanation — nothing you typed is lost. Width and height below the minimum region size round up to it. Numeric and keyboard edits participate in the same immutable-revision save as drag edits.

![Exam template page](images/exam-template.png)

## Outlines

The **outline** is the exam's logical structure:

- Nest questions into groups; only **leaf** questions carry points and get graded.
- Publication requires a valid leaf structure and a correct points total.
- Setup locks after grading begins — plan the outline and rubric before the first grade is saved. The one exception: rubric items can still be added, and titles/descriptions/order edited, so a forgotten rubric line can be fixed mid-grading.

![Outline editor](images/exam-outline.png)

See [The exam grading workflow](exam-grading-workflow.md) for where these fit in the pipeline.
