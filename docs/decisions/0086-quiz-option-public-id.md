# ADR 0086: Opaque learner-facing quiz option identifiers

- Status: Accepted.
- Source: User-reported answer-key leak follow-up to the quiz preview work
  (PR #403); PLAN.md M8 quiz track.
- Affected phases: Phase 27 (attempts/responses) and Phase 28 (grading)
  surfaces; no phase-gate change.
- Supersedes: None.
- Superseded by: None.

## Context and problem

The learner-safe question document (`attempts.learner_questions_document`)
shuffles options for `ordering` questions — and for `multiple_choice` when the
author opts into `randomize_options` — and strips `position`/`is_correct`.
But every option still carried its sequential database `id`. Options are
wholesale-deleted and `bulk_create`d in authored order on every edit
(`services._replace_question_items`), so Postgres hands out ids that increase
with authored position. For `ordering` the authored order *is* the answer
key, so a learner could sort the shuffled options by `id` and reconstruct the
perfect ordering. The same ids were also the join key for saved
`option_ids` response payloads, so the identifier could not simply be
removed.

## Options considered

- **Signed tokens** (Django `signing` over `question_id:option_id`, no
  schema change): workable, but makes the learner contract carry opaque
  cryptographic strings with key-rotation edge cases and no stable identity
  in the database.
- **Deterministic per-learner shuffle + positional ids**: rejected — the
  server would have to reproduce an invisible permutation at save time;
  mid-attempt option edits could silently mis-map responses to different
  options (wrong grades, not errors).
- **`public_id` UUID column (chosen)**: an explicit, stable, opaque
  identifier per option, exposed only on learner surfaces; the save path
  resolves it to the internal id before storage.

## Decision

- `QuizQuestionOption.public_id` is a random `UUIDField(default=uuid4,
  unique=True)` (migration `0010`, backfilled for existing rows).
- The staff question document (`services.question_document`) emits
  `public_id` alongside `id`; the learner document maps it to the option's
  `id` field, so learner payloads look like `{"id": "<uuid>", "text": ...}`
  and never contain the sequential DB id. Ordering/opt-in-MC arrays are
  still shuffled as before.
- Learner response saves (`attempts._validate_payload`) accept `option_ids`
  as a list of UUID strings, resolve each to the option's real `id` scoped
  to that question, and store the real ids in `QuizResponse.payload`.
  Stored payloads, grading (`grading.auto_score`), answer groups, exports,
  and all staff surfaces are unchanged — they keep using real ids.
- `learner_attempt_document` translates stored real `option_ids` back to
  `public_id` strings so saved-response round-trips stay consistent for the
  learner UI.
- Matching is unchanged: `match_lefts` ids remain sequential DB ids, but
  the key is the left→right pairing (not exposed), and authored order of
  match items does not encode correctness.

## Rationale

An explicit column is easier to reason about and debug than signed tokens,
has no expiry/rotation failure mode, and keeps one canonical opaque
identifier if more learner-facing ids are needed later. Translating at the
save boundary means every downstream consumer (grading, grouping, export,
staff review) continues to see stable real ids, so no grading or export
logic changes were required.

## Consequences and tradeoffs

- The learner-facing `option_ids` contract changes from integers to UUID
  strings; `LearnerQuizQuestionOption.id` and `QuizAnswerDraft.optionIds`
  are `string` in the frontend. Staff documents still expose both `id`
  (real) and `public_id`.
- Options are wholesale-replaced on every edit, so `public_id`s regenerate
  with the rows — same lifecycle as the real ids they replace; in-flight
  learner drafts referencing pre-edit options were already orphaned and
  remain so.
- Direct service callers of `attempts.save_response` must pass public-id
  strings (tests updated); there is no dual int/uuid acceptance, so raw
  sequential ids cannot be submitted even by a determined client.
- Matching left-item ids remain sequential (accepted residual: they reveal
  authored display order only, never the pairing).
- Contract artifacts regenerated (`public_id` added to the staff option
  output schema); migration `0010` backfills existing option rows.
