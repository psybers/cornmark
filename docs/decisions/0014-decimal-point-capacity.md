# ADR 0014: Decimal point-field capacity

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 (decimal points, two-decimal inputs/rounding) and Phase 1; [ARCHITECTURE.md](../../ARCHITECTURE.md) open decisions ("Numeric storage"); issue [#11 (P01-04)](https://github.com/psybers/cornmark/issues/11).
- Affected phases: 1 (demo LMS schema stores points); 2 (assignment/submission import stores provider points); 4–6 (question/rubric/result point fields reuse this capacity).
- Supersedes: None.
- Superseded by: None.

## Context and problem

ARCHITECTURE.md deferred "maximum point magnitude/field capacity and treatment of upstream Canvas points more precise than two decimals" until the first schema storing LMS/grading points. P01-04 persists the fake-LMS fixture dataset (assignment `points_possible`, submission `score`) as `DecimalField`s, which forces the capacity decision. PLAN.md already fixes the fractional side: inputs allow at most two decimal places and calculated rounding is half-up to two decimals.

## Options considered

- **`DecimalField(max_digits=8, decimal_places=2)`** — up to 999,999.99 points. Covers Canvas assignment point values with large headroom while keeping columns narrow.
- **`DecimalField(max_digits=10, decimal_places=2)`** — up to 99,999,999.99. More headroom than any realistic course total; wider than needed.
- **Larger/`Numeric` without bound or a text field** — rejected: unbounded or non-numeric storage conflicts with the DecimalField guardrail and loses DB-level validation.
- **Defer the schema** — rejected by the approved scope for P01-04, which persists LMS fixture data now.

## Decision

All persisted point/score fields use `DecimalField(max_digits=8, decimal_places=2)`. This resolves the field-capacity half of the ARCHITECTURE.md "Numeric storage" open decision. The other half — how to treat upstream provider point values more precise than two decimals — remains open and must be resolved before Phase 2 import work that can encounter them.

## Rationale

Canvas assignment point totals are typically small integers or one-decimal values; 6 integer digits plus 2 fractional digits is generous headroom without inviting absurd magnitudes. Two fractional digits match the plan's input/rounding rule exactly, so no additional rounding policy is needed for stored values. The capacity applies uniformly to `Assignment.points_possible`, `SubmissionVersion.score`, and the Phase 4–6 question/result fields that follow the same contract.

## Consequences and tradeoffs

- Values ≥ 1,000,000 points or with more than two decimals are rejected by field validation; provider data exceeding this must be handled explicitly (ties into the still-open upstream-precision question).
- If a future requirement needs larger totals, a migration widening `max_digits` is cheap; the constraint is recorded here so the choice is deliberate rather than accidental.
- No API or fixture changes result: fixture points (100.0, 120.0) and scores fit comfortably.

## Verification

Covered by `apps/lms/tests/test_demo_seed.py`, which asserts fixture `points_possible`/`score` round-trip through the DecimalFields unchanged.
