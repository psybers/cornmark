# ADR 0116: Regrade-request time windows

- Status: Accepted.
- Source: User-directed product scope — learners may only file regrade requests within a configurable window after grade release; each course has a default window (14 days) overridable per assessment. Amends ADR 0071's rejected "time-boxed request window" option.
- Affected phases: Phase 19 (regrade requests); applies to uploaded-scan/PDF exams (ADR 0070/0071), direct-upload PDF assignments (ADR 0115), quizzes (ADR 0085), and code projects (ADR 0064/0065 release surfaces).
- Supersedes: Partially amends ADR 0071 (the open-ended-window rejection); ADR 0071's lifecycle, targeting, and resolution rules are unchanged.
- Superseded by: None.

## Context and problem

ADR 0071 deliberately left regrade requests open indefinitely after grade release, reasoning that a deadline would force false Canvas divergence. The product has since grown four released-grade surfaces (exams, PDF assignments, quizzes, code projects) and unbounded dispute windows leave staff queues open forever. The user now wants a bounded window with instructor control: a course-level default that new assessments inherit, plus per-assessment overrides.

## Options considered

- **Keep requests open indefinitely (ADR 0071 status quo)** — rejected by product decision: unbounded queues and no defined end to grade disputes.
- **Fixed global window with no configuration** — rejected: different courses/assessments need different dispute periods (e.g. short turnarounds vs. term-long projects).
- **Per-assessment window only, no course default** — rejected: repeating the same value on every assessment is error-prone; a course default gives consistent policy with selective overrides.
- **Deadline anchored to assignment due date or a fixed calendar date** — rejected: the window must count from grade *release*, which instructors control and which can be delayed well past the due date.
- **Whole days in the course/LMS timezone** — selected over timestamps or rolling 24-hour periods: instructors think in days, and "N days after release" is unambiguous when pinned to a local end-of-day.

## Decision

- `Course.regrade_request_window_days` (non-nullable, default 14) plus `Course.regrade_request_window_unlimited`. `0` days disables new learner requests; the unlimited flag removes the deadline entirely.
- Each releasable assessment (`Assignment`/exam, `PdfAssignment`, `Quiz`, `CodeProject`) carries a nullable `regrade_request_window_days` override plus `regrade_request_window_unlimited`. Null days with unlimited=false means "inherit the live course default" — changing the course default retunes every inheriting assessment.
- Resolution order: assessment `unlimited` → assessment `days` (0 = disabled) → course `unlimited` → course `days` (0 = disabled).
- The deadline is the end of the local day `days` after the release date in `Course.lms_time_zone` (UTC when unset/invalid). Enforcement and learner-facing state (`regrade_requests_enabled`, `regrade_request_deadline`) live in `apps/courses/regrade_windows.py` and are applied in all four filing paths; expired or disabled windows return 400.
- Staff configuration: course settings expose both course fields; assignment setup exposes the exam/assignment override via a dedicated `regrade-window` endpoint returning effective policy; quiz/project/PDF settings forms accept the same override pair. Learner documents expose only `regrade_requests_enabled`/`regrade_request_deadline`.

## Rationale

Counting from `released_at` matches how instructors actually think about dispute windows — grades aren't disputable before release anyway, and release timing is instructor-controlled. Whole days ending at 11:59 PM local time avoids surprising learners with hour-precision cutoffs. Live inheritance keeps the course default authoritative without copying values onto each assessment, so a course-wide policy change does not require editing every quiz. Keeping `0` distinct from "unlimited" gives instructors an explicit off switch for assessments that should never accept disputes.

## Consequences and tradeoffs

- Requests filed before the deadline remain resolvable after it closes; the window gates *filing* only, not resolution of already-pending requests.
- Post-export disputes are now bounded like pre-export ones; ADR 0072's targeted re-export still covers resolutions that change exported totals within the window.
- `released_at` edits (re-release/correction flows) reset the effective deadline because the window counts from the current release timestamp; this is accepted as the simplest consistent rule.
- Learner UIs must reflect `regrade_requests_enabled` so the dispute affordance disappears or explains the closed window rather than failing on submit.
- New migrations add the course/assessment columns; OpenAPI and generated TypeScript types updated; drift check run.
- Verification: focused pytest coverage for policy resolution, deadline math, all four filing-path rejections, override set/clear, course-settings validation, and endpoint permissions.
