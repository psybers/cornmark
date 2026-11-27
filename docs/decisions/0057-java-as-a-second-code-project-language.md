# ADR 0057: Java as a second code-project language

- Status: Accepted (implemented).
- Source: User request — proof-of-concept second language: Java with
  `javac` compilation, `java <class>` execution, JUnit 6.1.2 unit
  tests, `eclipse-temurin:25-jdk` sandbox, and Maven-coordinate
  student dependencies.
- Affected phases: P15/P16 code projects.
- Supersedes: None.
- Superseded by: None.

## Context and problem

ADR 0051 abstracted the language seam; ADR 0053 added the compile
stage; ADR 0055 added availability management. Java exercises every
hook at once and forces decisions the Python-only implementation never
had to make: a real `compile_argv`, a non-pip dependency manifest, a
non-Python in-sandbox harness, and Maven Central egress through the
package proxy.

## Options considered

- **Java-native harness (~1000 lines: JSON parser, process manager,
  JUnit listener, literal codec)** — most faithful to "each language
  ships its own harness", but a large new attack/bug surface for a
  proof of concept.
- **Python harness inside the Java image (chosen)** —
  `cornmark_runner/java_harness.py` reuses the CPython harness's
  battle-tested `_run_limited` (timeout/process-group kill/output
  caps), spec loading, tracing, and result protocol verbatim. Only two
  small JVM helpers are new: `javaharness/CornMark.java` (`index` mode
  for class/method discovery, `worker` mode for reflective function
  invocation with Python-literal argument parsing and tagged result
  encoding) and the baked JUnit console-standalone jar for unit tests.
  The image carries `python3` purely as trusted runner tooling —
  student code still only ever executes as `java`/`javac`/`mvn`
  children under the same gVisor isolation.
- **Maven vs Gradle for dependency resolution** — Maven chosen: a
  minimal generated pom + `dependency:copy-dependencies` resolves
  transitives with one pinned plugin; Gradle needs a build script,
  wrapper, and a heavier daemon for the same result. Students supply
  bare `groupId:artifactId:version[:classifier]` coordinates either
  way.

## Decision

- `cornmark_runner/languages/java.py` (`JavaRuntime`): `.java` source
  members, dotted-class-name entrypoints, `dependencies.txt` manifest
  of Maven coordinates validated by the new shared
  `cornmark_runner/maven.py` policy module (rejects options, URLs,
  paths, shell metacharacters; enforces segment syntax), `javac`
  compile stage (`find … -exec javac … {} +` into `/work/build`),
  `java{version}` image template via `RunnerConfig.java_image_template`
  (`RUNNER_JAVA_IMAGE_TEMPLATE`), env tags `java<ver>-<reqhash>`,
  Maven resolve scripts for `/work/libs` (per-run) and
  `/opt/cornmark-libs` (env image, outside the `/work` bind so
  `docker commit` captures it), freeze via jar listing.
- JUnit is **baked** into the sandbox image
  (`/opt/cornmark-java/junit-standalone.jar`, console-standalone
  6.1.2 fetched at build), so `test_runner_requirement` is `None` —
  unlike pytest there is no per-run pin; the image tag's base-image
  digest already covers the version.
- `cornmark_runner/java_harness.py` is the exec-stage entry point:
  unit tests compile+run via `javac` + `ConsoleLauncher` with JUnit
  XML reports parsed into cases; cli tests run
  `java -cp … <entrypoint> <args>`; function tests discover a unique
  class via `CornMark index` then invoke per case via `CornMark worker`
  (stdin spec → marker JSON, identical protocol to the Python worker).
  Function/cli argument and matcher semantics are unchanged —
  literals and matchers are evaluated on decoded values, which the
  Java worker encodes with the same tagged-JSON schema.
- `backend/sandbox.java.Dockerfile`: `eclipse-temurin:25-jdk`, Maven
  3.9.11 binary, `python3`, compiled `CornMark` helper, JUnit jar.
- App side: `JavaProjectLanguage` adapter (`.java`, `dependencies.txt`,
  coordinate validation via `cornmark_runner.maven`, Java-identifier
  target functions, wrapper-dir stripping with no import-root
  preservation); `CODE_PROJECT_JAVA_VERSION` (default `25`);
  frontend `languages.ts` JAVA entry.
- Proxy allowlist default gains `repo.maven.apache.org` and
  `repo1.maven.org`; the resolve scripts translate `HTTPS_PROXY` into
  a generated `/work/maven-settings.xml` passed via `mvn -s` (the JVM
  ignores `*_PROXY` env vars and Maven's resolver transport ignores
  `proxyHost` system properties — corrected post-merge, see
  `docs/PROGRESS.md` "Java Maven proxy fix") and pin
  `-Dmaven.repo.local=/work/m2` because
  the sandbox user has no writable `$HOME`. Package/env-build stages
  replace `PATH`, so scripts export the toolchain PATH explicitly.

## Consequences

- Java projects get compile-error refunds for free via ADR 0053's
  `compile_error` path; `compile_argv` returning argv gates exec.
- Function-test discovery is class-based (unique class declaring a
  compatible method — static, or instance invoked on a fresh
  no-arg-constructed receiver per case) rather than file-based;
  overloads resolve by arity/coercion inside the worker, true
  ambiguity across classes reports `ambiguous_function`. Amended
  post-merge: instance methods are supported because students
  naturally write `Calculator`-style classes; a target that only
  exists as an instance method on a class without an accessible
  no-arg constructor fails the case as `TypeError`, not a config
  error. Anonymous, local, and non-static member classes are
  excluded from the index — they can never be constructed for an
  instance call, so their methods could only produce phantom
  ambiguity.
- Literal arguments support the Python-literal subset (strings, ints,
  floats, bool/None, list/tuple/dict/set); triple-quoted strings,
  bytes, and complex numbers are rejected as `BadLiteral`. Result
  encoding mirrors `literals.py` including set/dict canonical
  ordering.
- `CornMark index` loads every top-level class without initializing
  (`Class.forName(…, false, …)`), so static initializers do not run
  during discovery; unloadable classes are skipped.
- Trade-off accepted for the POC: python3 in the Java image is
  trusted tooling, documented here; a future JVM-native harness could
  replace `java_harness.py` without contract changes.
