# ADR 0058: Multi-version exam templates

- Status: Accepted (product decisions confirmed with the user; implementation in progress).
- Source: User feature request and design Q&A (2026-11-26); extends PLAN.md §3 exam-ingestion and grading rules.
- Affected phases: Post-release enhancement on the exam-ingestion/grading track (no PLAN.md phase assigned yet); touches Phases 3–9, 11–13 subsystems.
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0079](0079-multiple-marker-texts-per-exam-version.md) — a version's single expected marker text becomes a list of accepted texts so identical forms differing only in printed version letter can share one version.

## Context and problem

Exams often have multiple versions: instructors reorder pages, change problem numbers, or alter layout between versions. CornMark's `ExamTemplate`/`TemplateRevision` model assumes one blank-PDF lineage per assignment — a new revision supersedes the previous one, and every packet resolves regions through `template.current_revision`. There was no way to keep several coexisting forms, split batches against the correct one, or give different students different applicable questions.

User-confirmed product decisions:

- Versions may differ by content edits, page reorders, layout changes, and page count/question set — all in scope.
- Scan batches are segregated by version (one version per upload batch), preserving fixed-length splitting.
- The outline is mostly shared; a question absent from a version is not applicable to those students and is excluded from their grading denominator (per-version totals).
- Version creation is a tri-modal wizard; reorder-only versions auto-derive regions via page permutation.
- Version detection uses a marked marker region plus OCR suggestion; the instructor always confirms.
- A marker region is required once an exam has more than one version.
- Similar-answer grouping analyzes all versions together, resolving each packet's own version region.

## Options considered

- **Multiple `ExamTemplate` rows per assignment.** Rejected: `ExamTemplate.assignment` is a OneToOne, batches/packets/matching/review are all assignment-scoped, and the outline/rubric/grading denominator are shared — separate templates would duplicate the exam rather than model versions of it.
- **Coexisting `TemplateRevision` rows as versions.** Rejected: revisions form a single superseding chain per template (`current_revision`); versions need independent chains so editing version B never disturbs version A's layout or invalidates A's packets.
- **Per-student page shuffles.** Deferred: user confirmed reorders are version-level (consistent across all packets of a version), so packet→template-page mapping stays 1:1 by index.
- **Applicability derived from marked question regions.** Rejected: regions are optional view/grouping hints; deriving grading applicability from them would silently make unmarked questions not-applicable.
- **Per-version grading totals vs. fixed assignment total.** User chose per-version totals: each student's denominator and exported total reflect only the questions on their version.

## Decision

1. **`TemplateVersion` entity.** One `ExamTemplate` (per assignment) owns many `TemplateVersion` rows — one per printable form, with a label, ordering, its own `current_revision` pointer, an explicit `applicable_questions` set of leaf `Question` IDs, and its own `TemplateRevision` chain (`TemplateRevision.version` FK; uniqueness `(version, revision)`).
2. **Resolution switch.** Everywhere regions/geometry are resolved for a packet (`packet.template.current_revision` today), resolve via the packet's version (`packet.version.current_revision`), preserving the existing "latest layout wins" semantics per version. `ScanBatch.version` and a denormalized `ExamPacket.version` pin the form; `packet_size`/`split_revision` continue to pin the version's revision at upload.
3. **Version creation.** A wizard with three paths: page-permutation auto-derive (server reorders the source PDF's pages and remaps all regions through the inverse permutation — zero re-marking), copy+adjust onto an uploaded PDF (regions copied, out-of-range dropped with warnings), or blank. A **version marker region** (new region kind) plus expected text is required on every version once the exam has more than one version; it enables OCR version suggestion at batch upload.
4. **Applicability and totals.** `applicable_questions` is version-level and editable until grading results exist for affected pairs (then blocked, 409). Not-applicable questions are excluded from that student's grading denominator: status strip/matrix show N/A, result saves for inapplicable pairs are rejected, review totals/CSV/per-question stats use per-version denominators, and grouping runs exclude them from the answer universe.
5. **Version suggestion.** On batch upload, a lightweight best-effort OCR pass (in-request, bounded to one recognize call per marked version) reads the batch page at each candidate version's marker page index (the first packet always starts at batch page 0) and compares normalized text; the instructor confirms before splitting. Ambiguity, missing markers, or OCR failure → manual selection.
6. **Grouping.** Runs pin a per-version map of `{revision_id, region | error}`; each answer resolves its packet's version region. Groups may mix versions when recognized answers match.

## Rationale

The version sits between the exam (shared outline/rubric/roster/grading) and the layout (per-form blank PDF + regions), which is exactly where the real-world difference lives. Keeping `TemplateRevision` immutable and per-version preserves every existing invariant — provenance, pinned splits, staleness detection, reprocessing proposals — while `applicable_questions` gives the "mostly shared" outline an explicit, auditable exception mechanism instead of overloading optional regions.

## Consequences and tradeoffs

- **Migration:** existing templates get a default version owning all revisions/batches/packets; single-version exams behave identically.
- **Canvas export caveat:** `update_grade` sends only the earned total to one Canvas assignment with fixed points. When versions' applicable totals differ, a student on a shorter version cannot reach the Canvas maximum. Decision deferred to implementation review: raw score + export-preview warning is the v1 default; proportional scaling or equal-total enforcement remain alternatives (PLAN.md update records the chosen rule).
- **Marker OCR limits:** identical marker text across versions (e.g. a pure page-reorder derived from the same PDF) cannot be distinguished — setup warns and batches fall back to manual selection. Marker OCR failure never blocks the manual path.
- **MC option regions** are normalized within the question region and assumed to carry across versions; per-version option-region overrides are deferred unless a real layout difference requires them.
- **Version correction** after packets are confirmed is blocked (unconfirm first), keeping identity/match integrity rules unchanged.
- Affects: exams models/services/api, grouping pins/processing, grading denominators/review/export, template UI, OpenAPI contract, demo seed, and PLAN.md §3 (updated in the implementing change).
