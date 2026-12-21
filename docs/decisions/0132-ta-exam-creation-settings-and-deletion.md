# ADR 0132: TA exam creation, regrade-window settings, and deletion

- Status: Accepted.
- Source: User decision on 2026-12-14 — TAs should be able to change exam regrade windows and manage the exam lifecycle analogously to PDF assignments: create an exam for an existing LMS assignment, edit its settings, and delete it when service rules allow.
- Affected phases: Phase 3 exam setup/scan ingestion, Phase 19 regrade requests, and Phase 6/9 data-integrity interactions; no review-approval, LMS-export, staff-administration, template-revision, or post-grading identity-correction permission is widened.
- Supersedes: None.
- Superseded by: Partially superseded by [ADR 0135](0135-duplication-target-staff-and-instructor-sources.md) for exam-duplication target membership only.
- Amended by: [ADR 0136](0136-course-staff-action-policies.md) — LMS export/reconciliation mutations now follow the course grade-export policy rather than a uniform instructor-only rule.
- Amends: [ADR 0129](0129-ta-exam-scan-ingestion-and-matching.md) by moving initial exam creation, assignment-level regrade-window edits, and guarded exam deletion into the shared instructor/TA boundary while leaving subsequent template-structure management instructor-only.

## Context and problem

After ADR 0129, TAs could perform the operational scan-ingestion, matching, grading, review, and CSV workflow for exams but still could not create the exam configuration, change the exam's regrade-request window, or remove an unused exam configuration. PDF assignments already treat their operational profile as shared staff configuration: instructors and TAs may create, edit, and delete that profile when no submission history pins it.

Uploaded-scan exams differ structurally because the blank template and its immutable revision chain define the exam form. Fully sharing template-region and version management would conflict with the existing instructor-only template boundary, which PDF fixed-length assignments also preserve. The boundary therefore needed to distinguish creating an exam shell — including the required initial blank-template upload — from later template-structure management.

## Options considered

- **Keep exam creation, settings, and deletion instructor-only** — rejected for this product policy because it prevents TAs from managing the operational exam lifecycle even though they already perform scan ingestion, matching, and grading.
- **Share the exam lifecycle but keep later template-structure management instructor-only** — chosen. This matches the PDF-assignment operational-profile boundary while preserving the stronger fixed-template chain boundary.
- **Share all template management with TAs** — rejected. Template replacement, region/revision edits, version creation/configuration, renders used for markup, and crop previews define the exam structure and remain instructor-only, consistent with fixed-length PDF templates.

## Decision

Course instructors and TAs may create an uploaded-scan exam for an existing course assignment by uploading its initial blank exam PDF through `POST .../exam-template/`, subject to the existing roster-sync and feature-exclusivity validation. Creating local unlinked assignment rows remains instructor-only; the TA creation path applies to an assignment row that already exists in the course.

Course instructors and TAs may edit the assignment-level regrade-request window used by exams. The endpoint remains assignment-scoped rather than exam-profile-scoped because exams do not carry a separate operational-settings profile like PDF assignments.

Course instructors and TAs may delete an uploaded-scan exam configuration through `DELETE .../exam-template/` only while it is unused. Deletion is refused when any scan batch exists or when submission work other than placeholder missing rows exists. Staff may first delete eligible scan batches under the existing batch-deletion rules, then delete the exam configuration. Deletion removes the exam template, versions, and immutable revision rows; it reverts ingestion mode to `lms_submissions` and leaves the shared outline/rubric draft on the assignment, mirroring PDF-assignment profile deletion.

Later blank-template replacement, region/settings revision creation, template-version create/edit/question configuration, template renders used for markup, crop previews, exam duplication target membership (instructor-only at the time of this decision; see partial supersession by ADR 0135), post-grading identity correction, outline/rubric/setup publication, review approval, LMS export/reconciliation, staff administration, invites, and generic job management remain instructor-only or otherwise unchanged. Unrelated users remain unauthorized and receive the existing hidden-course response.

## Rationale

Initial blank-template upload is inseparable from creating an uploaded-scan exam: without it no exam configuration exists. Treating that upload as part of lifecycle creation gives TAs the requested PDF-assignment parity without weakening the subsequent immutable template-chain boundary. Guarded deletion likewise mirrors the PDF profile rule while avoiding implicit deletion of scan evidence: scan batches must be removed deliberately through their own audited/invariant-checked path first.

The regrade window is operational assessment policy rather than structural exam definition. TAs already resolve eligible regrades and manage comparable settings on PDF assignments, quizzes, and projects, so leaving the exam window instructor-only was an inconsistent restriction.

## Consequences and tradeoffs

- A TA can create an exam shell that they cannot subsequently revise structurally. Instructors must still configure or correct regions, replacement PDFs, versions, and crop settings when those are needed; simple scan splitting/manual matching can proceed without further template edits.
- Exam deletion is intentionally conservative. Batches block deletion even when they would individually be deletable, so removing scan evidence requires explicit batch deletion first. Submitted/excluded/versioned learner work permanently pins the exam configuration.
- Deletion removes private template object files eagerly where possible; the existing private-file cleanup remains the backstop for orphaned objects.
- Locking scan-batch creation and revision creation in the same assignment → template → version hierarchy used by deletion serializes lifecycle mutations without lock-order deadlocks, preventing a concurrent upload from appearing after the no-batch guard is checked.
- The assignment-level regrade-window endpoint is shared with TAs. Other assessment kinds have their own operational profile overrides, but this shared fallback no longer assumes an instructor-only writer.
- Affected documentation, authorization tests, API artifacts, and the staff-permissions reference must distinguish initial exam creation/deletion from continuing instructor-only template-structure management.
