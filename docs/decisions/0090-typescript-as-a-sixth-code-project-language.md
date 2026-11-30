# ADR 0090: TypeScript as a sixth code-project language

- Status: Accepted (implemented).
- Source: User request — add TypeScript to code projects, following
  `docs/code-language-support.md`; semantics approved by the user
  before implementation (`tsc` compile stage, `.ts`/`.mts`/`.cts`
  sources, reused npm manifest, enabled on deploy).
- Affected phases: P15/P16 code projects.
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark code projects support Python (interpreted), Java (JVM,
compiled, Maven), C and C++ (compiled, no deps, GoogleTest), and
JavaScript (interpreted, npm, `node:test`). TypeScript is the natural
sixth language and was explicitly deferred by ADR 0088 ("a future
`typescript` language could reuse this runtime's dependency/test
plumbing"). It differs from JavaScript in exactly one structural way:
submissions must be **transpiled** before Node can run them, which is
the runner contract's existing per-language compile stage
(`LanguageRuntime.compile_argv`, ADR 0053 — previously consumed only
by Java/C/C++).

User-approved semantics (clarified before implementation):

- Language key `typescript`; `runtime_version` is the **Node.js major**
  (`CODE_PROJECT_TYPESCRIPT_VERSION`, default `"22"`), same pin as
  JavaScript — the sandbox image is the official `node:<ver>` image.
- Execution: a **`tsc` compile stage** — submissions are transpiled
  (type-stripped, not type-checked) into `/work/build`, then the
  JavaScript harness machinery runs the compiled output. Full TS
  syntax is supported (enums, namespaces, parameter properties);
  type errors never fail a run because transpilation is
  diagnostics-free.
- Sources: `.ts`/`.mts`/`.cts` only (no `.tsx`/`.jsx`, no `.d.ts`
  source membership). `.mts`/`.cts` mirror `.mjs`/`.cjs` module-format
  rules; `.ts` module format follows the nearest `package.json`
  `"type"` field exactly like `.js` does for JavaScript.
- Dependencies: the **same `dependencies.txt` `name[@range]` npm
  manifest** and `jsdeps` policy as JavaScript; the `typescript`
  compiler itself is baked into the sandbox image, never a student
  dependency.
- Unit tests: **`node:test`**, same as JavaScript — instructor test
  sources are TypeScript, transpiled per run before execution.
- Availability: **enabled on deploy** (no `ProjectLanguageConfig`
  row); the sandbox image remains an operator prerequisite.

## Options considered

- **Node native type-stripping** (`--experimental-strip-types`,
  unflagged on Node ≥23.6 / ≥22.18) — rejected: it only supports
  "erasable" TypeScript syntax (no enums, namespaces, or parameter
  properties), its version floor is newer than the Node 22 LTS pin,
  and silently changing which syntax is legal per Node minor release
  is a worse contract than an explicit transpile stage.
- **Runtime transpile via `tsx`/`esbuild`/`ts-node`** — rejected:
  adds a third-party runtime dependency to resolve/install per run
  and duplicates what the compile stage already provides.
- **Real `tsc` CLI with a generated tsconfig** — rejected: `tsc`
  exits nonzero on *type* errors, which must not fail submissions
  (transpile-only semantics), and distinguishing syntax errors from
  type errors in CLI output is fragile. The `typescript` package's
  `transpileModule` API gives exactly transpile-only semantics with a
  deterministic per-file result.
- **`.tsx`/JSX sources** — deferred: JSX needs a transform decision
  (react vs preact vs none) that is a product choice, not a
  plumbing one; `.ts`/`.mts`/`.cts` cover the teaching use case.
- **Scanning compiled JS for export discovery** — rejected:
  CommonJS emit rewrites `export default <ident>` to
  `exports.default = <ident>`, losing the exported name the JS
  scanner recovers from source. Discovery therefore scans the TS/JS
  *sources* (the same regex machinery tolerates TS syntax) and maps
  each hit to its compiled path under `/work/build`.
- **Separate npm policy module** — rejected: `jsdeps` already
  enforces the identical `name[@range]` grammar; TypeScript reuses it
  verbatim, including instructor/student conflict keys.

## Decision

TypeScript is a first-class code-project language across the same
layers as the other languages:

- **Django adapter** (`apps.projects.languages.TypeScriptProjectLanguage`):
  `.ts`/`.mts`/`.cts` sources (`.d.ts` excluded), `dependencies.txt`
  npm manifest via `jsdeps`, JS-identifier target functions,
  common-prefix archive normalization like JavaScript.
- **Runner runtime** (`cornmark_runner.languages.typescript`):
  subclasses `JavaScriptRuntime` — identical dependency policy,
  package/env-build scripts, node_modules layout, `node:test`
  runner, and freeze reporting — overriding only the registry name,
  source/entrypoint extensions, `ts{version}` image template,
  `sandbox.typescript.Dockerfile`, the compile stage, and the harness
  entry point.
- **Compile stage** (`tsharness/compile.mjs`, trusted Node helper):
  `compile_argv` runs `node …/compile.mjs src /work/src /work/build`.
  It transpiles every `.ts`/`.mts`/`.cts` with
  `ts.transpileModule` (target ES2022; `.mts`→`.mjs` ESM, `.cts`→`.cjs`
  CommonJS, `.ts`→`.js` with the module kind chosen by the nearest
  `package.json` `"type"`, matching Node's own rule), copies every
  non-TS, non-`node_modules` file verbatim (so `.js` helpers,
  `package.json`, JSON assets, etc. keep working), and skips
  `node_modules` and `.d.ts`. A second `test` subcommand transpiles a
  single instructor test source to `.mjs` and rewrites `../src/…`
  import specifiers to `../build/…` so tests can keep the JavaScript
  `../src/` authoring convention while resolving compiled output.
- **Sandbox image** (`backend/sandbox.typescript.Dockerfile`):
  official `node:<major>-bookworm-slim` + python3 for the trusted
  control plane + `typescript@<pin>` installed under
  `/opt/cornmark-ts` (`ARG TYPESCRIPT_VERSION`, resolved by
  `compile.mjs` via `CORNMARK_TS_ROOT`, default `/opt/cornmark-ts`).
- **Harness** (`cornmark_runner.typescript_harness`): reuses the
  JavaScript harness's worker (`jsharness/worker.mjs`), tools,
  literal parser, tagged-JSON encoding, and TAP parsing. Function and
  CLI discovery scan TS/JS *sources* for export forms and the
  `require.main === module` guard, then execute the compiled
  counterparts under `/work/build`; `unit_test` transpiles the
  instructor's TypeScript source into `/work/jt` and runs it under
  `node --test-reporter=tap` with `cwd=/work/build`.

## Rationale

This is the smallest change that satisfies the existing contract:
the compile stage (ADR 0053) already provides exactly the
read-only-src/writable-build/read-only-exec-mount lifecycle TypeScript
needs, the JavaScript runtime already owns every npm/node_modules/test
concern TypeScript shares, and `transpileModule` gives deterministic,
bounded, diagnostics-free transpilation without a tsconfig or type
dependencies (`@types/*` are never needed — there is no type-checking
step). Subclassing `JavaScriptRuntime` keeps the two registries
honest: any future npm-policy or node_modules-layout fix lands in one
place.

## Consequences and tradeoffs

- **Security:** unchanged sandbox contract — runsc, no network for
  compile/exec, read-only rootfs, unprivileged user; npm egress only
  via the allowlisting proxy (no new hosts — `registry.npmjs.org` is
  already allowed). `compile.mjs` is trusted image tooling; student
  code never runs inside it (transpile is pure text transformation).
  Student-shipped `node_modules` directories are *not* copied into
  `/work/build` (they would be huge and are ignored for discovery,
  same as JavaScript); dependencies must go through `dependencies.txt`.
- **Type errors are not reported:** transpile-only means a submission
  with type errors still runs — consistent with "grading runtime
  behavior," but instructors should know the runner never type-checks.
  Even syntactically malformed sources emit best-effort output
  (`transpileModule` does not gate on diagnostics); broken output
  surfaces as ordinary Node runtime errors in the affected tests,
  and `compile_error` is reserved for harness-level failures
  (unreadable/oversized trees).
- **Version pinning:** `runtime_version` pins Node only; the `tsc`
  version is an image build arg (`TYPESCRIPT_VERSION`). As with the
  JavaScript image's floating `node:<major>` tag, operators own image
  rebuilds; env-image tags hash the base image ID so a rebuilt sandbox
  image invalidates env images correctly.
- **Module-format edge cases:** `.ts` module kind is decided per file
  by the nearest `package.json` `"type"` — identical to Node's rule,
  so emit and runtime agree. `export =`/`import = require()` survive
  only in CommonJS-mode files; `export =` whole-module exports are not
  discoverable as named `function` targets (the export scanner only
  recognizes named export forms), and other exotic TS module syntax
  outside the ESM/CJS interop surface is a documented limitation
  shared with JavaScript's own discovery rules.
- **Compile-output collisions:** distinct sources can map to the same
  emitted path (`foo.ts`→`foo.js` alongside a verbatim `foo.js`, or
  case variants like `foo.TS`+`foo.ts`). `compile.mjs` tracks claimed
  output paths and fails deterministically — surfaced as
  `compile_error` — rather than letting write order decide which
  content lands in `/work/build`.
- **Unit-test imports:** test sources must reference student modules
  as `../src/<path>` with the *emitted* extension (`.js` for `.ts`,
  `.mjs` for `.mts`, `.cjs` for `.cts`); `compile.mjs test` rewrites
  the `../src/` prefix to `../build/` after transpiling and also maps
  a trailing TS source extension in the specifier to the emitted one,
  so `../src/calc.ts` resolves too. The rewrite is a textual regex —
  a `../src/…` string literal that is not an actual import specifier
  is rewritten as well (instructor-facing only). Imports of
  `./`-relative siblings or bare specifiers are unaffected.
- **Verification:** runner unit tests for the runtime hooks and
  compile helper, live-node+typescript harness e2e tests (skipped
  without the toolchain), Django adapter/endpoint tests, frontend
  metadata; the `cornmark-runner-sandbox:ts22` image must be built
  before live evaluation (same operator prerequisite as every
  language).
