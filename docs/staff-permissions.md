# Staff permissions: instructor vs TA

Summary of course-staff capabilities as enforced server-side in the backend, cross-checked
against PLAN.md. Course roles live only on `CourseMember` — never on Django staff/superuser
flags. Unconditional instructor-only capabilities reject TAs with 403
(`PermissionDenied`); entries marked policy-dependent reject TAs only in the
restrictive course-policy state. Non-members receive 404.

## Instructor-only capabilities

### Course administration
- **Manage course membership** — add staff, change roles, remove members
  (`CourseMemberListView` / `CourseMemberDetailView`). This staff-membership
  boundary is unchanged even though TAs can decide student join requests.
- **Change course settings** — name/description/term/year overrides, anonymous-grading
  toggle, etc. (ADR 0063)
- **Manage join invites** — create/update/delete/rotate the course join code and set the
  approval mode.
- **Change staff-action policies** — grade release, LMS grade export, extension
  management, and learner-roster update policy writes are always instructor-only
  (ADR 0136), even when set to `all_staff`.

### Exam pipeline
- **Manage later exam-template structure** — upload replacement template PDFs, create
  versions/revisions, render revision/crop previews, and mark or change name/ID/answer
  regions after initial setup.
- **Correct packet identity after grading** — preview/apply the audited post-grading
  identity correction that moves existing scores and invalidates review/export.
- TAs share initial exam creation, assignment-level settings, deletion of unused exam
  configurations, and the operational scan-ingestion/matching workflow listed below,
  but not these later structural or post-grading identity-correction controls.

### Grading setup (exams)
- **Edit the question outline** — create/edit/delete/reorder questions. Instructor-only
  by default; becomes shared with TAs when the effective grading-setup editing policy
  is `all_staff` (ADR 0133).
- **Publish grading setup** — the publication step that locks configuration. Same
  policy-gated boundary as outline editing.
- **Edit rubrics** — entries, point values, copying rubrics between questions/assignments.
  Same policy-gated boundary as outline editing.
- **Change the grading-setup editing policy** — the course-wide default (course settings)
  and each assignment's override are always instructor-only writes, even when the
  effective policy is `all_staff`; TAs can read both values (ADR 0133).
- **Manage submission eligibility** — exclude/include submissions (graded-zero, missing,
  and excluded remain distinct).

### Review and export (all assignment types)
- **Approve the review** — the persisted instructor approval bound to a grading revision.
- **Export grades to the LMS when restricted** — start exports, re-export after
  changes, retry and reconcile uncertain outcomes. This is instructor-only only when
  the course grade-export policy is `instructors_only`; under the default `all_staff`
  policy TAs share these mutations. Applies to exams, code projects, PDF assignments,
  and quizzes alike (ADR 0136). Review approval remains uniformly instructor-only.

### LMS connections and sync
- **Own and manage LMS connections** — a connection belongs to one instructor-owner;
  connecting, reconnecting, designating, and connection-level syncing require the
  instructor. (Either role may download cached submission files.)
- **Manage observer access** — add manual observers, edit the selected students on
  manual and active provider-backed grants, and revoke manual grants. Observer
  management is always instructor-only, including when learner-roster updates are
  delegated to TAs. Provider-backed grants start with no students selected; roster
  synchronization owns their active/inactive lifecycle but never overwrites the
  instructor-selected targets (ADRs 0137, 0143).
- **Manually trigger course syncs** — the generic job-creation endpoint
  (`POST /api/v1/courses/{id}/jobs/`, "Only course instructors can manage jobs") backs
  the UI's on-request refresh actions on the course overview page: syncing
  course/assignment metadata and re-pulling the roster from the LMS. Any course
  instructor may use it (not just the connection owner); TAs cannot start these syncs
  and only see the status of jobs someone else started. (Domain-specific background
  work — exports, grouping runs, regrades — is triggered through those domains' own
  endpoints with their own permission rules, not through this endpoint.)

### Miscellaneous
- **Manage extensions when restricted** — for PDF assignments, code projects, and
  quizzes. Instructor-only by default; TAs share create/edit/delete when the course
  extension-management policy is `all_staff` (ADR 0136).
- **Manage PDF-assignment templates** (M9 fixed-template chain) — the M7 TA broadening
  explicitly does not extend to template management (ADR 0119).

### Regrade-request resolution (asymmetric)
- Instructors resolve **any** regrade request. A TA may resolve **only items they
  personally last saved or graded** (`GradingResultEntry` latest actor for exam questions,
  `ManualScore.last_grader` for code criteria). The same rule applies across exams,
  projects, and quizzes. Automated test disputes may be re-run by any course staff.

## What TAs *can* do (shared staff capabilities)
- Grade confirmed submissions; view PDFs, review totals/statistics, and export previews.
- **Author outlines/rubrics when the policy allows** — when the assignment's effective
  grading-setup editing policy is `all_staff` (course default `all_staff` with no
  assignment override, or an explicit assignment override), TAs share outline editing,
  rubric editing/copying, and grading-setup publication for that assignment (ADR 0133).
  TAs can never change the policy itself.
- **Create and manage the exam operational lifecycle** — create an uploaded-scan exam
  for an existing LMS assignment by uploading the initial blank template, edit the
  assignment-level regrade-request window, and delete an unused exam configuration when
  no scan batches or real submission work exist (ADR 0132). Later template-structure
  management and post-grading identity correction remain instructor-only.
- **Operate exam scan ingestion and packet matching** — upload/list scan batches; delete
  batches when the service invariants permit it; inspect and reorder batch/packet pages;
  detect or set batch versions; run OCR; view packet evidence and verification state;
  confirm, unconfirm, override, and bulk-confirm packet matches; and read the
  template/version metadata needed by the scan UI (ADR 0129). OCR remains advisory and
  never confirms identity by itself.
- **Download the review and gradebook-import CSVs** — both are read-only,
  member-readable artifacts. The gradebook-import file feeds the Canvas gradebook
  importer, but downloading it grants no LMS write permission and does not authorize
  CornMark LMS export actions.
- **Decide student join requests** — list, approve (explicitly linked to a student
  roster enrollment, never inferred from claimed identity; ADR 0038/0045/0110),
  reject, or revoke learner access through course invites (ADR 0128). This is
  student-only roster administration: TAs still cannot add/remove/change instructor
  or TA memberships and cannot manage the invite code or approval mode.
- **Release grades/feedback course-wide** — shared under the default `all_staff`
  grade-release policy; restricted to instructors only when the course chooses
  `instructors_only` (ADR 0136).
- Create and configure PDF assignments, code projects, and quizzes; author
  tests/criteria; publish projects/quizzes (the M5/M7/M8 broadening, ADR 0073).
- **Duplicate assessment configuration** for uploaded-scan exams, direct-upload
  PDF assignments, quizzes, and code projects into any course where they are staff.
  The source assessment must come from a course where the requester is an
  instructor; TA-only source courses are forbidden, non-membership remains hidden,
  and the duplication action is disabled for users with no instructor role in any
  course (ADR 0135). Copying produces inactive/draft configuration only — never
  submissions, attempts, grades, scan/match state, review/export state, or history.
- Start, cancel, retry, and view answer-grouping analysis runs; edit groups and use
  group grading. This lifecycle sharing is feature-specific (ADR 0127); generic course
  job creation/cancellation remains instructor-only. TAs can also annotate code
  attempts and resolve automated-test disputes by re-running under the current
  published version.
- **Update the learner roster when delegated** — manual student rows, learner
  enrollment edit/delete, and roster-review acknowledgment are shared under the
  default `all_staff` roster policy. Staff membership, provider-staff rows, manual
  staff additions, and invitations remain instructor-only regardless of policy
  (ADR 0136).
- Read-only access to roster, jobs, and export batch history.

## Notes
- TA authority is now partly data-dependent. Grading-setup authoring follows ADR 0133;
  grade release, LMS export mutations, extension management, and learner-roster writes
  follow the ADR 0136 course policies. Later exam-template structure management,
  post-grading identity correction, eligibility overrides, invite management,
  staff-membership management, review approval, and staff-action policy writes remain
  instructor-only. Student join-request decisions are deliberately shared under ADR 0128,
  operational exam scan ingestion/matching under ADR 0129, initial exam
  creation/settings/unused deletion under ADR 0132, and duplication uses shared
  target-staff/instructor-source scoping under ADR 0135.
- Enforcement sites: `backend/apps/courses/api.py` (`_require_instructor` for
  instructor-only staff administration, `_course_and_student_join_manager` for the
  shared student join-request boundary),
  `backend/apps/exams/api.py` (`_course_assignment_instructor` for instructor-only
  later exam structure/identity correction, `_course_assignment_staff` for shared
  initial creation, deletion, scan ingestion, matching, and duplication target access),
  with explicit instructor-source checks in the four duplication views,
  `backend/apps/assignments/api.py` (outline/rubric/publish, gated by the effective
  grading-setup editing policy per ADR 0133; assignment regrade-window updates are
  shared with TAs; the policy override endpoint itself is instructor-only),
  `backend/apps/grading/api.py` (`_instructor_only` — eligibility and review approval),
  `backend/apps/courses/permissions.py` plus release/export/extension/roster API
  call sites for ADR 0136 policy enforcement,
  `backend/apps/jobs/api.py` (generic job creation/cancellation),
  `backend/apps/lms/` (connection ownership), and the per-domain `extensions_api.py` /
  `templates_api.py` modules. `backend/apps/grouping/api.py` enforces the shared
  instructor/TA answer-grouping role boundary rather than instructor-only lifecycle
  control.
