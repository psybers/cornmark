# ADR 0088: JavaScript as a fifth code-project language

- Status: Accepted (implemented).
- Source: User request — add JavaScript to code projects, following
  `docs/code-language-support.md`; semantics approved by the user
  before implementation (both module systems, simple npm manifest,
  `node:test`, Node 22 LTS).
- Affected phases: P15/P16 code projects.
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark code projects support Python (interpreted), Java (JVM,
compiled, Maven), C and C++ (compiled, no deps, GoogleTest). JavaScript
is the most-requested fifth language. It differs from every existing
runtime in ways the language contract must pin down first:

- **Two module systems.** `.js` files may be CommonJS or ESM depending
  on the nearest `package.json` `"type"` field; `.mjs`/`.cjs` are
  explicit. A student ZIP may itself carry a `package.json`.
- **Dependencies.** npm is the ecosystem's package manager, but its
  spec grammar is far richer than pip/Maven coordinates (URLs, git
  specs, `file:` paths, dist-tags, semver ranges).
- **Unit tests.** Node ships a built-in test runner (`node:test`,
  TAP reporter) — no external framework to pin or install.
- **Interpreted execution.** Like CPython, there is no compile stage;
  the runner's `compile_argv` returns `None`.
- **Result marshalling.** Function tests keep the shared
  Python-literal authoring contract and tagged-JSON result encoding;
  JS values need a documented mapping (arrays, objects, `Map`, `Set`,
  `Uint8Array`, promises).

User-approved semantics (clarified before implementation):

- Language key `javascript`; runtime pinned by
  `CODE_PROJECT_JAVASCRIPT_VERSION` (Node major, default `"22"` — the
  active LTS line; the sandbox image is the official `node:<ver>`
  image).
- Dependencies: a **simple npm manifest** — `dependencies.txt` holds
  `name` or `name@range` lines only, resolved through the same
  allowlisting package proxy (`registry.npmjs.org` added to the
  default allowed hosts).
- Unit tests: **`node:test`** built into the runtime — no per-run or
  baked framework install.
- Module systems: **both CommonJS and ESM**, with `.js` format decided
  by the nearest `package.json` `"type"` exactly as Node decides it.

## Options considered

- **TypeScript support** — deferred: `tsc`/type-stripping adds a
  compile stage and a second language key; plain JS covers the
  teaching use case. A future `typescript` language could reuse this
  runtime's dependency/test plumbing.
- **Full npm spec grammar** (`npm:` aliases, git URLs, `file:` paths,
  workspace specs) — rejected: every non-registry spec is a
  policy/provenance hole the proxy allowlist cannot audit. The
  manifest accepts only `name[@range]` tokens; npm itself remains the
  authority on range semantics.
- **Bun/Deno instead of Node** — rejected: Node is the ecosystem
  default, `node:test` is built in, and the official `node` image
  gives a reproducible pinned runtime.
- **Vitest/Jest for unit tests** — rejected: they are third-party
  dependencies needing install/proxy resolution per run and a much
  larger sandbox surface; `node:test` covers assert-style teaching
  tests and needs nothing installed.
- **Separate harness per module system** — rejected: one
  `javascript_harness.py` + one `worker.mjs` handles both; the module
  loader picks `import()` vs `createRequire` from the same
  extension/package.json rule Node uses.
- **`Map`/`Set` for dict/set arguments** — rejected for ergonomics:
  Python dict literals map to plain JS objects (string keys; non-string
  keys are stringified — documented limitation). `Map`/`Set` remain
  valid *return* types and encode with their proper tags.

## Decision

JavaScript is a first-class code-project language implemented across
the same four layers as the other languages:

- **Django adapter** (`apps.projects.languages.JavaScriptProjectLanguage`):
  `.js`/`.mjs`/`.cjs` sources, `dependencies.txt` manifest, JS-identifier
  target functions, common-prefix archive normalization like Java/C.
- **Dependency policy** (`cornmark_runner.jsdeps`): `name[@range]`
  lines only; options, URLs, aliases, paths, and shell metacharacters
  rejected. Canonicalized lowercase like npm itself.
- **Runner runtime** (`cornmark_runner.languages.javascript`):
  `js<version>` image template, npm install into `/work/node_modules`
  (per-run) or `/opt/cornmark-node` committed into env images and
  exposed via a `/node_modules` symlink — Node's upward `node_modules`
  walk gives per-run packages natural precedence. `compile_argv` is
  `None`; `exec_argv` runs `javascript_harness.py`.
- **Sandbox image** (`backend/sandbox.javascript.Dockerfile`):
  official `node:<major>-bookworm-slim` + python3 for the trusted
  control plane; `node:test` needs no baked framework.
- **Harness** (`cornmark_runner.javascript_harness` +
  `jsharness/worker.mjs` + `jsharness/tools.mjs`):
  - `function` — static export scan (`export` forms + CommonJS
    `module.exports`/`exports` forms), then a per-case `node
    worker.mjs` subprocess that parses Python-literal arguments
    (tuples → `TupleValue`, dicts → plain objects, bytes →
    `Uint8Array`, sets → `Set`, complex literals rejected), invokes
    the export (awaiting thenables), and emits the nonce-tagged
    `__CORNMARK_RESULT__` marker with the shared tagged-JSON encoding
    (JS `Array`→list, `TupleValue`→tuple, plain object/`Map`→dict,
    `Set`→set, `Uint8Array`→bytes, bigint→int within safe range).
  - `cli` — explicit archive-relative entrypoint or the sole
    `require.main === module`-guarded file (CommonJS only; ESM
    entrypoints must be named explicitly); each case a fresh
    `node <file> <args>` subprocess.
  - `unit_test` — the instructor's `.mjs` source is written to
    `/work/jt/<id>.test.mjs` and run directly as
    `node --test-reporter=tap <file>` (executing the file emits the
    `node:test` TAP stream at top level — `node --test <file>` would
    wrap it as an indented subtest); top-level `ok`/`not ok` TAP
    lines become per-case outcomes (SKIP/TODO directives →
    `skipped`). Student modules are imported by relative path
    (`../src/...`). TAP `ok` lines are parsed from student stdout, so
    a test file printing forged `ok N -` lines at column 0 can add
    phantom display cases — the pass/fail verdict still comes from
    the process exit code, so this cannot flip a result.

## Rationale

This mirrors the established per-language pattern (ADR 0051, 0057,
0061, 0062) exactly: shared contract, per-language policy module,
registry entries on both sides, one sandbox Dockerfile, one harness.
Choosing built-in `node:test` and a name-only npm manifest keeps the
dependency surface as small as the other languages' while covering
the dominant teaching use cases; both module systems are supported
because real student code mixes them and Node's own resolution rule
makes the distinction unambiguous.

## Consequences and tradeoffs

- **Security:** unchanged sandbox contract — runsc, no network for
  execution, read-only rootfs, unprivileged user; npm egress only via
  the allowlisting proxy (`registry.npmjs.org` added to defaults).
  Student `package.json` files are honored for `"type"` but cannot
  add install-time hooks because `npm install` runs against the
  generated manifest, never the student's own (lifecycle scripts of
  *dependencies* still run — same trust level as pip building sdists;
  the proxy allowlist and sandbox bounds apply).
- **Numeric limits:** JS numbers are doubles; integers beyond
  `Number.MAX_SAFE_INTEGER` lose precision in arguments and results
  (documented; `bigint` results encode only within the safe range).
  There is no arbitrary-precision decimal like Python's `Decimal`.
  Expected literals are compared with the shared tagged encoding, so
  a JS integral return encodes as `int` — authors should write
  expected values without a trailing `.0` (`2`, not `2.0`).
- **Dict fidelity:** dict arguments become plain objects — non-string
  keys are stringified, so `{1: 'a'}` arrives as `{'1': 'a'}`.
  Instructors should use string keys (the UI hint says so).
- **Async functions:** results are awaited one microtask deep
  (`then`ables); a function returning a non-promise thenable chain
  resolves normally, but fire-and-forget async work is not awaited —
  same semantics as calling the function directly.
- **Entrypoint discovery:** only the CommonJS `require.main === module`
  guard is auto-detected; ESM CLI projects need an explicit
  `entrypoint` (`.js`/`.mjs`/`.cjs` path inside the archive).
- **Verification:** runner unit + live-node harness tests, Django
  adapter tests, frontend metadata; the `js22` sandbox image must be
  built before live evaluation (same operator prerequisite as every
  language).
