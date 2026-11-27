# ADR 0061: C as a third code-project language

- Status: Accepted (implemented).
- Source: User request — add C as a third programming language for code
  projects, following `docs/code-language-support.md`.
- Affected phases: P15/P16 code projects.
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark code projects support Python (interpreted) and Java (JVM,
compiled, Maven deps, JUnit). Adding C exercises the same seams but
with different answers: no package manager, a C/C++ split between
project sources (`.c`) and GoogleTest unit-test sources (`.cc`), a
compile stage producing objects rather than a single artifact, and no
runtime reflection for function-test discovery — C has no metadata, so
the harness must recover signatures by parsing source.

User-approved semantics (clarified before implementation):

- Toolchain: Debian trixie `gcc`/`g++` 14 (`runtime_version` `"14"`).
- Dependencies: none — C projects cannot install external packages.
- Function tests keep the shared Python-literal authoring contract
  (same as Java); the C worker marshals parsed values into C types.
- `unit_test` sources are C++ (`.cc`) GoogleTest files that wrap the
  project's C headers in `extern "C" {}` and provide a `main()` calling
  `RUN_ALL_TESTS()`.

## Options considered

- **Native C harness** — rejected for the same reason as Java's
  Java-native harness: a JSON parser, process manager, and literal
  codec in C is a large new attack/bug surface. A Python control-plane
  harness (`c_harness.py`) reuses `_run_limited`, spec loading, tracing,
  and the result protocol verbatim; student code still only ever runs
  as compiled `gcc`/`g++` binaries under gVisor.
- **Function signature discovery via compile probes** — rejected:
  C has no reflection and `auto` return-type inference is not
  dependable in C. The harness instead parses function *definitions*
  out of `.c`/`.h` sources (comments/strings stripped, `)` followed by
  `{` required) into a supported-type signature, generates a small C
  worker per test, and links it against the compile-stage objects.
- **Per-language literal syntax** — rejected per the language guide:
  per-language literal/matcher semantics are intentionally not
  abstracted. Authors use the shared Python-literal/JSON argument
  format; the harness coerces values onto the discovered C signature
  (documented subset below).
- **`main`-renaming at compile time (`-Dmain=…`)** — chosen: every
  `.c` is compiled with `-Dmain=cornmark_program_main_<sha1(rel)[:16]>`,
  giving each translation unit's entrypoint a unique symbol. The CLI
  link adds a tiny trampoline object whose `main` forwards to the
  entrypoint's renamed symbol; the function worker and gtest binary
  supply their own `main` with no project `main` left to collide.
- **Link-order + `-Wl,--allow-multiple-definition`** — rejected:
  first-definition-wins is GNU-ld-only (macOS `ld64` rejects the flag),
  makes duplicate *non*-`main` symbols silently resolve instead of
  failing, and cannot express "use this specific entrypoint's `main`"
  without ordering tricks. The rename approach is portable and makes
  multi-`main` projects link cleanly.

## Decision

- `cornmark_runner/languages/c.py` (`CRuntime`): `.c`/`.h` source
  members, entrypoints as archive-relative `.c` paths containing
  `main`, no dependency manifest (any non-comment content in
  `dependencies.txt` is rejected by `cornmark_runner/cdeps.py`),
  `gcc -c` compile stage into `/work/build` preserving relative paths
  with each file's `main` renamed to `_main_symbol(rel)`
  (`cornmark_program_main_<sha1(rel)[:16]>`), `c{version}` image
  template via `RunnerConfig.c_image_template`
  (`RUNNER_C_IMAGE_TEMPLATE`), env tags `c<ver>-<base-image-hash>`.
- `backend/sandbox.c.Dockerfile`: `debian:trixie-slim`, `gcc`/`g++`,
  `python3` (trusted harness control plane only), GoogleTest compiled
  once at image build into `/opt/cornmark-c/lib/libgtest.a` with
  headers at `/opt/cornmark-c/gtest/include`.
- `cornmark_runner/c_harness.py` is the exec-stage entry point:
  - `cli` — entrypoint is a `.c` path (explicit or the sole file
    defining `main`); linked once per test with a generated
    `main_trampoline.o` whose `main` forwards to the entrypoint's
    renamed symbol, then run per case with argv/stdin exactly like
    other languages. Multi-`main` projects link fine — every project
    `main` has a unique name and only the entrypoint's is called.
  - `unit_test` — the `.cc` source is compiled with `g++` against all
    project objects plus baked gtest; `GTEST_OUTPUT=xml:` produces the
    per-case report; a run that exits 0 without a gtest report fails
    (guards against a broken test binary).
  - `function` — the harness discovers a unique function *definition*
    and its signature, generates `worker.c` (prototype + stdin arg
    protocol + tagged-JSON result encoder), links it against all
    project objects, and runs it once per case. The function call runs
    in a `fork()`ed child so a student crash surfaces as a `Crash`
    worker error (failed) rather than a missing-marker `ProtocolError`
    (config error).
- Supported signature subset (anything else → test-level
  `unsupported_signature` error): return/param types limited to `void`,
  `_Bool`, the C integer types (`char`…`long long`, signed/unsigned),
  `float`/`double`, and `char *`/`const char *`. Argument coercion:
  ints range-checked per C type, floats accepted for floating params,
  `str`/`bytes`/`None` for string params (None → NULL), `bool` for
  `_Bool`. Results encode as the shared tagged JSON (`int`, `float`,
  `str`, `bool`, `none`); non-finite floats and invalid-UTF-8 strings
  are `UnsupportedResult` failures.
- App side: `CProjectLanguage` adapter (`.c`/`.h`, `dependencies.txt`
  manifest name kept so stray manifests are explicitly rejected, C
  identifier target functions, Java-style wrapper-dir stripping);
  `CODE_PROJECT_C_VERSION` (default `"14"`); frontend `languages.ts` C
  entry. Prism already ships `c`/`cpp` highlighting — no mapping
  needed.

## Rationale

- Keeps every contract guarantee: expected outputs/matchers never enter
  the sandbox, args travel over stdin, the spec is deleted before
  student code runs, and all student execution stays inside gVisor
  containers with the same resource bounds.
- The supported-type subset is deliberately small and documented;
  widening it later (e.g. `int *` array params, struct returns) is a
  harness-only change.
- No package-proxy changes: C has no runtime package installation, so
  `RUNNER_PACKAGE_ALLOWED_HOSTS` is untouched.

## Consequences and tradeoffs

- Signature discovery is heuristic source parsing, not a real C
  parser: K&R definitions, function-pointer params, arrays, typedefs,
  and `struct`/`enum` types yield `unsupported_signature`; multiple
  definitions yield `ambiguous_function`. This is documented in the
  frontend unit-test/function hints.
- The `-Dmain=<unique>` rename is a preprocessor rename, so any code
  that references `main` by name inside the same translation unit sees
  the renamed symbol consistently; cross-TU references to `main`
  (pathological) would fail to link. `main`-named identifiers in
  system headers are unaffected in practice.
- Function tests on multi-`main` projects still work (each `main` is
  unique); a genuinely duplicated *non*-`main` symbol across `.c`
  files fails the per-test link with `LinkError`, matching what a
  normal `gcc *.c` build would do.
- Env images for C are content-trivial (no deps) but still built through
  the standard path so `prepare`/publish flows stay uniform; the tag
  hashes the base image ID, so sandbox-image rebuilds invalidate them
  automatically.
- Trade-off accepted: `python3` in the C image is trusted tooling only,
  same posture as the Java image.
