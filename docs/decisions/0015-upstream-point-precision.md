# ADR 0015: Upstream point precision beyond two decimals

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 (decimal points, two-decimal inputs/rounding) and Phase 2; [ARCHITECTURE.md](../../ARCHITECTURE.md) open decisions ("Numeric storage" — upstream provider precision); issue [#13 (P02-01)](https://github.com/psybers/cornmark/issues/13); builds on [ADR 0014](0014-decimal-point-capacity.md).
- Affected phases: 2 (assignment/submission import); 4–6 inherit the same persisted capacity.
- Supersedes: None (resolves the remaining half of the numeric-storage open decision left open by ADR 0014).
- Superseded by: None.

## Context and problem

ADR 0014 fixed persisted point fields at `DecimalField(max_digits=8, decimal_places=2)`, matching PLAN.md's two-decimal input/rounding rule. Canvas can return point values with more fractional precision (e.g. `10.005`), and silently rounding them would corrupt the authoritative score CornMark exports back.

## Options considered

- **Reject the item at import with a recorded error** — the affected assignment/submission is skipped and surfaced as an import error; nothing is rounded or truncated.
- **Round half-up to two decimals at the adapter boundary** — rejected: the stored value would differ from the provider's authoritative value without the instructor ever seeing the discrepancy, and an export could then write back a different number than Canvas holds.
- **Widen persisted fields beyond two decimals** — rejected: conflicts with PLAN.md's two-decimal contract and ADR 0014's deliberate capacity.

## Decision

Provider point values with more than two decimal places are rejected, not rounded. `apps/lms/adapter.py` exposes `ensure_point_precision()`, which raises `LMSProviderError` for such values; the Canvas adapter applies it while mapping assignments, and the Phase 2 import tasks (P02-03/P02-05) must surface the failure as a per-item import error rather than aborting silently or coercing the value.

## Rationale

CornMark's score is authoritative only after instructor review; a provider value that cannot be represented exactly must become a visible error an instructor can resolve, not a hidden mutation. Rejecting at the normalization boundary keeps the rule in one place for every provider.

## Consequences and tradeoffs

- A Canvas course containing a >2-decimal `points_possible` cannot import that assignment until the instructor fixes it upstream or the policy is revisited — this is intentional friction, not a bug.
- `SubmissionVersion.score` values received from providers get the same treatment at import (P02-05).
- If Canvas proves to emit such values commonly in practice, a superseding ADR could introduce an explicit instructor-confirmed rounding step; nothing in this decision prevents that.

## Verification

`apps/lms/tests/test_canvas_adapter.py::TestPointPrecision` and `test_assignment_over_precision_rejected` cover the accept/reject boundary.
