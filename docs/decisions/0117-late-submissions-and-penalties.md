# ADR 0117: Late submissions and late-submission penalties

- Status: Accepted.
- Source: User feature request (2026-12-05); PLAN.md §3 learner-submission sections for code projects, PDF assignments, and quizzes.
- Affected phases: Post-Phase 29 enhancement across the M5/M7/M8 learner-submission surfaces; touches Phase 9/17/29 export paths.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Learner-submitted work (code-project attempts, PDF-assignment uploads, quiz attempts) is currently rejected the instant the effective due time passes. Instructors need a bounded late window plus an optional score penalty, applied consistently across all three surfaces, while preserving the earned score separately from the adjusted score that review approval and LMS export carry.

## Options considered

- **Per-profile structured models** (one policy table per assignment type) vs a **validated JSON policy** on each profile. Three near-identical policy shapes made separate tables pure duplication; the custom penalty configuration is inherently variable-length (threshold lists), which fits a validated JSON document — the same pattern as `TemplateRevision.settings` and quiz `expected` payloads. Chosen: JSON.
- **Persisted penalty amounts** on each graded record vs **derived penalty** computed wherever totals are produced. Persisting would freeze the policy at grade time but require recompute hooks on every policy/grading/extension change; deriving keeps one authoritative calculation and lets the existing `needs_reexport` divergence checks flag already-exported items when policy or scores change. Chosen: derived — the earned score and the submission's `submitted_at` are the stored facts; `earned`, `late_penalty`, and `adjusted` are computed together.
- **Penalty per attempt** vs **per learner final score**. User decision: per learner final score — the counting submission's lateness determines the penalty (the active PDF version, the single quiz attempt, the selected code-project attempt).

## Decision

Each of `Quiz`, `PdfAssignment`, and `CodeProject` gains three fields: `allow_late_submissions` (bool), `late_cutoff_at` (nullable datetime), and `late_penalty` (validated JSON config, empty/`none` = no penalty). `apps/penalties/services.py` owns validation, the acceptance-window rule, and the Decimal penalty calculation shared by all three apps.

- Late submissions require an effective due date (profile override or LMS cache). `late_cutoff_at`, when set, must be later than the effective due and later than now; blank means no cutoff. Acceptance rule: a submission is accepted while `now <= effective_due`, or — when late submissions are enabled — while `now <= late_cutoff_at` (or unbounded when the cutoff is blank). Per-scope due-date extensions (ADR 0069/0114) resolve first, so work received by an extended due is on time and penalty timing is measured from the extended due.
- Penalty presets: `none`, `lenient` (5% per 24h, max 25%), `standard` (10% per 24h, max 50%), `strict` (10% per 24h, max 100%), `flat` (10% one-time), and `custom`. Presets are stored as canonical config, not special cases. Custom supports kinds `one_time`, `increasing` (amount per `interval_hours`, counting begun intervals), and `thresholds` (step deduction at instructor-defined `after_hours` marks — the latest passed threshold's amount applies, thresholds do not stack); amounts are percent or fixed points, percentages apply to earned or possible points per `percent_base` (default `earned`), an optional `max_penalty` caps the total (blank = unlimited), and `grace_minutes` delays the start of penalty accrual. All penalty timing is measured from effective due + grace.
- The penalty is a pure function of (policy, `submitted_at`, effective due, earned, possible): `adjusted = max(0, earned - penalty)`, Decimal half-up to 2 places. It is computed at total-production time — never stored — so grading, policy, and extension changes stay consistent, and export `needs_reexport` checks flag divergent already-accepted writes.
- Surfacing: quiz `grade_totals`, the PDF-assignment `review_dataset` student rows (shared exam/PDF pipeline — exams have no late policy and are unaffected), project selection/result documents, learner grade documents, and export `intended_total` all carry `earned`/`late_penalty`/`adjusted` (or equivalent) so the original earned score is preserved separately from the adjusted score students see and the LMS receives.

## Rationale

One shared calculator guarantees the "consistent across all assignment types" requirement; derived penalties avoid a second source of truth and reuse existing revision/`needs_reexport` machinery for post-export drift. JSON config keeps the variable custom schema in one validated place instead of three divergent table sets.

## Consequences and tradeoffs

- Policy edits change computed totals without bumping grading revisions; approval snapshots bind the computed (adjusted) totals at approval time, and post-approval drift surfaces through `needs_reexport`/re-approval flows already in place.
- Untimed quiz attempts frozen past the cutoff remain `in_progress` (existing freeze semantics); only submitted attempts carry a `submitted_at` and can be penalized.
- Grouped PDF submissions and grouped project attempts resolve the penalty through the same submission scope (group extension/due) as intake.
- Help text and API docs must explain percent base, grace, and threshold semantics; defaults favor the simple presets.
