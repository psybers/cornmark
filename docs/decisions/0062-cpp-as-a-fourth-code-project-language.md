# ADR 0062: C++ as a fourth code-project language

- Status: Accepted (implemented).
- Source: User request — add C++ as another programming language for
  code projects, following `docs/code-language-support.md`.
- Affected phases: P15/P16 code projects.
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark code projects support Python (interpreted), Java (JVM,
compiled, Maven deps, JUnit), and C (compiled, no deps, GoogleTest —
ADR 0061). C++ shares C's toolchain family (Debian `g++`, the same
baked GoogleTest archive, the same compile-to-objects + per-test link
shape) but differs in the details that matter: richer type syntax
(`std::string`, references, `const`, qualified names), name mangling
(no `extern "C"` needed — and none wanted), overloading, and a
`gnu++20` dialect.

User-approved semantics (clarified before implementation):

- Language key `cpp`; runtime pinned by `CODE_PROJECT_CPP_VERSION`
  (GCC major, default `"14"` — same trixie toolchain as C).
- Dependencies: none — the `dependencies.txt` manifest is rejected
  outright, reusing `cornmark_runner.cdeps`.
- Sandbox image: **reuse the C image** (`cornmark-runner-sandbox:c14`)
  — it already ships `g++` 14 and `libgtest.a`; no new Dockerfile.
- Function tests keep the shared Python-literal authoring contract;
  the harness marshals parsed values into C++ types.
- `unit_test` sources are ordinary C++ (`.cc`/`.cpp`) GoogleTest files —
  no `extern "C"` wrapping, since project sources are C++ too.
- Function-test signature scope: an **extended subset** of C++ — see
  below.

## Options considered

- **Share `c_harness.py` via a language parameter** — rejected: the C
  scanner/classifier is C-typed throughout (specifier tables, `char *`
  strings, no references/`std::string`/overloads) and the generated
  worker is C. Threading a mode flag through ~1600 lines would make
  both languages harder to audit. Instead `cpp_harness.py` imports the
  language-neutral machinery from `c_harness` (`_run`, object/digest/
  include helpers, gtest XML parsing, worker-marker extraction, the
  stdin argument protocol, `_Signature`/`_CType`, literal encoding)
  and implements only the C++-specific scanning, classification,
  worker generation, and dispatch.
- **C++ reflection/`typeid`-based discovery** — rejected for the same
  reason as C/Java probes: return types and parameter types are not
  recoverable at runtime in a useful form, and compiling probe programs
  per candidate is fragile. Source parsing remains the mechanism.
- **Namespace/class/template support in function tests** — deferred:
  definitions inside `namespace {}` sit at brace depth > 0 and are not
  discovered (`function_not_found`); member functions, templates,
  `auto`/trailing returns, and function pointers yield
  `unsupported_signature`. Qualified targets like `ns::f` are not
  accepted by `is_valid_target_function`. This is a documented subset,
  not an oversight — extending it is a contract-visible change.
- **Overload resolution** — chosen, mirroring Java's arity/coercion
  scoring in spirit but simpler: all definitions of the target name
  are classified; per case, argument literals are decoded first, then
  the unique candidate whose arity matches and whose parameter kinds
  accept every literal is selected (exact-kind matches outrank
  promotions like `int` → `double`). Ties or no match fail the case;
  candidates with unsupported signatures are ignored. The worker is
  still generated per selected signature (cached by `(target, sig)`).
- **Mutable references / `T&` out-params** — rejected: the stdin
  protocol is input-only and only the return value is reported, so an
  out-parameter could never be observed. `const T&` parameters are
  accepted (the worker passes a local lvalue that binds naturally).
  `T&&` is likewise unsupported.
- **Structs/aggregates pass-by-value** — rejected for v1: field
  discovery and JSON↔aggregate mapping is a contract-semantics
  change. `unsupported_signature`.

## Supported function-test subset (cpp)

Parameters and return types:

- `void` (return only), `bool`, the C++ integer types (`char` …
  `unsigned long long`, `signed`/`unsigned` alone), `float`, `double`
- `char *`, `const char *` → C strings (mapped to/from Python `str`;
  `None` ↔ `nullptr`). Only the plain `char` family: `signed char *`
  and `unsigned char *` report `unsupported_signature` because the
  worker's `char *` buffer cannot bind to them.
- `std::string` by value or `const std::string &` → mapped to/from
  Python `str` (UTF-8 validated, NUL rejected on input)
- `const T &` for any supported arithmetic/bool/string `T` → treated
  as `T` (the worker binds a local lvalue)

Everything else — pointers other than single `char *`, references
other than `const T &`, `long double`, `wchar_t`/`char16_t`/`char32_t`,
`size_t`/typedefs, arrays, function pointers, templates, `auto`,
trailing return types, namespaces, classes/structs/enums, `volatile`
semantics — yields `unsupported_signature` (or `function_not_found`
when no file-scope definition exists).

Overloads are resolved per case as described above; genuinely ambiguous
cases report a failed case rather than guessing. Known scoring
limitations, all fail-closed: all integer widths share one literal
kind, so `f(int)` vs `f(long)` ties report `AmbiguousFunction` even
when the value would fit `int`; `const T &` collapses to `T`, so
`f(int)` and `f(const int &)` defined in different files report
`ambiguous_function`; C++20 `requires`-clauses are not scanned, so
such definitions report `function_not_found`.

## Compilation and execution

- Compile stage: `g++ -std=gnu++20 -O0 -g -Wall -Wextra
  -Dmain=cornmark_program_main_<sha1(rel)[:16]> -I/work/src -c` per
  `.cpp`/`.cc`/`.cxx`/`.c++`/`.C` source into `/work/build`, preserving
  relative paths with the extension kept in the object name
  (`foo.cpp.o`) — the same anti-collision and `main`-renaming scheme as
  C, so harness binaries link with no linker-specific flags and
  multi-`main` projects work.
- `cli`: identical trampoline design; the trampoline is C++ and its
  `main` arity/types are generated from the entrypoint's detected
  `main` parameter list (covers `()`, `(int, char**)`,
  `(int, char**, char**)`).
- `unit_test`: instructor `.cc`/`.cpp` GoogleTest source compiled with
  `g++ -std=gnu++20` against all objects + baked `libgtest.a`;
  `GTEST_OUTPUT=xml:` per-case report, same as C.
- `function`: per-signature `worker.cpp` generated with the same
  stdin `tag<TAB>payload` protocol and tagged-JSON result encoding;
  the defining translation unit is `#include`d under
  `#define main …`/`#undef main` so `static` file-scope targets work
  (anonymous-namespace definitions sit at brace depth > 0 and are not
  discovered); the call runs in a `fork()`ed child so crashes report
  `Crash`/`Exit`.
- **Result-marker integrity** — the stdin protocol's first line carries
  a per-case nonce that the worker echoes inside every
  `__CORNMARK_RESULT__` marker; the runner only accepts markers tagged
  with that nonce. Student code (including processes it `fork()`s, or
  C++ global constructors in the included translation unit) can print
  forged markers to inherited stdout but cannot learn the nonce — it
  travels only over the stdin pipe and is stored as raw bytes, scrubbed
  from the freed stdin buffer before `fork()`. The call child also
  calls `setpgid(0, 0)` so the parent can `kill(-pid, SIGKILL)` every
  descendant before exiting. The same nonce protocol was retrofitted
  into the C worker, which had the identical exposure.
- All C review hardening carries over by construction: `-idirafter`
  student include dirs in trusted compiles, SHA-256 binary integrity
  checks per case, per-test `/work/jt` reclamation + final wipe,
  exit-0-without-marker → student `Exit`, `main` rejected as a
  function-test target, gtest tarball already sha256-pinned.

## Consequences and tradeoffs

- `cpp` reuses the C sandbox image: `CODE_PROJECT_CPP_VERSION` and
  `CODE_PROJECT_C_VERSION` should name the same GCC major; the runner
  resolves `cornmark-runner-sandbox:c{version}` via
  `RUNNER_CPP_IMAGE_TEMPLATE` (default identical to the C template).
  Diverging versions fail closed (`sandbox_unavailable`) rather than
  silently mismatching — an operator can point
  `RUNNER_CPP_IMAGE_TEMPLATE` at a different tag if needed.
- Name mangling means no `extern "C"` is needed anywhere; it also means
  the trampoline/worker must be compiled as C++ with matching
  signatures — handled by generating declarations from the detected
  `main`/function signatures.
- The extended subset is deliberately bounded; unsupported constructs
  fail loudly at authoring/run time with `unsupported_signature`,
  never silently.
- `dependencies.txt` manifests are rejected exactly as in C; there is
  no package stage for `cpp`.
