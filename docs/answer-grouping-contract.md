# Answer-grouping product contract

This document is the implementation contract for PLAN.md Phases 11–13
(similar-answer grouping, milestone M4). It restates and pins down the
requirements in PLAN.md §3 "Similar-answer grouping", §5 "Answer groups
(uploaded exams)", and §6 Phases 11–13 so that Phase 12 (backend) and
Phase 13 (UI) can be built and reviewed against a single source. Where
this document and PLAN.md appear to differ, PLAN.md governs; any real
conflict must be surfaced, not silently resolved.

Status: **contract defined; recognition quality measured — held-out
pairwise precision 0.915 under the exact-match-key harness stand-in,
below the provisional ≥0.99 bar** (see
`benchmarks/answer-grouping/README.md` "Measured results"). Final
thresholds/datasets await user approval before any release claim.

## 1. Scope and eligibility

Grouping similar answers is a **review and grade-propagation aid only** —
never automatic scoring. It applies to uploaded-scan exams only.

An answer is eligible for grouping analysis only when **all** of the
following hold:

- The exam assignment uses the **uploaded scans** ingestion mode.
  Canvas-imported submissions are unsupported.
- The packet is **confirmed** (identity verified by an instructor).
  Unconfirmed candidates are not analyzed.
- The packet has an **eligible active submission version** — the version
  an analysis would read is the same one grading reads; superseded or
  replaced versions are excluded.
- The selected question is a **leaf question** on the exam.
- The question's template revision marks **exactly one question region**
  on the packet page that holds the answer. Zero regions or multiple
  regions for that question = **unsupported** for that answer (recorded
  distinctly, never silently approximated or merged with another
  region's crop).

Everything else — missing submissions, excluded packets, unconfirmed
candidates — is simply not part of the answer universe for that run and
is accounted for by the existing submission states, not by grouping
statuses.

## 2. Supported answer kinds

Exactly two answer kinds are supported initially; every other kind is
**unsupported** (a first-class accounting state, not an error):

1. **Multiple choice** — the response is a marked
   checkbox/radio-style selection inside the answer region. Option
   boxes are detected once on the blank template's marked question
   region (instructor-reviewable, ADR 0050); per answer, each
   configured option sub-region is scored for student ink and the
   marked set resolves to option identifiers — no answer OCR runs for
   MC (configuration-time template-label OCR is suggestion-only, §8).
   The semantic is the set of selected option identifiers. A response
   selecting zero options is blank; a response with ink but no marked
   option, or multiple marks on a single-choice question, is
   unreadable; a written letter/number with no marked box is likewise
   unreadable (written-choice OCR resolution is deferred).
2. **Short answer**, including mathematical expressions where
   equivalence is established under the conservative rules in §4
   (e.g. `0.5` = `1/2` under exact rational arithmetic).

The answer kind is a **per-question configuration** chosen by the
instructor/TA when setting up or first running an analysis (see §8). It
is pinned into the run; changing it marks the run stale (§7).

## 3. Answer categories and review statuses

Every eligible answer is accounted for **exactly once** per run in
exactly one of these states. The states are distinct from each other and
from missing submissions:

| Status | Meaning |
| --- | --- |
| `grouped` | The answer is a member of a finalized or proposed candidate group. Carries its group id, position, and whether the group is machine-proposed or manually created/reviewed. |
| `ungrouped` | The answer was processed successfully but belongs to no group — an explicit outcome, not an omission. Normal and expected (partial grouping is the common case). |
| `blank` | Crop-quality assessment determined the answer region contains no response (e.g. empty box, whitespace strokes below threshold). Blank is a quality assessment result — it is **never** inferred from recognition failure alone. |
| `unreadable` | A response is visibly present but cannot be recognized into a comparable representation (illegible handwriting, unparseable marks, ambiguous choice marks). Distinct from blank and from `failed`. |
| `unsupported` | The answer's kind or context is outside the supported scope: non-MC/non-short-answer question types, Canvas-imported submissions, unconfirmed packets, or questions without exactly one marked region. Recorded per answer so omissions stay visible. |
| `failed` | Processing itself failed for this answer (crop extraction error, recognizer crash, timeout) — an operational failure, retryable, distinct from content judgments like unreadable/blank. |

Rules:

- The six states plus "not eligible / not in universe" partition the
  eligible answer set exactly once per run; a run's accounting must
  reconcile (every eligible answer appears in exactly one bucket).
- Blank detection runs **before** recognition; a blank answer is never
  sent to the recognizer and never produces a recognition record.
- `unreadable`, `blank`, `unsupported`, and `failed` answers remain
  visible in the Answer groups view and are distinguishable there;
  they are never hidden inside group lists.
- These statuses describe *analysis outcomes*. They do not create,
  modify, or imply grading results.

## 4. Equivalence rules (conservative)

Grouping compares **safe normalized representations**, never raw
pixels and never fuzzy string similarity:

- **Multiple choice:** equivalence is equality of the resolved option
  set. `{"B"}` equals `{"B"}`; `{"B","C"}` differs from `{"B"}`;
  selection order is irrelevant. Options are identified by the
  configured mark-region array position (reading order maps to
  `options` order); only sub-regions whose measured mark score reaches
  the pipeline threshold count as selected, so stray pen strokes
  outside every option box never merge answers.
- **Short answer — exact normalized text:** after documented
  normalization (case policy per answer-type config, whitespace
  collapse, Unicode normalization), identical normalized strings are
  equivalent.
- **Short answer — stated result:** when recognized text shows work
  ending in `= <result>` and the post-`=` segment parses under the
  math rules below, the stated result is the comparable answer
  (grouping-v4+, ADR 0056); otherwise the whole normalized string is
  used.
- **Short answer — mathematical expressions:** equivalence only where
  semantics are established under explicitly supported assumptions —
  e.g. exact rational arithmetic establishes `1/2` = `0.5`. The
  comparator must **never** conflate differing domains, units,
  variables, signs, or constraints; `1/2` ≠ `2`, `x/2` ≠ `0.5x` unless
  the question's stated assumptions license it, and units (`5 m` vs
  `5 cm`) are never equivalent. Recognized text is data — it is never
  executed.
- **No transitive chaining:** similarity may propose pairs, but a
  merge may not form solely because A~B and B~C without A and C being
  equivalent under the rules above. Machine groups are proposals;
  uncertain members stay visibly uncertain.
- Questions requiring method-based or multi-step distinctions stay
  individually reviewed — the pipeline does not attempt to prove
  reasoning equivalence.
- The **image remains the source of truth**: recognition confidence is
  evidence shown to the reviewer, not proof of equivalence.

## 5. Runs, staleness, and re-runs

An analysis is a persisted **run** scoped to one exam assignment and
one leaf question. Each run pins:

- the submission-version checksum of every analyzed packet,
- the question id and its answer kind/recognizer configuration,
- the template revision and marked question region used,
- the recognizer/processing/model versions.

Staleness rules:

- Any change to packet membership, submission version, template
  revision, question region, answer kind, or recognizer configuration
  marks affected runs **stale**. Stale results remain visible but are
  surfaced with a stale notice in the UI; they are never silently
  presented as current.
- Re-running creates a **new** run. It never silently overwrites
  reviewed manual groupings: prior runs and their groups are
  preserved, and manual group structure reviewed under an earlier run
  is carried forward as proposals-to-review rather than mutated.
- Manual group edits are attributed to their run lineage; the UI must
  be able to show which run/config produced the suggestions a reviewer
  is acting on.

## 6. Permissions

- **Instructors and course TAs** may start, cancel, retry, and view
  analyses in the Answer groups view, and edit groups (merge, split,
  move, label, delete), including creating manual groups with no
  machine suggestion.
  Deleting a group returns its members to `ungrouped`; per-answer
  grading results are untouched. An explicit move (single answer or
  a bulk "Move selected to" selection) may place even a
  non-comparable answer (blank/unreadable/unsupported/failed) into a
  group — the reviewer can override the machine outcome. Creating a
  manual group may likewise be seeded from selected non-comparable
  answers under the same override rule. A bulk move
  is atomic: every touched group's revision is checked and the moved
  members are reassigned in one audited `move` edit; a source group
  emptied by the move is deleted.
- All authorization is server-side per PLAN.md §4: every run action,
  crop/thumbnail request, recognition-evidence read, and group edit is
  course-scoped. Generic course job create/cancel endpoints remain
  instructor-only, but answer-grouping run start/cancel/retry is shared
  with TAs per ADR 0127. TAs otherwise have no setup/membership/export
  privileges; this feature adds none.
- Only superadmin-created users and roster-linked learners exist;
  students have no access to grouping data.

## 7. Manual-edit concurrency

- Group edits (create/merge/split/move/bulk-move/label/delete,
  membership changes) use **revision-checked saves**: each edit
  carries the revision(s) it was based on; a stale revision returns a
  conflict and never silently overwrites another editor's or run's
  changes. Bulk moves check the revision of every touched group.
- On conflict the client preserves local input for explicit
  resolution — same semantics as grading-result saves.
- Manual groups are first-class: a reviewer can group entirely by hand
  with zero machine suggestions, and machine-proposed groups remain
  editable proposals until a human finalizes them.
- Answer-selection checkboxes — split-member selection inside a group
  and answer selection under "Other answers" (ungrouped answers for
  manual-group creation, non-comparable answers for bulk moves and
  manual-group creation) — support
  shift+click range toggling: a plain click toggles one answer and
  anchors the range; shift+click applies the clicked answer's toggled
  state to every answer between the anchor and the click, so a selected
  range is deselected by repeating the gesture on a selected answer.
- A finalized group is the unit the grading workspace presents; see §9.

## 8. Per-question recognizer/answer-type selection

- The answer kind (§2) and recognizer choice are configured **per leaf
  question**, not globally. Configuration lives with the question's
  exam/template data and is pinned into each run.
- For multiple choice, the configuration additionally holds the
  **option mark-regions**: normalized rects inside the marked question
  region, one per option in `options` order. Instructors may
  auto-detect candidates from the blank template render, then move,
  resize, add, or remove regions before saving and re-running
  analysis; region edits are ordinary config changes (§5 staleness).
  As a first-visit convenience, when a question still has the default
  (never-saved) configuration the Answer groups page runs this
  detection on first load (at most once per question per page view)
  and, if a plausible option set is found (2–26 boxes), saves it
  directly as the multiple-choice configuration with option
  identifiers suggested by OCR on the blank template's label strips
  (generated letters fill any gaps); the result remains fully
  instructor-editable, detection failure or an implausible count leaves
  the defaults untouched, and concurrent config writes resolve through
  the normal CAS.
- Recognizers run **locally** — no external model APIs and no runtime
  model downloads of student data (PLAN.md §3). The recognizer bake-off
  and selection are Phase 11 deliverables recorded in a numbered ADR.
- The manual-only baseline (no machine grouping, human groups only) is
  a supported configuration and must remain usable when recognition
  fails or is disabled.

## 9. Group grading flow

- Groups are **finalized before grading**. Partial grouping is normal:
  grouped answers grade as units; ungrouped answers grade individually
  like any other answer.
- Grading a finalized group applies one grade to every member, but the
  write path fans out to each member's own `GradingResult` with its
  own audit entries through the standard transactional save path —
  there is no group-level score. A member whose locked current result
  already exactly matches the applied inputs and recomputed score is
  treated as already applied and is not rewritten, so applying an
  individual grade to the whole group cannot append a duplicate no-op
  audit entry for that answer.
- Every member result remains independently editable and overridable
  at any time; later group-membership edits never rewrite
  already-saved member scores.
- Groups carry no score and do not affect review approval or export
  eligibility in any way.

## 10. Privacy, crops, and retention

- Answer crops and recognition text receive the **same** private
  storage, course-authorization, encryption, and retention protections
  as identity crops (PLAN.md §3/§4).
- **Identity crops are never accessed or mixed into answer analysis** —
  the answer pipeline reads only the marked question region of
  confirmed packets. Question regions are never identity/OCR-identity
  evidence.
- Crop previews expose alignment problems before analysis; thumbnails
  in the Answer groups view are served through the same authorized,
  private endpoints as identity-crop previews.
- Logs, job messages, and audit records must not contain student answer
  text or crop contents beyond record IDs and metadata; task messages
  carry record IDs only.
- The benchmark dataset (§benchmarks) contains no student-identifying
  information beyond the pseudonymous writer/exam/question keys
  defined there; real student scans are never committed to the repo.

## 11. Benchmark and metrics (Phase 11 deliverable)

- The labeled benchmark, its schema, partitioning rules, coverage gap
  analysis, and metric definitions live in
  `benchmarks/answer-grouping/README.md`.
- Provisional quality bar: **≥99% pairwise precision on reviewed
  held-out proposed within-group pairs**, plus reported false-merge
  counts/rates, coverage, recall, abstention, and reviewer effort —
  broken down per answer kind and per printed-vs-handwriting stratum.
- Final thresholds and datasets require **user approval before any
  release claim**. If representative labeled scans are unavailable,
  recognition quality is recorded as **unverified — not a pass**, and
  dependent phases must not proceed on unverified quality claims.
