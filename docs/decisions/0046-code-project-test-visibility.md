# ADR 0046: Code-project test visibility — hidden/visible with per-kind reveal fields, applied pre- and post-release

- Status: Accepted (implemented with this change; verification recorded in `docs/PROGRESS.md`)
- Source: PLAN.md §3 "Code projects" (visibility rules bullet, release bullet) as corrected by the product owner; supersedes the earlier "visibility after release" reading recorded in Phase 15–17 implementation.
- Affected phases: Phase 15 (test authoring), Phase 16 (runner detail payloads), Phase 17 (results/release surfaces and gate), Phase 18 (verification scope).
- Supersedes: None (clarifies/corrects PLAN.md wording; no prior ADR covered test visibility).
- Superseded by: None.

## Context and problem

The Phase 15–17 implementation interpreted "visibility" as a post-release-only binary flag: before release students saw no per-test outcomes at all, and after release hidden tests still exposed their real name with only score/pass-fail. The product owner corrected the requirement: visibility is the instructor's control over what students see *while working* (pre-release), and it stays in force after release. Three effective levels exist — fully known, partially visible (name plus instructor-chosen detail fields), and hidden (positional "Hidden N" label, never the name, plus points and pass/fail only) — and the revealable detail set differs by test kind.

## Options considered

- **Keep binary visible/hidden, add per-field flags only for function tests (status quo).** Rejected: cannot express "hidden name", cannot express partial visibility for CLI/unit tests, and pre-release shows nothing.
- **Three-level enum (hidden/partial/full) plus field flags.** Considered; rejected in favor of two levels plus field flags — "partial" is just visible-with-a-subset, and a third enum value would duplicate state the flags already express.
- **Two levels (hidden/visible) plus a per-kind `revealed_fields` list.** Selected. `visible` always shows the real name; the field list selects which details accompany it (empty list = name/points/pass-fail only). `hidden` shows only "Hidden N" + points + pass/fail regardless of fields.
- **Reveal fields as fixed boolean columns per detail.** Rejected: the field vocabulary differs per kind (8 CLI fields vs 2 unit-test fields); a validated JSON list keeps the schema flat and the vocabulary per-kind without a column explosion.

## Decision

- `ProjectTest.visibility` stays `hidden`/`visible`; the three function-only `show_*` booleans are replaced by `revealed_fields`, a JSON list validated against a per-kind vocabulary:
  - `unit_test`: `output` (exit code, bounded stdout/stderr), `source` (the test source itself).
  - `cli`: `arguments`, `stdin`, `stdout`, `stderr`, `exit_code`, `expected_stdout`, `expected_stderr`, `expected_exit_code`.
  - `function`: `arguments`, `expected` (return literal or matcher), `actual` (observed return), `stdout`, `stderr`, `expected_stdout`, `expected_stderr`.
- Hidden tests serialize to students as `{"name": "Hidden N", points, score, passed}` where N is assigned sequentially in published-version test order; the real name, kind, and all details are withheld on every student path, before and after release.
- Visible tests serialize their real name plus only the flagged fields; per-case entries expose index/status plus flagged fields. Structural outcome metadata — the test's `kind`/`status` and per-case `error_code` — is always present for visible tests (it distinguishes error from failed and is not case detail); everything else requires a flag.
- Function cases gain optional `expected_stdout`/`expected_stderr` assertions evaluated against the worker's captured streams (result-marker lines stripped) in the runner service.
- The runner service emits bounded observed/expected detail fields into `TestRun.details` for staff fidelity; reveal flags gate only student serialization, never what is stored.
- Pre-release, the learner results endpoint returns visibility-filtered per-test outcomes plus the automated total only — no manual scores, comments, annotations, source files, combined totals, or best-attempt selection. Release adds those surfaces permanently.

## Rationale

Matches the corrected product requirement directly: instructors can show students real feedback while iterating (known tests, or partial detail on visible tests) while keeping secret cases truly opaque (positional labels defeat name-based inference, and field-level filtering defeats output leakage). Keeping full fidelity in `TestRun.details` preserves staff inspection and regrade/audit needs; filtering at serialization is the single enforcement point, consistent with the existing release-gate pattern.

## Consequences and tradeoffs

- `TestRun.details` now carries expected values and observed streams for cli/function cases (bounded per field), increasing row size; oversized payloads still offload to private storage, which students never reach.
- Function expected-stdout/stderr is new grading semantics: a case can now fail on stream mismatch in addition to return mismatch.
- Hidden-test numbering is positional per published version, so reordering tests renumbers labels — acceptable because the label exists only to distinguish rows, not to identify a test across versions.
- Old `show_arguments`/`show_expected`/`show_actual` values migrate to the equivalent `revealed_fields` keys (`arguments`, `expected`, `actual`).
- Verification: focused results/filtering tests must cover pre-release access, "Hidden N" labelling, per-field suppression for all three kinds, and post-release parity; PLAN.md Phase 17 gate text updated accordingly.
