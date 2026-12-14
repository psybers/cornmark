# ADR 0121: Learner answer crops for fixed-length PDF assignments

- Status: Accepted.
- Source: User feature request (2026-12-09); PLAN.md §3 "Direct-upload PDF assignments" and "Fixed-length PDF assignments"; [ADR 0115](0115-pdf-assignment-grade-release-and-regrade.md), [ADR 0119](0119-fixed-length-pdf-assignment-templates.md), [ADR 0120](0120-answer-grouping-for-fixed-length-pdf-assignments.md).
- Affected phases: M7 learner grade visibility and M9 fixed-length PDF assignments (post-Phase-33 enhancement).
- Supersedes: None (narrows the region-framing limitation in [ADR 0115](0115-pdf-assignment-grade-release-and-regrade.md)).
- Superseded by: None.

## Context and problem

Fixed-length PDF assignments already pin every accepted submission to the immutable template revision whose question regions it matched. After staff release grades, learners can see per-question scores, selected rubric items, adjustments, and comments, but they cannot see which part of their uploaded document CornMark treated as the answer being graded. Instructors asked for the released learner view to show each answer crop beside that question's rubric outcome and score.

ADR 0115 had kept exam-style answer-region framing exam-only, and ADR 0119 introduced fixed template regions only for staff grading/grouping. The fixed-template workflow now has enough provenance to frame learner answers without per-attempt page selections: the learner's active attempt, its immutable uploaded PDF, and its pinned template revision together determine one region per leaf question.

## Options considered

- **Reuse answer-grouping crops.** Rejected as the primary mechanism: grouping runs are optional, can be stale or absent, and their recognition pipeline is a staff grading aid rather than the grade-view contract.
- **Embed base64 crops in the grade document.** Rejected: it would multiply the JSON payload by every question image and bypass ordinary image caching/loading behavior.
- **Derive and privately cache crops on demand through a learner-scoped image endpoint.** Selected. The existing bounded PDFium crop sandbox performs the render; private storage caches the immutable per-(version, question, pinned revision) PNG after the first read.
- **Precompute every crop at release time through a job.** Rejected for this slice: release is independent of template rendering, most views need only a subset of questions thanks to lazy image loading, and crop derivation is a bounded single-page operation rather than bulk OCR/recognition.

## Decision

- The learner released-grade document gains `answer_crop_available` per leaf question. It is true only for fixed-length assignments when the learner's active submitted attempt has an imported PDF, a valid pinned template revision belonging to the assignment, and exactly one marked region for that leaf question.
- A new authenticated learner endpoint, `GET /api/v1/learner/courses/<course_id>/assignments/<pdf_id>/grades/questions/<question_id>/answer-crop/`, returns the PNG crop for the caller's own active attempt. It is gated by the same published-assignment enrollment scope and course-wide grade release as the grades endpoint; all out-of-scope or unavailable cases are uniform 404s.
- Crop geometry uses the submission version's pinned immutable `PdfTemplateRevision`, never the current template revision, and the existing PDFium sandbox alignment/rotation path. No OCR, answer recognition, identity processing, or grouping run is involved.
- Derived PNGs are cached in private storage under server-generated immutable keys. Responses use private no-store headers because the URL addresses the learner's current active attempt rather than a versioned immutable resource.
- Variable-length assignments, questions with zero or multiple marked regions, missing pins/files, unreleased grades, non-learners, and other learners' submissions expose no crop.
- The React learner grade view renders available crops adjacent to the existing score, applied rubric items, adjustment, comment, and regrade-history display. Group submissions use the same shared active attempt as the grade document.

## Rationale

The pinned revision and immutable upload already provide the exact provenance needed, so this adds no mutable mapping or parallel rubric/score model. Deriving crops on demand keeps release synchronous behavior unchanged and avoids depending on optional grouping runs. A separate image endpoint keeps the grade JSON small and lets the browser lazy-load images while private-storage caching prevents repeated rendering.

## Consequences and tradeoffs

- ADR 0115's exam-only region-framing limitation is narrowed only for fixed-length PDF assignments; variable-length PDF assignments and exams are unchanged.
- First-time crop generation happens in the web request using the existing resource-bounded render sandbox. This is bounded page rendering, not bulk processing or OCR; repeated reads normally hit private-storage cache. Concurrent first reads may duplicate rendering work, but writes are atomic and deterministic.
- Learners already may download their own uploaded PDF, so the crop does not disclose new submission content. Authorization still remains explicit and release-gated.
- Cache entries are derived artifacts and may be rebuilt if removed; source PDFs, template revisions, and database provenance remain authoritative. No migration or backfill is required.
- A rendering failure removes the image rather than blocking access to scores or feedback; the UI shows an unavailable message only if the offered image cannot load.
- Affected docs/artifacts: PLAN.md M7/M9 scope, the learner/staff help articles, generated OpenAPI/TypeScript contract, backend/frontend tests, and `docs/PROGRESS.md` verification evidence.

## Amendment: assignment terminology normalization (2026-12-13)

The learner PDF-assignment contract and browser namespace were later normalized from `pdf-assignments` to `assignments` as terminology cleanup. The resource semantics, authorization, grade-release behavior, and profile-id keying described in this ADR are unchanged; endpoint examples in this document use the current `assignments` spelling. Staff administration endpoints remain under the PDF-assignment profile namespace.
