# ADR 0077: Remove packet-level exclusion; unconfirmed candidates are ignored

- Status: Accepted (implemented).
- Source: [PLAN.md](../../PLAN.md) §3 (Verify Matches workflow and
  completion rules); user-directed simplification 2026-11-23 (UI exclude
  actions dropped in `45f9418`; unconfirmed-packets-ignored semantics in
  `4e5988c`, which amended PLAN.md); this removal.
- Affected phases: 3 (Verify Matches), 9 (review approval/export
  blockers).
- Supersedes: the packet-exclusion parts of
  [ADR 0022](0022-packet-match-confirmation.md) — `PacketStatus.EXCLUDED`,
  `exclude_packet`, the exclude endpoint/bulk action, and exclusion UI;
  and the `excluded` count in the verification rollup described by
  [ADR 0024](0024-match-integrity-and-reprocessing.md). Confirmation,
  collision, audit, and reprocessing decisions in both ADRs stand.
- Superseded by: None.

## Context and problem

P03-04 gave `ExamPacket` three states — candidate, confirmed, excluded —
where exclusion required a recorded reason and counted toward "all
candidates resolved" for Verify Matches completion. On 2026-11-23 the
exclude actions were removed from the Verify Matches UI on the grounds
that packets which should not count can simply be left unconfirmed
(they are never gradable), and PLAN.md was amended so unconfirmed
candidates are ignored for grading and do not block review approval or
export — only scan batches still queued/processing or failed mid-split
block. That left the excluded state reachable only through a
direct API call: dead UI (filter tab, banner counts, reason display),
dead client function, and an API surface no product flow uses.

## Options considered

1. **Keep the state, API-only (rejected).** The exclude endpoint,
   bulk action, model fields, and status choice remain functional for
   hypothetical future use. Rejected: an instructor-only write path
   that creates a state the UI cannot create, display, or undo is
  contract surface without product value, and it keeps the
  "reviewed and rejected with a reason" semantics alive only in tests.
2. **Restore the exclude UI (rejected).** Re-adding per-packet/bulk
   exclude would revive the recorded-reason audit for junk packets
   (blank pages, duplicate scans, wrong exam version). Rejected by the
   2026-11-23 direction: unconfirmed packets are already ignored for
   grading, so exclusion buys only a label, not behavior.
3. **Full removal (chosen).** Delete the status, fields, service,
   endpoints, bulk action, client function, UI branches, and rollup
   count; migrate any existing `excluded` rows to `candidate`.

## Decision

- `ExamPacket.status` is `candidate | confirmed` only. There is no
  packet exclusion: an instructor marks a packet as not counting by
  leaving it unconfirmed, which is already ignored for grading and
  never blocks review approval/export.
- Removed: `PacketStatus.EXCLUDED`, `excluded_reason`/`excluded_by`/
  `excluded_at` fields, `matching.exclude_packet`, the
  `POST .../exam-packets/<id>/exclude/` endpoint, the `exclude` bulk
  action (bulk now accepts `confirm`/`unconfirm` only), the `excluded`
  verification-rollup count, `excludeExamPacket` in the TS client, and
  the Excluded filter/banner/card display in Verify Matches.
- `all_candidates_resolved` now means every packet is confirmed;
  `complete` is unchanged (≥1 confirmed packet and no unresolved scan
  batch).
- `match_history` is append-only: historical `exclude` entries on old
  rows are preserved as audit data even though no new ones are written.
- Submission-level exclusion (`Submission.State.EXCLUDED` with recorded
  reason, reinstate flow) is a different feature and is unchanged.

## Rationale

The product rule is now "confirm what counts; ignore the rest." A third
state added a write path, audit fields, a filter, and rollup semantics
for a distinction that changes no downstream behavior — unconfirmed and
excluded packets were already identical everywhere that matters
(no submission, no grading, no export, no blocker). Removing it shrinks
the contract and removes a state instructors could reach only via raw
API calls.

## Consequences and tradeoffs

- Migration `exams.0008` converts any `status="excluded"` rows to
  `candidate` before dropping the fields — they become ordinary
  unconfirmed packets (ignored for grading). `match_history` keeps the
  historical exclude entries.
- Lost capability: there is no longer any way to record *why* a packet
  was judged not to count (e.g. "blank scan", "wrong version"). The
  packet simply stays in the Unmatched filter. Accepted per the
  2026-11-23 direction; if a recorded-rejection need emerges it should
  be designed deliberately (e.g. a note field) rather than reviving
  the excluded status.
- Contract change: `exam-verification` drops `excluded`;
  `ExamPacketMatch` drops `excluded_reason`; the packet `status` enum
  and bulk `action` enum narrow. OpenAPI/TS types regenerated; the
  drift check is the guard.
- Tests updated: exclude service/API/bulk coverage removed or converted
  to unconfirm paths; the removed endpoint is asserted to 404;
  verification-rollup expectations updated.
