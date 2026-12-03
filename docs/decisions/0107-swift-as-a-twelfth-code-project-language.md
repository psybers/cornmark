# ADR 0107: Swift as a twelfth code-project language

- Status: Accepted (implementation in progress on branch `swift-language`).
- Source: User request — add Swift as another programming language for
  code projects, following `docs/code-language-support.md`; semantics
  confirmed with the user before implementation (full parity with the
  existing languages: function, unit-test, and CLI test kinds).
- Affected phases: P15/P16 code projects.
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark code projects support Python (interpreted), Java and Kotlin
(JVM, compiled, Maven deps, JUnit), C and C++ (compiled, no deps,
GoogleTest), JavaScript and TypeScript (Node, npm deps), Haskell
(compiled, Hackage deps, HUnit), Racket (compiled, package catalogs,
rackunit), and SWI-Prolog (interpreted-ish, no deps, plunit — ADR 0094).
Swift is a statically typed, compiled systems/application language with
a single-toolchain distribution (`swiftc` + XCTest inside the official
Docker image), no package-manager requirement for coursework, and a
module model where every submitted `.swift` file shares one module.

User-approved semantics (confirmed before implementation):

- Language key `swift`; runtime pinned by
  `CODE_PROJECT_SWIFT_VERSION` (default `"6.4"`, tracking the 6.4.x
  patch line of the official `swift:<ver>-noble` image).
- Sources: `.swift` files only.
- Dependencies: none — the `dependencies.txt` manifest is rejected
  outright, reusing the shared no-packages policy (`cdeps`). Students
  may `import Foundation` (it ships inside the toolchain) but cannot
  add packages.
- Compilation: a whole-module `swiftc -typecheck` pass runs as the
  compile stage for early `compile_error` reporting (the Haskell
  pattern); per-test binaries are compiled inside the bounded
  execution stage because function workers, XCTest bundles, and CLI
  executables need different entry points.
- `function` tests: `target_function` is a plain top-level `func`
  name. Case `arguments`/`expected` keep the shared Python-literal
  contract (`cornmark_runner.literals`); results cross the boundary
  as the shared tagged-JSON encoding via a trusted Swift codec.
- `unit_test` tests: instructor `source` is an XCTest suite —
  `XCTestCase` subclasses with `test*` methods — compiled together
  with the student sources into one module and run through a
  generated `XCTMain` entry.
- `cli` tests: `entrypoint` is an archive-relative `.swift` path
  carrying an entry marker (`main.swift` basename or an `@main`
  type); the compiled executable runs once per case.

## Options considered

- **SwiftPM (`swift build`/`swift test`) as the build system** —
  rejected: SwiftPM writes a multi-hundred-MB `.build` directory and
  module caches that do not fit the 64 MiB `/work/jt` tmpfs, adds
  package-resolution surface the no-deps policy forbids anyway, and
  its test discovery does not map onto per-test binaries. Direct
  `swiftc` invocation mirrors the Haskell harness instead.
- **Whole-module compile artifact reused across tests** — rejected:
  function workers need a generated `@main` driver reading a stdin
  protocol, XCTest needs a generated `XCTMain` runner, and CLI needs
  the student's own entry point; one binary cannot serve all three.
  Per-test `swiftc` compiles inside the exec stage (same split as
  Haskell, ADR 0092) keep each artifact minimal.
- **New tagged-JSON tags or a Swift-side JSON library** — rejected:
  Foundation's `JSONSerialization`/`Codable` exist in the image, but
  the trusted `swift_support.swift` ships a small hand-rolled parser
  and tagged codec so the wire format stays byte-identical to
  `literals.py` without depending on Foundation serialization
  quirks. Complex numbers and bytes have no Swift literal mapping and
  are rejected like other unsupported values.
- **Allowing `main.swift` top-level code in function/unit compiles** —
  rejected: `-parse-as-library` (required so the generated driver is
  the only entry point) rejects top-level expressions everywhere,
  including `main.swift` — the same constraint SwiftPM packages have.
  `@main` types are the supported entry form and are neutralized for
  library compiles (see below).

## Decision

Implement `swift` following `docs/code-language-support.md` with the
semantics above: `SwiftProjectLanguage` app adapter,
`SwiftRuntime` runner runtime, `sandbox.swift.Dockerfile`
(`swift:6.4-noble` + python3 harness control plane, mirroring the
Java/Haskell images), a `swiftc -typecheck` compile stage, and
`swift_harness.py` — a trusted Python control plane that compiles and
drives Swift binaries inside the execution container — plus
`swift_support.swift`, the trusted in-image source providing the JSON
parser, `CmTagged`/`cmFrom`/`cmTagged` codec, and `cmEmitOK`/
`cmEmitError` marker emission. Student sources compile with
`-swift-version 5` so submissions keep Swift 5 language semantics on
the Swift 6 toolchain.

## Consequences and tradeoffs

- Function/unit compiles use `-parse-as-library` and rewrite any
  student file carrying an `@main` attribute into `jt/` with the
  attribute blanked (positions preserved via the comment/string
  stripper), because a student `@main` would emit a second `main`
  symbol and collide with the generated driver. `main.swift`
  top-level code fails function/unit compiles with a clear
  diagnostic; CLI tests are unaffected. This is documented in the
  help article and the harness docstring.
- Per-test compiles make each `function`/`unit_test` case batch pay
  one `swiftc` invocation (~1–3 s warm, more cold); timeouts are
  per-test as configured. Whole-module typecheck means syntax/type
  errors surface once as `compile_error` before any test runs.
- Function discovery is a stripped-source scanner over top-level
  `func` declarations only: methods, generic functions, `async`,
  closures/function types, `inout`, and `private`/`fileprivate`
  decls are unsupported (`unsupported_signature`); same-named decls
  across files are `ambiguous_function`. Type mapping covers the
  scalar types, optionals, `[T]`/`Array<T>`, `Set<T>`, and
  `[String: V]`/`Dictionary<String, V>` — non-String-keyed
  dictionaries have no literal form.
- XCTest runs synchronously only; `async` test methods are reported
  as skipped with a stderr note. Per-case outcomes map from
  `Test Case '...' passed|failed|skipped` lines.
- `dependencies.txt` manifests are rejected exactly as in C/C++/Prolog;
  there is no package stage and no new package-proxy hosts.
- The sandbox image is the official multi-GB `swift` toolchain plus
  python3; operators should expect a large first pull and should keep
  the `swift<ver>` image tag for every `runtime_version` that can
  still be regraded.
