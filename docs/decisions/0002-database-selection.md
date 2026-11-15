# ADR 0002: PostgreSQL and Django ORM

- Status: Accepted for implementation planning; implementation not yet verified.
- Source: [PLAN.md](../../PLAN.md), sections 2–4 and 6–8; established user decisions reflected there.
- Affected phases: 0, 6.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Courses, memberships, configuration revisions, submissions, grading history, and jobs require relational constraints and transactional integrity.

## Options considered

PostgreSQL was the established database default. Prisma belonged to the earlier stack; Django ORM replaced it when Django was selected. No competing production database evaluation was recorded.

## Decision

Use PostgreSQL with Django ORM and Django migrations. Use PostgreSQL for transaction/concurrency integration tests.

## Rationale

This preserves the established relational database choice while using the selected backend framework’s persistence tooling.

## Consequences and tradeoffs

Migrations, constraints, and transaction tests are required. SQLite is not a substitute for concurrency evidence. Numeric field capacity remains open; grading values allow up to two decimal places with half-up calculated rounding.
