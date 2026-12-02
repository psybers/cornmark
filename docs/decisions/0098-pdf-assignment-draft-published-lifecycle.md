# ADR 0098: PDF assignments get a draft/published lifecycle

- Status: Accepted.
- Source: User direction — "pdf assignments should have a draft/published status exactly like code projects and quizzes."
- Affected phases: M7 direct-upload PDF assignments (Phases 20–24), learner visibility, open-window notifications.
- Supersedes: None.
- Superseded by: None.

## Context and problem

`CodeProject` and `Quiz` both carry a `state` of `draft`/`published` that gates learner visibility: drafts 404 in learner list/detail endpoints and reject attempt/submission writes, while staff retain full access. `PdfAssignment` had no equivalent — every profile was immediately visible to approved learners (only the effective open/due window gated uploads), so there was no way to prepare a PDF assignment privately before learners saw it.

Two differences from the sibling domains shaped the design:

- A `PdfAssignment` profile carries **no gradable configuration of its own**. The outline/rubric lives on the shared `lms.Assignment` and already has its own publish flow (`publish_outline`); quiz publish validates its question tree because the quiz *is* the configuration. There is nothing profile-local to validate at publish time.
- Quiz unpublish is blocked once `QuizAttempt` rows exist ("published work is part of the attempt contract"); code-project unpublish is always allowed because `ProjectVersion` snapshots preserve the published contract. PDF submissions are immutable `SubmissionVersion` history with no snapshot mechanism, so the quiz rule is the closer fit.

## Options considered

1. **Status quo — no publish state, visibility controlled only by open/due window.** Rejected by user direction; cannot hide an assignment from learners while still letting staff configure it.
2. **Reuse the LMS `Assignment.published` flag as the gate.** Rejected — that flag is provider-synced read-only state, not a CornMark-controlled lifecycle; learners currently ignore it entirely, and coupling visibility to sync state would make unpublished-in-Canvas profiles ambiguous.
3. **Full quiz parity — publish validates a published grading outline.** Considered and rejected: it would couple the profile lifecycle to the shared exam-outline machinery (which legitimately stays unpublished/draft while staff iterate) and force every fixture/test through a full valid outline before learners could see anything. Submissions remain gradable whenever the outline is later published, so gating visibility on outline state buys nothing.
4. **Selected: plain state flip + submission-work-guarded unpublish** (details below).

## Decision

`PdfAssignment` gains `state` (`draft`/`published`, default `draft`) with `publish_pdf_assignment`/`unpublish_pdf_assignment` services and `POST .../publish/`/`.../unpublish/` endpoints taking the standard `RevisionOnlySerializer` CAS body and returning the full assignment document.

- **Publish** is a plain `draft → published` flip under the row lock with revision check. No configuration validation — the profile has none; the outline's own publish flow is unchanged and independent.
- **Unpublish** (`published → draft`) is refused once `assignment_has_submission_work` is true — i.e. any non-`missing` submission or any submission version exists. Placeholder `missing` group rows do not count (same rule as profile deletion).
- **Learner gating**: the learner list filters `state=published`; every learner write path — detail fetch, upload intake, group membership, and page selections — resolves through `_learner_scope`, which now filters `state=published`, so drafts 404 with no existence leak. The mutating services (`submit_pdf`, `learner_add_member`/`learner_remove_member`, student `set_pages`) additionally re-check `state` under the `PdfAssignment` row lock so an in-flight request cannot mutate a draft after an unpublish lands.
- **Notifications**: `sweep_open_windows` only notifies for published PDF assignments (previously all, since no state existed).
- **Migration**: existing rows are marked `published` so current learner visibility is preserved; new profiles start `draft`.
- **Staff surfaces** are unaffected: staff list/detail/config/submissions/grading all continue to work in either state. Profile config edits remain allowed while published; only learner visibility is gated, and the effective open/due window still controls when uploads are accepted.

## Rationale

- Mirrors the established quiz/code-project contract (`state` + revision-CAS publish endpoints + learner 404 gating) so the three assignment domains behave identically for staff and learners.
- The quiz-style unpublish guard is the right fit because PDF attempts are immutable submission history with no republish-snapshot mechanism; once learners have submitted, hiding the assignment would orphan visible work.
- Keeping publish validation-free avoids inventing a second publish semantic for the shared outline and keeps "published" cheap to reach — matching code projects where publish mainly snapshots, not gates on grading config.

## Consequences and tradeoffs

- Instructors/TAs must now publish a PDF assignment before learners see it — one extra step, consistent with quizzes/projects. The migration preserves visibility for all pre-existing assignments.
- A published assignment can still be edited (config, window, description) without re-publish, same as quiz config edits; learners see changes immediately. If a stronger "lock while published" rule is wanted later it would be a separate decision.
- Unpublish becomes impossible after the first real submission — deliberate, matching quizzes; staff who need to hide an assignment with work must rely on the due window instead.
- The staff list still surfaces the LMS `published` flag separately (provider state) alongside the new CornMark `state`; the badge now derives from `state`.
- Affected docs: this ADR, PLAN.md (PDF scope bullet), `docs/PROGRESS.md`, instructor/TA/student help articles, `contracts/openapi.json` + generated types. No PLAN.md requirement change — this fills a gap in the M7 scope, consistent with the quiz/project lifecycle already specified.
