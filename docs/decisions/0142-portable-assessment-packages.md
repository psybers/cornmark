# ADR 0142: Portable assessment packages

- Status: Accepted.
- Source: User-approved design on 2026-12-25: export/import uploaded-scan exams, direct-upload PDF assignments, quizzes, and code projects as shareable packages; course overview exports may contain multiple selected assessments, imports may select a subset, and duplicate dialogs gain an import-from-file mode.
- Affected phases: Phase 3 exam setup, Phases 14–18 code projects, Phases 20–24 direct-upload PDF assignments, Phases 25–29 quizzes, authorization/security, jobs/storage retention, and frontend accessibility.
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark already duplicated assessment configuration between courses for users with appropriate source/target roles, but there was no way to move an assessment to another CornMark installation or share it with an instructor who does not share course membership. The export must contain enough authoring information to recreate an identical draft — including template PDFs, quiz images, rubrics, tests, and answer-bearing configuration — without ever carrying student work or course membership data.

A single JSON document is a poor fit because exam and fixed-length PDF templates are binary PDFs and quizzes embed binary images. Multi-assessment course export/import is also bulk work and therefore must follow the repository's PostgreSQL-backed background-job architecture rather than performing unbounded work in web requests.

## Options considered

- **One JSON file with base64-encoded binary assets** — rejected. It inflates PDFs/images, encourages very large request bodies, and makes asset validation/checksum handling less direct.
- **Type-specific package formats** — rejected. Course export/import needs a mixed-type container, and separate formats would duplicate ZIP/manifest security validation.
- **One versioned ZIP package format for all assessments, with `manifest.json` plus asset files** — chosen. Single-assessment export is the same format with one assessment entry.
- **Synchronous export/import in web requests** — rejected for the course-aware workflow because multi-assessment serialization and import are bulk work and must have durable progress, recovery, cancellation, and per-item outcomes.
- **Persisted jobs for export generation and per-assessment import execution** — chosen. Upload inspection remains synchronous and bounded so users can review package contents before committing to an import.

## Decision

CornMark uses a versioned `.cornmark.zip` package containing `manifest.json` and binary assets below `assets/<assessment-key>/`. The manifest identifies `cornmark-assessment-package` format version 1, package-wide settings inclusion, optional teaching defaults, and one or more assessment entries. Entries use portable keys (`q1`, rubric keys, asset IDs) rather than meaningful database IDs; decimal values remain strings.

Exports may include uploaded-scan exams, direct-upload PDF assignments, quizzes, and code projects. Exported content is limited to reusable authoring configuration: outlines/rubrics, structural settings, templates and regions, quiz question/answer configuration and images, and project tests/criteria/source. Packages never include students, roster or membership data, submissions, scan batches, packets, attempts, responses, grades, review/export/release state, extensions, comments, audit history, LMS credentials, or synchronization state. Imported assessments are always unpublished/inactive drafts.

A package-wide export choice controls course/term-specific policy fields such as open/due overrides, late-submission settings, regrade windows, attempt limits/cooldowns, and group settings. Structural assessment content is always included. Course exports may also carry teaching defaults limited to default rubric scoring behavior and the default regrade-request window; applying those defaults during import is explicit, off by default, and instructor-only.

Course overview provides multi-select export (all configured assessments selected by default) and inspect-then-select import. Type-specific list rows provide single-assessment export shortcuts. Existing duplicate dialogs provide an import-from-file mode filtered to their assessment type. Import users choose a clean existing target assignment or, where existing course rules permit, a new CornMark-native assignment. Duplicate target selections are rejected; exact-name clean targets may be preselected as a convenience; points differences are warnings only.

Export generation runs as a persisted background job and stores the package in private storage for up to 24 hours. Import upload/staging is bounded and validated synchronously, privately staged for up to 4 hours, then executed as a persisted job with one item per selected assessment. Assessment imports are independent and atomic: sibling failures do not roll back successful assessments, and per-assessment outcomes are persisted. Workers recheck requester membership/authorization, expiration, target cleanliness, package integrity, and type-specific validation before writing.

The package reader is the sole ZIP trust boundary. It rejects malformed archives, unsafe or duplicate paths, encrypted members, excessive file counts/sizes, excessive compression ratios, oversized or deeply nested manifests, unsupported versions/kinds, missing or unreferenced assets, checksum mismatches, and invalid decimal/key shapes. Domain importers revalidate PDFs/images and configuration using existing domain validators. Object keys and download filenames are server-controlled, and package contents are never logged.

Export is instructor-only in the source course. Import inspection/execution is available to instructors and TAs in the target course, subject to existing target/creation rules; applying teaching defaults and creating new CornMark-native assignments remain instructor-only. Non-members receive the normal course-scoped 404 behavior.

## Rationale

A single ZIP container handles binary assets without base64 inflation while retaining a small, inspectable manifest. Using one format for single- and multi-assessment export avoids duplicate security machinery and lets course overview and type-specific workflows share the same implementation.

Persisted jobs match the existing architecture for bulk work: PostgreSQL remains authoritative for progress and outcomes, RabbitMQ/Celery performs execution, and redelivery/worker recovery can safely resume bounded idempotent items. Per-assessment import items give partial success rather than making one bad assessment waste successful work, while each item's transaction prevents half-imported configuration.

Short private retention limits the exposure window for answer keys and test expectations while preserving enough time for download or import completion. Keeping rows after object-byte expiry retains job/result metadata without retaining sensitive package bytes.

## Consequences and tradeoffs

- Package files are sensitive assessment-authoring material. Users must be told to treat them accordingly; CornMark can reduce risk through private storage/expiry but cannot control a downloaded file.
- Exported database IDs are intentionally meaningless. Import cannot preserve exact ordering/internal identity except through portable keys and positions.
- The importer recreates current draft configuration, not historical versions, student work, or publication state. Exams import current template revisions as revision 1 drafts rather than preserving template revision history.
- Applying teaching defaults is deliberately narrow and explicit; broader course policy, membership, anonymous grading, staff-action policy, invite, and LMS-linkage settings are not portable through this feature.
- Background export/download requires polling rather than an immediate response. This cost is accepted to preserve durable progress/recovery for course-sized packages.
- Verification must cover ZIP abuse, checksum/path validation, permissions, wrong/malformed payloads, quiz image reference rewriting, template geometry/PDF validation, independent partial import outcomes, target conflicts, retention cleanup, generated contract drift, and accessible keyboard/focus behavior in the dialogs.
