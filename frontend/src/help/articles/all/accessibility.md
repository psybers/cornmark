---
title: Accessibility and screen readers
description: How CornMark exposes document content, and alternative workflows for handwritten scans.
category: Getting started
order: 30
---

## Reading PDF content

CornMark displays scanned exams and PDF submissions in a built-in viewer.

- **Born-digital PDFs** (exported from Word, LaTeX, or a text editor) carry embedded text. The viewer exposes that text to screen readers, and you can select and copy it. How meaningful the reading order is depends on how the PDF was made: properly tagged PDFs expose real structure, while untagged ones fall back to raw content order, which can be jumbled.
- **Every viewer has an "Open PDF" link** in its toolbar. This opens the document in your browser's or device's own PDF viewer in a new tab, which may offer a more accessible reading experience than the in-app viewer — for example tagged reading order, headings, reflow, and access to links and form fields the in-app viewer does not surface.

## Scanned and handwritten work

Most exams graded in CornMark are handwritten paper submissions scanned to PDF. Scans are images: they contain no embedded text, and handwriting cannot reliably be converted to text by software. CornMark does not claim these images are accessible.

Learner exam/submission views and the staff grading workspace and submission review pages offer a **text transcript** disclosure: a per-page plain-text alternative built from the PDF's embedded text layer when one exists, and from best-effort OCR otherwise. OCR of handwriting is approximate at best — wording and reading order can be wrong — so every OCR'd page is labelled as such, and the transcript is a mitigation, not a faithful reproduction. On courses using anonymous grading, staff transcripts withhold pages whose template page carries the marked name/ID regions, because the recognized text would expose the student's handwritten identity.

If you use a screen reader, the practical alternatives are:

- **Learners:** ask your instructor for your graded PDF and use the download link to open it in a viewer you control. If you need your feedback in another format, contact your instructor — they can export or transcribe comments and scores.
- **Instructors and TAs supporting screen-reader users:** the grading notes and scores you enter in CornMark are text and are accessible; the student's handwritten original is not. Plan an alternative channel — for example reading the work with the student, or having a grader transcribe needed passages — the same way you would for paper grading outside CornMark.

## What is exposed programmatically

Template regions are never drag-only: the exam and fixed-length template editors list every region with its type, question association, page, and editable numeric x/y/width/height inputs in normalized page coordinates, so precise region geometry is fully operable without a pointer. The revision's page size in points and rotation are shown as text.

When a question has a marked answer region, screen-reader users are told which page the region is on and where it sits on the page, as text, instead of relying on the dashed visual outline. The current page, zoom level, and pan position are all keyboard-operable: focus the viewer and use the arrow keys (Shift for larger steps), Page Up/Page Down, Home to reset, and +/− to zoom. The same instructions are available to sighted users in the viewer itself: a visible hint sits at the viewer's bottom-right corner, and the adjacent **Keyboard help** button opens a panel listing the complete keyboard controls. The directional pad at the bottom-left corner pans the page one step per click, so panning never requires a drag gesture.

## Control target sizes

Interactive controls are at least 24×24 CSS pixels, including the compact buttons in dense grading tables and toolbars. Small visual affordances that must stay compact on the page canvas — template and option-region resize handles and the overlay remove buttons — have an invisible enlarged hit area meeting the same minimum, and every region also exposes numeric geometry inputs, so operating them never depends on precise pointing. Destructive confirmations are visually separated from neighboring actions.

## Narrow screens, zoom, and text spacing

Core grading and project-review controls reflow on narrow screens and at high browser zoom: toolbars and metadata wrap, manual project criteria stack into one column, form controls such as drop-downs shrink to fit instead of widening the page, and floating annotation controls shrink to their source pane. Dialogs stay within the viewport and remain dismissible. A few intrinsically two-dimensional artifacts — especially source code, PDF pages, and dense matrices — may scroll within their own viewing region rather than forcing the whole page sideways.

## Authoring guidance for instructors

If you create fixed-template exams or fixed-length assignments yourself, you control how accessible the source document is:

1. Export tagged PDFs. In Word use *Save as PDF* with "Document structure tags" enabled; in LaTeX use a current kernel with tagging support.
2. Check the reading order with a screen reader or Acrobat's accessibility checker before uploading.
3. Do not scan a printed template if you can upload the born-digital original — scans lose all text structure.

## Scrolling clipped panels and tables

Wide tables (such as the grading matrix, roster, and review summaries) and bounded output panels (test output, source snapshots, log text) can clip their content when the viewport is narrow or the content is large. Whenever such a region actually clips content, it enters the tab order automatically: press Tab to focus it — the focused region shows the same sky focus ring as other controls — then scroll with the arrow keys, Page Up/Page Down, or Home/End. Regions whose content already fits do not add extra tab stops. Each focusable region carries a spoken label (for example "Grading matrix table" or "Standard output") so screen-reader users know what they are scrolling.

## Keyboard shortcuts

Every interactive control in CornMark is keyboard-operable, and most views document their shortcuts in a help dialog. Press **?** or open the shortcuts help in the grading workspace for the full list.

Single-character shortcuts — such as `z`, `,`, `.`, `?`, the rubric digits `1`–`9`, and `j`/`k` annotation navigation — can be turned off entirely in **Settings → Keyboard shortcuts**. Turning them off prevents accidental activation while navigating ordinary controls or using voice input; every action remains available through visible on-page controls. Arrow keys, Page Up/Page Down, Escape, and modifier shortcuts such as Ctrl/⌘+S are unaffected because they are not single-character keys, and the PDF viewer's `+`/`−` zoom keys are unaffected because they only act while the viewer itself is focused. The shortcuts help dialog always reflects your current setting: turned-off keys are marked as inactive there. Shortcuts never fire while you are typing in a field, while a dialog is open, or while focus is on a control that uses the same key itself.
