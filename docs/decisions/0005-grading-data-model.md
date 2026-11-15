# ADR 0005: Versioned question results with optimistic concurrency

- Status: Accepted for implementation planning; implementation not yet verified.
- Source: [PLAN.md](../../PLAN.md), sections 2–4 and 6–8; established user decisions reflected there.
- Affected phases: 3, 5–9.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Multiple graders must save independently without silently overwriting work, while preserving score meaning across attempts and identity corrections.

## Options considered

The plan establishes sequential edits to one current result per submission-version/question and audit history. Independent multi-assessment score aggregation is explicitly deferred. No broader scoring-model evaluation was recorded.

## Decision

Grade leaf questions against published immutable setup revisions. Keep immutable submission versions, one current result per version/question, explicit draft/graded status, revision-checked transactional saves, and append-only history. Python computes authoritative Decimal scores. Scores follow the packet after audited instructor identity correction; unresolved target collisions block correction.

## Rationale

This implements the plan’s score integrity and concurrent-grading rules while distinguishing a graded zero from missing or draft work.

## Consequences and tradeoffs

Stale same-question writes conflict; separate questions save independently. Setup changes lock after grading starts. Identity/score changes invalidate review/export. Automatic regrading and independent assessment aggregation are deferred. Post-export identity repair remains unresolved.
