# ADR 0111: Per-question allowed file types for quiz file uploads

- Status: Accepted (implementation on branch `quiz-file-upload-types`).
- Source: User request — instructors should be able to restrict which
  file types a `file_upload` quiz question accepts, enforced in the
  learner interface.
- Affected phases: M8 quizzes (Phases 26–27 surfaces; no gate change).
- Supersedes: None.
- Superseded by: None.

## Context and problem

`file_upload` leaf questions previously accepted a single global set
of file types (PDF, common images, CSV, text/Markdown, and Office
documents) for every question. Instructors need per-question control —
e.g. "PDF only" for a lab report — and learners need to see and be held
to that restriction before and during upload.

## Options considered

- **Free-form MIME type / extension entry.** Rejected: arbitrary
  instructor-supplied types would let staff-configured questions admit
  active content (HTML/SVG) into files staff later download, and free
  text invites inconsistent tokens.
- **Per-question subset of a fixed catalog (chosen).** A bounded set of
  canonical file-type tokens; instructors can only narrow the globally
  supported set, never widen it.
- **Extension-only enforcement.** Rejected as sole mechanism: extensions
  are trivially spoofed. The existing detected-type + magic-byte checks
  remain authoritative; the allowlist is checked against the detected
  type.

## Decision

- `QuizQuestion.allowed_file_types` (JSON list) stores canonical tokens
  from `FILE_UPLOAD_TYPE_CATALOG` in `apps.quizzes.services`: `csv`,
  `docx`, `gif`, `jpeg`, `md`, `pdf`, `png`, `pptx`, `txt`, `webp`,
  `xlsx`. `jpeg` covers both `.jpg` and `.jpeg` filenames
  (`FILE_TYPE_ALIASES`). `null`/unset means the full catalog — the
  default at authoring time, so instructors typically narrow.
- The field is validated with the rest of the leaf payload: only
  `file_upload` leaves may carry it, it must be a non-empty subset of
  the catalog, and type changes clear or re-validate it like the other
  leaf fields. It is not part of `expected` (file uploads stay manually
  graded).
- `save_response_file` rejects uploads whose *detected* type token is
  not in the question's list, before magic-byte verification and before
  any bytes are stored. The global extension allowlist and size cap are
  unchanged and still apply — the per-question list can only restrict.
- The learner-safe question document exposes `allowed_file_types`; the
  learner UI sets the file input's `accept` attribute from it, shows an
  "Accepted files" hint, and pre-checks the chosen filename client-side
  (a hint only — the server re-validates). Server rejections surface
  the field error to the learner.
- The staff question editor shows the allowed types as removable chips
  with a datalist-autocomplete input restricted to the catalog.

## Rationale

A fixed catalog keeps the staff-download safety posture of the existing
global allowlist while giving instructors the narrowing control they
asked for. Checking the detected type (not the claimed extension) keeps
the enforcement honest; storing an explicit sorted list per question
makes the authoring-time choice durable if the catalog later grows.

## Consequences and tradeoffs

- Existing `file_upload` questions created before this change have
  `allowed_file_types = null`, which the upload path treats as "all
  supported types" — behavior is unchanged for them. New questions
  store the explicit full catalog by default.
- Restricting types after learners have already uploaded is not
  possible through normal config locks (question edits require
  unpublished/no-attempt state), so stored answers are never
  retroactively invalidated.
- Client-side `accept`/filename checks are UX only; the authoritative
  enforcement is server-side in `save_response_file`.
- Affected docs: PLAN.md quiz bullet (file-upload validation now
  includes per-question allowed types), help articles for staff/learner
  quiz surfaces.
