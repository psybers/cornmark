# ADR 0053: Optional per-language compilation stage in the runner

- Status: Accepted.
- Source: User directive — some languages require compiling student
  submissions before they can run (Python does not); compilation
  failures must not consume the student's attempt limit, and both
  staff and student UIs must surface the compiler output when a
  compilation step exists. Builds on [ADR
  0051](0051-language-abstraction-for-code-projects.md) (the
  `LanguageRuntime` abstraction this extends) and [ADR
  0039](0039-code-runner-isolation.md) (sandboxed runner pipeline).
- Affected phases: 16 (code runner), 17 (attempt lifecycle/limits).
- Supersedes: None.
- Superseded by: None.

## Context and problem

ADR 0051 made the runner contract language-agnostic but assumed every
language's submissions execute directly from source: archive extraction
flows straight into the package stage and then the test-execution
container. Languages with a compile step (e.g. `javac`, `g++`,
`dotnet build`) need an intermediate stage that turns source into
runnable artifacts, and a failed compile is a distinct outcome:
the student's code never ran, so — per product decision — the attempt
must not count against their attempt limit/cooldown, and the compiler
diagnostics must reach both the learner (so they can fix and
resubmit) and staff (for review/debugging). Python has no such step
and must see no change in behavior or UI.

## Options considered

- **Compilation inside each language's in-sandbox harness.** Rejected:
  it splits the "does the submission build?" gate across N harness
  implementations and makes the failure outcome a per-language result
  convention rather than a contract-level one; the app could not
  distinguish "compile failed before any test ran" from "tests ran and
  failed" without every harness agreeing on a result shape anyway.
- **Compile stage orchestrated by the runner service, declared by the
  language runtime.** Selected: the service owns stage ordering,
  container sandboxing, timeouts, and the contract error code; the
  `LanguageRuntime` only declares *how* to compile (argv). This keeps
  one pipeline, one failure taxonomy, and one debug-record shape for
  every language.
- **Compile as part of the package-install stage.** Rejected: package
  install is dependency resolution (refunded on index/sandbox faults);
  mixing compilation into it would blur two different failure
  semantics and force recompiles on dependency-only changes.

## Decision

`LanguageRuntime.compile_argv(src_dir, build_dir)` returns the
container argv for a compilation stage, or `None` for languages that
need none (CPython). For `evaluate` requests only, the runner service
runs that argv once — after package install, before the test-execution
stage — in the same sandbox image with the same isolation profile
(`runsc`, no network, read-only rootfs, uid 65534, cgroup limits),
`/work/src` read-only, a fresh writable `/work/build`, and the
run-environment bind when one exists. `/work/build` is then mounted
read-only into the execution stage and its path is published to the
harness via `spec["build_dir"]`.

Exit 0 proceeds to the execution stage. Any other exit — or a
`RUNNER_COMPILE_TIMEOUT_SECONDS` (default 300s) timeout — returns the
contract error code `compile_error` with a bounded compiler-output
tail; the compile container is still recorded in the staff debug
record under stage `compile`.

App side, `compile_error` maps to the new `CodeAttempt.FailureKind.
COMPILE_ERROR`: it joins `infrastructure`/`dependency_resolution` in
never consuming the attempt limit/cooldown (`NON_CONSUMING_FAILURE_KINDS`)
but — unlike them — is **not** staff-retryable, because recompiling the
same immutable archive under the same pinned version fails
identically. The sanitized output tail is stored in `failure_detail`
and exposed to the learner (like `dependency_resolution`) and staff.
Learner UI shows compile-specific copy; staff UI shows the raw detail
and the `compile` stage in the sandbox debug dialog. Languages with no
compile step (`python`) produce no compile container, no `build_dir`,
and no `compile_error` — nothing about compilation is visible.

## Rationale

- One orchestration point means sandboxing, timeouts, cleanup, and
  debug recording cannot drift per language.
- `None`-default semantics make "no compilation" the zero-cost path:
  Python's pipeline, contract traffic, and UI are byte-for-byte
  unchanged.
- Refunding the attempt matches the product rule that failures before
  student code *runs* never consume attempts; withholding retry
  respects determinism (a retry of identical inputs cannot succeed).
- Reusing `failure_detail` (bounded, tail-kept, stderr-sliced for
  learners) avoids a new storage field, migration-heavy payload, and
  serializer surface for what is the same class of diagnostic as
  dependency-resolution output.

## Consequences and tradeoffs

- A new language implementing `compile_argv` gets compile gating,
  refund semantics, and UI surfacing for free; its harness must know
  to consume artifacts under `/work/build` (path provided in the spec).
- Compile time is bounded by `RUNNER_COMPILE_TIMEOUT_SECONDS` and
  counts against the run's wall clock but not per-test timeouts.
- Compiler output is truncated to the same bound as other failure
  details (~2 KB tail for learners, ~1.5 KB inside the runner
  message); extremely verbose diagnostics lose their head, matching
  existing dependency-resolution behavior. Learner-visible detail is
  the stderr tail, so language adapters should emit diagnostics on
  stderr (the ``compile_argv`` contract says so).
- ``/work/build`` artifacts are capped by
  ``RUNNER_COMPILE_MAX_OUTPUT_BYTES`` (default 2 GiB), mirroring the
  run-environment size sanity so compiler output cannot fill the
  runner host disk; the compile tmpfs is exec-capable for toolchain
  helpers, matching the package stage.
- `prepare` requests never compile (they build environments, not
  evaluate submissions).
- Migration `projects.0011` adds the `compile_error` choice; OpenAPI
  enums and `schema.d.ts` regenerated. Affects the attempt failure
  taxonomy documented in submissions API/module docs.
