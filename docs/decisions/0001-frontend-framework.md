# ADR 0001: React and TypeScript frontend

- Status: Accepted for implementation planning; implementation not yet verified.
- Source: [PLAN.md](../../PLAN.md), sections 2–4 and 6–8; established user decisions reflected there.
- Affected phases: 0, 7–8.
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark needs interactive PDF navigation, rubric editing, autosave, keyboard controls, and conflict resolution.

## Options considered

Established alternatives discussed were Django-rendered pages with targeted JavaScript and Django with React. A FastAPI/React backend variant was also discussed; no benchmark-based comparison was recorded.

## Decision

Use React, TypeScript, Vite, and React Router, with a Django/DRF backend in the same repository. Use the UI/PDF libraries specified in PLAN.md.

## Rationale

The user selected Django and React. React owns browser interactions while Python owns authoritative business rules.

## Consequences and tradeoffs

Two language toolchains and an explicit API contract must be maintained. Node is needed for development/builds, not as a production application server. Exact compatible versions remain open.
