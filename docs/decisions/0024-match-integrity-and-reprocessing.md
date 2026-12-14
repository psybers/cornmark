# ADR 0024: Match-integrity audit, derived verification state, and revision-scoped OCR evidence

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 (match verification rules,
  template revisioning), §6 Phase 3 task 3C; [ARCHITECTURE.md]
  (../../ARCHITECTURE.md) uploaded-exams section; [TESTING.md]
  (../../TESTING.md) exams-and-matching section; [ADR 0022]
  (0022-packet-match-confirmation.md); [ADR 0023]
  (0023-local-ocr-suggestions.md); Issue #26 (P03-06).
- Affected phases: 3 (task 3C, gate); phases 6/9 consume confirmed
  submissions only.
- Supersedes: None.
- Superseded by: partially [ADR 0077](0077-remove-packet-exclusion.md) —
  the `excluded` verification-rollup count was removed with the packet
  exclusion state; the derived-rollup, audit-trail, and
  revision-scoped-evidence decisions stand.
- Amended by: [ADR 0129](0129-ta-exam-scan-ingestion-and-matching.md) — course TAs share scan-ingestion and packet-matching operational access; template management and post-grading identity correction remain instructor-only.

## Context and problem

P03-04 shipped confirm/override/exclude with optimistic concurrency,
collision prevention, and append-only `match_history`; P03-05 added
revision-scoped `IdentityRead` rows and suggestion blobs. P03-06 must
complete ingestion integrity without silently changing confirmed work:

- Instructor match overrides need an auditable, API-visible trail.
- Verification completeness must be explicit: a later batch reopens it
  while prior confirmed packets stay usable, and exclusions carry
  reasons.
- Template reprocessing must produce reviewable proposals (fresh OCR
  suggestions for candidates) rather than replacing confirmed matches.

Open questions: where verification state lives, how stale OCR evidence
is treated after a template revision, and how much audit surface the
API exposes.

## Options considered

1. **Derived verification rollup + revision-scoped suggestion evidence
   (chosen).** `GET .../exam-verification/` computes
   `{total, candidate, confirmed, excluded, all_candidates_resolved,
   complete}` from packet statuses on every request — no stored flag to
   drift. `all_candidates_resolved` is true iff no candidates remain;
   `complete` follows the PLAN.md Verify Matches rule — at least one
   confirmed student packet AND every candidate confirmed or explicitly
   excluded — so an empty or all-excluded assignment is resolved but
   not complete. New batches add candidates and reopen verification
   automatically. `compute_packet_suggestion` counts only
   `IdentityRead` rows produced under the template's *current*
   revision; superseded-revision reads — which remain only until the
   next OCR run replaces a packet's reads wholesale — are ignored as
   evidence (`stale_reads` recorded in the suggestion blob).
   The packet list exposes `match_history` (the existing append-only
   audit trail) and a `suggestion_stale` flag comparing the blob's
   `template_revision` to the current revision.
2. **Stored `verification_status`/`verified_at` fields on the
   assignment.** Rejected: a second source of truth that must be
   maintained by every mutation path (confirm, exclude, batch split,
   reorder, template revision); derivation cannot drift.
3. **Keep using all reads regardless of revision.** Rejected: after a
   template revision changes identity regions, old crops describe
   different geometry; treating them as current evidence could suggest
   against the wrong pixels. Confirmed packets are unaffected either
   way — they are skipped by the OCR handler — but candidates must be
   re-scanned before their suggestion means anything.
4. **Separate audit/event table for match history.** Rejected for this
   phase: `match_history` is already append-only, actor-stamped, and
   atomic with the state change (ADR 0022); exposing it satisfies the
   audit requirement without a second write path. A dedicated audit
   service remains a later-phase option if cross-entity audit queries
   are needed.

## Decision

- Verification completeness is **derived**, never stored, and split
  into two signals: `all_candidates_resolved` (no candidates remain)
  and `complete` (PLAN.md rule — ≥1 confirmed packet plus all
  candidates resolved). The rollup is instructor-only like every
  ingestion/matching endpoint.
- OCR suggestion evidence is **revision-scoped**: only reads whose
  `template_revision` equals the template's current revision feed
  `compute_packet_suggestion`; stale reads are counted and explained in
  `reasons`, and `suggestion_stale` surfaces the same comparison to the
  UI. Reads are *not* retained across runs — each OCR run replaces a
  packet's `IdentityRead` set wholesale (the established P03-05
  idempotency semantic), so superseded-revision reads survive only
  until reprocessing or for confirmed/excluded packets the handler
  skips. Re-running OCR on re-pended candidates produces fresh
  reviewable proposals; confirmed packets keep their matches,
  submissions, and their last-run reads untouched.
- The append-only `match_history` (action, actor, timestamp, prior
  state, enrollment/reason detail) is exposed read-only on the packet
  list serializer — overrides and exclusions are auditable through the
  same authorized API surface instructors already use.

## Consequences

- New batches automatically reopen verification; no migration or
  backfill needed. The UI banner reflects live counts on every packet
  list load.
- A template revision change marks existing suggestions stale
  (`suggestion_stale`) and re-pends candidates on the next OCR run;
  confirmed packets keep their verified match and immutable submission
  versions — confirmed work is never silently reprocessed.
- `match_history` adds payload to packet list rows; entries are small
  dicts and packet counts per assignment are bounded by roster size.
- Grading/review/export eligibility enforcement remains with the
  later-phase consumers (P06-04+); this ADR only fixes the Phase-3
  verification signal they will consume.

## Verification

- `apps/exams/tests/test_integrity.py` (9 tests): rollup counts and
  reopen-on-new-batch, `complete` requiring ≥1 confirmed packet
  (all-excluded and empty assignments stay incomplete), instructor-only
  authorization (TA 403, non-member 404), confirm/override/exclude
  history contents and API exposure, stale-revision reads excluded from
  suggestions, candidate-only reprocessing with confirmed packets
  untouched, `suggestion_stale` flag, wholesale read replacement per
  revision.
- Full `apps/exams` suite: 111 passed. API drift check clean after
  OpenAPI/TS regeneration.

## Follow-ups

- P06-04: consume `exam-verification` completeness (or packet-status
  counts) when enforcing review-approval/export eligibility.
- Post-grading identity correction integration evidence lands in
  Phases 6/9 per the confirmed Phase-3↔6 dependency.
