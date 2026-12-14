# ADR 0022: Packet-to-enrollment confirmation and submission creation

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 (verification workflow,
  transactional confirmation, collision rule, exclusion), §6 Phase 3
  task 3B/3C; Issue #24 (P03-04) — manual matching path before OCR;
  [ADR 0021](0021-scan-batch-packet-splitting.md) for packet provenance.
- Affected phases: 3 (task 3B UI groundwork, gate); phases 6/9 consume
  the confirmed submissions for grading/export.
- Supersedes: None.
- Superseded by: partially [ADR 0077](0077-remove-packet-exclusion.md) —
  the `excluded` packet status, exclusion reason fields, exclude
  endpoint/bulk action, and exclusion UI were removed; the
  confirmation/collision/audit model stands.
- Amended by: [ADR 0129](0129-ta-exam-scan-ingestion-and-matching.md) — course TAs share scan-ingestion and packet-matching operational access; template management and post-grading identity correction remain instructor-only.

## Context and problem

Verify Matches must let an instructor confirm each candidate packet to
a roster enrollment (or override/exclude it) before OCR suggestions
exist (P03-05). PLAN.md requires: transactional link + submission
version creation, duplicate-student collision prevention with explicit
resolution, audited identity changes, revision-checked bulk actions,
and unconfirmed packets staying ineligible for grading/export.

Open questions: where match state lives, how confirmation maps to the
existing Submission/SubmissionVersion/SubmissionFile model, how
collisions and overrides are represented, and how bulk actions stay
safe.

## Options considered

1. **Match state on `ExamPacket` + real submission rows (chosen).**
   `status` (candidate/confirmed/excluded), `enrollment`, actor/timestamp
   fields, `match_version` (optimistic concurrency), and append-only
   `match_history` live on the packet. Confirmation creates a
   `Submission` (get-or-create per assignment+enrollment), a
   `SubmissionVersion` (`source_type=uploaded_exam`, `exam_packet` FK
   provenance), and an imported `SubmissionFile` pointing at the
   packet's private PDF — all in one transaction.
2. **Separate `PacketMatch`/`MatchDecision` table.** Rejected: adds a
   join for data that is inherently 1:1 with the packet's current
   state; history is already covered by `match_history` and immutable
   `SubmissionVersion` rows.
3. **Collision enforcement.** Service-level check under row locks plus
   a partial unique constraint `unique_confirmed_packet_per_enrollment`
   on `(assignment, enrollment)` where status=confirmed — defense in
   depth per AGENTS.md. `assignment` is denormalized onto the packet to
   make the constraint expressible.
4. **Override/reassign.** Allowed while ungraded: the packet's prior
   `SubmissionVersion` is marked `superseded` (row preserved), the old
   submission's state is recomputed, and a new version is created on
   the target enrollment's submission. Post-grading correction is the
   dedicated audited instructor flow assigned to Phase 3C per PLAN.md;
   Phases 6/9 cover grading/export integration and recheck evidence.
5. **Bulk actions.** `exam-match-bulk` applies an explicit item list
   `{packet_id, action, enrollment_id?, reason?,
   expected_match_version?}`; each item is independent — stale
   revisions and collisions fail per-item and are reported, never
   silently skipped or blocking siblings.

## Decision

- `ExamPacket.status`: `candidate → confirmed | excluded`. Exclusion
  requires a recorded reason; excluded packets create no submission
  work. Re-confirming an excluded packet clears the exclusion fields.
- `match_version` increments on every mutation; confirm/exclude accept
  `expected_match_version` → 409 on stale (same pattern as template
  revisions).
- Confirmation is idempotent for the same enrollment; switching
  enrollments supersedes the packet's previous version(s) and resyncs
  the old submission state (`MISSING` when no active versions remain,
  never touching `EXCLUDED`).
- `SubmissionVersion.exam_packet` records packet provenance;
  `SubmissionVersion.superseded` marks versions displaced by override.
- Packet PDFs are served to SubmissionFile by reference (`object_key` +
  `sha256` already content-addressed); `size_bytes`/`page_count` are
  recorded at split/reorder time.
- API (instructor-only, course-scoped): packet list with
  status/batch/student-name filters + DRF pagination, confirm, exclude,
  bulk, inline packet PDF, and identity-crop endpoints. The crops
  endpoint cuts the template revision's name/ID regions from packet
  pages — the same evidence OCR consumes in P03-05.
- UI: dedicated Verify Matches page — all candidates across batches,
  status filters, student-name search, per-packet roster search +
  confirm/override, exclusion with reason, packet page thumbnails, full
  PDF preview, identity crops, and bulk confirm/exclude of an
  explicitly selected set — bulk confirm requires a per-packet roster
  assignment in a review panel before the exact set is submitted.

## Consequences

- Confirmed packets immediately produce gradable submission work;
  candidates/excluded produce none — "unconfirmed stays ineligible" is
  structural, not a flag check.
- A new batch adds CANDIDATE packets only; confirmed matches are
  untouched, and verification completeness is derivable (any
  candidate/excluded-without-resolution keeps the step incomplete per
  PLAN.md's completion rule — evaluated by later phases).
- `match_history` + immutable versions + `superseded` give a full audit
  trail without a separate audit table (grading-result audit remains
  Phase 6 scope).
- OCR (P03-05) will write *suggestions* onto candidates; confirmation
  semantics are unchanged — a suggestion never confirms without an
  instructor action.
- Manual bulk confirmation ships in P03-04: the UI collects a
  per-packet enrollment for the selected set and submits confirm items
  with revision checks through `exam-match-bulk`. Only bulk
  confirmation *of OCR suggestions* is deferred to P03-05, where the
  suggestion set exists.

## Verification

- 14 tests in `apps/exams/tests/test_matching.py`: transactional
  confirm (submission/version/file), idempotency, collision 409 +
  service/DB-constraint backing, wrong-course/inactive enrollment
  rejection, stale-version conflict, override supersede + state resync,
  exclusion reason + resync, bulk per-item results, API filters/authz/
  file/crops.
