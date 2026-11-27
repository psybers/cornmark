# ADR 0026: Minimal outline publication guard ahead of P05-03

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 publish rule ("a published outline has at least one positive-point leaf … a leaf total equal to the LMS assignment maximum; a mismatch blocks publishing/export"), Phase 4 gate ("an LMS-total mismatch is visible and cannot be published"), Phase 5 tasks; issue [#31 (P04-GATE)](https://github.com/psybers/cornmark/issues/31) deadlock resolution.
- Affected phases: 4 (gate criterion); 5 builds the full publication model on top.
- Supersedes: None (narrows the deferral recorded in ADR 0025).
- Superseded by: None.

## Context and problem

The Phase 4 gate requires that an LMS-total mismatch "cannot be
published", but PLAN.md places publication ("Publish grading setup",
immutable configuration revisions, rubric/manual readiness) in Phase 5
— and every Phase 5 issue is transitively blocked by the Phase 4 gate
issue. Strictly deferring enforcement to P05-03 deadlocked the backlog:
#31 could not pass without work that #31 itself blocked.

The user resolved the deadlock by authorizing a minimal publish guard
now, with the full immutable-revision machinery still deferred.

## Options considered

- **Keep the strict deferral** — gate stays open until P05-03; Phase 5
  never starts. Rejected: circular blocker, no path forward.
- **Close #31 recording the criterion as deferred to P05-GATE** —
  rejected: retroactively weakens an explicit gate criterion.
- **Full P05-03 publication now** — immutable revisions, rubric
  readiness, unpublish rules: too large and depends on P05-01/P05-02
  models that do not exist yet.
- **Minimal guard: a publish endpoint that validates the outline and
  locks draft edits until unpublish** — the smallest real enforcement
  of the gate criterion.

## Decision

`apps/assignments` gains `OutlinePublication` (one-to-one with
`Assignment`; `published_at`, `published_by`). `POST
.../outline/publish/` runs the whole-outline validation under the
assignment lock and records publication; `DELETE` on the same path
unpublishes. Publishing rejects — with an actionable 400 listing every
blocker — outlines with no leaf questions, unpointed leaves, a
non-positive leaf total, or `points_match == false`. While a
publication record exists, `create_question`/`update_question`/
`delete_question` raise 409 until the setup is unpublished, so the
published state cannot silently diverge from the draft.

Explicitly out of scope (unchanged deferrals): immutable published
revisions and revision snapshots (P05-03), rubric item/manual-score
readiness checks (P05-01/P05-03), and the grading-aware unpublish guard
("unpublish/edit only before grading begins" — no grading exists yet,
so unpublish is currently unconditional; P05-03/P06 tighten it).

## Rationale

The gate criterion is about the *ability to publish a mismatched
outline*, not about revision immutability. A validated publish record
plus an edit lock is the smallest honest enforcement: it persists real
state, rejects the prohibited transition server-side, and gives the UI
a truthful published/locked state. Building it in `apps/assignments`
keeps publication next to the invariants it protects; P05-03 can
replace the single record with revision entities without changing the
endpoint contract.

## Consequences and tradeoffs

- The Phase 4 gate's publish criterion is now enforced and tested
  (service + API tests, live browser evidence); #31 can close.
- Publish/unpublish is instructor-only; reads still expose
  `published_at`/`published_by_email` to all course members.
- Republishing refreshes the timestamp; there is exactly one active
  publication record per assignment until P05-03 introduces revisions.
- The edit lock is coarser than final semantics: P05-03 must decide
  whether published drafts stay editable behind an unpublish step or
  revisions decouple draft from published state. The current lock
  matches PLAN.md's "unpublish and edit" wording.
- `OutlinePublication` will likely be superseded or extended by the
  P05-03 revision model; the migration is additive and cheap to evolve.
