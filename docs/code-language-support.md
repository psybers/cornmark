# Adding a programming language to code projects

This guide describes the complete change needed to add a new language to
CornMark's code-project feature. It is written from the Python, Java,
Kotlin, C, C++, JavaScript, TypeScript, Haskell, Racket, Prolog, Go,
and Swift, and Rust implementations; use those as the reference
before starting.

Read these first:

- [ADR 0039 — code runner isolation](decisions/0039-code-runner-isolation.md)
- [ADR 0044 — prebuilt environment images](decisions/0044-prebuilt-project-environment-images.md)
- [ADR 0048 — submission bundling and archive normalization](decisions/0048-submission-bundling-and-archive-normalization.md)
- [ADR 0051 — language abstraction](decisions/0051-language-abstraction-for-code-projects.md)
- [ADR 0053 — per-language compilation stage](decisions/0053-per-language-compilation-stage.md)
- [ADR 0055 — language availability](decisions/0055-superuser-managed-code-language-availability.md)
- [ADR 0057 — Java as a second language](decisions/0057-java-as-a-second-code-project-language.md)
- [ADR 0061 — C as a third language](decisions/0061-c-as-a-third-code-project-language.md)
- [ADR 0062 — C++ as a fourth language](decisions/0062-cpp-as-a-fourth-code-project-language.md)
- [ADR 0088 — JavaScript as a fifth language](decisions/0088-javascript-as-a-fifth-code-project-language.md)
- [ADR 0090 — TypeScript as a sixth language](decisions/0090-typescript-as-a-sixth-code-project-language.md)
- [ADR 0092 — Haskell as a seventh language](decisions/0092-haskell-as-a-seventh-code-project-language.md)
- [ADR 0093 — Racket as an eighth language](decisions/0093-racket-as-an-eighth-code-project-language.md)
- [ADR 0094 — SWI-Prolog as a ninth language](decisions/0094-swi-prolog-as-a-ninth-code-project-language.md)
- [ADR 0104 — Kotlin as a tenth language](decisions/0104-kotlin-as-a-tenth-code-project-language.md)
- [ADR 0106 — Go as an eleventh language](decisions/0106-go-as-an-eleventh-code-project-language.md)
- [ADR 0107 — Swift as a twelfth language](decisions/0107-swift-as-a-twelfth-code-project-language.md)
- [ADR 0108 — Rust as a thirteenth language](decisions/0108-rust-as-a-thirteenth-code-project-language.md)
- [docs/operations.md §11](operations.md) for sandbox-image and runner operation

## Architecture at a glance

There are **two language registries**, one in each deployable artifact:

| Side | Registry | Owns |
|---|---|---|
| Django app | `backend/apps/projects/languages.py` — `ProjectLanguage` | Upload/archive rules, dependency-manifest member and policy, target-function name validation, runtime version stamped into snapshots, language picker options |
| Runner service | `backend/cornmark_runner/languages/` — `LanguageRuntime` | Contract validation, archive source predicate, dependency validation/rendering, sandbox/env image naming and build scripts, package install, optional compile stage, harness invocation |
| Sandbox image | `backend/sandbox.<language>.Dockerfile` | Toolchain, test framework, trusted harness/helper files, writable `/work/jt` mountpoint when needed |
| Frontend | `frontend/src/lib/languages.ts` — `LanguageUi` | Display labels and form copy driven by `project.language` |

The HTTP contract already carries `language` + `runtime_version`; test
kinds (`unit_test`, `cli`, `function`) are language-neutral. Do not add a
parallel `python_version`-style field. The app and runner deploy together,
and published `ProjectVersion` snapshots pin the language/runtime they
were published under.

Choose a `name` matching the runner contract's language rule:
`^[a-z][a-z0-9_]{0,31}$` (lowercase identifier, at most 32 characters).
`CodeProject.language`, `ProjectLanguageConfig.name`, and the API field
all use that practical bound.

## Before writing code: decide the language semantics

Write down these answers first; they determine every adapter:

- **Runtime/version pin.** What string identifies the supported runtime
  (`"25"`, `"3.13"`, `"22"`, …), and which setting/env var controls it?
- **Source files.** Which extensions/member names count as source? Should
  matching be case-sensitive? What should a single-file upload wrap as?
- **Archive normalization.** Does the language need wrapper-directory
  stripping, import-root preservation, deterministic rewrites, or none?
- **Dependency manifest.** What file name and line/format do students and
  instructors use? Is there a shared policy module both app and runner can
  import? What package hosts must the allowlisting proxy permit?
- **Entrypoint.** What does an explicit CLI `entrypoint` mean for this
  language, and how is it validated?
- **Function discovery.** How does a `target_function` name map to a
  callable/class/method, and when is it missing or ambiguous?
- **Unit-test framework.** What source format do `unit_test` tests use,
  how are per-case outcomes reported, and is the framework baked into the
  image or installed per run/env image?
- **Compilation.** Does submission source need a compile stage before
  execution? If yes, where do artifacts go and how does the harness find
  them?
- **Function-result encoding.** The runner contract currently uses the
  shared Python-literal/matcher semantics in `cornmark_runner.literals`
  and `cornmark_runner.matchers`. A new language must either map those
  values into native types and emit the same tagged-JSON result encoding,
  or the change becomes a contract/authoring-semantics change requiring
  an ADR and broader design.

If the last point cannot be satisfied with the existing contract, stop and
record a decision before implementing: per-language literal/matcher
semantics are intentionally not abstracted today.

## 1. Django/app adapter

Edit `backend/apps/projects/languages.py`.

### Implement `ProjectLanguage`

`ProjectLanguage` is a `typing.Protocol`; implement a normal class (see
`PythonProjectLanguage` and `JavaProjectLanguage`) and register an
instance in `_REGISTRY` under the same `name` used by the runner runtime.

Required attributes:

- `name` — registry key and `CodeProject.language` value.
- `label` — display label for project pages.
- `source_label` — archive error fragment, e.g. `"Rust (.rs)"`.
- `required_packages_placeholder` — example lines shown in the
  instructor project-create dependency field via
  `project_language_options()` (learner copy comes from `LanguageUi`).

Required methods and what they affect:

- `runtime_version()` — return the operator-pinned runtime string. This
  is stored in `ProjectVersion.environment.runtime_version` and sent to
  the runner as `runtime_version`. Add a Django setting such as
  `CODE_PROJECT_<LANG>_VERSION` in `backend/config/settings.py`, backed
  by `CORNMARK_CODE_PROJECT_<LANG>_VERSION`.
- `is_source_filename(filename)` — accepts a bare upload for the
  single-file path in `prepare_submission()`.
- `is_source_member(filename)` — decides whether a ZIP member counts as
  language source; the archive must contain at least one. This predicate
  is also passed to `cornmark_runner.archive.extract_archive()` when the
  runner unpacks `/work/src`.
- `upload_error()` — message for non-source, non-ZIP uploads.
- `requirements_member_name()` — top-level ZIP member used as the
  student's dependency manifest when no explicit requirements field is
  supplied. The manifest remains in the archive under `/work/src`; for
  package/env-build stages the runner writes the normalized manifest at
  `/work/<requirements_filename>`.
- `validate_dependencies(text)` — validate/normalize dependency text.
  Raise `cornmark_runner.requirements.RequirementsError` (or a compatible
  error the app already catches) so submission intake and instructor
  conflict checks work.
- `render_dependencies(lines)` — render normalized lines back to manifest
  text for storage/payload use.
- `dependency_key(line)` — return a normalized package identity used to
  reject student requirements that duplicate instructor-mandated
  packages. Independently of the language, `CodeProject.
  allow_student_dependencies=False` makes `submit_attempt` reject *any*
  non-empty student requirement set — explicit field or embedded
  manifest member, including a manifest masked by an empty explicit
  field — under the project lock after idempotent replay.
- `normalize_archive(archive_bytes, files)` — return canonical archive
  bytes after `validate_archive()` has accepted the member list. It may
  strip wrapper directories or rewrite members, but must remain
  deterministic when it does rewrite (fixed ZIP timestamps are the
  existing convention). If no rewrite is needed, return the original
  bytes so checksums stay stable.
- `is_valid_target_function(name)` — authoring-time syntax check for
  function tests. The runner harness still performs real discovery; this
  only rejects obviously invalid names early.

Then add the adapter to `_REGISTRY`:

```python
_REGISTRY: dict[str, ProjectLanguage] = {
    PythonProjectLanguage.name: PythonProjectLanguage(),
    JavaProjectLanguage.name: JavaProjectLanguage(),
    YourLanguage.name: YourLanguage(),
}
```

Leave the app-side `DEFAULT_LANGUAGE` as `"python"` unless the product
intentionally changes the default for new projects and legacy snapshots.

No model migration is needed: `CodeProject.language` and
`ProjectLanguageConfig.name` are plain character fields, and the API's
`language` field is not a choices field — it is validated by
`get_language()`/`enabled_language_names()`. `snapshot_language_runtime()`
also needs no change: it resolves through `get_language()` and falls back
to the adapter's `runtime_version()` for snapshots without a recorded
version.

### Shared dependency-policy module

If the language's manifest format is not PEP 508/pip or Maven
coordinates, add a shared policy module under `backend/cornmark_runner/`
(e.g. `maven.py` is the Java precedent). It should:

- enforce size/count/line limits;
- reject URLs, local paths, VCS/scheme references, options/flags, shell
  metacharacters, and environment-variable expansion;
- return normalized lines;
- expose a package-key normalization function for instructor-conflict
  checks;
- raise `RequirementsError` so both app and runner paths classify policy
  failures consistently.

Both `ProjectLanguage` and `LanguageRuntime` can import this module, which
keeps authoring and execution policy identical.

### Runtime-version setting and Compose plumbing

Add the app-side setting in `backend/config/settings.py`:

```python
CODE_PROJECT_<LANG>_VERSION = _env_str(
    "CORNMARK_CODE_PROJECT_<LANG>_VERSION", "<default>"
)
```

Then document/pass it through:

- `.env.example` — add the `CORNMARK_CODE_PROJECT_<LANG>_VERSION` entry
  near the Python/Java project settings.
- `docker-compose.yml` — add it to the shared `x-backend-env` anchor so
  every backend service that consumes the anchor sees the same value.

The version recorded at publish time is immutable for that
`ProjectVersion`; changing the env var affects only newly published
versions. Keep sandbox image tags for old versions available while those
versions can be regraded.

### Availability

`ProjectLanguageConfig` (ADR 0055) controls whether a registered language
can be selected for **new** projects. A missing row means enabled, so a
new adapter becomes selectable as soon as the app deploys. If the rollout
must be staged, create a disabled `ProjectLanguageConfig` row before
exposing the language (for example with a data migration or an immediate,
verified admin/ops step). Existing projects are unaffected either way.

The `GET /api/v1/courses/<id>/code-languages/` endpoint and
`POST /api/v1/courses/<id>/code-projects/` `language` field need no code
changes; they are driven by `project_language_options()` and
`enabled_language_names()`.

## 2. Runner `LanguageRuntime`

Add `backend/cornmark_runner/languages/<language>.py`, subclass
`LanguageRuntime` from `languages/base.py`, and register it in
`languages/__init__.py`:

```python
from cornmark_runner.languages import yourlang as _yourlang

register(_yourlang.YourLanguageRuntime())
```

The service pipeline is already language-neutral: it extracts the archive,
validates requirements, writes the manifest, optionally installs packages,
optionally compiles, writes `/work/spec.json`, runs `exec_argv`, parses the
last parseable `{`-prefixed stdout line as the result document, and
evaluates outcomes outside the sandbox.

Implement every abstract method deliberately:

### Contract/archive methods

- `name`, `source_label` — must match the app adapter's registry key and
  archive label.
- `validate_runtime_version(version)` — return the normalized version or
  raise `LanguageError`. The runner contract only checks the language
  identifier shape; version policy belongs here.
- `validate_entrypoint(entrypoint)` — validate the optional CLI
  entrypoint override. Reject absolute paths, traversal, NUL/backslash,
  and anything outside the language's safe entrypoint syntax.
- `is_source_member(filename)` — same source predicate semantics as the
  app adapter. Keep the two implementations consistent.

### Dependency methods

- `validate_requirements(text)` — validate merged requirement text and
  return normalized lines; wrap policy errors in `LanguageError` for the
  contract layer.
- `requirements_text(lines)` — manifest content written to
  `/work/<requirements_filename>`.
- `requirements_filename()` — manifest filename at the workspace root.
  Keep it aligned with the app adapter's `requirements_member_name()` so
  the submitted manifest and normalized manifest have the same basename.

### Image methods

- `sandbox_image(config, runtime_version)` — return the Docker image tag
  for the base sandbox. Follow the Java precedent by adding a
  language-specific `RunnerConfig` field such as
  `yourlang_image_template`, an env var such as
  `RUNNER_YOURLANG_IMAGE_TEMPLATE`, a `RunnerConfig.from_env()` entry, a
  `.env.example` entry, and the `runner` service environment in
  `docker-compose.yml`. Do not reuse Python's legacy `image_template`
  field for a third language. The template should contain `{version}` and
  produce a Docker-tag-safe reference. Add any other operator knobs the
  runtime needs (resolver/test-framework pins, timeouts) to
  `RunnerConfig`, `from_env()`, `.env.example`, and the `runner` service
  environment the same way.
- `sandbox_dockerfile()` — repo-relative path to the language's
  Dockerfile (see §3).
- `environment_image_tag(config, runtime_version, req_lines,
  base_image_id)` — deterministic content-hash tag under
  `config.env_image_prefix`. Use a language-specific tag prefix (Python
  uses `py`, Java uses `java`) and include every input that can change
  the installed environment: requirement lines, runtime version, resolver
  or toolchain versions that are not captured by `base_image_id`, and any
  test-runner pin. Java includes its Maven plugin version; Python includes
  the pytest pin.
- `environment_build_script(config, req_lines)` — shell payload run as
  root in a writable env-build container on the internal package network.
  It must install the project requirements into the committed image
  filesystem and write the freeze file to `freeze_filename()` under
  `/work`. Remember that `/work` is bind-mounted and is **not** captured
  by `docker commit`; dependencies that must persist in env images need a
  non-`/work` destination (Java uses `/opt/cornmark-libs`).
- `freeze_filename()` — filename the build script writes under `/work`;
  the service reads up to 256 KiB of it as `resolved_requirements`.

### Package stage methods

- `test_runner_requirement(config)` — return an extra pinned requirement
  needed by `unit_test` kinds, or `None` if the test framework is baked
  into the sandbox image. If it returns a requirement, the env-image tag
  and build script must include the same pin so prebuilt images and
  per-run installs agree.
- `package_install_script(config, *, system_site, extra_requirements)` —
  shell payload that creates the per-run dependency environment under
  `/work` and installs `/work/<requirements_filename>` plus
  `extra_requirements`. It runs on the internal package network with the
  proxy environment injected and a deliberately minimal
  `PATH=/usr/local/bin:/usr/bin:/bin`; export the real toolchain `PATH`
  inside the script if needed. `system_site=True` means the image is a
  prebuilt env image and student requirements must layer on top of
  already-installed project packages.

The package script must honor the injected `HTTP_PROXY`/`HTTPS_PROXY`
variables (and language-specific proxy configuration if the tool ignores
them). Do not weaken the allowlisting proxy or add direct egress.

### Compilation stage

- `compile_argv(*, src_dir, build_dir)` — return container argv for a
  bounded compile stage, or `None` for interpreted/no-compile languages.
  The service runs it once per `evaluate` request after package install:
  `/work/src` is read-only, `/work/build` is writable during compile and
  read-only during execution, and the run-environment bind is present.
  Nonzero exit/timeout becomes `compile_error`; `prepare` requests skip
  this stage.

### Execution methods

- `exec_argv()` — argv for the no-network execution container. It must
  invoke the language harness with `/work/spec.json` (or the language's
  equivalent fixed path).
- `exec_env()` — minimal environment for compile/exec containers. Set
  `PATH` explicitly when the toolchain is not under the package stage's
  minimal PATH; env images can inherit the env-build container's stripped
  environment through `docker commit` (the Java PATH bug is the
  cautionary example). Do not include secrets or student-controlled
  paths.
- `run_env_interpreter(workdir)` — container path of the run environment's
  interpreter when the package stage produced one; otherwise `None`. The
  service places it in the spec as `interpreter`.
- `run_env_bind(workdir)` — `(host_path, container_mount)` for the
  dependency environment, or `None`. The host path must be under the
  per-request workdir; the mount string includes the desired mode (for
  example `"/work/libs:ro"`). This bind is also used for the post-install
  size sanity check.

### Optional service hooks

Two non-abstract hooks let a runtime adjust the shared run pipeline
(added for Rust in ADR 0108):

- `requires_package_stage(config)` — default `False`: the package stage
  is skipped when there are no requirements. Return `True` when the
  language needs the stage unconditionally (Rust always needs a writable
  `CARGO_HOME`/target dir on the run-environment bind).
- `sandbox_memory(config)` — default `None` (use `RUNNER_MEMORY`).
  Return a Docker size string (e.g. `"4g"`) to raise the memory bound for
  this language's package/compile/exec/env-build containers; heavy
  toolchains like `rustc`/linkers exceed the 512m default.

## 3. Sandbox image

Create `backend/sandbox.<language>.Dockerfile`.

It must preserve the existing isolation contract: the image is only ever
launched by the runner under gVisor/approved runtime with read-only
rootfs, dropped capabilities, unprivileged user, resource limits, and no
external network during execution. Include:

- the language toolchain/runtime at the version selected by the runtime
  adapter;
- any package-resolution tool needed by `package_install_script` and
  `environment_build_script`;
- the test framework, or a documented per-run/env-image install path;
- `WORKDIR /opt/cornmark`, `COPY backend/cornmark_runner ./cornmark_runner`,
  and `PYTHONPATH=/opt/cornmark` when the harness/helpers are Python
  modules — including `python3` in the image when a non-Python language
  still uses a Python harness control plane (the Java image does);
- any helper binaries/source needed by the harness (Java compiles
  `cornmark_runner/javaharness/CornMark.java` into `/opt/cornmark-harness`);
- `mkdir -p /work/jt && chmod 1777 /work/jt` if the harness writes
  per-test scratch files there — the `/work/jt` tmpfs inherits the image
  mountpoint mode and the sandbox user is unprivileged;
- build args whose defaults match the configured runtime/test-framework
  versions, with comments explaining what must stay in sync.

Both `backend/runner_service.Dockerfile` and `backend/Dockerfile` copy the
whole `cornmark_runner` package, so a new harness module ships in the app
and runner images automatically; the sandbox Dockerfile still needs its
own copy/build step.

Build the image before enabling projects:

```sh
docker build -f backend/sandbox.<language>.Dockerfile \
  --build-arg <LANG>_VERSION=<version> \
  -t cornmark-runner-sandbox:<language-tag> .
```

Use the `ARG` names declared by the Dockerfile (Python uses
`PYTHON_VERSION`/`PYTEST_VERSION`; Java uses `JAVA_VERSION`/`MAVEN_VERSION`/
`JUNIT_VERSION`).

Or through Compose by setting `SANDBOX_DOCKERFILE` and
`SANDBOX_IMAGE`/the language's `RUNNER_*_IMAGE_TEMPLATE` together. The
Compose `sandbox-image` target's Python build args are Python-specific;
non-Python images normally use direct `docker build` or explicit
overrides. See `docs/operations.md` §11.

## 4. In-sandbox harness

Add `backend/cornmark_runner/<language>_harness.py` (or a native helper
behind the same contract). It is the only stdout producer for the
execution stage.

Contract requirements:

- Accept the spec path as its argument, normally via
  `exec_argv() -> [..., "/work/spec.json"]`.
- Load the sanitized spec and delete it before running student code when
  reusing the Python harness helpers (`cornmark_runner.harness._load_spec`
  already does this).
- The spec contains `src_dir`, `work_dir`, `language`, `interpreter`,
  `entrypoint`, `max_output_bytes`, `tests`, and optionally `build_dir`.
  It deliberately omits expected outputs and matcher expressions.
- For `function` tests, case arguments are Python-literal source strings.
  Parse them safely (never `eval`/pickle-equivalent), invoke the target,
  and emit a worker result containing `ok`, `result` as the tagged JSON
  encoding from `cornmark_runner.literals`, or `error.type/message`.
  Use the service's recognized config-error types (`ProtocolError`,
  `SpecTooLarge`, `BadSpec`, `MissingFunction`, `AmbiguousFunction`,
  `BadLiteral`, `FileNotFound`) only for authoring/config problems;
  student exceptions should be ordinary failures.
- For `cli` tests, run the entrypoint once per case with argv/stdin and
  return bounded `exit_code`, `stdout`, and `stderr`.
- For `unit_test` tests, compile/run the language's test framework and
  return per-case entries shaped as `{"name": ..., "status": ...}` with
  status in `passed`, `failed`, `error`, or `skipped` when the framework
  can report them.
- Always return a final JSON document on stdout, normally:

  ```json
  {
    "ok": true,
    "resolved_requirements": "...",
    "tests": [{"id": "...", "kind": "...", "cases": []}]
  }
  ```

  The service scans stdout in reverse for the last parseable
  `{`-prefixed line. Diagnostics go to stderr.
  `resolved_requirements` should be the frozen/resolved dependency set
  when known (Java lists resolved jars; Python runs `pip freeze`).
  The `/v1/runs` `prepare` kind (distinct from `/v1/environments/build`)
  has no tests but still executes the harness, so the harness must handle
  an empty `tests` list and still return `resolved_requirements`.

Reuse `cornmark_runner.harness._run_limited` when the harness is Python:
it already provides stdin payloads, wall-clock timeout, process-group kill
(including descendants), output caps, and bounded tail capture. Java's
harness is the model for a Python control-plane harness driving a
non-Python toolchain; a fully native harness must reproduce the same
bounds and result shape.

Security rules that must survive:

- Student code never runs inside the evaluator/control plane.
- Expected outputs/matchers never enter the sandbox.
- Function arguments travel over stdin pipes to workers, not through
  predictable on-disk files when avoidable.
- The harness deletes the spec before student code executes.
- No student-controlled module can shadow trusted harness imports (the
  Python harness deliberately controls `PYTHONPATH`).

## 5. Package proxy and package hosts

Package installation only reaches the allowlisting `runner-proxy` on the
internal `runner-pkg` network. If the new language downloads dependencies
over HTTP(S):

- add the required package hosts to `RUNNER_PACKAGE_ALLOWED_HOSTS` in the
  `runner` and `runner-proxy` service environment (the Compose default
  currently includes PyPI and Maven Central); the proxy permits only
  ports 80/443;
- ensure `package_install_script()`/`environment_build_script()` route the
  tool through the injected proxy variables or a generated language-native
  proxy config;
- remember the allowlist is global: adding a host widens package egress
  for every language, so add only what the ecosystem requires;
- `RUNNER_PACKAGE_INDEX_URL` is pip-specific. Do not assume it applies to
  npm/cargo/Maven/Gradle/etc.; each language's script owns its resolver
  endpoint policy.

If the language has no runtime package installation, still implement the
dependency hooks (they can reject all nonempty requirements) and document
that choice.

## 6. Frontend

Edit `frontend/src/lib/languages.ts`:

- add a `LanguageUi` constant for the new language;
- add it to `REGISTRY` under the same `name`;
- fill every field accurately:
  - `dependencyLabel` and `requirementsPlaceholder` for instructor and
    learner package fields;
  - `argumentHint` — remember the current contract uses Python-style
    literal/JSON arguments even for Java, so copy should say so unless the
    contract changes;
  - `entrypointGuard` — language-specific CLI discovery hint, or `null`;
  - `matcherHint` — matcher expressions are still the shared safe Python
    expression language evaluated service-side;
  - `unitTestRunner`, `unitTestSourceHint`, and
    `unitTestSourcePlaceholder` for the language's test framework,
    discovery rules, and example source shown in the textarea.

`getLanguageUi()` falls back to Python for unknown values, so older
payloads remain safe, but a registered language should have real copy.

Other frontend files normally need **no** changes:

- `CodeProjectsPage.tsx` fetches `code-languages/` and renders options
  dynamically.
- `ProjectTestForm.tsx`, `CodeProjectPage.tsx`, and
  `LearnerCodeProjectPage.tsx` call `getLanguageUi(project.language)`.
- `submissionArchive.ts` is language-neutral; the backend validates the
  resulting ZIP.
- `codeHighlight.ts` is extension-based, not language-registry-based. If
  the new source extension is missing, add the Prism component loader,
  dependency entry, `EXT_LANGUAGE` mapping, and `LANGUAGE_ALIASES` entry
  when Markdown fence names differ from the Prism component name.

No OpenAPI/schema regeneration is needed if the API shape is unchanged;
the `language` field and `CodeLanguage` option shape already exist.

## 7. Tests to add/update

Follow the Python/Java test patterns rather than inventing a new style.

### Runner unit/policy tests

Add `backend/tests/runner/test_<language>.py` covering:

- registry lookup and `is_source_member`;
- runtime-version and entrypoint validation, including unsafe values;
- dependency policy accept/reject/normalize/render/key cases;
- sandbox and env image tag determinism/content sensitivity;
- `sandbox_dockerfile()` path;
- `compile_argv()` presence/shape (or `None` for interpreted languages);
- `exec_argv()`/`exec_env()`;
- package/env-build scripts and proxy handling;
- `run_env_interpreter()`/`run_env_bind()`.

Extend `test_contract.py` if the language needs contract-level coverage
(valid/invalid `language`/`runtime_version`/entrypoint cases). Existing
service orchestration tests in `test_service.py` use a fake Docker client;
add focused cases if the language changes orchestration assumptions (for
example compile-stage binds or run-env paths).

`test_sandbox_image.py` already asserts every registered language's
`sandbox_dockerfile()` exists. If the new harness uses `/work/jt`, add a
language-specific assertion or generalize that test; the current explicit
`chmod 1777 /work/jt` check is Python-specific.

### Harness tests

Add `backend/tests/runner/test_<language>_harness.py`. Prefer real
subprocess/toolchain tests like `test_java_harness.py`, skipped when the
toolchain is unavailable. Cover:

- function discovery success, missing target, ambiguous target;
- literal argument parsing and tagged result encoding;
- CLI discovery/explicit entrypoint, argv/stdin, exit/stdout/stderr;
- unit-test framework case reporting;
- timeout/output-limit behavior where practical;
- empty `tests`/`prepare` behavior and `resolved_requirements`.

If the harness reuses `harness._run_limited`, do not duplicate its tests;
verify the language-specific command construction and result mapping.

### Django/app tests

Update `backend/apps/projects/tests/`:

- `test_projects.py` — adapter unit coverage and `code-languages`
  endpoint/options; disabled-language create rejection if availability is
  part of the change.
- `test_submissions.py` — single-file wrapping, ZIP source/manifest
  handling, archive normalization, dependency validation, and
  instructor/student package conflicts for the new language.
- `test_case_authoring.py` — target-function validation and any
  language-specific authoring rules.
- `test_envbuild.py` — verify env-build payloads carry the new
  `language`/`runtime_version` and that failed/built environment states
  behave correctly.

If package policy lives in a new `cornmark_runner` module, test it beside
the other runner policy tests (`test_requirements.py`, `test_java.py`).

### Frontend tests

Update existing fixtures/mocks as needed:

- `CodeProjectsPage.test.tsx` — language options and create payload when
  the selector is exercised.
- `LearnerCodeProjectPage.test.tsx` / `CodeProjectPage.test.tsx` — labels,
  dependency copy, and unit-test placeholder if fixtures cover them.
- `codeHighlight.test.ts` — only if a new Prism mapping was added.

A small `languages` unit test is reasonable if the project wants direct
coverage of `getLanguageUi`, but the existing component tests are the
minimum regression surface.

### Live/ops verification

On a Linux host with `runsc`, add or extend a live case in
`backend/tests/runner/test_live.py` for an end-to-end `evaluate` under the
real sandbox image. The existing live file is Python-specific; keep new
language evidence explicit rather than silently changing the Python
baseline. Record the command/results in `docs/PROGRESS.md`.

## 8. Implementation checklist

Use this order; each step has a natural verification point.

1. **Choose semantics and write/accept any needed ADR.** Especially cover
   dependency format, literal/matcher compatibility, compile stage, and
   package hosts.
2. **Add shared dependency policy** if the manifest format is new.
3. **Add the Django `ProjectLanguage` adapter** and register it.
4. **Add the `CODE_PROJECT_<LANG>_VERSION` setting** and pass
   `CORNMARK_CODE_PROJECT_<LANG>_VERSION` through `.env.example` and
   Compose backend env.
5. **Add the runner `LanguageRuntime`**, register it, and add any
   `RunnerConfig`/env/Compose template needed for its sandbox image.
6. **Add the sandbox Dockerfile** and build the image.
7. **Add the harness/helper** and wire `exec_argv`/`exec_env`.
8. **Update package-proxy host configuration** if dependencies need new
   hosts.
9. **Add the frontend `LanguageUi` entry** and Prism mapping if needed.
10. **Add tests** on both sides.
11. **Decide rollout visibility.** Because a missing
    `ProjectLanguageConfig` row means enabled, stage with a disabled row
    if the image is not ready when the app deploys.
12. **Update docs/progress** (`docs/PROGRESS.md`; update operations docs
    if operator steps differ).

## 9. Deployment order

For a normal release:

1. Merge/deploy app + runner code together. The contract already versions
   `language`/`runtime_version`; do not run a new app against an old
   runner that lacks the language registry entry.
2. Build the new sandbox image on every runner host before enabling the
   language for real projects.
3. Restart/rebuild `web`, `worker`, `job-worker`, `heavy-worker`,
   `extract-worker`, `beat`, `runner-worker`, `runner`, `runner-proxy` as appropriate
   (`docker compose up -d --build`).
4. Publish a test project/version and let the env-image build run; verify
   `ProjectVersion.environment.status=built` and that attempts reference
   the expected image.
5. Keep old sandbox/env image tags while old published versions can still
   be regraded.

If the language is disabled during rollout, existing Python/Java projects
continue normally; enabling it later only affects new project creation.

## Common pitfalls

- Registering the app adapter but forgetting the runner runtime (or vice
  versa): creation/authoring may work while every run fails with
  `unsupported language` or `image_unavailable`.
- Forgetting `RunnerConfig.from_env()`/Compose for the image template:
  `sandbox_image()` falls back to a default tag that was never built.
- Using a non-`{version}` template or a template that produces an invalid
  Docker tag for the runtime version.
- Including dependency resolver/toolchain versions in the env-image tag
  inputs incorrectly, causing stale cached env images.
- Writing persistent env-image dependencies under `/work`: bind-mounted
  content is not captured by `docker commit`.
- Forgetting to export toolchain `PATH` in package/env-build/exec env:
  the package stage deliberately starts with a minimal PATH, and env
  images inherit container env through `docker commit`.
- Letting the harness emit diagnostics on stdout: the service expects the
  result document as the last `{` line, but keeping stdout clean avoids
  ambiguity.
- Treating `unit_test` source as portable: the authoring UI and harness
  must agree on the actual test framework and discovery rules.
- Assuming frontend changes are needed everywhere: most UI is driven by
  `project.language` and `LanguageUi`; only copy/highlighting usually
  change.
