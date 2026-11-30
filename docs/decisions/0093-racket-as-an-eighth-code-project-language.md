# ADR 0093: Racket as an eighth code-project language

- Status: Accepted.
- Source: User request — add Racket as another programming language for
  code projects, following `docs/code-language-support.md`; semantics
  clarified with the requester before implementation (see below).
- Affected phases: P15/P16 code projects.
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark code projects support Python (interpreted, pip), Java (JVM,
compiled, Maven, JUnit), C and C++ (compiled, no deps, GoogleTest —
ADRs 0061/0062). Racket is a distinct ecosystem: modules written in
`#lang` dialects, a real package manager (`raco pkg`) backed by the
pkgs.racket-lang.org catalog, byte-compilation via `raco make`, and the
rackunit test framework shipped in the base distribution.

User-approved semantics (clarified before implementation):

- Language key `racket`; runtime pinned by
  `CODE_PROJECT_RACKET_VERSION` as a **full version** (e.g. `"8.14"`),
  matching the official Racket CS release line.
- Source files: **`.rkt` only**. Single-file uploads wrap as a top-level
  `.rkt` module; archives strip the common wrapper directory like
  Java/C/C++ (module paths are filesystem-relative, no import roots to
  preserve).
- Dependencies: a `dependencies.txt` manifest where each line is a
  **catalog package name with an optional content-checksum pin**
  (`name` or `name:<checksum>`, checksum = 40/64 lowercase hex passed
  to `raco pkg install --checksum`). Catalogs publish no release
  numbers — the checksum *is* the version. `raco pkg` URLs, git
  specs, `pkg:` links, and local paths are rejected — they bypass the
  allowlisting proxy model.
- Compilation: a **`raco make` compile stage** runs over a writable copy
  of the sources under `/work/build` so syntax/expand errors surface as
  `compile_error` before tests execute (`/work/src` stays read-only).
- `function` tests: the harness **loads modules and resolves the
  target as a top-level binding** (any `#lang` the image ships);
  missing/ambiguous targets are config errors.
- `unit_test` tests use **rackunit** (`#lang racket` + `rackunit`
  require — upstream rackunit ships no `#lang rackunit` language),
  which ships in the base distribution — no per-run test-framework
  pin.
- CLI `entrypoint` is a **relative path to a `.rkt` file** in the
  archive; when omitted, discovery looks for a `(module+ main ...)`
  submodule — the idiomatic Racket entrypoint — across sources.
- Test arguments keep the shared Python-literal/JSON authoring contract,
  but map to **Racket-native values**: JSON objects become immutable
  hashes (Racket's native dictionary — an alist cannot round-trip
  nested values), arrays become lists, strings stay strings, numbers
  become exact/inexact rationals as appropriate, `true`/`false` become
  `#t`/`#f`, `null` becomes `'()`. This is a documented
  contract-semantics choice
  per language, consistent with how Java/C/C++ already reinterpret the
  same literal surface into native types.

## Options considered

- **No external packages (C/C++ model)** — rejected by the requester:
  Racket's teaching value includes libraries like `data`, `math`, and
  community packages; `raco pkg` is the ecosystem's actual mechanism.
- **Full `raco pkg install` argument syntax** (URLs, `--git`, `pkg:`
  links, `--catalog` flags) — rejected: non-catalog sources defeat the
  host-allowlist proxy, and flag parsing in a line manifest invites
  injection. Name(+optional checksum) against the default catalog is the
  auditable subset.
- **Static `define` scanning for function discovery** — rejected:
  `#lang` modules only produce bindings after expansion/instantiation;
  a reader-level scan cannot see `define-syntax`-generated or
  `racket/unit`-style definitions. Loading modules in a worker process
  matches the Python/Java "real callable" model.
- **`raco test` CLI for unit tests** — deferred: `raco test` prints a
  summary but does not expose stable per-check names/statuses in a
  machine-readable channel. The harness instead loads the test module
  under rackunit with a result-collecting runner (the `run-tests`
  machinery with a custom check listener) so per-case
  `passed`/`failed`/`error` entries match the contract.
- **Interpreted-only (no compile stage)** — rejected by the requester in
  favor of `raco make`: expansion errors and missing requires fail fast
  as `compile_error` instead of surfacing per-test.
- **Debian `racket` package vs official image** — the sandbox image is
  built `FROM` the official `racket/racket:<version>-full` image (the
  `-full` variant is required: the plain tag is a minimal install
  without `raco make`/`raco pkg`/`raco setup`) pinned to the same
  `CODE_PROJECT_RACKET_VERSION` so the pinned string is the real
  release version, not a Debian repackage revision.

## Decision

Add `racket` as an eighth code-project language:

- **App adapter** `RacketProjectLanguage` in
  `backend/apps/projects/languages.py`; `CODE_PROJECT_RACKET_VERSION`
  setting (`CORNMARK_CODE_PROJECT_RACKET_VERSION`, default the current
  8.x release at implementation time).
- **Shared policy** `cornmark_runner/racketpkgs.py`: line-based manifest
  (`name` or `name:<checksum>`), size/count limits, rejection of
  URLs/paths/flags/shell metacharacters — same shape as
  `maven.py`/`requirements.py`.
- **Runner runtime** `cornmark_runner/languages/racket.py`:
  `cornmark-runner-sandbox:racket{version}` image via
  `RUNNER_RACKET_IMAGE_TEMPLATE`; env-image tag prefix `racket`;
  `raco make` compile stage; `exec_argv` runs a Python control-plane
  harness (`cornmark_runner.racket_harness`) which spawns sandboxed
  `racket` worker processes; package installs go through `raco pkg
  install` against the pkgs.racket-lang.org catalog. Package placement
  uses Racket's layered-install scopes: env images install with
  `--scope installation` as root into the image's pkgs dir (outside
  `/work`, so `docker commit` captures it and every process finds it on
  the default search path); per-run installs use the default `user`
  scope relocated by `PLTADDONDIR=/work/racketpkgs` into the
  bind-mounted workspace, mounted read-only into exec.
- **Sandbox image** `backend/sandbox.racket.Dockerfile`:
  `racket/racket:<version>` base plus `python3` (the harness control
  plane is Python, same pattern as Java/C/C++) and the harness sources.
- **Harness** `cornmark_runner/racket_harness.py` plus a small Racket
  worker script under `cornmark_runner/racketharness/` (mirroring
  `javaharness/CornMark.java`): loads modules, resolves bindings,
  marshals JSON-encoded arguments to Racket-native values, runs the
  call in a subprocess with the same timeout/output bounds, and emits
  the tagged-JSON result encoding from `cornmark_runner.literals`.
- **Package proxy**: add `pkgs.racket-lang.org`,
  `download.racket-lang.org`, `mirror.racket-lang.org`, and
  `github.com` to `RUNNER_PACKAGE_ALLOWED_HOSTS` (user-approved:
  github.com is required because most catalog packages clone from it
  over HTTPS through the CONNECT proxy). `raco pkg`/`net/url` honors
  the injected `HTTP_PROXY`/`HTTPS_PROXY` env vars natively. Catalog
  entries whose sources use the `git://` protocol (port 9418) or
  non-allowlisted hosts fail closed with `dependency_resolution`.
- **Frontend** `LanguageUi` entry `racket` (`unitTestRunner: "rackunit"`,
  `.rkt` highlighting if Prism supports it — otherwise no mapping).
- **Rollout**: `ProjectLanguageConfig` row created **disabled** before
  merge/deploy so the language is not selectable until the sandbox image
  is built and verified (ADR 0055).

## Rationale

Every prior language addition followed the same layered pattern; Racket
fits it with two genuinely new pieces — a real package manager and a
compile stage — both of which already have precedent shapes (Maven
resolution for deps; `javac`/`g++` for compile). The catalog-name-only
manifest keeps dependency policy auditable and the proxy allowlist
meaningful. Loading modules for function discovery matches the
contract's "real callable" requirement better than any static scan can
for a macro-heavy language.

## Consequences and tradeoffs

- `raco pkg install` resolution happens inside the package/env-build
  containers on the internal `runner-pkg` network; catalog entries
  float at build/run time unless pinned with `name:<checksum>`. Env
  images freeze whatever was resolved at build time; `raco pkg show`
  output lands in `freeze.txt` so regrades are auditable. Per-run
  installs without a prebuilt env image resolve at run time — same
  semantics as pip's floating ranges today.
- Only HTTPS-fetchable package sources work: catalog entries backed by
  `git://` (port 9418) or hosts outside the allowlist fail closed.
  This is an accepted v1 limitation; widening it means widening the
  global proxy allowlist, which affects every language.
- `#lang` dialects are unrestricted: any language shipped in the image
  (typed/racket, etc.) loads. The harness must therefore tolerate
  module top-level effects; timeouts/output caps bound them.
- Racket's value model is richer than the literal surface (mutable
  pairs, impersonators, structs). The worker maps only the documented
  JSON subset; anything else the student returns is encoded via the
  shared tagged-JSON rules (opaque/unrepresentable → contract-defined
  failure, matching how other languages treat unrepresentable results).
- Package placement: env-build runs `raco pkg install --scope
  installation` as root (image fs, captured by `docker commit`);
  per-run installs default to the `user` scope under
  `PLTADDONDIR=/work/racketpkgs` (bind-mounted, mounted `:ro` into exec
  via `run_env_bind`). `exec_env` always exports `PLTADDONDIR` so both
  scopes resolve; a missing dir is an empty scope. Racket writes
  compiled-file caches opportunistically — unwritable caches degrade
  to recompile-per-process, never failure.
- `CODE_PROJECT_RACKET_VERSION` and the image tag must move together;
  old sandbox/env tags stay available while published versions can be
  regraded (same rule as every language).
- Docs affected: `docs/PROGRESS.md`, `docs/operations.md` §11,
  `.env.example`, `docker-compose.yml`, and this ADR index.
