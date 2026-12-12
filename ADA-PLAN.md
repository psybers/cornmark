# CornMark accessibility remediation plan

Date: 2026-12-11  
Status: findings only — no application code changed

## Scope and standard

This audit reviewed CornMark from both staff/instructor and learner perspectives against the ADA Title II web-rule baseline of WCAG 2.1 Level AA, with selected WCAG 2.2 AA concerns noted where they are important usability risks. It combined:

- automated axe-core scans of representative authenticated staff and learner routes on the seeded demo stack;
- manual inspection of keyboard operation, focus management, screen-reader semantics, dynamic-status behavior, tables, forms, PDF/canvas rendering, drag/pointer interactions, and timeout behavior;
- source review of shared components used across multiple workflows.

Representative routes included course overview/roster/settings/extensions, exam outline/template/scan/verify/grading/review workspaces, PDF-assignment settings/outline/submissions, quiz settings/outline/preview/grading/review, code-project settings/tests/submissions/grading/review, learner coursework, learner PDF assignment, learner quiz, learner code project, learner exam review, settings, and help.

This is a remediation plan, not a legal certification. Interactive re-testing with keyboard-only operation, a screen reader, browser zoom/reflow, and assisted-readiness review is required after remediation.

## Existing accessibility strengths

Keep these behaviors while remediating:

- every page is inside a shell with a skip link, semantic header/main/footer landmarks, route-change focus movement to `main`, and page titles;
- form controls generally have text labels or accessible names;
- several workflows already use native buttons, fieldsets, `aria-current`, progressbar metadata, and `role="alert"`/`role="status"`;
- the outline drag-and-drop implementation includes `KeyboardSensor`;
- several dialogs, including the PDF viewer and grading shortcut help, already implement parts of correct modal focus management;
- learner quiz ordering questions expose explicit Move up/Move down buttons rather than drag-only ordering;
- page-selection editing has a checkbox-based keyboard-accessible variant.

## Highest-priority barriers

### A11Y-01 — PDF and scan content is not available to screen readers

**Severity:** critical  
**Affects:** staff and learners  
**Primary WCAG:** 1.1.1 Non-text Content, 1.3.1 Info and Relationships, 4.1.2 Name/Role/Value

`PdfPane` and `PdfViewerDialog` render pages through pdf.js with `renderTextLayer={false}` and `renderAnnotationLayer={false}`. The result is effectively a canvas image. A screen reader receives little or no meaningful document text, reading order, links, form structure, or annotation structure. This affects the staff grading workspace, scan/batch/template viewers, learner released-exam review, learner PDF review, and PDF preview dialogs.

Relevant code:

- `frontend/src/components/PdfPane.tsx` — pointer-driven viewer and PDF page rendering
- `frontend/src/components/PdfViewerDialog.tsx` — modal PDF rendering
- `frontend/src/components/PageSelectionThumbEditor.tsx` — page thumbnails also suppress text layers, although their controls do have labels

Required changes:

1. Do not treat the canvas bitmap as the document content. Enable an accessible text layer where PDFs contain embedded text, with correct reading order and positioning.
2. Give the viewer a clear accessible name and expose page-level text content in a screen-reader-accessible representation, not only visually.
3. Provide an accessible alternative for document content:
   - for born-digital PDFs, preserve/expose embedded text and document structure;
   - for scanned printed text, provide OCR text with page/region association and confidence/error handling;
   - for handwritten or otherwise non-OCR-able student work, provide a documented alternative workflow and do not claim the image itself is accessible.
4. Ensure question-region outlines are exposed programmatically with question title, page, and bounds, not only as dashed visual rectangles.
5. Preserve a download/open-in-native-PDF-viewer path where the source PDF itself is more accessible than the in-app canvas view, and label that path clearly.
6. Audit learner-facing fixed templates and instructor-created PDFs for tagged-PDF accessibility; add authoring guidance or validation for required templates.

Acceptance evidence:

- keyboard and screen-reader users can perceive page content, current page, question association, and feedback-bearing regions;
- automated scan no longer sees the PDF area as an unlabeled canvas-only object;
- manual NVDA/VoiceOver verification confirms meaningful reading order on representative text PDFs and scan/OCR fixtures.

---

### A11Y-02 — PDF panning is pointer-dependent and normal scrolling is overridden

**Severity:** critical for keyboard-only users  
**Affects:** staff and learners  
**Primary WCAG:** 2.1.1 Keyboard; also relevant to WCAG 2.2 SC 2.5.7 Dragging Movements

In `PdfPane`, viewport panning is implemented through pointer drag and wheel/touch gestures. The viewport is not focusable and has no keyboard panning operation. Once zoomed, keyboard-only users cannot independently reach all portions of the page. Plain wheel events are also intercepted and converted to panning, which can trap or confuse users expecting normal scroll behavior.

Relevant code: `frontend/src/components/PdfPane.tsx`, especially the pointer handlers and wheel listener around lines 386-580.

Required changes:

1. Make the PDF viewport focusable with an accessible name such as “Exam page viewer”.
2. Add keyboard panning: arrow keys for small movement, Shift+arrows or PageUp/PageDown-compatible behavior for larger movement, Home/End or documented equivalents where appropriate.
3. Ensure keyboard shortcuts do not conflict with the page navigation shortcuts already used by the grading workspace.
4. Add visible instructions near the viewer and include them in the grading shortcut help.
5. Do not unconditionally prevent normal wheel scrolling; either leave plain wheel behavior to the browser or provide a clearly scrollable region with predictable keyboard focus behavior.
6. Provide non-drag pan controls as a single-pointer alternative, not only drag/pinch gestures.
7. Announce the visible page/region position only when useful; avoid noisy continuous live-region output.

Acceptance evidence:

- a keyboard-only user can zoom and pan to every part of a multi-page PDF using documented keys;
- focus is visible inside the viewer;
- browser/page scrolling remains predictable outside intentional viewer interaction.

---

### A11Y-03 — Exam/PDF template region creation and resizing are mouse-only

**Severity:** critical for staff keyboard users  
**Affects:** instructors and TAs who configure exams/templates  
**Primary WCAG:** 2.1.1 Keyboard; also relevant to WCAG 2.2 SC 2.5.7 Dragging Movements

Template regions are created by mouse-dragging on the page image. Resize handles are non-focusable `div` elements with mouse-only handlers. The instruction text explicitly says to drag on the page and drag edges/corners. Although coordinates are displayed in a list, they are not editable, so there is no keyboard-accessible alternative for creating or precisely resizing a region.

Relevant code:

- `frontend/src/pages/ExamTemplatePage.tsx` around lines 1179-1245
- `frontend/src/pages/PdfTemplatePage.tsx` equivalent editor
- `frontend/src/components/templateRegionEditor.tsx` around lines 641-696

Required changes:

1. Add a keyboard-operable region workflow:
   - create a region from explicit page/x/y/width/height inputs; or
   - provide a focusable region overlay with arrow-key movement/resizing plus a documented creation mode.
2. Make existing regions focusable and give them meaningful names including kind/question, page, and coordinates.
3. Make resize handles keyboard-operable or replace them with numeric/keyboard resize controls.
4. Announce creation, movement, resize, deletion, and validation errors through a polite live region.
5. Keep precise coordinate editing available even when pointer manipulation exists; precision editing benefits all users.
6. Update instructions so they do not present dragging as the only method.

Acceptance evidence:

- a staff member using only a keyboard can create, move, resize, delete, and save every region type required for exam and fixed-length PDF templates.

---

### A11Y-04 — Source-code annotation workflows are mouse-dependent and parts are not focusable

**Severity:** critical/high  
**Affects:** staff grading code projects; learners reviewing feedback  
**Primary WCAG:** 2.1.1 Keyboard, 4.1.2 Name/Role/Value, 1.4.13 Content on Hover or Focus

Staff annotation creation depends on selecting source text with a mouse. Highlighted source ranges and hover tooltips are mouse-oriented. Annotation cards are clickable `<li>` elements rather than buttons or other focusable controls. The learner review has the same clickable-`<li>` problem. Staff edit/delete buttons are keyboard reachable, but activating the card to jump to the annotated source location is not.

Relevant code:

- `frontend/src/pages/CodeProjectAttemptPage.tsx` — staff source viewer/annotation creation and clickable annotation cards
- `frontend/src/components/AnnotatedSourceView.tsx` — mouse hover-only annotation tips
- `frontend/src/components/LearnerAttemptReview.tsx` around lines 190-201 — clickable non-focusable learner annotation cards

Required changes:

1. Replace clickable `<li>` behavior with a real button or link inside the card, with an accessible name such as “Show annotation on `path`, line X”.
2. Add a keyboard-accessible annotation-creation workflow:
   - line/start-line/end-line or line/column/range inputs; or
   - a focusable code viewer with documented keyboard text selection.
3. Ensure annotated ranges are focusable or otherwise operable and expose annotation presence without relying on color or hover.
4. Make hover tooltips also appear on focus, remain dismissible with Escape, and remain hoverable/persistent as required by content-on-hover rules; alternatively remove dependence on tooltips by linking every mark to its annotation card.
5. Do not use `j`/`k` navigation as the only keyboard path; use standard focusable controls and standard list/grid navigation semantics.
6. Review the floating Markdown editor’s non-modal `role="dialog"` usage and focus behavior; use appropriate popover/dialog semantics and make cancellation possible without pointer input.

Acceptance evidence:

- a keyboard-only staff user can create, edit, delete, navigate to, and understand annotations;
- a keyboard-only learner can activate every annotation and jump to its source context;
- no annotation content is available only through mouse hover.

---

### A11Y-05 — Several modal dialogs do not fully manage focus

**Severity:** high  
**Affects:** staff and learners  
**Primary WCAG:** 2.1.2 No Keyboard Trap, 2.4.3 Focus Order, 4.1.2 Name/Role/Value

Some dialogs implement focus trapping/restoration, but others do not. Examples:

- `OnBehalfSubmitDialog` handles Escape but has no initial focus movement, Tab trap, inert background, or focus restoration.
- the exam “Add exam version” dialog has `role="dialog"`/`aria-modal` but no equivalent complete focus management.
- the grading workspace unsaved-navigation dialog is not passed through the existing `useDialogFocus` helper used by other dialogs.

Relevant code:

- `frontend/src/components/OnBehalfSubmitDialog.tsx` around lines 66-105
- `frontend/src/pages/ExamTemplatePage.tsx` around lines 685-725
- `frontend/src/pages/GradingPage.tsx` around lines 1607-1665

Required changes:

1. Create one shared accessible modal-dialog implementation and use it consistently.
2. On open, move focus to the dialog container or the first meaningful control.
3. Trap Tab/Shift+Tab while the modal is open.
4. Close consistently with Escape unless the action is intentionally destructive and requires an explicit choice.
5. Return focus to the invoking control on close.
6. Make the background inert or otherwise prevent keyboard interaction behind the modal.
7. Use `aria-labelledby` pointing at the visible heading rather than only `aria-label` where practical.
8. Cover creation/edit/regrade/debug/export/confirm/PDF dialogs in one regression-test matrix.

Acceptance evidence:

- keyboard focus never escapes a modal while it is open;
- screen readers announce the dialog title/purpose on open;
- closing every dialog returns focus predictably.

---

### A11Y-06 — Single-character keyboard shortcuts cannot be disabled or remapped

**Severity:** high  
**Affects:** primarily staff grading and code-review workflows  
**Primary WCAG:** 2.1.4 Character Key Shortcuts

The grading workspace uses global single-character shortcuts such as `z`, `,`, `.`, `?`, and numeric keys `1`-`9` for rubric items. Annotation navigation also uses `j`/`k`. These are suppressed in editable fields, but they remain global when focus is on buttons, links, the document body, or other non-editable controls. WCAG requires at least one of: a way to turn the shortcut off, a way to remap it to include a modifier, or activation only when the relevant component has focus.

Relevant code:

- `frontend/src/pages/GradingPage.tsx` around lines 769-830
- `frontend/src/components/GradingControls.tsx` around lines 463-482
- `frontend/src/pages/CodeProjectAttemptPage.tsx` annotation keyboard navigation

Required changes:

1. Add a user preference to disable single-character shortcuts, or require a modifier/configurable remap.
2. Alternatively scope shortcuts to a clearly focused grading/annotation widget and expose that behavior programmatically.
3. Keep the existing shortcut-help dialog synchronized with the user’s effective configuration.
4. Ensure shortcuts never fire while focus is on any interactive control that uses the same key for its own behavior.

Acceptance evidence:

- users can turn off or remap character shortcuts;
- accidental activation does not occur while navigating ordinary controls.

## Other confirmed WCAG issues

### A11Y-07 — Text and button colors fail contrast requirements

**Severity:** high  
**Affects:** staff and learners  
**Primary WCAG:** 1.4.3 Contrast (Minimum)

Automated scans found repeated contrast failures:

- white text on `bg-sky-600` measured about 4.06:1, below 4.5:1 for normal-size text. Examples include workflow buttons/tabs on exam outline, template, scan, verify, review, and other pages.
- `text-slate-400` measured about 2.5-2.6:1 on white/light backgrounds. Examples include “Drop here for top level”, timestamps, checksum text, and list ordinals.
- `text-slate-500` on selected light-sky question chips measured about 4.46:1 for 12 px text, marginally below 4.5:1.
- regrade timestamps in the learner exam view use `text-slate-400` at 2.63:1.

Required changes:

1. Replace normal-size white-on-`sky-600` controls with a darker color such as the existing `sky-700`/darker token, or otherwise verify 4.5:1.
2. Do not use `text-slate-400` for meaningful normal-size text; reserve it for truly decorative content only.
3. Establish accessible semantic tokens for primary buttons, selected tabs/chips, secondary text, metadata, disabled text, and status text.
4. Re-run automated contrast scans across staff and learner states, including hover/selected/disabled states.
5. Do not use disabled opacity as the only indicator when the control’s state is important; pair it with text or `aria-disabled`/native disabled state.

---

### A11Y-08 — Inline links are distinguishable only by color

**Severity:** high  
**Affects:** staff and learners  
**Primary WCAG:** 1.4.1 Use of Color

Axe flagged links embedded in text that are not underlined until hover and do not have sufficient contrast distinction from surrounding text. Confirmed examples include:

- learner home “Enter its invite code”;
- quiz review “Download responses CSV”.

The same `text-sky-700 hover:underline` pattern appears elsewhere and should be treated as a design-system issue, not a two-instance fix.

Required changes:

1. Underline inline links by default or provide another non-color visual distinction.
2. Keep underline on hover/focus rather than introducing it only on hover.
3. Navigation/menu-like links may remain non-underlined when their context makes them visually distinct, but paragraph and inline action links need a non-color cue.

---

### A11Y-09 — Grading and review tables need stronger row/header semantics and link names

**Severity:** high  
**Affects:** staff  
**Primary WCAG:** 1.3.1 Info and Relationships, 2.4.4 Link Purpose (In Context), 4.1.2 Name/Role/Value

Complex grading matrices use columns for students, tests/criteria/questions, and totals, but the first cell in each body row is usually a `<td>` rather than `<th scope="row">`. Cell links often have only text such as “0/10”, “ungraded”, or a short state. Repeated links therefore do not expose the student and question/criterion context when a screen-reader user navigates by links or Tab. Some review/detail tables use bare `<th>` cells without scope and empty action headers.

Relevant examples:

- `frontend/src/pages/GradingMatrixPage.tsx`
- `frontend/src/pages/CodeProjectGradingPage.tsx` around lines 385-455
- `frontend/src/pages/QuizGradingPage.tsx` around lines 717-756
- `frontend/src/pages/ReviewPage.tsx`
- `frontend/src/pages/CodeProjectAttemptPage.tsx` manual-criteria table

Required changes:

1. Make student/subject cells row headers with `<th scope="row">` where the row represents a student/submission.
2. Give repetitive matrix-cell links explicit accessible names, e.g. “Grade Blake Student, Question 2 — currently ungraded”.
3. Add `scope="col"` consistently and provide visually hidden text for empty action columns.
4. For very wide matrices, consider sticky row headers and visible keyboard focus so users do not lose row context while horizontally scrolling.
5. Verify table navigation with a screen reader, not only automated markup checks.

---

### A11Y-10 — Important asynchronous state changes are not consistently announced

**Severity:** high  
**Affects:** staff and learners  
**Primary WCAG:** 4.1.3 Status Messages

Some errors and loading states use appropriate roles, but several important updates are plain text or are missing programmatic status behavior:

- quiz autosave states (“Saving…”, “Saved”, conflict/incomplete/failure) render as ordinary paragraphs;
- file upload progress/success/rejection messages in quiz responses are not consistently alerts/statuses;
- upload/submission completion and processing-state changes across project/PDF/exam flows need a consistent announcement pattern;
- visual progress bars exist in places, but completion/failure text and state transitions need equivalent live-region behavior.

Relevant code:

- `frontend/src/components/QuizQuestionAnswer.tsx` around lines 235-330
- upload and async-action panels across learner/project/PDF/exam workflows

Required changes:

1. Introduce a shared visually-hidden live-region/status component.
2. Announce meaningful state transitions, not every keystroke or progress increment:
   - save started/completed/failed after debounce;
   - upload started/completed/failed;
   - conflict requiring user action (assertive);
   - job queued/processing/completed/failed;
   - permission/deadline/session changes.
3. Use `role="alert"` or `aria-live="assertive"` sparingly for errors requiring immediate attention; use polite status for ordinary completion.
4. Preserve visible text and live-region text consistency.
5. Test with a screen reader because duplicated roles/live regions can cause noisy double announcements.

---

### A11Y-11 — Quiz timer behavior needs accessible milestone and expiry announcements

**Severity:** high for timed assessments  
**Affects:** learners  
**Primary WCAG:** 2.2.1 Timing Adjustable, 4.1.3 Status Messages

The learner quiz displays a visual `role="timer"` countdown that updates every second and auto-submits at zero. There is no deliberate non-disruptive announcement strategy for time remaining, staff-granted extra time, or automatic submission. Announcing every second would be harmful, but announcing nothing means screen-reader users may miss critical changes.

Relevant code: `frontend/src/pages/LearnerQuizPage.tsx` around lines 720-735.

Required changes:

1. Keep the visual countdown but do not continuously read it.
2. Announce useful milestones, such as 10 minutes, 5 minutes, 1 minute, and expiration/auto-submission, configurable for longer/shorter assessments.
3. Politely announce staff-granted extra time when the resync detects it.
4. After auto-submit, move focus or announce the submitted/read-only state clearly.
5. Ensure learners who receive extra-time accommodations can perceive the updated deadline before the stale deadline passes.

---

### A11Y-12 — Validation errors are generally not programmatically associated with their fields

**Severity:** medium/high  
**Affects:** staff and learners  
**Primary WCAG:** 3.3.1 Error Identification, 3.3.3 Error Suggestion, 1.3.1 Info and Relationships

`RegisterPage` now demonstrates the desired pattern (`aria-invalid`, per-field `aria-describedby`, per-field alerts), but most other forms flatten API `field_errors` into a form-level error string. This occurs across course/settings, project, quiz, PDF-assignment, rubric, grouping, extension, export, grading, and setup forms. Users may hear a general error without being moved to or informed about the exact invalid control.

Required changes:

1. Extend the registration form pattern into a shared field-error utility/component.
2. Set `aria-invalid="true"` and `aria-describedby` on the relevant input/select/textarea.
3. Render errors adjacent to fields and include correction guidance when known.
4. Move focus to the first invalid field or provide a visible/announced error summary with links to fields.
5. Preserve form-level non-field errors separately.
6. Audit native `required`/`min`/`max` constraints for consistent visual required indicators and accessible instructions.

---

### A11Y-13 — Quiz question grouping semantics are inconsistent

**Severity:** medium  
**Affects:** learners  
**Primary WCAG:** 1.3.1 Info and Relationships, 4.1.2 Name/Role/Value

Some quiz controls are labeled individually, but question grouping is inconsistent. In particular, single-select multiple-choice uses a generic `role="group"` even though radios constitute a radio group, and question text/title relationships vary by question type. True/false uses `role="radiogroup"`; matching selects use individual labels; ordering uses buttons. The result is usable in places but semantically uneven.

Relevant code: `frontend/src/components/QuizQuestionAnswer.tsx`.

Required changes:

1. Wrap each question input set in `fieldset`/`legend`, or use correct `radiogroup` semantics for single-select questions.
2. Programmatically connect the question title and body/instructions to the answer control(s).
3. Give ordering and matching editors group labels that explain the task, not only individual control labels.
4. Ensure disabled/read-only review states preserve the same question-answer relationship rather than becoming disconnected text.

---

### A11Y-14 — Section/page changes in paginated quizzes need focus and announcement review

**Severity:** medium  
**Affects:** learners  
**Primary WCAG:** 2.4.3 Focus Order, 4.1.3 Status Messages

The group-paginated quiz scrolls the replacement section into view but focus remains on the pagination control. This is convenient for repeated Next activation, but screen-reader users may not know what changed or where the new content begins.

Required changes:

1. Decide and document the intended pattern:
   - keep focus on Next/Previous for repeated navigation and announce the new page name in a polite live region; or
   - move focus to the new section heading when using direct page jumps.
2. Ensure `aria-current` remains correct and page changes do not cause loss of unsaved answer state.
3. Verify behavior with keyboard-only and screen-reader users.

---

### A11Y-15 — Alternative text for document images and help screenshots needs a content audit

**Severity:** medium  
**Affects:** staff and learners  
**Primary WCAG:** 1.1.1 Non-text Content

Many images have some alt text, but several alternatives are generic rather than equivalent. Examples include “Template page 1”, “Question region on the blank template”, “name crop”, and empty alt inside the enlarged screenshot dialog. Generic text does not convey the information a user needs when the image itself is the content. Help screenshots may also communicate UI workflows visually without adjacent step-by-step text equivalents.

Required changes:

1. Decide per image whether it is decorative, functional, or content-bearing.
2. For template/page/crop images, expose the meaningful extracted information nearby: page number, region labels/coordinates, recognized identity/OCR text, or a clear statement that the content is unavailable.
3. For help screenshots, provide complete step-by-step text instructions so the screenshot is illustrative rather than required.
4. In lightboxes, do not rely only on the dialog label when the enlarged image itself carries content; provide equivalent caption/description.
5. Add lint/review guidance preventing generic alt text for content-bearing document images.

---

### A11Y-16 — Opening links in new tabs/windows is not consistently disclosed

**Severity:** medium/low  
**Affects:** staff and learners  
**Primary WCAG:** 3.2.5 Change on Request (best-practice interpretation), consistent with predictable behavior requirements

Some file/download/external links open in a new tab or window without warning in the accessible name or surrounding text. Examples include learner PDF attempt files and the footer GitHub link.

Required changes:

1. Prefer same-tab navigation unless a new context is necessary to preserve unsaved work.
2. When a new tab is necessary, include “opens in a new tab” visually or in a visually hidden accessible name.
3. Apply consistently to PDF/file/external links.

---

### A11Y-17 — Target size and dense-control spacing should be improved

**Severity:** medium usability risk; WCAG 2.2 AA item, not part of the WCAG 2.1 Title II baseline  
**Affects:** staff and learners, especially touch and motor-impaired users  
**Primary WCAG:** 2.5.8 Target Size (Minimum) in WCAG 2.2

Several compact icon/text controls are likely below the WCAG 2.2 24×24 CSS-pixel minimum, including Markdown toolbar buttons, small remove/resize controls, thumbnail chips, and compact pagination/annotation actions. This is not a WCAG 2.1 failure but is a significant accessibility improvement and may become a future procurement expectation.

Required changes:

1. Establish a minimum interactive target size of 24×24 CSS px, preferably 44×44 on touch-heavy screens.
2. Increase spacing around adjacent destructive controls.
3. Do not rely on tiny overlay handles as the only way to operate regions/images.

---

### A11Y-18 — Reflow and zoom require a full verification pass

**Severity:** unknown; verification needed  
**Affects:** staff and learners  
**Primary WCAG:** 1.4.4 Resize Text, 1.4.10 Reflow, 1.4.12 Text Spacing

The layout uses responsive breakpoints in many places, and data tables may legitimately require two-dimensional scrolling. However, the audit did not fully verify 200%/400% zoom or a 320 CSS-pixel viewport across the complex grading, PDF, quiz-editing, and review workspaces. Dense toolbars, fixed-height split panes, wide matrices, floating editors, and absolute-positioned PDF controls are high risk.

Required changes:

1. Test all major staff and learner flows at 200% and 400% browser zoom.
2. Test at 320 CSS px width and with WCAG text-spacing overrides.
3. Ensure floating toolbars/dialogs/popovers remain visible, reachable, and dismissible.
4. Ensure horizontal scrolling is limited to content that truly requires two-dimensional layout, such as complex data tables, and that row context remains available.
5. Add Playwright viewport regression tests for representative pages.

## Design-system remediation workstream

To avoid fixing the same defects repeatedly, implement these shared primitives first:

1. **AccessibleModal** — labeling, initial focus, trap, Escape behavior, inert background, restore focus.
2. **AccessiblePdfViewer** — keyboard panning, accessible text/alternative content, page semantics, region descriptions, predictable scrolling.
3. **LiveStatus** — centralized polite/assertive status announcements with deduplication.
4. **FieldError/FormErrorSummary** — per-field association, `aria-invalid`, focus/error-summary behavior.
5. **AccessibleLink/Button tokens** — contrast-safe colors and inline-link styling.
6. **MatrixTable/CellLink helpers** — row headers and contextual accessible link names.
7. **Keyboard shortcut preference/registry** — disable/remap support and centralized conflict detection.
8. **Accessible region/annotation editors** — keyboard and numeric alternatives for spatial selection.

## Recommended implementation order

### Phase A — severe keyboard/screen-reader blockers

1. A11Y-01 PDF/scan accessible content alternative.
2. A11Y-02 keyboard-operable PDF panning.
3. A11Y-03 keyboard-operable template region editing.
4. A11Y-04 keyboard/focus-accessible source annotations.
5. A11Y-05 shared modal focus management.
6. A11Y-06 shortcut disable/remap support.

### Phase B — high-confidence WCAG failures with broad impact

7. A11Y-07 contrast tokens and failed states.
8. A11Y-08 inline-link visual distinction.
9. A11Y-09 grading/review table semantics and contextual links.
10. A11Y-10 async status announcements.
11. A11Y-11 timed-quiz announcements.
12. A11Y-12 field-level validation associations.

### Phase C — robustness, usability, and verification

13. A11Y-13 quiz grouping semantics.
14. A11Y-14 paginated-quiz focus/announcement behavior.
15. A11Y-15 alternative-text/content audit.
16. A11Y-16 new-tab disclosure.
17. A11Y-17 target-size improvements.
18. A11Y-18 zoom/reflow/text-spacing verification and regression coverage.

## Required regression-testing strategy

Add accessibility verification as a first-class part of the test suite:

1. Add axe-core scans for representative staff and learner routes in Playwright, including authenticated states with realistic seeded data.
2. Add keyboard-only Playwright tests for:
   - PDF viewer page/zoom/pan;
   - template region create/move/resize/delete;
   - source annotation create/edit/delete/jump;
   - modal focus trapping/restoration;
   - paginated quiz navigation;
   - grading matrix table interaction.
3. Add semantic assertions for row headers, field errors, live regions, accessible names, focus order, and aria states.
4. Maintain a manual screen-reader checklist using at least VoiceOver/Safari on macOS and preferably NVDA/Chrome or NVDA/Firefox on Windows.
5. Maintain zoom/reflow test evidence at 200%, 400%, and 320 CSS px.
6. Document remaining unavoidable limitations for scanned handwriting and describe the approved accommodation workflow.

## Definition of done for ADA remediation

A flow should not be considered accessibility-complete merely because axe passes. For each staff and learner workflow, completion means:

- no axe WCAG A/AA violations in representative states;
- all functionality is operable with keyboard alone;
- focus is visible and moves predictably;
- screen readers expose names, roles, states, table structure, validation, and dynamic updates;
- document/PDF content has an actual accessible equivalent or documented accommodation path;
- color is never the sole means of conveying meaningful state;
- text contrast meets 4.5:1 for normal text and 3:1 for large text/essential non-text indicators;
- timed behavior is perceivable and accommodates approved extra time;
- the workflow survives 200%/400% zoom and small-viewport reflow without loss of content or functionality.
