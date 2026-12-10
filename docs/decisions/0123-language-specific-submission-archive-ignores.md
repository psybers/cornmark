# ADR 0123: Language-specific submission archive ignores

- Status: Accepted (implemented).
- Source: User request (2026-12-10) — code-project uploads should omit disposable files and folders such as `.DS_Store`, `__pycache__/`, and `.venv/`, including inside ZIP archives, with language-dependent ignore lists in the language configuration.
- Affected phases: Post-Phase 18 hardening; code-project submission intake only.
- Supersedes: None.
- Superseded by: None.
- Amends: [ADR 0048](0048-submission-bundling-and-archive-normalization.md) and [ADR 0051](0051-language-abstraction-for-code-projects.md) — archive canonicalization now includes a language-configured noise-removal step before wrapper normalization.

## Context and problem

Students commonly submit an entire working directory. Those uploads can
contain OS metadata (`__MACOSX/`, `.DS_Store`, `Thumbs.db`), editor/VCS
metadata, virtual environments, dependency directories, caches, and
compiled/build artifacts. Keeping those members inflates private storage
and the files staff see, can make archive size limits depend on irrelevant
generated output, and can accidentally satisfy source detection (for
example a `.py` file inside a copied virtual environment). The unwanted
set differs by language: `node_modules/` matters to JavaScript and
TypeScript, `target/` to Rust and JVM projects, `dist-newstyle/` to
Haskell, and so on.

## Options considered

- **No filtering; reject noisy uploads.** Rejected: common archiver and
  development-tool output would make otherwise valid submissions fail,
  and students would have to understand implementation-specific cleanup.
- **Client-side filtering only.** Rejected: the browser already passes a
  lone ZIP through untouched, staff-on-behalf and API clients can bypass
  the learner UI, and the server must remain authoritative for the bytes
  it stores and executes.
- **One global ignore list.** Rejected as too blunt: cache/build artifact
  conventions are language-specific, and a global list would either miss
  important cases or ignore directories that are meaningful in another
  language.
- **Database/admin-editable ignore configuration.** Rejected for this
  slice: pattern mistakes could silently remove student work, the correct
  defaults ship with each language adapter, and no operator use case was
  requested. The static adapter contract keeps changes reviewable and
  tested with the language implementation.
- **Language-adapter-owned static ignore rules (chosen).** Extend each
  `ProjectLanguage` intake adapter with an explicit ignore configuration
  while the shared archive primitive performs safe validation and removal.

## Decision

`apps.projects.languages.ProjectLanguage` now exposes
`archive_ignore_component_patterns` plus `is_ignored_archive_member`.
Patterns are case-insensitive glob patterns matched against individual
POSIX archive path components; a match on any component excludes that
file or directory subtree at any depth. Every language inherits common
OS/editor/VCS noise rules and adapters add language-specific rules (for
example Python virtual environments/bytecode, JavaScript/TypeScript
`node_modules`, JVM/Rust `target`, Haskell `dist-newstyle`, Racket
`compiled`, and conventional object/build artifacts). The adapter tuples
in `apps/projects/languages.py` are the authoritative list.

ZIP intake calls `cornmark_runner.archive.validate_and_filter_archive`
before wrapper normalization. The validator bounds the raw central-directory member count before ignores are applied, but ignored file
payloads do not count toward per-file or total uncompressed size limits
because they are removed without extraction. Accepted members still go
through all existing path, duplicate, encryption, symlink, file-type,
size, and required-source validation. If anything was removed, the
archive is rewritten deterministically with only the validated regular
files; otherwise the original bytes are preserved unchanged. Wrapper
normalization and dependency-manifest discovery then operate on the
filtered canonical archive.

The API contract, multipart shape, database schema, and runner contract
are unchanged. Browser bundling of multiple loose files is also
unchanged: those files become a ZIP and the server applies the same
rules, as does a ZIP uploaded directly or submitted on a student's
behalf.

## Rationale

Server-side filtering is the only point through which learner, staff,
and API submission paths all pass. Component-scoped rules handle noise
at any depth without requiring students or instructors to understand
wrapper layout, and adapter-owned tuples keep language assumptions in
the same seam established by ADR 0051. Exempting ignored payloads from
uncompressed-size validation is necessary for the primary use case —
large virtual environments and dependency directories should disappear
rather than reject the upload — while remaining safe because those
members are never read into the canonical archive or extracted. Keeping
the raw member-count bound prevents a small ZIP with many ignored entries
from imposing unbounded processing work.

## Consequences and tradeoffs

- Filtering is intentionally silent and not retroactive: new stored
  archives, source viewers, checksums, and execution inputs omit ignored
  members; previously stored attempts keep their immutable archives and
  retry semantics.
- A source file placed inside a conventionally generated directory (for
  example `node_modules/` or `.venv/`) no longer counts as submitted
  source. That is the intended policy, but overly broad future patterns
  could remove meaningful work, so additions should remain conventional
  artifact/cache/environment names and need focused tests.
- Pattern matching is case-insensitive because much of the noise is
  produced on case-insensitive developer filesystems. Exact path-scoped
  gitignore semantics are deliberately not implemented; component rules
  are simpler and apply inside wrapper directories.
- Ignored member metadata is not trusted because the member is removed
  before storage/execution. Non-ignored members retain the full existing
  adversarial validation, and rewriting uses bounded streaming copies so
  forged uncompressed sizes cannot bypass extraction limits.
- `ProjectLanguageConfig` remains an availability/label control (ADR
  0055), not an operator-editable ignore-list surface. Making ignores
  dynamically configurable would be a separate decision requiring safe
  validation, auditability, and migration semantics.
