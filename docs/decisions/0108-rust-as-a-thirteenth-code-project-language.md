# ADR 0108: Rust as a thirteenth code-project language

- Status: Accepted (implementation in progress on branch `cornmark-rust-language`).
- Source: User request — add Rust as another programming language for
  code projects, following `docs/code-language-support.md`; semantics
  clarified with the user before implementation.
- Affected phases: P15/P16 code projects.
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark code projects support Python (interpreted), Java (JVM,
compiled, Maven deps, JUnit), C and C++ (compiled, no deps, GoogleTest),
JavaScript and TypeScript (Node, npm deps, node:test), Haskell (GHC,
Hackage deps, per-run Cabal environments), Racket (compiled, catalog
packages, rackunit), SWI-Prolog (interpreted, no deps, plunit), Go
(Go modules, `go test`), and Swift (swiftc, stdlib + XCTest, no
packages). Rust is a compiled, statically typed systems language with a real
package manager (Cargo) and crates.io ecosystem. It exercises every
language-abstraction seam (ADR 0051) differently from the existing
languages: there is no reflection or dynamic dispatch, so function
tests need generated, statically-typed worker code; the module system
means a flat `.rs` archive must be mapped onto a generated Cargo
project; and compilation is expensive enough to need dedicated sandbox
resources.

User-approved semantics (clarified before implementation):

- Language key `rust`; runtime pinned by `CODE_PROJECT_RUST_VERSION`
  (Rust release, default `"1.85.0"`).
- Sources: `.rs` files; the common leading directory chain is stripped
  like Java/C (module paths are declared, not filesystem-relative, so
  wrapper directories are noise).
- Dependencies: **Cargo deps via manifest**. `dependencies.txt` holds
  one Cargo dependency entry per line in TOML key/value form —
  `name`, `name = "*"`, `name = "1.2"`, or
  `name = { version = "...", features = ["a", "b"], default-features = false }`.
  The normalized text is dropped verbatim under `[dependencies]` in the
  generated `Cargo.toml`. Policy (`cornmark_runner.rustdeps`) rejects
  `git`/`path`/`registry`/`workspace`/`optional`/`package` renames,
  build-dependencies, URLs, and shell metacharacters; crates.io is the
  only registry (`index.crates.io` + `static.crates.io` join the
  package-proxy allowlist).
- **Flat `.rs` archive → generated Cargo project.** The harness copies
  `/work/src` into a generated project (`/work/home/proj`) whose
  `Cargo.toml` declares a `cornmark_student` lib rooted at
  `src/cornmark_lib.rs`. That generated root declares one
  `#[path]`-attributed `pub mod` per submitted `.rs` member (module
  name = sanitized file stem, keywords raw-escaped, collisions
  suffixed). Each member keeps its archive-relative path under `src/`,
  so `mod`/`include!`/`include_str!` resolution inside student files
  behaves exactly like a hand-written Cargo project, and sibling
  modules are reached via `crate::<module>::…`.
- No service-level compile stage (`compile_argv` → `None`, the
  Haskell pattern): the harness drives Cargo inside the execution
  container. All Cargo state lives on the run-environment bind:
  `CARGO_HOME=/work/home/cargo`,
  `CARGO_TARGET_DIR=/work/home/target`, `CARGO_BUILD_JOBS=1`, and every
  build/test runs `--offline` (the package stage fetches everything
  through the proxy). The run-environment bind is mounted **read-write**
  for this language — Cargo must write registry locks and target
  artifacts; poisoning it only affects the current sandboxed run.
- The package stage **always runs** for Rust (new
  `LanguageRuntime.requires_package_stage` hook) so `/work/home`
  exists even for dependency-free submissions; its script seeds
  `/opt/cornmark-rust/{cargo,target}` from prebuilt env images, writes
  a probe manifest, runs `cargo fetch`, and freezes `Cargo.lock` to
  `freeze.txt` (the resolved-requirements record).
- Env images (`environment_image_tag`/`environment_build_script`)
  scaffold a dummy crate with the instructor dependency set, run
  `cargo fetch` + `cargo build` into `/opt/cornmark-rust/{cargo,target}`,
  and freeze `Cargo.lock`. `test_runner_in_environment_image` is false:
  each run re-resolves the merged instructor+student set per attempt.
- **Sandbox resources.** rustc/linking dwarf the other toolchains, so
  `LanguageRuntime` gains a `sandbox_memory` hook (default: the
  configured `RUNNER_MEMORY`); Rust returns `RUNNER_RUST_MEMORY`
  (default `"4g"`). The hook is consulted by the package, compile,
  exec, and env-build stages.
- `function` tests support a documented signature subset: file-scope
  `fn` (brace depth 0, outside `impl`/`mod`/`trait`), no
  `async`/`unsafe`/`extern`/`const`/generics/`where`, parameters
  `name: Type` with types drawn from `bool`, `i8`–`i64`/`isize`,
  `u8`–`u64`/`usize` (no `i128`/`u128`), `f32`/`f64`, `String`,
  `&str` (parameters only), and `Option<T>`/`Vec<T>` nested to depth
  ≤ 4; return types use the same set minus references, with absent
  return meaning `()`. Anything else is `unsupported_signature`.
  `target_function` is `func` or `module::func` where `module` is the
  sanitized file-stem module name; a bare name must resolve to exactly
  one classifiable definition.
- Function results reuse the shared tagged-JSON encoding
  (`cornmark_runner.literals`): ints→`int`, floats→`float` (non-finite
  rejected), `bool`→`bool`, `String`/`&str`→`str`, `Option`→`none` or
  the inner value, `Vec`→`list`, `()`→`none`. Arguments arrive as
  Python-literal sources (the default authoring path — no
  `case_validation` change), are `ast.literal_eval`ed harness-side,
  encoded as tagged JSON, and converted to the signature's Rust types
  by generated worker code; mismatches are `TypeError` case failures.
- Each `function` test gets a generated bin
  (`src/bin/cm_fn_<id>.rs`) that `include!`s the defining file inside a
  `mod inner` — so private items are callable — followed by a generated
  shim that reads a nonce + JSON argument array on stdin, converts,
  calls the function under `catch_unwind`, and emits the nonce-tagged
  result marker. `#[path]` declarations for every student file at the
  bin root keep `crate::…` paths working. The worker uses only `std`
  (a small JSON parser/serializer is generated inline) so function
  tests never depend on student crates.
- `cli` tests: `entrypoint` is an archive-relative `.rs` path (or the
  sole file-scope `fn main` is discovered). A generated bin
  `src/bin/cm_cli_<id>.rs` contains only
  `include!("../<entrypoint>");`, making the entrypoint file the bin's
  crate root — `fn main`, `mod` declarations, and `crate::` paths all
  behave exactly like a real Cargo binary. Cases run the built binary
  per case with argv/stdin.
- `unit_test` tests: the instructor `source` is a Rust file placed at
  `tests/cm_ut_<id>.rs` in the generated project and run via
  `cargo test --test cm_ut_<id> --offline`; `test NAME … ok|FAILED|
  ignored` lines map to `passed`/`failed`/`skipped` cases. Test code
  links the `cornmark_student` lib, so items under test must be `pub`
  (real Rust visibility — documented in the UI copy).

## Options considered

- **Require students to submit a full Cargo project** (`Cargo.toml` +
  `src/`) — rejected by the user: it breaks the shared flat-archive
  intake/normalization contract every other language uses.
- **Python-side signature parsing vs. Rust-side reflection** — Rust
  has no reflection; a restricted file-scope signature parser (the same
  approach the C/C++ harnesses take for their subsets) plus generated,
  statically typed worker bins is the only faithful option. Anything
  outside the subset reports `unsupported_signature` rather than
  guessing.
- **`pub fn` requirement for function targets** — rejected in favor of
  the `include!`-inside-`mod inner` worker, which can call private
  file-scope functions and preserves `mod`/`crate::` resolution.
- **serde_json for worker marshaling** — rejected: it would make every
  function test depend on a crates.io fetch and couple test execution
  to the dependency set. A small std-only JSON codec is generated into
  each worker instead.
- **A service-level `compile_argv` stage** — rejected (Haskell
  precedent): the generated project only exists inside the harness, and
  a pre-exec build could not be reused because `/work/build` mounts
  read-only at execution. Per-test `cargo build --offline` against the
  shared `CARGO_TARGET_DIR` compiles the lib and deps once per run.
- **Read-only `/work/home` like Haskell** — rejected: Cargo must write
  locks/artifacts during `cargo build`/`cargo test` at execution time.
  The bind is per-request and sandboxed, so `rw` grants no new
  capability beyond what the build itself needs.
- **GNU/other Rust-like ecosystems** — not applicable; rustc + Cargo +
  crates.io is the canonical toolchain.

## Decision

Implement `rust` per `docs/code-language-support.md` with the semantics
above: `RustProjectLanguage` app adapter, `rustdeps` shared manifest
policy, `RustRuntime` runner runtime (`rust{version}` image template,
`RUNNER_RUST_MEMORY` resource hook, always-on package stage,
rw run-environment bind), `sandbox.rust.Dockerfile` (official
`rust:<ver>-slim-bookworm` + python3/gcc/ca-certificates), and
`rust_harness.py` generating the Cargo project, function workers, CLI
bins, and `cargo test` invocations described above.

## Consequences and tradeoffs

- First `cargo build` per run compiles the dependency closure; env
  images and the seeded `/work/home/target` make instructor-dependency
  rebuilds incremental, but student-only crates still compile inside
  the per-run timeout (`max_run_seconds`, default 1800s). Very large
  dependency trees may exceed it — the same bound every language
  shares.
- The 2 GiB post-install size sanity on the run-environment bind now
  covers Cargo registry + target artifacts; unusually large dependency
  trees can hit `dependency_resolution` — consistent with the existing
  bound for other languages. Because Cargo also grows `target/` during
  the exec stage (there is no compile stage), the service applies the
  same bound again after execution and reports
  `infrastructure`/`execution environment exceeds size limit` on
  violation; the per-request workdir is removed either way.
- `sandbox_memory`/`requires_package_stage` are new optional
  `LanguageRuntime` hooks with defaults preserving every existing
  language's behavior; only Rust overrides them.
- Function-test coverage is intentionally a subset (no generics,
  traits, references beyond `&str`, tuples, or `impl` blocks). Authors
  get `unsupported_signature`/`function_not_found` errors rather than
  silent misbehavior; the UI copy documents the supported types.
- `mod` declarations inside `include!`d entrypoints/worker files rely on
  rustc resolving them relative to the included file — verified by the
  harness tests; files relying on exotic path attributes may not be
  discovered.
- crates.io additions widen the global package-proxy allowlist by two
  hosts (`index.crates.io`, `static.crates.io`); no other egress is
  added and `git`/`path` dependencies remain rejected.
- The sandbox image needs Rust plus `python3` (harness control plane)
  and `gcc`/`libc6-dev` (crates with C dependencies), mirroring the
  Java/Haskell image pattern.
