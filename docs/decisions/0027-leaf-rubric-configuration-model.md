# ADR 0027: Per-leaf rubric configuration model and endpoints

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 invariants 4–6 (scoring modes, group semantics, manual scoring, bounds policies), Phase 5 tasks; issue [#32 (P05-01)](https://github.com/psybers/cornmark/issues/32); user-approved choices (single `RubricEntry` tree; expandable per-leaf panel on the outline page).
- Affected phases: 5 (rubric configuration; grading consumes this model in P05-02+).
- Supersedes: None.
- Superseded by: None.

## Context and problem

P05-01 must let instructors configure, per leaf question, one explicit
scoring mode (additive / deductive / manual), signed rubric items that
may be standalone or grouped, manual-mode base scores, and independent
negative/over-max bounds policies — all persisted, ordered, accessible,
and instructor-writable only.

Two shape choices were consequential: how groups and standalone items
share one ordering, and where the editor lives.

## Options considered

- **Separate `RubricItem` and `RubricGroup` models plus a placement
  table** — more tables, duplicated position logic, harder to keep one
  interleaved order.
- **Single self-referencing `RubricEntry` tree** (kind = item | group,
  depth capped at two: top-level blocks, group → items only) — mirrors
  the `Question` outline model, one ordered layout per leaf.
- **Rubric fields on `Question` only** — cannot express groups/items.
- **Editor as a separate page** — rejected by the user; an expandable
  per-leaf panel on the existing outline page keeps context.

## Decision

`Question` gains leaf-scoped fields: `scoring_mode`
(`additive`|`deductive`|`manual`, default `additive`),
`manual_base` (nullable Decimal), `allow_negative`, `allow_over_max`.
`RubricEntry` is a self-referencing model on `Question` with `kind`,
`title`, `description`, signed `points` (items only), and dense
per-sibling-group `position` under the same partial-unique-constraint +
park-then-assign renumbering pattern as `Question`.

Service rules (`apps/assignments/services.py`):

- Rubric configuration and entries exist on **leaves only**; parents
  are rejected.
- Items require signed points matching the leaf's mode (additive ≥ 0,
  deductive ≤ 0, bounded to two decimals); groups never carry points
  and cannot nest.
- `manual` requires a numeric `manual_base` and forbids entries;
  switching to `manual` with entries, or switching additive↔deductive
  with sign-mismatched items, is rejected — mode/sign mismatches fail
  at write time rather than surfacing later.
- All rubric mutations serialize under the assignment row lock and are
  blocked (409) while the outline is published, matching the outline
  edit lock.

API (member read, instructor write; mutations return the fresh rubric
document):

- `GET/PATCH .../outline/questions/{id}/rubric/` — config.
- `POST .../rubric/entries/` and `PATCH/DELETE .../rubric/entries/{id}/`
  — entries; DELETE takes `confirm_subtree` like question deletes.

The document is a flat DFS list (`parent_id`, `depth`, `kind`, `points`
as decimal strings) matching the outline contract style. The UI is an
expandable per-leaf panel on `OutlinePage` with mode/bounds controls,
accessible add/edit/move/group/ungroup/delete controls, and draft
preservation on failed saves.

## Rationale

The single-tree shape reuses proven invariants (dense positions,
subtree confirms, flat DFS API, lock discipline) and gives groups and
standalone items one shared ordering — the exact requirement. Mode/sign
validation at write time keeps stored configuration always consistent,
so later grading code never sees a mismatched sign. Rejecting (rather
than auto-fixing) mode switches follows the codebase's no-silent-data-
loss convention.

## Consequences and tradeoffs

- Grading (P05-02+) reads `scoring_mode`, `manual_base`, bounds flags,
  and the entry tree; score = mode base + selected signed items +
  adjustment, clamped per the two flags — none of that is implemented
  here.
- "A leaf needs ≥1 item or manual scoring" is enforced only at
  write time for the manual/items exclusivity; publish-time readiness
  validation remains P05-03 scope.
- Entries allow at most two levels; regrouping an item across groups
  takes outdent-then-indent (same interaction ceiling as the outline
  editor's sibling-scoped indent).
- `RubricEntry` rows cascade with their `Question`; outline deletion
  removes rubric configuration implicitly, consistent with the draft
  model.
- Copying rubrics across courses and publication readiness checks are
  later Phase 5 tasks and may extend these endpoints.

## Verification

- `pytest apps/assignments` — 47 passed (26 new rubric tests covering
  mode/sign matrix, ordering persistence, parent rules, subtree
  confirm, publish lock, member/instructor/outsider authorization).
- Frontend: 46 vitest tests pass (10 new `RubricPanel` tests).
- ruff/mypy/`manage.py check`/`makemigrations --check` clean;
  OpenAPI + `schema.d.ts` regenerated.
- Live browser evidence for the panel is deferred to the P05-GATE run.

## References

- [PLAN.md](../../PLAN.md) §3 invariants 4–6, Phase 5.
- [ARCHITECTURE.md](../../ARCHITECTURE.md) — Decimal/decimal-string and
  authorization guardrails.
- ADR 0025 (draft outline model), ADR 0026 (publication guard the
  rubric mutations lock behind).
- `backend/apps/assignments/{models,services,api}.py`,
  `frontend/src/components/RubricPanel.tsx`.
- Issue [#32](https://github.com/psybers/cornmark/issues/32).
- Phase evidence: [docs/PROGRESS.md](../PROGRESS.md).
- Status: implementation verified by automated tests; live gate
  evidence pending P05-GATE.

## Template notes

Follows `docs/decisions/README.md`: context/problem, options, decision,
rationale, consequences/tradeoffs, status, affected gates, references.
The "Verification" section records implementation evidence separately
from the decision status, per AGENTS.md.

## Affected gates

Phase 5 gate (rubric configuration criteria); no earlier gate changed.
The ADR authorizes the model/API/UI shape only — it does not mark any
phase gate passed.
