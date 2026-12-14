# ADR 0115: PDF-assignment grade release and learner regrade requests

- Status: Accepted.
- Source: PLAN.md M7 direct-upload PDF assignments (§"Direct-upload PDF
  assignments") and Phase 19 regrade requests; user-directed scope in this
  session (full exam parity for learner grade visibility, group members may
  file, separate pdfassignments models).
- Affected phases: M7 PDF assignments (Phases 20–24 surfaces), Phase 19
  regrade-request parity, learner grade visibility.
- Supersedes: None (amends the PLAN.md §M7 "learner grade visibility is
  deferred" rule recorded under ADR 0073).
- Superseded by: None. Region framing is narrowed by [ADR 0121](0121-learner-answer-crops-for-fixed-length-pdfs.md) for fixed-length assignments.

## Context and problem

M7 direct-upload PDF assignments reuse the exam outline/rubric/grading/
review/export pipeline but deliberately deferred every learner-facing
grade surface: PLAN.md stated "no grade release, regrade requests, or
feedback surface is added for PDF assignments." Learners could submit,
resubmit, and manage groups, but never saw a grade.

Learner regrade requests are meaningless without a released grade to
dispute, so adding them requires lifting part of that deferral. The exam
domain already implements the target behavior (ADR 0070 release, ADR 0071
requests); code projects and quizzes have their own parallel request
pipelines.

PDF assignments also differ from exams in two ways that shape the design:
submissions are `student_upload` versions with no acknowledgment step and
no per-version applicable-question subset, and group submissions share one
`lms.Submission` whose subject is a `submission_group` (null enrollment) —
`ExamRegradeRequest.enrollment` cannot represent that.

## Options considered

- **Reuse `ExamRegradeRequest`/`ExamGradeRelease`** keyed to
  `lms.Assignment`, generalizing `enrollment` to nullable plus a
  `submission_group` FK. Rejected by user direction: it would change the
  shipped exam tables' semantics for every existing row and blur the
  exam/PDF domain boundary that ADR 0073 established; code projects and
  quizzes already keep per-domain request models.
- **Requests only, no release** (learners dispute blind). Rejected:
  contradicts the exam rule that requests target *released* items and
  leaves learners unable to see what they dispute.
- **Scores-only visibility** (no rubric items/comments). Rejected by user
  direction in favor of full exam parity.
- **Separate pdfassignments models** mirroring the exam request shape.
  Selected.

## Decision

PDF assignments gain the exam-parity learner grade surface:

- `PdfAssignmentGradeRelease` (one per `PdfAssignment`) is the
  course-wide, permanent-open release, created by any course member
  (instructor or TA) through the existing shared
  `assignments/<id>/grading/release/` endpoint, which now dispatches on
  assignment kind. The release document gains `pdf_id` so staff surfaces
  can route to the PDF request queue.
- `PdfAssignmentRegradeRequest` + `PdfAssignmentRegradeRequestEvent`
  mirror `ExamRegradeRequest`: one leaf-question dispute per request,
  pinned filing version, `previous` re-dispute chain, at most one pending
  request per (submission, question), append-only events, upheld /
  adjusted / denied resolution. `enrollment` records the *filing* learner
  (non-null — filers are approved learners); the `submission` FK carries
  the graded subject, individual or group.
- Filing requires the course-wide release, a submitted submission, an
  active (newest non-superseded) version, a leaf question of the
  assignment, no excused version, and an existing `GradingResult` — the
  same "there is a grade to dispute" rule as exams. All outline leaves are
  applicable (student-upload versions carry no exam packet).
- Resolution re-saves through the shared transactional
  `GradingResult` path (`create_result`/`update_result`), so CAS,
  audit entries, `grading_revision` invalidation, and post-export
  `needs_reexport` marking behave exactly as for exams. TAs resolve only
  items whose current result they last saved; instructors resolve any.
- Group submissions: any current group member with an approved login may
  file (their `enrollment` is recorded as filer); the request and its
  resolution apply to the shared attempt, and resolution notifications
  fan out to all current group members plus the filer — ADR 0064/project
  parity. The one-pending-per-(submission, question) constraint is
  subject-scoped, so members share a single dispute queue per item.
- Learner surfaces: `GET .../assignments/<id>/grades/` returns the
  released per-question document (scores, selected rubric items,
  adjustments, comments, full request history, total/all-graded) and 404s
  until release; `POST .../regrade-requests/` files a dispute. Learner
  assignment documents gain `grade_released` so coursework grouping can
  place released PDF work under "Grades released".
- Staff surfaces: `.../assignments/<id>/regrade-requests/` list,
  detail, and resolve endpoints mirror the exam queue; the shared Review
  page renders the PDF panel when the release document reports `pdf_id`.
- Notifications reuse the existing preference kinds: instructors + last
  grader on filing, all group members + filer on resolution, course
  staff + submitted learners on release.

## Rationale

Mirroring the exam pipeline keeps every invariant PLAN.md §3 requires —
released-item targeting, one-open-request race guard, CAS-checked
adjustments, audit events, review/export invalidation — without new
grading machinery. Separate models keep the M7 domain boundary clean and
avoid migrating shipped exam rows. Reusing the shared release endpoint
and grading/review routes means the staff UI changes are confined to
which request queue renders.

## Consequences and tradeoffs

- PLAN.md's M7 learner-visibility deferral is narrowed: grades, rubric
  selections, comments, and regrade requests are now in scope for PDF
  assignments. File download/ink variants and exam-style PDF region
  framing initially remained exam-only; [ADR 0121](0121-learner-answer-crops-for-fixed-length-pdfs.md)
  later adds fixed-length answer-region crops while variable-length work
  continues to use the submission's own file endpoints instead.
- The grading-workspace `regrade_request` deep-link banner remains
  exam-only; PDF requests resolve from the Review-page queue (the
  workspace link still opens the correct attempt/question).
- Group disputes are subject-scoped: a second member cannot file a
  competing pending request on the same question until the first
  resolves, matching the exam one-open rule.
- `ExamGradeRelease`-equivalent state now exists per domain; the shared
  release endpoint dispatches internally, so API consumers see one
  contract.
- New tables require a migration; no data backfill (feature is new).
- Affected docs: PLAN.md M7/Phase-19 lines, this ADR index,
  `docs/PROGRESS.md`, learner/staff help articles.

## Amendment: assignment terminology normalization (2026-12-13)

The learner PDF-assignment contract and browser namespace were later normalized from `pdf-assignments` to `assignments` as terminology cleanup. The resource semantics, authorization, grade-release behavior, and profile-id keying described in this ADR are unchanged; endpoint examples in this document use the current `assignments` spelling. Staff administration endpoints remain under the PDF-assignment profile namespace.
