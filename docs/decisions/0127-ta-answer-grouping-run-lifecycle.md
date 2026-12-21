# ADR 0127: TA answer-grouping run lifecycle control

- Status: Accepted.
- Source: User decision on 2026-12-13 — because TAs can start an answer-grouping analysis, they should also be able to cancel or retry one.
- Affected phases: Phases 11–13 similar-answer grouping authorization and run lifecycle; no LMS export, setup, membership, or ingestion/matching permission is widened.
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0135](0135-course-staff-action-policies.md) — LMS export mutations now follow the course grade-export policy; this answer-grouping lifecycle decision does not itself govern export.

## Context and problem

Answer grouping already treats instructors and course TAs as the analysis/review audience: both roles may start analyses, view runs and evidence, and edit groups. The run lifecycle endpoints nevertheless split control narrowly: TAs could start a run but received 403 when cancelling or retrying one. That asymmetry made the shared workflow hard to operate — a TA who started an expensive or no-longer-needed analysis could not stop it, and a TA reviewing a failed/cancelled analysis could not queue its replacement.

The implementation-specific restriction was not a meaningful data-access boundary. Cancel and retry operate on the same course-scoped run records that TAs can already read, and retrying creates a replacement analysis rather than changing setup, membership, grading authority, or LMS export behavior.

## Options considered

- **Keep cancel/retry instructor-only** — rejected for this product policy because it leaves TAs able to create work they cannot stop or recover, despite otherwise sharing the answer-grouping workflow.
- **Allow instructors and course TAs to cancel and retry answer-grouping runs** — chosen. This makes lifecycle control match the roles already authorized to start and review analyses.
- **Broaden the generic course job create/cancel endpoints** — rejected. Those endpoints remain instructor-only; this decision is limited to the answer-grouping run lifecycle API.

No additional implementation was evaluated; the user decision directly selected the permission boundary above.

## Decision

Course instructors and TAs may cancel queued/running answer-grouping analyses and retry failed/cancelled analyses as new runs for courses where they are members. Unrelated users remain unauthorized and receive the existing hidden-course response.

The existing state rules are unchanged: only non-terminal runs can be cancelled, only failed/cancelled runs can be retried, cancellation remains cooperative, and retry creates a new pinned run without mutating the prior run. Generic job creation/cancellation, exam setup and ingestion/matching, membership management, review approval, and LMS grade export remain instructor-only where already specified.

## Rationale

Starting, cancelling, and retrying are three parts of operating the same analysis. Since TAs are trusted to start analyses and edit their resulting groups, preventing only cancellation/retry creates operational friction without protecting additional data. Keeping the broad generic job API instructor-only preserves the narrower job-management boundary while allowing the feature-specific lifecycle needed for the shared grouping workflow.

## Consequences and tradeoffs

- A TA can cancel a queued/running analysis started by another staff member in the same course. This is intentional shared-staff operation; cancellation is visible through run/job state and remains cooperative rather than destructive.
- A TA-triggered retry creates a new pinned run with that TA as requester; prior runs and reviewed manual grouping remain preserved.
- Regression tests must cover TA cancel/retry success, terminal-state conflicts, and outsider rejection. UI tests must show the controls for TAs in the appropriate run states.
- Documentation must distinguish this feature-specific lifecycle permission from generic course job management, which remains instructor-only.
