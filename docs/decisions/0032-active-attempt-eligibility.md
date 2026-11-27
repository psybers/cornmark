# ADR 0032: Active-attempt eligibility, acknowledgment, exclusion, and progress (P06-03)

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 (submission/version rules, concurrency-and-progress) and Phase 6; issue #38 (P06-03); interactive implementation decisions recorded in [issue #38 comment](https://github.com/psybers/cornmark/issues/38#issuecomment-7031243394) (active-version model, pending-replacement grading, mutation scope, non-active saves) and implemented in the phase PR.
- Affected phases: 6 (grading engine), 7 (grading UI), 8 (coordination), 9 (review/export).
- Supersedes: None.
- Superseded by: None.

## Context and problem

P06-02 made result saves transactional but accepted any persisted
version/question. PLAN.md requires grading only against the *active
acknowledged* version, explicit instructor acknowledgment of
replacement attempts, instructor exclusions with recorded reasons, and
progress computed over eligible work with distinct missing/excluded/
import-failed/pending-replacement counts. The schema had
`pending_replacement` (flag) and `SubmissionVersion.superseded` but no
active-version pointer, no exclusion audit fields, and no acknowledgment
record.

## Options considered

- **Active version:** (a) explicit `Submission.active_version` FK
  pointer; (b) derived — newest non-superseded attempt, with the
  previous attempt staying active while `pending_replacement` is set.
  The pointer duplicates derivable state and must be kept in sync with
  every version/supersede/import path; derivation cannot drift. **Chosen:
  (b)** — `services.active_version()` is the single definition.
- **Pending replacement grading:** (a) block all grading for the
  submission; (b) allow only the acknowledged (previous) version;
  (c) allow either. PLAN.md says review/export use "only the active
  acknowledged version" and requires acknowledgment of the *active
  attempt change* — the old attempt remains the acknowledged active
  work until then. **Chosen: (b).**
- **Non-active version saves:** reject with 409; results already saved
  on a version that later becomes non-active are preserved as history
  but immutable. **Chosen: reject.**
- **Mutation scope:** acknowledge-attempt and exclusion endpoints ship
  in P06-03 (instructor-only) because the deliverables require
  acknowledgment and recorded exclusion reasons; read-side progress is
  member-visible.

## Decision

- `active_version(submission)` derives the gradable version: newest
  non-superseded attempt, or the previous one while
  `pending_replacement=True` (the newest awaits acknowledgment). When
  only one non-superseded candidate remains — sync sets the flag on
  total version count, so superseded history can leave a lone
  candidate — there is no acknowledged attempt to fall back to and
  nothing is active until the pending attempt is acknowledged.
- `_save_result` rejects ineligible versions with 409: excluded or
  non-submitted submissions, superseded/non-active versions, the
  pending (unacknowledged) newest attempt, and excused versions.
- Eligibility checks serialize with acknowledgment/exclusion: the save
  transaction locks the assignment row, then the version and
  submission rows (`select_for_update`) before evaluating
  `_version_ineligibility`. Since P06-04, `acknowledge_attempt` and
  `set_submission_exclusion` bump `Assignment.grading_revision`
  *before* taking the submission lock, so every grading-state path
  acquires the assignment row first — the same global order — and no
  cycle exists. A save can therefore never pass its eligibility check
  and commit after an exclusion or acknowledgment lands — proven by
  PostgreSQL independent-connection race tests.
- `POST .../submissions/{id}/acknowledge-attempt/` (instructor) clears
  `pending_replacement` and records `attempt_acknowledged_by/_at`
  (new audit fields, migration 0009); 409 when nothing is pending.
- `POST .../submissions/{id}/exclusion/` `{reason}` (instructor, reason
  required) sets state EXCLUDED plus `excluded_reason/_by/_at`;
  `DELETE` on the same path reinstates, recomputing state from
  non-superseded versions.
- `GET .../grading/progress/` returns aggregate progress: eligible
  active versions × leaf questions as draft/graded/ungraded cells,
  `percent_graded` (null — never a misleading 100% — when the
  denominator is empty), per-question breakdown, separate submission
  counts (eligible/missing/excluded/import_failed/pending_replacement),
  and `refreshed_at`.
- Import-failed submissions with an active version remain eligible
  (the failure is metadata-level, e.g. score precision); they are still
  counted under `import_failed` so the UI can surface them.

## Rationale

Derivation keeps one source of truth for "active" across import,
matching, supersede, and acknowledgment paths — a stored pointer could
silently diverge. Recording acknowledgment/exclusion actor+time+reason
satisfies PLAN.md's audit requirements without a generic event log.
Aggregate progress (not the full cell matrix) is the P06-03 deliverable;
the paginated submission×question matrix is Phase 7 UI scope.

## Consequences

- Once a replacement is imported, only the acknowledged attempt is
  gradable until an instructor acknowledges; old results remain
  readable history but reject further writes.
- Excluded submissions reject grading saves and count separately;
  exclusion is instructor-only and always reasoned.
- `excused` versions are ineligible — Canvas-flagged waived work is not
  graded (eligibility metadata the sync already preserves).
- Phase 7 must build the cell-level status matrix and conflict
  comparison UX on top of these endpoints; review/export (Phase 9)
  consume the same eligibility rules.

## Affected gates

Phase 6 gate (P06-GATE, issue #40): eligibility distinctions, pending
replacement acknowledgment, exclusion reasons, and non-100% empty
progress are now implemented and tested; the gate additionally requires
the Phase 6 domain/concurrency proofs already recorded under P06-01/02.
