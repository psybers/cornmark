# ADR 0006: Same-origin REST API and generated client types

- Status: Accepted for implementation planning; implementation not yet verified.
- Source: [PLAN.md](../../PLAN.md), sections 2–4 and 6–8; established user decisions reflected there.
- Affected phases: 0 onward.
- Supersedes: None.
- Superseded by: [ADR 0012](0012-api-contract-and-types.md), for the TypeScript generator selection only; the REST/OpenAPI contract direction stands.

## Context and problem

The Django backend and React frontend require a shared contract for sessions, decimal values, errors, and concurrent writes.

## Options considered

The earlier full-stack proposal used server actions. The selected Django/React plan establishes a versioned REST API; no alternative API protocol evaluation was recorded.

## Decision

Use DRF endpoints at /api/v1/ under the browser origin, drf-spectacular OpenAPI generation, and generated TypeScript API types. Follow PLAN.md serialization/error/revision conventions and commit schema/types with CI drift checks.

## Rationale

The explicit contract keeps frontend/backend behavior aligned and preserves server authority over validation, authorization, and grades.

## Consequences and tradeoffs

Contract artifacts must evolve with API changes. Vite proxies backend paths in development; production SPA fallback must preserve API errors. The TypeScript generator remains open.

Clarification: ADR 0012 subsequently selected openapi-typescript for TypeScript type generation; the remainder of this decision is unchanged.
