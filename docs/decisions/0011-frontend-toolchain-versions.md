# ADR 0011: Frontend toolchain and dependency versions

- Status: Accepted; versions verified locally via lint/typecheck/test/build, not yet through the Phase 0 gate.
- Source: [PLAN.md](../../PLAN.md) section 2 stack table and section 6 Phase 0; issue [#2 (P00-02)](https://github.com/psybers/cornmark/issues/2).
- Affected phases: 0 onward; revisited when later-phase frontend dependencies are added.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Phase 0 requires a reproducible React/TypeScript/Vite application with committed lockfile. ARCHITECTURE.md lists frontend runtime/dependency versions as an open decision due in Phase 0.

## Options considered

- Track latest releases unpinned.
- Pin compatible versions with a committed `pnpm-lock.yaml`.

Only the second approach was evaluated in practice; no benchmark comparison was performed.

## Decision

pnpm 12.21.0 (`packageManager` field in `frontend/package.json`, committed `pnpm-lock.yaml`). React 19.3.1, react-dom 19.3.1, react-router 8.5.1. Vite 8.3.8 with `@vitejs/plugin-react` 6.3.0 and `@tailwindcss/vite` (Tailwind CSS 4.3.5, CSS-first `@import "tailwindcss"` configuration). TypeScript pinned to 5.9.3 — typescript-eslint 8.72.2 does not support TypeScript 7.x. Vitest 5.1.0 with jsdom 31.0.1 and React Testing Library 16.3.3 for component tests. ESLint 10.15.0 flat config with typescript-eslint and react-hooks. Later-phase libraries (`react-pdf`, `@dnd-kit/*`) are intentionally not installed yet.

## Rationale

Versions were resolved with pnpm and verified by `pnpm typecheck`, `pnpm lint`, `pnpm test`, and `pnpm build` on Node 26. TypeScript stays on the 5.9 line until typescript-eslint supports TS 7; upgrading is a deliberate later change.

## Consequences and tradeoffs

- `frontend/pnpm-lock.yaml` and `frontend/package.json` `packageManager` must stay in sync; pnpm is a required tool (Corepack is not bundled with current Node releases).
- The Vite dev server proxies `/api` to `CORNMARK_API_ORIGIN` (default `http://localhost:8000`); production same-origin routing and SPA fallback preserving API errors remain P00-04/P00-GATE work.
- No API client, secrets, or authoritative score logic exists in the frontend yet; the typed client arrives with P00-03.
- ESLint/Type-Script/Vitest entry points exist now; CI wiring is P00-05.
