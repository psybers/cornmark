# ADR 0047: Per-case unit-test outcomes and proportional scoring for code-project tests

- Status: Accepted (implemented with this change; verification recorded in `docs/PROGRESS.md`)
- Source: Product-owner request during Phase 17+ iteration: instructors need per-case pytest outcomes for `unit_test` grading, and test scores should be proportional to passing cases.
- Affected phases: Phase 16 (runner evaluation payloads), Phase 17 (scoring/results surfaces).
- Supersedes: None.
- Superseded by: None.
- Clarifies: [ADR 0046](0046-code-project-test-visibility.md) — defines which unit-test case fields are structural metadata vs. reveal-gated.

## Context and problem

`cli` and `function` tests already report per-case outcomes (`{index, status, ...}`) through `TestRun.details`, but `unit_test` grading collapsed pytest's whole run into a single pass/fail blob: no case count, no per-case status, and scoring was all-or-nothing. Instructors could not see which pytest cases failed, and students could not see partial progress. The product owner asked for per-case results shown to both instructors and students, with score proportional to the number of passing cases.

## Options considered

- **Keep pytest's default summary and regex the progress line (`3 passed, 1 failed`).** Rejected: gives counts but not per-case identity, so neither instructors nor students could see which cases failed.
- **Parse pytest's JUnit XML report.** Considered; rejected: requires an extra plugin/dependency inside the sandbox image and a second output channel, when pytest's own `-rA` short-summary already lists every collected case with its outcome on stdout.
- **`pytest -rA` + parse the "short test summary info" block.** Selected: no new dependencies, the summary is tail-bounded output that survives the runner's stderr-truncation window, and it covers passed/failed/error/skipped/xfailed uniformly.
- **Proportional scoring scoped to `unit_test` only.** Considered; rejected by the product owner in favor of applying the same rule to every test kind that reports cases (`cli`, `function`, `unit_test`).

## Decision

- The harness runs pytest with `-rA` and parses the short test summary into `outcome["cases"]`: `{name, status, error_code?}` where `name` is the pytest nodeid location and `status` is normalized to `passed`/`failed`/`skipped`/`error` (unknown outcomes degrade to `error`). The overall test `status`/`exit_code` semantics are unchanged.
- `_test_score` awards `points * passed_cases / total_reported_cases` (half-up to 0.01) whenever a result reports a non-empty `cases` list, for all test kinds. Every reported case counts in the denominator, including skipped/xfailed; an `error` run scores zero; results without cases keep the previous all-or-nothing rule.
- Students see per-case entries for visible tests: positional `index` and `status` (plus `error_code`) are structural metadata shown without a reveal flag, matching the cli/function precedent in ADR 0046. Unit-test case `name`s derive from the instructor's test source, so they are emitted only when `source` is in `revealed_fields`.
- Staff continue to see the full-fidelity `TestRun.details` (names, streams) regardless of reveal flags.
- `_offload_summary` preserves bounded `stdout`/`stderr` tails in addition to `cases` when details exceed the inline limit, so the `output` reveal degrades gracefully for unit tests whose payloads now always include cases.

## Rationale

`-rA` is the smallest change that yields per-case identity without new sandbox dependencies. Treating index/status as structural keeps ADR 0046's model intact — outcomes, not content — while gating case names behind `source` prevents a partial source reveal instructors never opted into. Uniform proportional scoring gives students consistent partial-credit semantics across test kinds and matches the product owner's explicit choice.

## Consequences and tradeoffs

- A visible unit test with skipped cases can show `status=passed` while scoring below full points (skipped counts in the denominator); this is deliberate — instructors control skips via their own test source.
- Student-visible unit cases are positional (`Case 1`, `Case 2`, …) in pytest collection order; without `source` revealed, students see which ordinal case failed but not its function name.
- pytest summary parsing depends on pytest's `-rA` output format; the parser degrades safely (unknown tokens dropped, empty summary → all-or-nothing scoring) and the harness pins the pytest invocation flags.
- A student calling `pytest.exit()`/`os._exit(0)` can truncate the reported case set; proportional scoring does not create this exposure (exit 0 was already full credit) and generally reduces it when earlier cases failed.
- Pre-existing `TestRun` rows keep their old binary scores until a publish-triggered regrade recomputes them under the new rule.
- Verification: harness tests cover `-rA` parsing edge cases; runner-service, submissions-scoring, results-serialization, and frontend tests cover the per-case pipeline end to end.
