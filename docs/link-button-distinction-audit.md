# Link/button visual distinction audit (A11Y-28)

Classification audit of every residual `hover:underline` and visually similar
link-ish pattern in `frontend/src` (production `.tsx`, tests excluded), as
required by ADA-plan item A11Y-28. The original inline-link remediation
shipped the shared `InlineLink`/`INLINE_LINK_CLASS`/`InlineRouterLink`
primitives (permanent underline, no color-alone dependence); this audit
covers the remaining one-off occurrences.

## Standardized treatments

- **Inline links in prose / standalone navigation links** →
  `InlineLink`/`InlineRouterLink` (permanent `underline underline-offset-2`,
  `hover:text-sky-900`, shared focus outline).
- **Compact text actions** (formerly `<button>` elements styled as links with
  colored text + hover-only underline) → shared `Button` variants:
  - `variant="text"` — sky progressive/neutral actions (`text-sky-700 hover:bg-sky-100`)
  - `variant="textDanger"` — destructive actions (`text-red-700 hover:bg-red-100`)
  - `variant="subtle"` (pre-existing) — dismissive/neutral actions (`text-slate-700 hover:bg-slate-100`)

  All three share one structural treatment: colored underline-free text with
  padding, rounding, a hover background, and the shared focus outline, so
  buttons read as buttons and are never misrepresented as links. The `text`
  and `textDanger` variants were added by this audit because the `subtle`
  treatment existed only in the neutral slate tone.
- **Grading-matrix score-cell links** (chip-style navigation in the grading
  grids) → permanent `underline underline-offset-2` added; ungraded cells
  previously depended on color plus hover alone.
- **Disclosure `<summary>`/toggle controls** → permanent underline consistent
  with the existing `InlineDisclosure` primitive, or the `text` Button
  variant when implemented as a button.

## Actions taken

### A. Text-style buttons converted to shared Button variants (76 occurrences)

| Location | Count | Treatment |
| --- | --- | --- |
| `components/ProjectTestForm.tsx` (remove case/argument) | 2 | `textDanger` sm |
| `components/QuizQuestionEditor.tsx` (file-type reset/select-all; outline delete confirm/cancel) | 4 | `text` xs / `textDanger` xs / `subtle` xs |
| `components/templateRegionEditor.tsx` (remove region) | 1 | `textDanger` sm |
| `components/LateSubmissionSettings.tsx` (remove threshold) | 1 | `textDanger` sm |
| `components/ManualCriteriaEditor.tsx` (save/cancel/reorder/edit/delete/confirm/keep) | 8 | `text` sm / `subtle` sm / `textDanger` sm |
| `components/LearnerPdfGroupSection.tsx` (group-member removal) | 3 | `textDanger` / `subtle` |
| `components/GradingControls.tsx` (grading-history disclosure toggle) | 1 | `text` xs |
| `components/QuizQuestionAnswer.tsx` (reload, clear file, remove confirm/keep) | 4 | `subtle` xs / `textDanger` sm |
| `components/GroupsPanel.tsx` (edit/delete/confirm/keep/cancel) | 5 | `text`/`textDanger`/`subtle` xs |
| `components/RegradeRequestStatus.tsx` (request a regrade) | 1 | `text` xs |
| `components/RubricPanel.tsx` (delete confirm/cancel) | 2 | `textDanger`/`subtle` xs |
| `pages/CodeProjectPage.tsx` (keep; change-language destructive confirm; cancel) | 3 | `subtle` sm / `textDanger` sm |
| `pages/VerifyMatchesPage.tsx` (bulk-pick change; OCR suggestion show/hide toggles; packet-pages toggle) | 5 | `text` xs/sm; OCR controls keep the page's violet tone via a tone override on the shared treatment |
| `pages/QuizQuestionGradePage.tsx` (next-ungraded navigation action; edit-grade disclosure toggle) | 2 | `text` sm; next-ungraded keeps its amber tone via override |
| `pages/AnswerGroupsPage.tsx` (grade-this-question action; clear merge selection) | 2 | `text` sm / `subtle` sm |
| `pages/ScanBatchesPage.tsx` (batch-detail disclosure toggle) | 1 | `text` sm |
| `pages/OutlinePage.tsx` (inline delete confirm/cancel) | 2 | `textDanger`/`subtle` xs |
| `pages/QuizPage.tsx`, `pages/PdfAssignmentPage.tsx`, `pages/AssignmentSetupPage.tsx` ("Keep" beside danger confirm) | 3 | `subtle` sm |
| `pages/ReviewPage.tsx` (export reconcile/retry; outcomes disclosure toggle) | 3 | `text` xs |
| `pages/LearnerCodeProjectPage.tsx` (group-member removal) | 3 | `textDanger`/`subtle` |
| `pages/CourseSettingsPage.tsx` (reset-overrides confirm/keep) | 2 | `textDanger`/`subtle` sm |
| `pages/PdfAssignmentSubmissionPage.tsx` (open-file viewer action) | 1 | `text` sm |
| `pages/ExtensionsPage.tsx` (row edit/delete/confirm/keep; form cancels) | 10 | `text`/`textDanger`/`subtle` xs |
| `pages/CodeProjectTestsPage.tsx` (reorder/edit/delete/confirm/keep) | 6 | `text`/`textDanger`/`subtle` sm |
| `pages/GradingMatrixPage.tsx` (question column-header next-ungraded action) | 1 | `text` xs with layout overrides |

### B. Links converted to a permanent non-color distinction (14 occurrences)

| Location | Count | Treatment |
| --- | --- | --- |
| `components/PhaseStepper.tsx` (workflow-phase stepper links used across overview pages) | 1 (shared) | `InlineRouterLink` |
| `pages/ProjectManualGradePage.tsx` (previous/next student, next-ungraded navigation) | 3 | `InlineRouterLink`; next-ungraded keeps its amber tone |
| `pages/QuizQuestionGradePage.tsx` (previous/next question navigation) | 2 | `InlineRouterLink` |
| `pages/GradingPage.tsx` (answer-groups toolbar link) | 1 | `InlineRouterLink` |
| `pages/QuizGradingPage.tsx` (question column-header link) | 1 | `InlineRouterLink` |
| `pages/GradingMatrixPage.tsx` (answer-groups column-subheader link) | 1 | permanent underline (slate secondary tone kept) |
| `pages/GradingMatrixPage.tsx`, `pages/QuizGradingPage.tsx`, `pages/CodeProjectGradingPage.tsx` (grading-matrix score-cell navigation chips) | 4 | permanent `underline underline-offset-2` on the existing chip styling |
| `pages/ReviewPage.tsx` (score-snapshot `<summary>`) | 1 | permanent underline consistent with `InlineDisclosure` |
| `pages/CodeProjectAttemptPage.tsx` (requirements-text `<summary>`), `components/AttemptDebugDialog.tsx` (two debug `<summary>` elements) | 3 | permanent underline consistent with `InlineDisclosure` (review follow-up — same treatment as the score-snapshot summary) |

### C. Visually similar patterns audited and kept with rationale (no conversion needed)

| Pattern | Locations | Rationale |
| --- | --- | --- |
| Button-styled links: bordered, padded, hover-background (`rounded border border-sky-700 px-2 py-1 …`) | `components/ExamRegradeRequestsPanel.tsx`, `ProjectRegradeRequestsPanel.tsx`, `QuizRegradeRequestsPanel.tsx`, `PdfRegradeRequestsPanel.tsx` | These read as buttons/chips, not prose links: the permanent border, padding, and hover background — not color or hover alone — evidence interactivity. |
| Navigation tab/menu links | `components/CourseNav.tsx` | Menu-like navigation in a `nav` landmark with tab styling (`border-b-2` selected state, tint backgrounds); position and layout evidence interactivity per the item-5 navigation exception. |
| Pill/banner links with border + background | `pages/CoursesPage.tsx` (amber join pill), `pages/ObserverPages.tsx` (bordered link) | Button-styled links; permanent border/background treatment rather than color alone. |
| `NewTabLink`, existing `InlineLink`/`InlineRouterLink` usages | many | Already use the permanent-underline shared primitive from the original remediation. |

## Regression guard

`frontend/src/link-button-distinction.test.ts` fails if any production `.ts`/`.tsx`
file reintroduces the `hover:underline` utility outside an explicit
allowlist (currently empty — no occurrence needed one), and pins the shared
primitive treatments. Any genuinely justified future exception must be
allowlisted there and documented here.

## Verification notes

- No user-facing behavior changed: all conversions are visual-consistency
  changes on the same elements, roles, and actions, so help articles were
  not updated.
- Compact rows/toolbars keep their density: the `xs`/`sm` sizes match the
  former `text-xs`/`text-sm` footprints with small padding additions that
  improve target size toward the WCAG 2.2 24×24 CSS-px minimum.
