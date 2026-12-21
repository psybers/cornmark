# ADR 0072: Targeted Canvas re-export after post-export regrade resolutions

- Status: Accepted (product decisions confirmed in design discussion; implementation not started).
- Source: User-directed product scope — regrade requests may resolve after grades were already exported to Canvas; changed totals must reach the LMS without a full re-export. PLAN.md Phase 19.
- Affected phases: Phase 19; interacts with Phase 9 (exam export) and Phase 17 (project export) item state machines.
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0135](0135-course-staff-action-policies.md) — targeted re-export triggering follows the course grade-export policy rather than a uniform instructor-only rule.

## Context and problem

ADR 0071 allows regrade requests at any time after release, including after Canvas export. A resolution that changes a student's total after their grade was already posted to Canvas leaves the LMS holding a stale score. PLAN.md requires instructor-triggered export with recorded partial/uncertain outcomes and forbids silently zeroing or blindly retrying writes. The question is how changed totals get back to Canvas.

## Options considered

- **Disallow requests after export** — rejected by product decision: disputes remain valid post-export.
- **Full re-export of the whole assignment/project** — rejected: rewrites unchanged students' grades unnecessarily and widens the blast radius of uncertain outcomes.
- **Manual instructor follow-up outside CornMark** — rejected: silent divergence between CornMark totals and Canvas is exactly what the export audit trail exists to prevent.
- **New export batch containing only affected students** — selected: reuses the existing per-item state machine, job dispatch, reconciliation, and retry paths scoped to a student subset.

## Decision

- When a regrade-request resolution changes a total that was previously exported for a student, the affected export items are marked for targeted re-export. "Previously exported" means the student's latest export item reached a recorded Canvas outcome — the comparison uses that item's stored total snapshot, so a resolution that nets to the same total marks nothing. In-flight or unreconciled items are not "exported"; they resolve through the existing reconcile path first, and the targeted export's pre-write eligibility recheck covers any residual race. For group attempts, every member whose exported row is affected is marked.
- Re-export is instructor-triggered only (matching all Canvas write authority) and scoped to exactly the students whose totals changed — never the full roster. Like any export it requires a current review approval: approval remains a roster-wide snapshot, so the instructor re-approves after resolutions settle and then triggers the scoped write for the changed-student subset.
- The write reuses the existing `LmsAdapter.update_grade` path, which issues `PUT /courses/:id/assignments/:id/submissions/:user_id` with `posted_grade`; Canvas overwrites the previously posted grade, so no new LMS capability is required.
- The targeted export runs through the same durable job/item machinery as a normal export: per-item pending/uncertain/succeeded/failed states, recoverable dispatch, pre-write eligibility rechecks, and reconcile-before-retry semantics for uncertain outcomes are preserved unchanged.
- Until the targeted re-export completes, the divergence is explicit state (marked items visible in the export UI), never silent. A resolution that does not change an exported total marks nothing.

## Rationale

Canvas's submission-update endpoint already overwrites `posted_grade`, so targeted re-export needs no adapter changes — only a way to select a subset of students and record that their previously-exported rows are stale. Routing through the existing export item pipeline inherits every integrity guarantee (audit, partial-failure tracking, uncertain-outcome reconciliation) instead of inventing a second write path. Scoping to changed students minimizes writes and keeps the instructor in control of when Canvas is touched, consistent with "manual explicit export" (PLAN.md §8).

## Consequences and tradeoffs

- Export item/batch models (both `grading.ExportItem`/`ExportBatch` and `projects.ProjectExportItem`/`ProjectExportBatch`) need a stale/needs-reexport marking plus a mechanism to enqueue a subset-scoped export — likely a new batch whose items cover only affected students, or a filtered re-run of existing items; exact mechanics are a Phase 19 implementation choice within these semantics. The current-approval requirement means routine post-export resolutions may need an approval refresh before the scoped export can run — accepted because approval is cheap relative to a wrong Canvas grade.
- "Total changed" must be computed against the value actually exported (the approved snapshot at export time), not merely "a score changed" — a resolution that changes a per-item score but nets to the same total needs no Canvas write.
- Demo mode still refuses all live writes; fake-adapter tests can verify overwrite semantics because recorded `update_grade` payloads already overlay read-back.
- Uncertain outcomes during re-export reconcile against Canvas read-back exactly like initial exports; a student must never be re-written blindly after an uncertain attempt.
- Group fan-out means one resolution can mark several export rows; the scoped export must dedupe students.
- Verification: post-export resolution → marked items → instructor-triggered targeted export → Canvas overwrite asserted via fake adapter; unchanged-total resolutions mark nothing; uncertain re-export outcomes reconcile; permission tests prove instructor-only triggering.
