# ADR 0030: Leaf score computation and manual-score semantics (P06-01)

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 invariants 2–7 and Phase 6; issue #36 (P06-01); user decision on the P06-01/P06-02 boundary.
- Affected phases: 6 (grading engine), 7 (grading UI), 8 (coordination), 9 (review/export).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Phase 6 needs an authoritative server-side score computation before the
transactional save path (P06-02, issue #37) exists. Two details needed a
decision: how far P06-01 extends (models/endpoints vs. P06-02's
persistence/concurrency scope), and what "manual score" means relative
to the configured `manual_base` — PLAN.md's schema lists both a manual
base on the question configuration and a manual score on the result
without defining their relationship.

## Options considered

- **Boundary:** (a) pure scoring functions only; (b) models + scoring +
  API preview now, saves in P06-02; (c) everything including
  transactional saves now. Option (c) would collapse the issue split
  the backlog defines (#37 owns expected-revision CAS, atomic audit
  writes, and the concurrency proofs). Option (a) cannot satisfy #36's
  "authoritative decimal-string API results" deliverable.
- **Manual score:** (a) per-result `manual_score` replaces
  `manual_base` when supplied; (b) `manual_score` always equals
  `manual_base` and the field is redundant; (c) `manual_score` is an
  additive delta on the base. Option (c) contradicts invariant 6
  ("mode base … (or manual base) plus signed adjustment" — the
  adjustment field already carries deltas). Option (b) wastes the
  schema field and blocks legitimate per-attempt variance.

## Decision

P06-01 delivers the `apps.grading` storage models
(`GradingResult`/`GradingResultItem`/`GradingResultEntry`), the pure
`compute_score` service, and a non-persisting
`POST .../grading/score-preview/` endpoint. P06-02 owns the
transactional save: expected-revision compare-and-swap, atomic
input/score/audit writes, first/last grader metadata, and setting
`Assignment.grading_started_at`.

For manual mode, `manual_score` is an optional per-result override: when
absent the configured `manual_base` applies; when supplied it is
validated with the same bounds policies (`allow_negative`,
`allow_over_max`) as the configured base. `manual_score` is rejected on
additive/deductive leaves, and rubric item selection is rejected on
manual leaves.

## Rationale

The preview endpoint exposes authoritative decimal-string scores to the
UI without creating persistence semantics P06-02 must then migrate.
Manual override matches the schema (result carries its own manual
score), keeps `manual_base` as the instructor-configured default, and
reuses the existing bounds validation so no new policy surface is
introduced.

## Consequences and tradeoffs

- Score math lives in exactly one place (`apps.grading.services`); the
  preview endpoint and the future save path share it, so previewed and
  persisted scores cannot diverge.
- `GradingResultEntry` exists before any writer; P06-02 must append
  entries atomically with result writes (its stated scope).
- `manual_score` override means two manual leaves' results can differ
  from their configured bases — audit snapshots in P06-02 must record
  the effective base used, not just the configured one.
- The preview endpoint performs no persistence and no eligibility
  checks (submission state, published configuration); it is a pure
  computation aid. Eligibility enforcement is P06-03 scope.
- No ADR-level change to PLAN.md: the manual-base/score relationship is
  an implementation detail consistent with invariant 6.
