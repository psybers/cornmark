# ADR 0135: Course staff-action policies

- Status: Accepted.
- Source: User decision on 2026-12-21 — courses need instructor-controlled settings for who may release grades, export grades to the LMS, manage student extensions, and update the learner roster; each setting chooses `all_staff` or `instructors_only`. The approved defaults are all staff for grade release, grade export, and learner-roster updates, and instructors only for extensions.
- Affected phases: course settings, exam/PDF-assignment review-release-export, code-project release/export/extensions, quiz release/export/extensions, roster management.
- Supersedes: None.
- Superseded by: None.
- Amends: the extension-management restrictions in ADRs 0069/0114, the previously uniform TA restrictions on LMS grade-export mutations in ADRs 0072/0076/0126/0127/0129/0132, and the learner-roster write restrictions in ADRs 0130/0131.

## Context and problem

CornMark historically allowed TAs broad grading participation while reserving several consequential actions to instructors: LMS grade-export mutations, learner-roster writes, and extension management. Grade release was already available to all staff. Courses delegate operational responsibility differently, so a single hard-coded boundary was too inflexible. At the same time, permissions must remain course-scoped and must not allow TAs to escalate into staff administration or approval authority.

## Options considered

- **Keep the hard-coded instructor/TA boundary** — rejected because it does not support courses that delegate export, extension, or learner-roster operations to TAs.
- **Four independent course policies with instructor-only policy writes** — chosen. Grade release, grade export, extension management, and learner-roster updates have different risk profiles and operational owners, so one shared setting would conflate unlike actions.
- **Per-assessment overrides** — rejected for this slice as unnecessary complexity. Course-level policy is the approved scope; no requirement currently demands per-assessment variation.
- **Extend roster delegation to staff membership management** — rejected. The approved roster scope is learner-roster writes only. Staff membership rows, provider-staff role overrides, manual staff additions, and invitations create or change course access and remain instructor-only.

## Decision

`Course` carries four `StaffActionPolicy` fields with values `all_staff` and `instructors_only`:

- `grade_release_policy`, default `all_staff`;
- `grade_export_policy`, default `all_staff`;
- `extension_management_policy`, default `instructors_only`;
- `roster_update_policy`, default `all_staff`.

Instructors may always perform all four actions. `all_staff` additionally delegates the action to course TAs. Course members may read the settings; only instructors may write them, regardless of their current values.

The policies are enforced server-side as follows:

- grade release covers the permanent learner-visible release action for exams/PDF assignments, code projects, and quizzes;
- grade export covers starting and targeted re-export of LMS export batches plus reconcile/retry mutations for exams/PDF assignments, code projects, and quizzes; export history/detail reads and CSV downloads remain member-readable, and review approval remains instructor-only;
- extension management covers create/edit/delete of code-project, PDF-assignment, and quiz extensions; listing/viewing remains staff-readable;
- learner-roster update covers manual student rows, learner enrollment edit/delete, and roster-review acknowledgment.

Staff-authorization boundaries outside that learner-roster scope do not change: course-staff membership management, provider-staff enrollment edit/delete, manual instructor/TA additions, invitations, post-grading identity corrections, review approval, structural template administration, and generic job administration remain governed by their existing rules. Course serialization exposes requester-specific capability booleans so the React UI hides controls it cannot use; those booleans are presentation aids only and never replace server enforcement.

## Rationale

Independent policies match the different consequences of each action: learner visibility, external LMS writes, accommodation integrity, and roster data quality. The chosen defaults reflect current TA grading workflows while making extension management opt-in delegation because incorrect accommodations directly affect assessment conditions. Instructor-only policy writes prevent delegated TAs from changing the delegation boundary itself. Persisting the policies on the course keeps enforcement auditable, consistent across assessment kinds, and independent of client role inference.

## Consequences and tradeoffs

- Existing courses migrate to the approved defaults. This intentionally relaxes prior behavior: TAs can release/export grades and perform learner-roster writes immediately unless an instructor restricts those policies. Extension behavior is unchanged by default.
- Authorization becomes data-dependent; clients must use the serialized capability booleans rather than inferring capabilities solely from `role`.
- Export workers still perform the existing eligibility, revision, destination, roster, and approval rechecks. Permission is evaluated at the explicit staff action; changing a policy does not retroactively invalidate an already-created batch.
- Course-level policy cannot express per-assessment exceptions. If that need emerges, it requires a separate decision rather than implicit interpretation.
- Migration, OpenAPI/generated types, authorization regression tests, staff UI gating, course-settings copy, and staff-permissions documentation must remain aligned so the four scopes do not drift.
