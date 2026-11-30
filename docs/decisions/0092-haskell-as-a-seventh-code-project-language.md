# ADR 0092: Haskell as a seventh code-project language

- Status: Accepted.
- Source: User-approved language semantics for the code-project language extension; `docs/code-language-support.md`; ADR 0051 (language abstraction), ADR 0044 (environment images), ADR 0053 (compile stage), ADR 0061/0062 (compiled-language harness precedent).
- Affected phases: M5 code projects / Phase 16 runner execution; language availability, dependency policy, sandbox image operations, and test authoring UX.
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark supports `python`, `java`, `c`, `cpp`, `javascript`, and `typescript` through paired Django/runner adapters plus a frontend `LanguageUi`. Adding Haskell is not a label-only change: it needs a GHC/cabal-install sandbox image, a Hackage dependency policy, a compilation model for `.hs` modules, and in-sandbox harnesses for `cli`, `function`, and `unit_test` kinds.

User-approved semantics: language key `haskell`; `dependencies.txt` backed by Hackage; full test-kind parity (`unit_test`, `cli`, `function`); `unit_test` uses HUnit; default runtime pin GHC `9.12.4` via `CODE_PROJECT_HASKELL_VERSION`.

## Options considered

- **Reuse the Python harness with `runghc`/`ghci`.** Rejected: interpreted evaluation would not exercise the compiled-module semantics students submit, would complicate module imports and `main`, and would not give a stable compilation-failure contract.
- **Generate a Cabal project per run and use `cabal build`/`cabal run`.** Considered; rejected for the first implementation because per-test entrypoints need generated `Main` wrappers and per-case result protocols that are easier to control with direct `ghc --make` invocations against `/work/src`.
- **Install dependencies into a shared package database for image and per-run layers.** Considered; Cabal's modern `install --lib` manages GHC package *environment files*, not a simple stackable package-db we can safely merge across the committed image and the read-only `/work` bind. The first implementation therefore resolves the full merged requirement set into a per-run `/work` Cabal environment; prebuilt environment images still validate/cache the toolchain and instructor set (ADR 0044 mechanics unchanged).
- **Function-test discovery by parsing `.hs` sources for `name :: Type` signatures plus `name args = ...` definitions.** Selected, mirroring the C/C++ source-scanning precedent; Haskell has no reflection. The supported signature subset is deliberately small (documented in the harness/ADR consequences).

## Decision

Add `haskell` as a registered language end to end:

- Source members are `.hs` files; uploads may be a single `.hs` file or a ZIP. `dependencies.txt` is the manifest member.
- Dependency lines are `name` or `name==version` Hackage package specifications only — no URLs, paths, options, VCS references, or shell syntax. Bare names resolve to the newest compatible Hackage release at install time; `==` pins an exact version.
- The runner uses a dedicated `backend/sandbox.haskell.Dockerfile` based on the official `haskell` image line with GHC `9.12.4` and cabal-install `3.14.1.1`; `CODE_PROJECT_HASKELL_VERSION` / `CORNMARK_CODE_PROJECT_HASKELL_VERSION` pins the GHC version and `RUNNER_HASKELL_IMAGE_TEMPLATE` names the sandbox tag.
- Entrypoints are archive-relative `.hs` paths containing `main :: IO ()`. CLI tests compile a generated `Main` wrapper that imports the entrypoint module and forwards to its `main`; multiple `main` definitions are ambiguous.
- Function tests require an explicit top-level type signature in a supported subset: `Int`, `Integer`, `Double`, `Float`, `Bool`, `String`, `Char`, and lists `[T]` of those types. The harness generates a Haskell worker that decodes the same tagged-JSON argument/result protocol used by the other languages (via `aeson`) and emits nonce-tagged `__CORNMARK_RESULT__` markers.
- Unit tests are Haskell modules defining `cornmarkTests :: Test` (a `Test.HUnit` `Test` value). The harness compiles a generated `Main` that runs the suite through `Test.HUnit.Base.performTest`/`testCasePaths` and maps per-case outcomes for proportional scoring.
- Dependency installation uses `cabal install --lib --package-env` into `/work` for runs and into the image filesystem for environment builds, with `HOME`/`CABAL_DIR`/store paths kept under the writable mount or committed image path as appropriate. Hackage hosts are added to `RUNNER_PACKAGE_ALLOWED_HOSTS`.

## Rationale

This matches the existing language-abstraction boundary: Django owns authoring/intake policy, the runner owns execution policy, and the frontend owns copy/highlighting. GHC 9.12.4 is the operator-approved default and has current Hackage support for the pinned test/JSON libraries (`HUnit` 1.6.2.0, `aeson` 2.2.5.1). Using `ghc --make` per generated entry keeps the trusted/untrusted split identical to C/C++: the Python harness controls compilation, workers, timeouts, output bounds, and result markers; student code only runs inside the same gVisor/no-network sandbox.

Resolving the merged dependency set per run is the conservative choice for correctness: it avoids relying on undocumented or fragile layering of two Cabal package environments (committed image vs read-only `/work` bind). The cost is that Haskell environment images do not make per-attempt dependency resolution free; they still provide publish-time validation, content-hash caching of the toolchain/framework, and the ADR 0044 operational model.

## Consequences and tradeoffs

- **Security/authorization:** no new trust boundary. Hackage fetches go through the existing allowlisting proxy on the internal package network; execution remains `--network none`, read-only rootfs, unprivileged user, tmpfs scratch, and gVisor. Dependency lines are policy-validated on both Django and runner sides. Because `ghc --make` gives home-package modules priority over package modules, the harness enumerates every module name exposed by the installed package dbs (`ghc-pkg dump` plus Cabal store `*.conf` files) and rejects `unit_test`/`function` runs whose student sources declare a colliding `module` name — otherwise e.g. `module Data.Aeson` or `module System.Exit` could replace trusted imports and forge result markers. CLI runs are exempt: their stdout/exit codes are compared service-side and cannot be forged this way. When the package dbs cannot be enumerated the check fails closed for those kinds.
- **Data integrity:** `dependencies.txt`, snapshots, env-image tags, and freeze files follow the same immutable-version model as other languages. Per-run freeze records the resolved Cabal package set for the attempt.
- **Verification:** unit tests cover `hdeps` policy, Django adapter registration/validation, runner contract/runtime hooks, harness source scanning/worker generation, service config/env wiring, and frontend metadata/highlighting. Live GHC/cabal execution is not verified in CI unless the sandbox image and Docker are available.
- **Operations:** operators must build `backend/sandbox.haskell.Dockerfile` to the tag named by `RUNNER_HASKELL_IMAGE_TEMPLATE` (default `cornmark-runner-sandbox:haskell{version}`), add `hackage.haskell.org` (and any required CDN host Cabal contacts) to `RUNNER_PACKAGE_ALLOWED_HOSTS`, and set `CORNMARK_CODE_PROJECT_HASKELL_VERSION` if overriding the GHC pin.
- **Limitations:** function tests support only the documented signature subset; richer Haskell types (records, ADTs, tuples beyond lists, `Maybe`, custom classes) are out of scope for the first implementation and report `unsupported_signature`. Haskell dependency resolution is per-run, so environment images cache less than pip/Maven for dependency-heavy projects — mitigated by seeding each run's Cabal store/package index/download cache from the env image's `/opt/cornmark-haskell` tree so `cabal install` reuses compiled units instead of rebuilding the closure per attempt.
- **Docs/tests affected:** `docs/code-language-support.md`, `docs/PROGRESS.md`, `docs/operations.md`/`DEVELOPMENT.md` sandbox-image notes, `.env.example`, `docker-compose.yml`, backend tests, frontend tests.
