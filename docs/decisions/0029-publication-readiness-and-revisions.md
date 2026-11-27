# ADR 0029: Publication readiness and immutable configuration revisions (P05-03)

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 publish rule ("published configuration is immutable; unpublishing is allowed only before grading exists; serialize configuration changes against the first save"), Phase 5 tasks and gate; issue [#34 (P05-03)](https://github.com/psybers/cornmark/issues/34); supersedes the deferral notes in ADR 0026.
- Affected phases: 5 (publication), 6 (grading consumes revisions; first-save locking).
- Supersedes: the "immutable revisions remain P05-03" deferral in ADR 0025/0026 (those ADRs stay valid for the minimal-guard history).
- Superseded by: None.

## Context and problem

ADR 0026 added a minimal publish guard so the Phase 4 gate could pass:
single `OutlinePublication` row, whole-outline validation, edit lock.
P05-03 must deliver the real semantics: whole-assignment readiness
(rubric/manual per leaf), immutable published *revisions*, and
grading-aware unpublish — plus the serialization seam P06-02's first
grading save needs.

Open choices: how revisions are stored, what "rubric ready" means, and
how unpublish learns grading has begun before the grading app exists.

## Options considered

- **Normalized revision tables** (revision → question/rubric rows) —
  faithful to the aspirational PLAN.md entity list but duplicates the
  whole configuration model and every invariant for data that is only
  ever read as a unit.
- **JSON snapshot per publish** (chosen) — one immutable document per
  revision capturing questions + rubric trees; simple, self-contained,
  and exactly what P06 needs to validate selections against.
- **Overwrite a single snapshot** — loses history; audit entries could
  not retain meaning across republishes. Rejected.
- **Rubric readiness**: any entry vs ≥1 *item* — groups organize but
  never score, so a group-only leaf is still incomplete. Chosen: leaf
  ready iff `scoring_mode == "manual"` or ≥1 item entry.
- **Grading-aware unpublish before P06**: a `_grading_started()` seam
  returning `False` (no grading app exists) vs a persisted marker vs
  inventing a placeholder model. Chosen: `Assignment.grading_started_at`
  — a real nullable timestamp P06-02 sets atomically with the first
  saved grading result under the same row lock, so the guard is
  enforceable and testable today rather than a hardcoded `False`.

## Decision

- New `ConfigurationRevision` model: `assignment`, `revision`
  (unique per assignment, increments per publish), `snapshot`
  (JSONField), `published_at`/`published_by`. Rows are append-only —
  application code never updates or deletes them; admin is read-only.
- `OutlinePublication.active_revision` FK points at the in-force
  revision (nullable for pre-P05-03 rows). `publish_outline` validates
  under the assignment row lock, then creates revision N+1 and links
  it — concurrent publishes serialize on the lock.
- `configuration_snapshot()` captures a self-contained document:
  assignment id, LMS `points_possible`, and every question's id,
  parent, title, points, position, scoring mode, manual base, bounds
  flags, plus each leaf's rubric entry tree in DFS order.
- `_publication_blockers` gains the rubric-readiness check; the same
  blockers are exposed read-only as `summary.publish_blockers` and per
  leaf as `rubric_ready` (null on parents) in the outline document, and
  `ready` in the rubric document — the UI derives completion state
  without attempting a publish.
- `Assignment.grading_started_at` (migration `lms/0008`) is the
  grading-begun marker. `_grading_started()` reads it; both
  `publish_outline` and `unpublish_outline` refresh the locked row and
  raise 409 once set — publish is guarded too so a republish cannot
  drift the in-force revision after grading begins. P06-02 MUST set
  the flag atomically with the first saved grading result inside
  `_lock_assignment`; that shared row lock is the "serialize
  configuration changes against the first save" mechanism. All config
  mutations — publish, unpublish, outline/rubric edits, copy — already
  take the same lock.
- Republish after unpublish+edit appends revision N+1; earlier
  revisions remain byte-identical, so scores/audit saved against a
  revision keep their meaning.

## Rationale

A JSON snapshot is the proportionate model: published configuration is
only ever consumed as a whole (grading validates selections against
it), it avoids duplicating every domain invariant into revision tables,
and it is trivially auditable. Exposing readiness in the outline
summary lets the UI show publish blockers proactively instead of only
surfacing them on a failed POST. The `_grading_started` seam keeps the
grading-aware rule honest without a fake model.

## Consequences and tradeoffs

- Draft edits still mutate live `Question`/`RubricEntry` rows after
  unpublish; revisions are snapshots, not live pointers — P06 must read
  the snapshot (or re-publish) for authoritative config, which the
  snapshot's self-contained IDs support.
- Legacy `OutlinePublication` rows have `active_revision = NULL`; the
  next publish backfills revision 1. Acceptable for demo data.
- The guard is only as strong as P06-02's discipline: the first
  grading save must set `grading_started_at` in the same transaction
  as the result write, under `_lock_assignment`. If it does not, a
  config change could slip between the first save and the flag —
  flagged as a P06-02 acceptance obligation.
- Snapshot size grows with outline size; fine for exam-scale outlines.
- Group-only rubrics do not satisfy readiness; instructors must add an
  item or switch to manual.

## Verification

- `pytest apps/assignments` — 74 passed (6 new: readiness matrix incl.
  group-only rejection and manual leaf, immutable revision append +
  snapshot integrity across edit/republish, outline-doc readiness/
  blockers/revision fields, rubric-doc `ready` flag, grading-started
  publish/unpublish lock at service + API level; existing publish
  tests updated to configure rubrics).
- Frontend: 50 vitest tests (1 new publish-blockers/badge test);
  tsc/lint/build clean; OpenAPI + `schema.d.ts` regenerated.
- Full backend suite and live browser evidence recorded in
  docs/PROGRESS.md.

## References

- [PLAN.md](../../PLAN.md) §3, Phase 5; issue [#34](https://github.com/psybers/cornmark/issues/34).
- ADR 0026 (minimal guard this supersedes), ADR 0027 (rubric model),
  ADR 0028 (copy semantics).
- `backend/apps/assignments/{models,services,api}.py`,
  `frontend/src/pages/OutlinePage.tsx`, `frontend/src/components/RubricPanel.tsx`.
- Phase evidence: [docs/PROGRESS.md](../PROGRESS.md).

## Affected gates

Phase 5 gate criteria "valid configuration publishes; incomplete leaves
fail" — implementation evidence recorded; gate verdict belongs to
P05-GATE (#35).
