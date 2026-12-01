# ADR 0095: Email notification system

- Status: Accepted (implementation in progress).
- Source: User request — add an email notification system covering
  staff and learner events, with per-user toggles in settings.
- Affected phases: Cross-cutting; amends the Phase 19 "no notification
  system" bullet in PLAN.md.
- Supersedes: None.
- Superseded by: None.

## Context and problem

PLAN.md Phase 19 previously recorded "No notification system":
learners see regrade-request status on their grade views on next load,
and staff work from in-app queues. The product owner now wants email
notifications for six event kinds, each individually toggleable per
user (default on):

- Staff: student course-access requests (manual-approval join requests
  only), newly filed regrade requests, and grade releases.
- Learners: an assignment/quiz/project reaching its open time, grades
  released on submitted work, and regrade requests being resolved.

Audience refinements from the requester: join requests go to course
instructors only (TAs cannot decide them); regrade requests go to
instructors plus the staff member who last graded the disputed item
(project test disputes have no human grader, so any course staff may
resolve them and the full staff roster is notified); grade releases
go to all course staff.

## Options considered

- **In-app notification center vs. email.** The request specifies
  email; in-app surfaces already exist for every event, so email is
  purely additive and no inbox model is required.
- **Synchronous `send_mail` vs. a Celery task.** A dedicated task per
  email adds broker/queue coupling for a low-volume, latency-tolerant
  channel; delivery is deferred to `transaction.on_commit` instead and
  failures are logged without failing the request.
- **Notification outbox table vs. send-on-commit.** Only the
  open-window sweep needs at-most-once semantics (it re-scans an
  overlapping lookback window); a small `NotificationDelivery`
  dedupe-key ledger covers that without a general outbox.
- **Preference storage.** Six `BooleanField`s on a
  `NotificationPreference` row per user (absent row = all enabled)
  beats a JSON blob for schema clarity and matches the codebase's
  explicit-model style.
- **Audience-scoped settings UI vs. showing all six toggles.** The
  preferences response carries an `audiences` block (`staff`/`learner`)
  computed at role granularity — staff = instructor/TA `CourseMember`
  in ≥1 course (join-request mail is instructor-only, so a TA-only
  user still sees that staff toggle), learner = approved join backed
  by an ACTIVE enrollment — and the settings section
  renders only the groups the caller can actually receive. A
  dual-role user sees both; `is_learner` on `/auth/me/` stays
  exclusive and is untouched.

## Decision

- New `apps.notifications` Django app: `NotificationPreference`
  (one-to-one `User`, six toggles), `NotificationDelivery`
  (unique `dedupe_key` claim rows), a service layer that resolves
  recipients and sends via `transaction.on_commit` +
  `django.core.mail.send_mail`, a `GET`/`PATCH`
  `/api/v1/notifications/preferences/` endpoint whose response also
  carries the caller's `audiences` flags, and a Celery beat
  task `notifications.sweep_open_windows` (60s) that emails course
  learners when a published quiz, PDF assignment, or published code
  project's open time crosses into a 15-minute lookback window. The
  effective open mirrors each model's own gate: quizzes and PDF
  assignments resolve `open_at` else LMS `unlock_at`
  (`effective_window()`); code projects gate submissions on `open_at`
  alone, so the sweep does not apply the `unlock_at` fallback there.
- Wiring lives at the domain service layer: `request_join` (pending
  only — auto-approved links send nothing), `release_exam_grades`,
  `release_quiz`, `release_project`, the three `file_*_regrade_request`
  functions, and the three resolve paths (including the
  `test_rerun` worker settle for project test disputes).
- Regrade-file recipients are course instructors plus the item’s last
  grader (`GradingResultEntry`/`QuizGradeEntry` latest actor,
  `ManualScore.last_grader`); project test disputes have no human
  grader, so the full course staff roster is notified for those.
- Email transport is env-configured Django mail settings
  (`DJANGO_EMAIL_*`); debug defaults to the console backend, production
  defaults to SMTP.

## Rationale

Sending inside `on_commit` keeps dedupe claims and domain writes
atomic, guarantees no email for rolled-back actions, and avoids
broker dependency for a handful of events per course action. The
dedupe ledger makes the periodic sweep idempotent across restarts and
overlapping windows without tracking per-user "already notified"
state on domain objects.

## Consequences and tradeoffs

- Email content is plain text with course/item names only — no
  student names, IDs, or roster detail beyond what the recipient's own
  role already exposes (instructors see the registrant's claimed
  email/name on the pending queue).
- Delivery is best-effort: SMTP failures are logged and the dedupe
  claim released; a failed send is never retried automatically for
  one-shot events, and sweep misses beyond the lookback window are not
  recovered. PLAN.md keeps in-app state as the authoritative record.
- `transaction.on_commit` sends synchronously after commit in the
  request/worker path; `EMAIL_TIMEOUT` (default 10s, env-tunable) bounds
  each SMTP attempt and failures cannot break the triggering action.
- The sweep notifies *all* approved learners in a course when an item
  opens, including learners who may never attempt it; preference
  toggles bound the volume.
- Open-time detection depends on the LMS-cached `unlock_at` for
  inherited windows; provider changes are picked up on the next sync,
  matching existing effective-window semantics.
- A new `notifications` migration and six preference fields are the
  only schema additions; no changes to grading/release invariants.
