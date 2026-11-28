# ADR 0067: Score-neutral rubric amendments after grading begins

- Status: Accepted.
- Source: PLAN.md §3 "Configuration and submission versioning" (as amended by this change); user request during Phase 6+ hardening.
- Affected phases: Phase 5 (rubric builder/publication), Phase 6 (grading saves), review/export eligibility unchanged.
- Supersedes: None.
- Superseded by: None.

## Context and problem

PLAN.md locked all outline/rubric mutation once the first grading result is saved (`Assignment.grading_started_at`, set atomically under the assignment row lock — ADR 0029/0031). In practice instructors discover rubric gaps or mislabeled items *during* grading: a forgotten rubric line, a wrong title/description, or items that need reordering for readability. The previous options were per-result manual adjustments (inconsistent, per-student) or copying the whole assignment (does not help the exam in flight).

The lock exists because `GradingResult.selected_items` references live `RubricEntry` rows and every save recomputes the score from current entry points. Editing points, reparenting, or deleting entries could silently change or invalidate persisted scores and their audit meaning.

## Options considered

1. **Keep the full lock** and rely on per-result adjustments/comments — cheapest, but pushes a configuration error into N manual per-student fixes with no config-level audit.
2. **Full amendment + regrade workflow** — unpublish/edit/republish with deterministic regrade of affected results and review/export invalidation. Correct long-term answer for point/structure changes, but a substantially larger feature (entry identity across revisions, regrade semantics, approval invalidation UX). PLAN.md already reserves this as future work ("explicit migration/regrade workflow").
3. **Score-neutral amendments only** — allow operations that provably cannot change any persisted score.

## Decision

Option 3. Once `grading_started_at` is set (which implies the setup is published and can no longer be unpublished), instructors may:

- create rubric items and groups on a leaf (including items inside existing groups), with points still validated against the leaf's scoring mode;
- edit existing entries' `title`, `description`, and sibling `position`.

Everything else stays locked: item points, reparenting, deletion, rubric config (scoring mode, manual base, bounds flags), rubric copy, and all outline/question mutations. While published but *before* grading begins, the previous unpublish-first rule is unchanged.

## Rationale

Grading resolves selected items by row id and recomputes from live entries on every save. A newly created entry starts unselected, so no existing result's inputs or score can change; renaming/reordering likewise touches no scoring field. Restricting amendments to these operations keeps the published-configuration invariant intact for everything that affects scores, while covering the most common mid-grading fixes (missing rubric line, wrong label, bad ordering).

## Consequences and tradeoffs

- The published `ConfigurationRevision` snapshot remains an immutable record of what was published; live rubric entries may legitimately diverge from it after grading begins. Snapshots are never rewritten, and no already-saved score can change — later saves simply see additional selectable items.
- Review/export eligibility is unaffected: amendments do not bump `grading_revision` (that counter tracks result saves); a grader selecting a new item is an ordinary result save that bumps it and stales approvals as usual.
- Point corrections, missing/extra *questions*, mode changes, and deletions still require the deferred regrade/migration workflow or a new assignment — this ADR does not weaken those guards.
- UI: the outline page exposes `grading_started`; the rubric panel enters an amendment mode that hides points/grouping/delete/config/copy controls while keeping add/rename/reorder.
- Tests: `apps/assignments/tests/test_rubric.py` covers allowed and rejected amendment operations at service and API level; `RubricPanel.test.tsx` covers the amendment-mode control set.
