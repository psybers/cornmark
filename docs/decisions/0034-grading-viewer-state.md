# ADR 0034: Grading viewer state — per-user saved views and file rotation

- Status: Accepted.
- Source: PLAN.md §3 (ViewerState domain model), PLAN.md §6 Phase 7 / issue #41 (P07-01); implementation in PR closing #41.
- Affected phases: Phase 7 (grading workspace); later review/export phases unaffected.
- Supersedes: None.
- Superseded by: None.

## Context and problem

PLAN.md requires the grading workspace to persist, per user, the last
explicitly saved view — submission file, page, zoom, and a normalized
viewport anchor — keyed by submission version and question, plus a
separate per-user/per-file 90-degree rotation preference that never
mutates the stored PDF. Saved state must restore safely across viewport
sizes, and PDFs must remain private behind authenticated course-scoped
endpoints.

No `ViewerState` model or viewer endpoints existed; no endpoint listed a
submission version's files for the picker.

## Options considered

- Store the whole viewer state (including rotation) on one model keyed
  by (user, version, question): rejected — PLAN.md separates rotation as
  a per-user/per-file preference independent of question.
- Store rotation client-side only (localStorage): rejected — the plan
  requires per-user persistence usable across devices and sessions.
- Add viewer endpoints under the existing grading namespace
  (`.../grading/versions/{id}/...`, `.../grading/files/{id}/...`) with
  the same course-membership authorization as grading saves: selected.
- Expose file bytes through a new grading-scoped download route:
  rejected — the existing authenticated `submission-files` endpoint
  already enforces course membership; reuse keeps one authorization
  path.

## Decision

- `apps.grading.models.ViewerState`: unique (user, version, question);
  fields file, page, zoom, anchor_x/anchor_y normalized 0..1 decimal
  strings; `updated_at`.
- `apps.grading.models.ViewerRotation`: unique (user, file); rotation
  restricted to {0, 90, 180, 270}.
- Endpoints (any course member; non-members 404):
  - `GET .../grading/versions/{version_id}/workspace/` — version identity
    + file list (id, filename, position, page_count, status).
  - `GET/PUT .../grading/versions/{version_id}/view/?question_id=` /
    body `question_id` — read/upsert saved view; validates file belongs
    to the version, page bounds (against `page_count` when known),
    zoom 0<z≤8, anchors 0..1.
  - `GET/PUT .../grading/files/{file_id}/rotation/` — per-user rotation.
- Frontend: `react-pdf` (pdf.js) renders one page at a time against the
  existing private file URL; rotation applies to the render only.
  Normalized anchor restores the same relative page point at viewport
  center regardless of pane size.

## Rationale

Matches PLAN.md's explicit ViewerState shape and the project's
course-scoped authorization and decimal-string API conventions. Keeping
rotation separate honors the "separate user + file rotation preference"
rule and lets different questions on the same file share one rotation.
Reusing the existing file endpoint avoids duplicating private-PDF
authorization.

## Consequences and tradeoffs

- Saved views are upsert-per-key (last explicit save wins); there is no
  history requirement for viewer state.
- `page_count` may be null until file import finishes; page bounds are
  enforced when known and the client also bounds by pdf.js `numPages`.
- pdf.js runs fully client-side; the worker bundle adds frontend weight
  (build chunk-size warning is expected and acceptable for now).
- Pan is implemented as pointer-drag translate inside an overflow-hidden
  viewport — no scroll anchoring complexity; normalized anchors restore
  relative position, not exact scroll offsets.
- Grading-result controls, autosave, and submission navigation remain
  later Phase 7 tasks and are intentionally absent.
