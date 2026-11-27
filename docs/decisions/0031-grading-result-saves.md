# ADR 0031: Grading result saves — CAS, audit, and the first-save lock (P06-02)

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 invariants 4–8 and Phase 6; issue #37 (P06-02); interactive implementation decisions recorded in [issue #37 comment](https://github.com/psybers/cornmark/issues/37#issuecomment-7029771872) (API shape, status mapping, save-guard scope) and implemented in PR #100.
- Affected phases: 6 (grading engine), 7 (grading UI), 8 (coordination), 9 (review/export).
- Supersedes: None.
- Superseded by: None.

## Context and problem

P06-01 defined the result models and score math but persisted nothing.
P06-02 must provide the transactional save path: one current
`GradingResult` per (submission version, question), optimistic
`expected_revision` checks, atomic input/score/audit writes, and the
first-save `Assignment.grading_started_at` marker that ADR 0029's
publication guards depend on. Three details needed decisions: whether
create and update share one upsert endpoint or are separate operations,
how draft/graded/reopen is expressed in the request, and which
eligibility rules the save path enforces now versus defers to P06-03.

## Options considered

- **API shape:** (a) a single upsert `PUT`; (b) separate `POST` create
  and `PATCH` update. A `PUT` cannot distinguish "expected revision 0 /
  does not exist yet" from a stale write cleanly and makes the
  first-save race harder to reason about. Separate verbs keep the
  existence check (`POST` → 409 if present) and the CAS check
  (`PATCH` → 409 on mismatch) explicit. **Chosen: (b).**
- **Status mapping:** (a) inferred from payload content; (b) explicit
  `status` field (`draft`/`graded`). Inference cannot express "save
  this draft" vs "mark graded" vs "reopen a graded result to draft"
  unambiguously. **Chosen: (b).** Ordinary edits preserve the stored
  status; explicit `status` transitions set/clear `graded_at`.
- **Save guards:** (a) enforce only "outline published" now; (b) also
  enforce active-attempt eligibility, missing/excluded/import-failed
  distinctions, and replacement acknowledgments now. (b) is P06-03's
  scope per the backlog split and PLAN.md's phase ordering. **Chosen:
  (a)** — eligibility remains P06-03; any course member may grade any
  persisted version/question of a published assignment.

## Decision

- `POST .../grading/results/` creates the first result for
  `(submission_version_id, question_id)` with `expected_revision: 0`;
  `PATCH .../grading/results/{id}/` updates under
  `expected_revision` CAS. Both reject unknown fields including
  client-supplied `score`; the server always recomputes via
  `compute_score` (ADR 0030).
- Every save runs in one transaction under `select_for_update` on the
  `Assignment` row — the same lock `_lock_assignment` gives every
  outline/rubric/publication mutation — so a first save cannot race a
  configuration change. The transaction verifies a published outline
  exists, resolves effective inputs (absent PATCH fields keep stored
  values), recomputes the score, bumps `revision`, rewrites selected
  items from the authoritative computation, appends a
  `GradingResultEntry` audit row (`before`/`after` snapshots), and sets
  `grading_started_at` when unset — all atomically.
- Concurrent same-revision writes serialize on the result row lock;
  the loser sees the bumped revision and returns 409. Concurrent first
  creates serialize on the assignment lock; the loser sees the
  committed row and returns 409 (the unique `(version, question)`
  constraint is the final backstop).
- Stale-revision and duplicate-create conflicts carry the current
  authorized result document: `ConflictError` accepts an optional
  `payload` dict merged into the error envelope, and the grading
  service attaches `{"result": result_document(...)}`. The 409 is
  documented per-operation via `GradingResultConflict` (envelope +
  optional `result`), satisfying PLAN.md's "409 with the current
  authorized result/revision" without a separate read endpoint.
- Status is explicit: `draft`/`graded` only. Graded→graded edits keep
  `graded_at`; graded→draft clears it; draft→graded stamps it. A graded
  zero is a valid graded result.

## Rationale

The assignment row lock is the single serialization point both
configuration writers and the first grading save already share
(ADR 0029), so no new lock ordering is introduced. CAS on `revision`
rather than timestamps gives a stable, client-verifiable token and
matches PLAN.md's "transactional compare-and-swap" wording. Storing
only the winning write plus append-only `before`/`after` snapshots keeps
current state and history consistent by construction — they commit in
the same transaction or not at all.

## Consequences

- Stale writes return 409 with the current revision in the message;
  clients must reload and reapply local edits explicitly — never
  silently overwritten.
- Once any result exists for an assignment, `grading_started_at` is set
  and publish/unpublish/outline/rubric mutations all reject — grading
  cannot race configuration drift.
- Eligibility restrictions (unconfirmed packets, excluded/missing
  versions, replacement acknowledgments) are NOT enforced here; P06-03
  adds them before Phase 7's UI depends on them.
- No read/list endpoint for results or audit history ships in P06-02;
  the grading UI (Phase 7) will need list/history endpoints — flagged
  for that phase rather than added speculatively.

## Affected gates

Phase 6 gate (P06-GATE, issue #40): CAS conflict behavior, atomic
audit, and first-save publication lock are proven here with
PostgreSQL independent-connection tests; eligibility proofs remain
P06-03's obligation.
