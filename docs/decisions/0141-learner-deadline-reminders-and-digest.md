# ADR 0141: Opt-in learner deadline reminders and digests

- Status: Accepted.
- Source: User-approved UX remediation for learner-UX review issue 12 (remaining scope: opt-in deadline reminders or a daily/weekly digest); builds on [ADR 0095](0095-email-notifications.md) and the durable outbox in [ADR 0140](0140-learner-decision-and-submission-email-outbox.md).
- Affected phases: Cross-cutting learner coursework workflows (quizzes, code projects, PDF assignments).
- Supersedes: None.
- Superseded by: None.

## Context and problem

The learner notification preferences cover events (work opening, grades released, regrade resolution, join decisions, submission receipts) but nothing helps a learner anticipate a deadline for work they have not completed. The UX review recommends this strictly as an *opt-in* feature with course/assessment links, plain-language accessible copy, and no grades or sensitive data in email. Three properties make this different from the existing event mail:

1. Deadlines are per-learner: staff extensions (quiz `QuizExtension`, project/PDF submission-scope extensions) move the effective deadline later for individual learners or groups, and quizzes/PDF assignments can inherit LMS-cached due dates.
2. Reminders and digests are *scheduled*, not event-driven: nothing in the domain fires when a deadline approaches, so a periodic scan must find them, must never double-mail across overlapping scans, and must tolerate the deadline or enrollment changing between queueing and delivery.
3. Quiet hours were explicitly left out of scope; timing copy stays simple.

## Options considered

- **Event-driven reminders (queue at publish/edit time):** precise but fragile — every deadline-affecting mutation (extensions, sync prompts, LMS metadata) would have to maintain future intents, and cancellation of stale intents is exactly the failure mode the outbox cannot express.
- **Periodic scan with static pre-rendered email bodies:** simple, but a deadline moved between scan and delivery would misstate the deadline in the email.
- **Periodic scan plus worker-side eligibility re-check (chosen):** the scan queues durable outbox intents carrying a structured `context` (item/enrollment IDs and the exact effective deadline); the delivery worker re-verifies enrollment, preference, and deadline currency immediately before sending, suppressing the intent when it no longer holds.
- **Reminder lead time:** a single fixed lead of 24 hours was chosen over configurable per-learner or multi-lead reminders — the review asks for a consideration-level feature, and one lead time keeps copy and expectations simple. This is a product default open to later revision, not an architectural constraint.
- **Completion rule:** reminders/digests target work the learner's submission scope has not submitted *at all*. For quizzes this is forced (submission is terminal). For code projects and PDF assignments resubmission is meaningful, but the feature's purpose is preventing missed work; re-reminding learners who already engaged was judged noise. Documented as a tradeoff below.

## Decision

Add two opt-in learner preferences: `learner_deadline_reminder` (boolean, default off — the first off-by-default kind, so preference resolution now consults per-kind defaults) and `learner_digest_frequency` (`off`/`daily`/`weekly`, default off; weekly sends on Monday).

A Celery beat sweep (every 15 minutes, well inside the 24-hour lead) scans published quizzes, code projects, and PDF assignments for learner-effective deadlines entering the window `now < due <= now + 24h`. Per-learner deadlines resolve through the same extension helpers the submission path uses; group-scoped extensions and group submissions apply to every current group member. Items are skipped when not yet open, past due, grade-released (submissions are frozen), or already submitted by the learner's scope. The dedupe key embeds the exact effective deadline (`deadline-reminder:<kind>:<item>:<user>:<due-iso>`), so overlapping scans never double-mail, and a staff extension that moves the deadline produces a fresh key — one new reminder against the new deadline.

A second beat task (hourly) queues digests at the first run at or after 13:00 UTC — weekly digests only on Monday — so a paused worker still delivers same-day rather than skipping. The digest lists actionable unsubmitted work with deadlines in the next 7 days across all of the learner's active approved courses, grouped by course with links; not-yet-open items are included with their open date. Learners with nothing actionable receive nothing. Dedupe keys are per period (`digest:<frequency>:<user>:<date-or-ISO-week>`).

Both kinds reuse the `NotificationOutbox`: ID-only broker messages, processing lease, bounded retries, sweep recovery. The outbox gains a nullable structured `context` column and a terminal `suppressed_at` marker; the delivery worker re-checks scheduled kinds before sending (enrollment still active and approved, preference unchanged, deadline unchanged and still upcoming). A moved or passed deadline suppresses the stale copy — the scan re-queues the correct one under its own key.

Emails are plaintext, name the course and item, state the deadline in the course's configured time zone, link the learner route, and contain no grades or work content.

## Rationale

The scan-and-recheck split keeps rendering simple while guaranteeing the two facts that matter at send time — the learner can still act, and the deadline stated in the email is still their deadline. Reusing the outbox keeps one delivery/recovery mechanism for all durable mail. Computing everything in UTC and formatting in the course time zone matches how the rest of the product treats deadlines as instants. Opt-in defaults implement the review's requirement exactly.

## Consequences and tradeoffs

- The 24-hour lead means deadlines that become actionable *inside* the window (e.g. an extension granted 12 hours before due, or a quiz that opens 6 hours before due) still remind — but only once the scan first observes them inside the window; deadlines that open after the lead window never fully applies may produce reminders with little notice. Accepted: the digest covers the longer horizon.
- Learners who submit early receive no further reminders for that item even though resubmission could improve their score (projects/PDF assignments). Accepted scope judgment; the item disappears from their digest too.
- Scan cost is bounded by the deadline-window queries; group/extension resolution is per-course bulk. No per-request work is added.
- Digest content is rendered at queue time and not re-rendered at delivery; the worker re-check verifies only continued eligibility, so a deadline that moves within the delivery lag (seconds to minutes) can stale a digest line. Accepted: digests are periodic summaries, and the next digest corrects it; individual reminders — the time-critical kind — do re-verify the exact deadline.
- `suppressed_at` is a new terminal outbox state: suppression is never retried and rows purge on the same 90-day retention. Event-driven kinds are unaffected (no re-check, no context).
- The 13:00 UTC send hour is a fixed product default chosen for morning delivery in the deployments' primary time zones; per-learner send-time preferences and quiet hours are deliberately out of scope.
- A learner-visible preferences UI addition (checkbox plus radio group) follows the existing accessible settings patterns; in-app surfaces never depend on email.
