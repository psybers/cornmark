# ADR 0087: Post-release quiz answer keys for auto-gradable items

- Status: Accepted.
- Source: User request — once quiz grades are released, the student view should show the answer for any autograded items; PLAN.md quiz release rule.
- Affected phases: M8 Phases 27–29 (attempt document, learner quiz UI, release semantics).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Quiz release already exposes per-question scores, comments, totals, and regrade state only after `QuizRelease` exists **and** the learner's attempt is `submitted` (ADR 0083). Learners had no way to see what the configured correct answer was for automatically scored items, which makes released scores harder to review before filing a regrade request.

The answer keys are sensitive while a quiz is open or unsubmitted: exposing them earlier would create a correctness oracle. The learner question document and staff student preview intentionally strip `expected`, `is_correct`, points, and ordering/matching keys, so the reveal must not weaken those surfaces.

## Options considered

- **Attach keys to the learner question document.** Rejected: the detail endpoint is shared by the live quiz page and staff preview, and it is fetched independently of attempt state. Gating there would either leak keys to in-progress attempts or require the detail view to resolve attempt state redundantly.
- **Attach keys to each grade row.** Considered: grades are already release-gated per question. Rejected as the primary shape because the key belongs to the question configuration, not to one attempt's grade provenance; a top-level map also covers auto-gradable leaves whose final grade was manually overridden or excluded.
- **Reveal only grades whose `source` is `auto`.** Rejected: "autograded items" describes questions configured for automatic grading. Manual overrides, comments, and exclusions are grading outcomes on the same keyed question; hiding the configured key for those rows would make the released review view inconsistent.
- **Return raw `expected` plus option correctness.** Rejected for learner payloads: raw staff fields include internal ordering positions and DB option ids that ADR 0086 intentionally removed from learner documents.

## Decision

The learner attempt document gains a release-gated `correct_answers` map keyed by leaf-question id. It is populated only when the same `QuizRelease` + `submitted` gate that exposes grades is true; otherwise it is an empty object.

The map contains an entry for every auto-gradable leaf with a usable configured key:

- `short_answer`: accepted answers, normalization flags, and optional regex.
- `numeric`: expected value and tolerance.
- `true_false`: expected boolean.
- `multiple_choice`: public option ids for correct options.
- `ordering`: public option ids in authored correct order.
- `matching`: left-item id → right-value pairs using the ids already exposed by the learner question document.

Essay/file-upload leaves and auto-gradable types without a usable key (for example keyless short answer) are omitted. Learner question documents, staff preview, in-progress attempts, and pre-release payloads remain key-free.

## Rationale

Keeping the key on the attempt document preserves the existing authorization boundary: the quiz detail payload stays learner-safe for taking/previewing, while post-submit review data arrives with the grades it explains. Reusing `public_id` UUIDs for option answers preserves ADR 0086's protection against reconstructing ordering keys from sequential ids, and matching keeps the already-exposed left-item ids rather than adding new identifiers.

## Consequences and tradeoffs

- After release, submitted learners can see configured keys for auto-gradable questions; this is the requested review feedback and intentionally mirrors score visibility.
- Keys remain hidden from in-progress attempts even after release, preserving the no-correctness-oracle rule.
- Manual-only questions still reveal nothing because there is no configured key to show.
- The API contract gains `correct_answers` on `QuizLearnerAttempt`; generated OpenAPI/TypeScript artifacts and learner UI rendering are part of the same change.
- Staff surfaces are unchanged; they already receive the full question document.
