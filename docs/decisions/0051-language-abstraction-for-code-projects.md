# ADR 0051: Programming-language abstraction for code projects

- Status: Accepted.
- Source: User directive — prepare the code-projects framework so languages other than Python can be added without re-plumbing; user-visible behavior unchanged.
- Affected phases: Post-Phase 18 hardening; no PLAN.md gate changes (PLAN.md scope remains the Python code-project workflow).
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0105](0105-code-project-language-change.md) — `CodeProject.language` may change before submissions exist; the runtime pin lives in published versions and attempts. [ADR 0123](0123-language-specific-submission-archive-ignores.md) — `ProjectLanguage` also owns archive-ignore component patterns.

## Context and problem

Before this change, "Python" was hardcoded throughout the code-project pipeline: `CodeProject` had no language identity, the runner contract carried `python_version`, archive validation required `.py` members, dependency policy was PEP 508/pip-only, image naming was `py<version>`, and the in-sandbox harness (`cornmark_runner/harness.py`) plus several frontend strings assumed CPython/pytest. Adding a second language would have meant touching every layer anyway, but diffusely — with no single place that owns "what does language X mean".

## Options considered

- **Per-language strategy objects/registries on each side.** Two registries: `apps/projects/languages.py` (`ProjectLanguage`, authoring/intake concerns) and `cornmark_runner/languages/` (`LanguageRuntime`, execution concerns). Chosen.
- **Single shared language definition.** Rejected: the app and runner are separately deployed artifacts with different concerns (upload normalization vs. sandbox execution); a shared package would couple release boundaries for no benefit — both sides already share low-level primitives (`cornmark_runner.archive`, `cornmark_runner.requirements`, `cornmark_runner.literals`).
- **Language plugins loaded dynamically.** Rejected: static registries are auditable, typed, and sufficient; dynamic loading adds supply-chain and debugging surface for a hypothetical need.
- **Keep `python_version` and add parallel fields.** Rejected per the approved wire-contract decision: the runner contract moves to `language` + `runtime_version` versioned together with no backward compatibility (runner and app deploy together via Compose).

## Decision

Language identity is a first-class field end to end:

- `CodeProject.language` (CharField, default `"python"`, migration `projects.0010`) is set at creation and immutable afterward; the API exposes it on list/detail/create payloads.
- Published `ProjectVersion` snapshots record top-level `language` and `environment.language`/`environment.runtime_version`; `_build_run_payload`/`envbuild` resolve language from snapshot → project → default and accept legacy `python_version` snapshot keys for versions published before this change.
- The runner contract (`POST /v1/runs`, `POST /v1/environments`) carries `language` + `runtime_version`; `cornmark_runner.contract` resolves the runtime via `cornmark_runner.languages.get_language` and delegates runtime-version shape and entrypoint validation to it.
- `cornmark_runner.languages.LanguageRuntime` owns execution concerns: source-member detection, dependency validation/rendering/manifest filename, sandbox + environment image naming and build scripts, the sandbox
  Dockerfile path, per-run install script, test-runner requirement pin, the optional compilation-stage argv ([ADR
  0053](0053-per-language-compilation-stage.md)), execution argv/env, and run-environment interpreter/bind discovery. `PythonRuntime` is the only implementation; `cornmark_runner/harness.py` is explicitly the CPython harness reached through the python runtime's `exec_argv` — a future language ships its own harness module behind the same contract.
- `apps.projects.languages.ProjectLanguage` owns authoring/intake concerns: source filename/member rules, single-file upload wrapping, archive wrapper normalization (Python import-root aware), dependency manifest member name + policy + package-key normalization, target-function name rules, and the operator runtime version (`CORNMARK_CODE_PROJECT_PYTHON_VERSION` for Python). Upload/download UI copy is driven by `frontend/src/lib/languages.ts`.
- Test *kinds* (`unit_test`/`cli`/`function`) remain language-neutral contract concepts; only the language is abstracted.

## Rationale

Two thin registries put every language assumption behind one named interface per deployment artifact, which is exactly the seam needed to add e.g. a JavaScript runtime later: one `ProjectLanguage`, one `LanguageRuntime`, one harness module, one migration-free `language` value. Python behavior is preserved bit-for-bit (same image tags, same install/freeze commands, same archive normalization, same validation messages modulo the new field names).

## Consequences and tradeoffs

- Wire contract changed (`python_version` → `language` + `runtime_version`); app and runner must deploy together — already true under Compose.
- Debug records now store `language`/`runtime_version`; staff debug UI updated accordingly. Old debug records lacking the fields render as `—`.
- `archive.validate_archive`/`extract_archive` take an `is_source_member` predicate + `language_label`; defaults preserve `.py`/"Python (.py)" for legacy callers.
- Snapshot compatibility: pre-change published versions still run (fallback chain to `python`/`python_version`); new publishes always carry the new keys.
- No user-facing change: Python remains the only registered language; create payloads may omit `language`.
- Deferred seam: function-test *value* semantics are still shared Python-flavored primitives — case arguments/expected values are Python literal source (`cornmark_runner.literals`, `ast.literal_eval` in the harness worker) and matchers are whitelisted Python expressions (`cornmark_runner.matchers`, `case_validation`). A language needing different literal/matcher semantics extends the contract with per-language hooks; likewise the package policy is pip/PyPI-shaped (`requirements.txt`, `pip freeze`, `RUNNER_PACKAGE_ALLOWED_HOSTS`). Documented here so the "one adapter per side" claim is not overstated: test *kinds* stay contract-neutral, but per-language case semantics are expected to live inside each language's harness/adapter when a second language lands.
