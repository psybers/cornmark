# ADR 0120: Answer grouping for fixed-length PDF assignments

- Status: Accepted.
- Source: User feature request (2026-12-09); PLAN.md §3 "Fixed-length PDF assignments" and the answer-grouping contract (`docs/answer-grouping-contract.md`).
- Affected phases: Phase 32 (M9); extends the Phases 11–13 grouping machinery.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Similar-answer grouping (Phases 11–13) currently applies only to
uploaded-scan exams: the answer universe is confirmed `ExamPacket`s
whose pages map through a template version, and each answer's region
resolves through that version's revision. Fixed-length PDF
assignments (ADR 0119) produce `student_upload` `SubmissionVersion`s
with no packet and no identity matching, but their template revision
marks exactly one question region per leaf question on a known page —
the same evidence grouping needs.

## Options considered

- **Extend `apps.grouping` eligibility to fixed-length submissions**
  vs building a parallel grouping pipeline. The run/group/recognition/
  membership models are already assignment-scoped with nullable
  packet fields; only eligibility and per-answer resolution are
  exam-specific. Chosen: extend the existing services.
- **Resolve each answer's region from the revision pinned on its
  `SubmissionVersion`** vs the run's single pinned revision. Per-
  version resolution mirrors ADR 0058's per-version region pins and
  stays correct when a template revision lands mid-run. Chosen:
  per-version pins recorded in `run.pins`, same shape as exams.
- **Synthesize packet-like records** vs reading the submission's own
  `SubmissionFile` PDF directly. The student's PDF *is* the answer
  document; no packet indirection is needed. Chosen: crop directly
  from the version's file `object_key` at `region.page`, with the
  pinned revision's PDF as the alignment reference.

## Decision

- `eligible_versions` additionally returns active, non-excused
  `student_upload` versions for assignments whose `PdfAssignment`
  profile has `submission_format="fixed"`; every other assignment
  kind keeps its existing rules (uploaded scans only).
- Runs for fixed-length assignments pin the current template revision
  id and resolve `region`/`region_error` per leaf question from that
  revision's question regions (the same single-region rule:
  zero or multiple regions ⇒ `unsupported`).
- Per-answer evaluation for a fixed-length version: eligibility
  re-check (`_version_still_eligible`), region/revision resolution
  from the version's pinned `template_revision` (falling back to the
  run pin for pre-pin data), page bounds against the submission
  file's `page_count`, then the identical crop → blank assessment →
  recognition/MC-mark → comparison pipeline used for exam packets,
  reading PDF bytes from the version's `SubmissionFile.object_key`
  and aligning against the pinned revision's template PDF.
- `packet`/`packet_sha256` provenance fields stay null/empty for
  these answers; `version_checksum` covers the submission-version +
  file checksum as today.
- `supports_answer_groups` on the grading matrix and outline
  documents becomes true for `uploaded_scans` assignments and for
  `student_uploads` assignments whose profile is `fixed`; all other
  modes stay unsupported.
- Staleness triggers extend to template-revision creation (new
  revision ⇒ affected runs stale) alongside the existing
  config/outline/submission triggers.
- Grouping remains a review and grade-propagation aid only — never
  automatic scoring — per the answer-grouping contract.

## Rationale

The fixed template supplies exactly the evidence exams get from
packets and template versions, minus identity. Reusing the pipeline
keeps the six-state accounting, comparator, MC mark analysis, manual
grouping, and grade propagation identical across assignment kinds.

## Consequences and tradeoffs

- `AnswerRecognition.packet` remains nullable (already is); consumers
  must tolerate packet-less recognitions — the API already exposes
  packet fields as optional.
- Answers whose pinned revision lacks the question's region, or whose
  page is out of range, record `unsupported` — visible, never
  approximated.
- Template revisions created after a run pin mark that run stale via
  the new trigger; prior run results are preserved per existing
  staleness rules.
- Variable-length `student_uploads` assignments remain ineligible —
  without fixed regions there is no defined answer region.
- Affects `apps.grouping` services/API gating, `apps.assignments` and
  `apps.grading` matrix flags, OpenAPI/types, and the Answer groups
  UI entry points. Gate: Phase 32.
