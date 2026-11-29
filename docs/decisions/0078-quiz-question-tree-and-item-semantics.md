# ADR 0078: Quiz question tree — item semantics, expected-answer config, and edit locking

- Status: Accepted (product decisions confirmed by the user in the M8 scope; implementation verification in progress).
- Source: PLAN.md §1 (M8), §3 "Quizzes", Phase 26; issue #349.
- Affected phases: 26–28 (M8 acceptance gates).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Phase 26 needed concrete rules for the quiz question tree that Phase 25 deliberately deferred: how each of the eight leaf types stores its answer key, how grouping/leaf conversion and reparenting behave, what "expected answer" configuration looks like per type, and when the tree may be edited. PLAN.md fixes only the invariants (leaf-only points/types, ten response types, Markdown bodies, bounded regex, publish-time leaf-total check); the item/key representation and lock timing were open.

## Options considered

- **Per-type key storage.** Chosen: correctness lives wherever it is most natural per type — `is_correct` flags on `QuizQuestionOption` rows for multiple choice, authored option order *is* the key for ordering, each `QuizQuestionMatchItem` left→right pair is inherently correct for matching, and a validated `expected` JSON document for short answer / numeric / true-false only. Alternatives rejected: a uniform `expected` JSON for every type (duplicates child rows and invites inconsistency between the option list and a parallel key list) and separate key tables per type (eight near-identical tables for no gain).
- **Ordering key = authored order.** Chosen: the option list order *is* the correct sequence; `is_correct` is rejected on ordering options. Alternative rejected: explicit position targets per option — the authored order already expresses it, and a second representation could disagree.
- **Matching pairs.** Chosen: `QuizQuestionMatchItem(left, right)` pairs; the learner-facing right column is the set of `right` values (uniqueness enforced per question). Response maps a left item to a right value; correctness is pair membership. Alternatives rejected: two independent left/right lists paired by index (fragile under reordering) and a separate "distractor" right pool (deferred — not in the confirmed scope).
- **`expected` JSON schema.** Chosen: per-type documents validated and normalized at write time — short answer `{accepted[], strip_spaces, lowercase, regex}` (regex compiled and length-bounded at authoring; execution resource limits land with the Phase 28 grader), numeric `{value, tolerance}`, true/false `{answer}`; unknown keys rejected; essay/file-upload and item-keyed types must keep `expected` null. Alternative rejected: typed columns per type (sparse, mostly-null columns) — JSON keeps the row shape uniform while service validation preserves the same guarantees.
- **Edit locking.** Chosen: question-tree mutations are rejected while `state == published` (unpublish first, republish re-validates the whole tree); once `QuizAttempt` rows exist (Phase 27) the lock becomes permanent for structural/config fields. Alternative rejected: allow edits that auto-unpublish — silently changing what "published" means mid-flight is worse than an explicit unpublish step.
- **Leaf↔group conversion.** Chosen: a childless node may convert leaf→group (all leaf fields and child rows cleared) or group→leaf (requires a complete leaf payload in the same call). Nodes with children can never become leaves. Alternative rejected: forbidding conversion entirely — forces delete/recreate for a common authoring flow.
- **API document shape.** Chosen: flat depth-first node list with `depth`, `parent_id`, decimal-string points — same convention as the exam outline API — returned whole after every mutation with the bumped `quiz.revision`. Alternative rejected: nested tree payloads (recursive schema, harder client diffing).

## Decision

- `QuizQuestion` mirrors the outline invariants: self-FK `parent`, dense per-sibling-group `position` (park-then-assign renumbering under the quiz row lock), `title`, Markdown `body`, and leaf-only `question_type`/`selection_mode`/`points`/`expected`. `multiple_choice` carries `selection_mode` single/multi; ordering/matching carry ordered `QuizQuestionOption`/`QuizQuestionMatchItem` children.
- Per-type key rules are exactly those listed above; publish re-validates every rule server-side (option counts, correct-option counts, match uniqueness, TF key presence) in addition to write-time checks, and requires the leaf-points total to equal the Canvas `points_possible`.
- Question mutations require `expected_revision` CAS against `Quiz.revision`; every successful mutation bumps it. Published quizzes reject all question mutations until unpublished; Phase 27 adds the permanent once-attempts-exist lock.
- Question endpoints are staff-only (course membership), matching the quiz profile endpoints; learners get no question surface until Phase 27's take-quiz API.

## Rationale

Storing each key where it is authored keeps a single source of truth per type and makes the Phase 28 grader a pure read of stored rows plus the `expected` document — no key reconstruction. The flat document matches the established outline contract, so the Phase 26 editor reuses known client patterns. The publish-then-lock rule preserves the meaning of a published quiz exactly as the outline publication lock does for exams.

## Consequences and tradeoffs

- Matching has no distractor pool: learners match each left item to the correct-pair right values only. If instructors later want shuffled/distractor right columns, that is an additive `QuizQuestionMatchOption`-style change, not a reshape.
- Ordering/matching partial-credit rules remain deferred to the Phase 28 grading ADR; the stored key representation supports either exact or partial policies without migration.
- `expected` is schemaless JSON at the DB level; correctness depends on service validation on every write path (API and any future import/seed path must go through `apps.quizzes.services`).
- Config edits while published require an explicit unpublish/publish cycle; there is no draft-while-published state.
- The `position`/`parent` unique constraints are non-deferrable; all structural edits must keep the park-then-assign renumbering discipline — a new mutation path that skips it will hit `IntegrityError` under concurrency.

## Verification

Implementation verification is recorded in `docs/PROGRESS.md` (P26-01): `apps/quizzes/tests/test_questions.py` covers tree/nesting/cycle rules, per-type config validation incl. regex rejection, publish blockers and lock semantics, and API permissions/CAS.
