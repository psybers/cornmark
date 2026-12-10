# ADR 0048: Code-project submission bundling and archive normalization

- Status: Accepted.
- Source: Product request (2026-11-25): learners may select any file(s); non-ZIP selections are bundled client-side, and the server removes unnecessary wrapper directories from archives.
- Affected phases: Phase 16 (submission intake); M5 learner submission UX.
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0123](0123-language-specific-submission-archive-ignores.md) — language-configured noise members are removed before validation/canonicalization.

## Context and problem

Submission intake previously required learners to upload a single `.py`
file or a ZIP archive whose members sat at the archive root. Two
practical problems followed: learners naturally want to select several
loose files (or a single non-ZIP file) without first archiving them, and
archives produced by "compress this folder" tools nest every member under
a wrapper chain such as `foo/bar/blah/...`, so imports and entry points
break or look wrong relative to what the student intended.

## Options considered

- **Client-side bundling only.** Accept multiple files in the learner UI
  and ZIP them in the browser; keep the backend contract (single `file`
  multipart field carrying a ZIP) unchanged. Chosen for bundling.
- **Server-side multi-file intake.** Accept repeated `files[]` multipart
  fields and build the archive server-side. Rejected: it changes the API
  contract, OpenAPI schema, and generated client types for no benefit —
  the browser can produce the same canonical ZIP.
- **No normalization.** Store archives exactly as uploaded. Rejected:
  wrapper directories are noise for the common "zipped a folder" case and
  can break module imports.
- **Unconditional prefix stripping.** Strip the common leading directory
  chain from every archive. Rejected as unsafe: a directory that is
  itself a Python module (`__init__.py` present, or its name bound by an
  absolute import such as `import blah`) must keep its directory name or
  relative structure for imports to keep working.

## Decision

- The learner UI accepts any file selection. A lone `.zip` is uploaded
  unchanged; any other selection (multiple files, or a single non-ZIP
  file) is bundled into a ZIP in the browser (`fflate`), with each
  file's basename as its member name and collisions deduplicated.
- The API contract is unchanged: one multipart `file` field carrying a
  `.py` or `.zip`, plus optional `requirements`/`submission_key`.
- After the existing archive validation, `prepare_submission` rewrites
  ZIPs whose file members all share a leading directory chain: wrapper
  levels are stripped down to — but not including — the first component
  that may be a Python module (contains `__init__.py` at that level, or
  is the root of an absolute import found by AST-scanning submitted
  `.py` files). If no component is module-significant, the whole common
  prefix is removed. Archives needing no stripping are stored
  byte-identical, preserving checksums/idempotent dedup.
- `requirements.txt` is read from the normalized archive, so a
  requirements file inside a stripped wrapper is still honored.

## Rationale

Client-side bundling keeps the versioned API and runner contract
untouched while covering the common "pick my files" flow; the server
remains the authority on archive validity. Prefix normalization matches
what "compress this folder" produces and what students intend, while the
module-preservation rule avoids breaking `import blah`-style code —
verified by AST import scanning rather than heuristics on names alone.
Deterministic rewrite output (fixed timestamps) keeps checksums stable
for identical canonical content.

## Consequences and tradeoffs

- Stored/staff-downloadable archives reflect normalized paths; attempt
  source views and annotations therefore show canonical member names.
- Identical content submitted as a folder-ZIP and as loose files now
  produces the same checksum, strengthening pending-submission dedup.
- Edge cases accepted: a nested `.zip` selected alongside other files is
  stored as an opaque member; directory (folder) picking is not offered
  (`webkitdirectory` not used); duplicate basenames are renamed
  client-side (`name (2).ext`).
- Import scanning is best-effort: exotic dynamic imports
  (`importlib.import_module("blah")`, `__import__`) are not detected, so
  a module directory could be flattened in those rare cases; `__init__.py`
  presence still protects regular packages.
- No API/schema change; no migration. Verified by backend prepare-level
  tests and frontend bundling tests.
