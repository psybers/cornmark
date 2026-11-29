# ADR 0073: Direct-upload PDF assignments — domain model, group submissions, learner access

- Status: Accepted — implemented and verified through the Phase 20–23 gates (see `docs/PROGRESS.md` P20-GATE–P23-GATE entries); Phase 24 e2e evidence in P24-01.
- Source: PLAN.md §1 (M7), §3 "Direct-upload PDF assignments", Phases 20–24.
- Affected phases: 20–24 (M7 acceptance gates).
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark needed a course workflow combining two existing domains: students submit a PDF directly (like code-project submissions, but PDF), and staff grade it with the exam outline/rubric/grading/review/export pipeline. Open questions: which existing models the feature reuses versus forks, how group submissions are represented in the `Submission`/`SubmissionVersion`/`GradingResult` chain that currently assumes one enrollment per submission, how resubmission interacts with the active-attempt rules, and which learner-access rules apply.

## Options considered

- **Reuse `lms.Assignment` + `apps.assignments` outline/rubric + `apps.grading` + Phase 9 review/export, with a thin `PdfAssignment` profile app.** The grading engine is already generic over `(SubmissionVersion, Question)`; review/export are keyed on `lms.Assignment`. This was chosen.
- **Fork a parallel submission/grading hierarchy for PDF assignments.** Rejected: duplicates the most invariant-heavy code in the system (CAS saves, audit, review binding, export reconciliation) and guarantees drift.
- **Group submissions as one `Submission` per member sharing versions, or per-member `Submission` rows with only the submitter carrying files.** Both break review/export accounting (missing vs submitted states fan out incorrectly) or the `(assignment, enrollment)` uniqueness rule. Rejected.
- **Nullable `enrollment` + `submission_group` FK on `Submission` with exactly-one check and partial unique constraints.** Chosen; mirrors how `ProjectExtension` already models group-vs-enrollment targets.
- **Learner access:** reuse the M5 self-registration/join-request model (ADR 0038/0045) vs roster-only identities. The user confirmed reuse — students must log in to upload, and the M5 approval flow already links logins to roster enrollments safely. Chosen.
- **Resubmission acknowledgment:** reuse `pending_replacement` instructor acknowledgment vs last-submission-wins. The user confirmed last submission is graded; acknowledgment would contradict that. Chosen: new `student_upload` versions become active immediately.

## Decision

- `PdfAssignment` is a OneToOne profile on `lms.Assignment` (new `ingestion_mode="student_uploads"`); an LMS assignment already used by an exam or code project cannot also be a PDF assignment.
- `Submission.enrollment` becomes nullable; `submission_group` FK to `PdfAssignmentGroup` added; a check constraint enforces exactly one subject and partial unique constraints replace the current `(assignment, enrollment)` uniqueness for each subject kind.
- `SubmissionVersion` gains source type `student_upload`; provider-facing fields that have no LMS meaning are nullable or carry generated CornMark identifiers — never fabricated provider IDs.
- `PdfAssignmentGroup`/`PdfAssignmentGroupMember` mirror the ADR 0064 code-project group rules, including roster-wide membership (non-login learners allowed), member add/remove without self-leave, and staff management including the ungrouped-student add surface. The names deliberately parallel `ProjectGroup`/`ProjectGroupMember` — they are separate models in `apps/pdfassignments` (project groups carry attempt-limit/cooldown semantics that do not apply here), not a shared abstraction; the `Submission.submission_group` FK is distinct from `CodeProject`'s `submission_groups` related name.
- Group totals fan out to every member's Canvas export row, matching the project export precedent.
- Learner grade visibility, regrade requests, grade release, and feedback surfaces are out of scope for M7.

## Rationale

Reusing `lms.Assignment`/`apps.assignments`/`apps.grading`/Phase 9 machinery preserves every existing invariant (publication locking, CAS saves, audit, review binding, export reconciliation) and makes PDF assignments a new ingestion mode of the same grading domain rather than a third parallel system. The `Submission` schema change is the minimal honest representation of "one submission shared by many enrollments"; alternatives either corrupt per-member accounting or fork the result chain.

## Consequences and tradeoffs

- The `Submission` migration touches every consumer that assumes `enrollment` is non-null (grading queue/progress/matrix, review dataset/CSV, export, demo seed, admin, learner surfaces). This is the highest-risk part of M7 and is gated by Phase 20/23 tests.
- `display_name`/anonymous-grading behavior must be defined for group submissions (group label, not a member name) to avoid leaking or misattributing work.
- Last-submission-wins means a student's earlier graded attempt is superseded without acknowledgment; results remain as history but are not gradable — consistent with "the last submission is the one that is graded" but different from Canvas re-import semantics, which are unchanged.
- Deferred: learner grade visibility/release for PDF assignments (would interact with ADR 0070/0071 if added later); extensions/late-pass for due dates; per-question page *regions* (only whole pages are selectable).
- Membership changes bump `PdfAssignment.results_revision` (separate from the config `revision` CAS, matching `CodeProject.results_revision`), so Phase 21 review approval/export currency binds membership state exactly as it binds grading state for exams/projects: a membership change after approval invalidates it rather than silently re-scoping an approved export. Members added after an export require a fresh export cycle; a removed member's already-written Canvas row is never rewritten by a later group export (recheck blocks writes for non-members).
- Under course anonymous grading, staff-facing `student_upload` files stream the raw learner-authored PDF — the same exposure Canvas-imported files already have. A learner can type their name into the document, so anonymity is procedural (staff discipline) rather than technical for this source type; the ADR 0066 region-redaction path does not apply because PDF assignments mark no identity regions. Accepted for M7; revisit if anonymous grading is used with this feature.
- "Every roster learner is accounted exactly once" is enforced at intake (P20-04): a learner who joins a group cannot also hold an individual submission subject on the same assignment, and vice versa — group join/member edits must reject targets whose subject kind conflicts, so one Canvas row can never receive two different group/individual totals.
