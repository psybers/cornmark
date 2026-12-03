# ADR 0104: Kotlin as a tenth code-project language

- Status: Accepted (implemented).
- Source: User request — add Kotlin as another programming language for
  code projects, following `docs/code-language-support.md`; semantics
  clarified with the user before implementation.
- Affected phases: P15/P16 code projects.
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark code projects already support Python (interpreted), Java
(compiled JVM, Maven dependencies, JUnit), C and C++ (compiled, no
dependencies, GoogleTest), JavaScript and TypeScript (Node), Haskell
(GHC/Hackage), Racket (`raco`), and SWI-Prolog. Kotlin is a JVM language
with a distinct source syntax and compiler (`kotlinc`) but the same
bytecode, dependency-resolution, and JUnit execution model as Java.
Adding it exercises the language-abstraction seams (ADR 0051) while
reusing the Java/Maven/JUnit plumbing rather than duplicating it.

User-approved semantics (clarified before implementation):

- Language key `kotlin`; runtime pinned by
  `CODE_PROJECT_KOTLIN_VERSION` (Kotlin release, default `"2.4.21"`).
- Sources: `.kt` files only; `.kts` scripts and `.java` helpers do not
  count as Kotlin source members.
- Dependencies: the same `dependencies.txt` Maven coordinate manifest
  and `maven` policy as Java (`groupId:artifactId:version[:classifier]`).
- Compilation: a `kotlinc` compile stage writes class files to
  `/work/build`; there is no separate Kotlin/JVM bytecode staging
  format beyond the standard compile-stage contract (ADR 0053).
- Entrypoints: fully-qualified JVM class names (for example
  `com.example.MainKt` for top-level `fun main` or an `object`/class
  with a JVM-compatible `main`); discovery uses the shared JVM class
  index.
- Unit tests: JUnit 5 (Jupiter) Kotlin sources compiled with `kotlinc`
  and run through the baked JUnit Platform Console Standalone jar.
- Function tests: shared Python-literal/JSON argument encoding and the
  shared tagged-JSON result encoding; JVM reflection invokes the
  discovered method. Kotlin `object` and `companion object` receivers
  resolve through their generated `INSTANCE`/`Companion` fields.
- Availability: enabled on deploy like the other registered languages;
  the sandbox image remains an operator prerequisite.

## Options considered

- **A fully separate Kotlin runtime duplicating Java's Maven/package
  logic** — rejected: dependency validation, Maven resolution scripts,
  env-image jar layout, run-env binds, and freeze reporting are
  identical; duplicating them would let the two JVM languages drift.
- **Subclassing `JavaRuntime` and overriding only Kotlin-specific
  hooks** — selected: source predicate, entrypoint validation,
  `kotlinc` compile argv/env, Kotlin harness path, sandbox image
  template/Dockerfile, and env-image tag prefix stay explicit while
  Maven policy and package scripts are inherited unchanged.
- **Gradle or Kotlin Multiplatform (KMP) dependency manifests** —
  rejected for this slice: CornMark's existing JVM contract is Maven
  coordinates in `dependencies.txt`, and Gradle/KMP introduce project
  files, wrapper/toolchain resolution, and metadata the current archive
  model does not carry.
- **kotlin-reflect baked into the sandbox** — rejected: it is a normal
  Maven artifact and should be declared as a dependency when needed;
  baking it would silently change the dependency surface.
- **Native Kotlin scripting (`.kts`) support** — deferred: `.kts` uses
  script semantics and a different compilation entry path; `.kt`
  sources cover the teaching use case.
- **Top-level function name as the `target_function`** — retained via
  JVM discovery: `kotlinc` emits top-level functions into `<File>Kt`
  classes, and the class index reports method names, so the existing
  unique/ambiguous discovery contract applies unchanged.

## Decision

Implement `kotlin` as a first-class code-project language across the
existing registries:

- **Django adapter** (`apps.projects.languages.KotlinProjectLanguage`):
  subclasses the Java adapter for `.kt` source membership, Maven
  `dependencies.txt`, common-prefix archive normalization, and simple
  JVM identifier target functions; `CODE_PROJECT_KOTLIN_VERSION`
  records the Kotlin release in published snapshots.
- **Runner runtime** (`cornmark_runner.languages.kotlin.KotlinRuntime`):
  subclasses `JavaRuntime` for Maven validation/rendering, package and
  env-build scripts, run-env binds, and freeze reporting; overrides the
  registry name, `.kt` source predicate, dotted JVM entrypoint rules,
  `kotlin{version}` sandbox image template, `sandbox.kotlin.Dockerfile`,
  `kotlin` env-image tag prefix, `kotlinc` compile argv/env, and
  `kotlin_harness.py` exec argv.
- **Compile stage**: `kotlinc -nowarn -no-stdlib -no-reflect` compiles
  all `.kt` files under `/work/src` into `/work/build` in one
  invocation. Because `kotlinc` does not expand `dir/*` classpath
  wildcards (KT-9756), the trusted compile script enumerates the baked
  Kotlin stdlib/annotations jars, the JUnit jar, `/work/libs/*.jar`, and
  `/opt/cornmark-libs/*.jar` explicitly; execution keeps the Java-style
  wildcard `CLASSPATH` for `java -cp`.
- **Sandbox image** (`backend/sandbox.kotlin.Dockerfile`):
  `eclipse-temurin` JDK + Maven + pinned Kotlin compiler distribution
  under `/opt/kotlinc` + baked JUnit Platform Console Standalone jar +
  python3 for the trusted harness control plane + the shared
  `javaharness/CornMark.java` helper compiled to `/opt/cornmark-harness`.
- **Harness** (`cornmark_runner.kotlin_harness.py`): Python control
  plane mirroring `java_harness.py`; `unit_test` sources are compiled
  with `kotlinc` into `/work/jt/classes` and run through JUnit's
  console launcher with XML case reporting; `cli` runs
  `java -cp … <fqcn> <args>` per case; `function` runs the shared
  `CornMark worker` with `"kotlin": true` so Kotlin singleton receivers
  resolve correctly.
- **Shared JVM helper** (`javaharness/CornMark.java`): accepts the
  optional `kotlin` worker-spec flag and resolves `object`/companion
  receivers via generated `INSTANCE`/outer-class `Companion` fields;
  package/class scanning tolerates Kotlin's semicolon-free `package`
  directives and Kotlin declaration keywords.

## Rationale

Kotlin's JVM output makes the Java sandbox and Maven/JUnit machinery the
correct base: submissions still produce `.class` files under
`/work/build`, dependencies still resolve as Maven jars into
`/work/libs` or `/opt/cornmark-libs`, and tests still run under JUnit 5.
The only genuinely new execution surface is `kotlinc` compilation and
Kotlin-specific source/entrypoint/discovery rules, so subclassing keeps
those differences localized and reviewable. Reusing the shared
`CornMark.java` index/worker avoids a second reflective harness while
the small `kotlin` flag handles Kotlin's singleton object model.

## Consequences and tradeoffs

- **Security:** unchanged sandbox contract — runsc, no network during
  compile/exec, read-only rootfs, unprivileged user, bounded resources.
  Maven egress remains restricted to the existing allowlisting proxy
  (`repo.maven.apache.org`/`repo1.maven.org` already permitted); no new
  package hosts are required. Student Kotlin code never runs inside the
  trusted Python harness control plane.
- **Version pinning:** `runtime_version` records the Kotlin release
  (`2.4.21` by default). The Temurin JDK and JUnit versions are sandbox
  image build args; env-image tags include the base image ID, so a
  rebuilt sandbox image invalidates cached env images correctly.
- **Classpath limitation:** `kotlinc` requires explicit jar paths for
  compilation, so the compile/unit-test scripts enumerate classpath
  entries with shell globs; `java -cp` still uses wildcards. Missing
  directories are tolerated by the `-e` guards.
- **Kotlin object model:** function discovery indexes JVM methods, so
  `object Foo` and `companion object` methods are discoverable; the
  worker must use the singleton receiver rather than a private
  constructor. Top-level functions are discovered through their
  generated `<File>Kt` classes exactly like other JVM members.
- **Authoring semantics:** `target_function` remains a simple JVM
  method name; `entrypoint` remains a dotted JVM class name. Kotlin
  backtick-escaped identifiers, operators, suspend functions beyond
  ordinary reflective invocation, multiplatform/common sources, and
  `.kts` scripts are outside this slice.
- **Dependencies:** Kotlin declarations requiring `kotlin-reflect`,
  coroutines, or other libraries must list them in `dependencies.txt`
  like Java Maven coordinates; only the Kotlin standard library and
  annotations jars are baked into the image.
- **Verification:** runner unit tests cover registry/contract hooks and
  package/env scripts; live `kotlinc`/`java` harness tests cover
  function discovery (top-level, instance, `object`, companion), CLI
  discovery/explicit entrypoints, and JUnit XML case reporting when the
  local toolchain is present; Django tests cover adapter rules,
  language options, project creation, and submission preparation. The
  `cornmark-runner-sandbox:kotlin2.4.21` image must be built before live
  sandbox evaluation.
