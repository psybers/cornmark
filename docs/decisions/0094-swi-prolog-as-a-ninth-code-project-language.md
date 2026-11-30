# ADR 0094: SWI-Prolog as a ninth code-project language

- Status: Accepted (implementation in progress on branch `prolog-language`).
- Source: User request — add Prolog as another programming language for
  code projects, following `docs/code-language-support.md`; semantics
  clarified with the user before implementation.
- Affected phases: P15/P16 code projects.
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark code projects support Python (interpreted), Java (JVM,
compiled, Maven deps, JUnit), C (compiled, no deps, GoogleTest —
ADR 0061), and C++ (compiled, no deps, GoogleTest — ADR 0062). Prolog
is a relational, dynamically typed logic language: there are no return
values, no static type signatures to recover, and no standard package
manifest. Adding it exercises every language-abstraction seam
(ADR 0051) differently from the existing languages.

User-approved semantics (clarified before implementation):

- Language key `prolog`; dialect **SWI-Prolog**; runtime pinned by
  `CODE_PROJECT_PROLOG_VERSION` (SWI-Prolog major, default `"9"`).
- Sources: `.pl` files; `.plt` (plunit test-file convention) and `.pro`
  also count as source.
- Dependencies: none — the `dependencies.txt` manifest is rejected
  outright, reusing the shared no-packages policy (`cdeps`).
- No compilation stage: SWI-Prolog compiles to VM bytecode at load
  time; `compile_argv` returns `None`.
- `function` tests: `target_function` is written `name/arity`
  (explicit arity). Case `arguments` are **raw Prolog term source**,
  not Python literals — a contract/authoring-semantics deviation
  recorded here and reflected in `LanguageUi.argumentHint`.
- Result model ("both conventions"): if the predicate's arity equals
  `nargs + 1`, the last argument is an output argument whose binding is
  the result; if arity equals `nargs`, success yields `true` and
  failure yields `false`. Only the first solution is used
  (`once/1` semantics); non-determinism beyond that is not observed.
- Results cross the sandbox boundary as **canonical Prolog term text**
  carried in the shared tagged-JSON encoding's `str` tag. The expected
  side stores the author's term text and is canonicalized at compare
  time by the same Python-side parser/canonicalizer
  (`cornmark_runner.prologterm`) that validates authoring input, so
  equality is canonical-term equality. Matcher expressions see `$result`
  bound to the canonical term text (a Python `str`).
- `unit_test` tests use **plunit**: the instructor's `source` is a
  Prolog source file containing `begin_tests` blocks; the harness loads all
  submitted `.pl`/`.plt`/`.pro` sources plus the test source and runs
  `run_tests`, reporting per-case outcomes.
- `cli` tests: `entrypoint` is an archive-relative `.pl`/`.plt`/`.pro`
  path; the
  harness runs `swipl -q -s <entrypoint> -- <argv>` once per case with
  stdin forwarded, capturing bounded exit code/stdout/stderr.
- Authoring-time validation of term syntax is deliberately light
  (length/charset/balance via `prologterm`); terms are parsed for real
  inside the sandbox by `swipl` `read_term`, so malformed terms
  surface as test errors, not authoring rejections.

## Options considered

- **Python-literal arguments mapped to Prolog terms** (like Java's
  literal→Java-type marshaling) — rejected by the user: it cannot
  express compound terms, dicts, or Prolog-specific syntax, defeating
  the point of choosing Prolog.
- **Restricted Python-side term-subset parser at authoring** —
  rejected: full Prolog term syntax (operators, quoted atoms, module
  qualification) is the point of the language; a Python re-implementation
  would drift from `read_term`. Light syntactic checks plus
  sandbox-side parsing chosen instead.
- **New `"term"` tag in `literals.py`** — rejected: it would change the
  shared contract and evaluator decode path for every language.
  Canonical term text inside the existing `str` tag keeps the contract
  unchanged; expected-side canonicalization happens service-side with
  the same `prologterm` module.
- **`name` only, arity inferred** — rejected: ambiguous when multiple
  arities of a predicate exist; explicit `name/arity` matches Prolog's
  own predicate identity.
- **GNU Prolog / Tau Prolog** — rejected: SWI-Prolog is the dominant
  teaching/research dialect, ships plunit, and has mature sandbox
  packaging.

## Decision

Implement `prolog` following `docs/code-language-support.md` with the
semantics above: `PrologProjectLanguage` app adapter, `PrologRuntime`
runner runtime, `sandbox.prolog.Dockerfile` (SWI-Prolog + Python
harness control plane, mirroring the Java image pattern), and
`prolog_harness.py` driving `swipl`. `case_validation.validate_cases`
and `service._check_function_case` gain a language-aware literal mode
for `prolog` (term text instead of `ast.literal_eval`); all other
languages keep the existing Python-literal path.

## Consequences and tradeoffs

- `expected.literal` and `arguments` for `prolog` are Prolog term
  source. They still travel in the `{"literal": "<text>"}` payload
  shape, so the wire contract and `_sandbox_spec`/`_bounded_arguments`
  plumbing are unchanged; only authoring validation and service-side
  expected comparison branch on language.
- Canonical term text is only as faithful as `prologterm`'s parser.
  It must handle the full `read_term` surface used in practice
  (atoms incl. quoted, numbers, strings, lists, compounds, operators
  written in canonical prefix form) and fail closed on anything it
  cannot canonicalize — a canonicalization failure is a test/config
  error, never a silent pass.
- Variables are permitted in argument terms (fresh per case); an
  unbound output argument or non-terminating predicate surfaces as a
  bounded worker error/timeout like other languages.
- plunit case granularity depends on what plunit reports; the harness
  emits `passed`/`failed`/`error`/`skipped` per reported case and the
  test-level status follows the unit's aggregate.
- `dependencies.txt` manifests are rejected exactly as in C/C++;
  there is no package stage and no new package-proxy hosts.
- The sandbox image needs SWI-Prolog plus `python3` (harness control
  plane), mirroring `sandbox.java.Dockerfile`.
