# ADR 0133: Course and assignment grading-setup editing policy

- Status: Accepted.
- Source: User decision on 2026-12-21 — courses need a setting for who may create/update outlines and rubrics ("all staff" or "instructors only"), with per-assignment settings that inherit the course-wide default and can override it; only instructors may change either setting, while TAs may view them.
- Affected phases: Phase 4/5 outline and rubric authoring, course settings, assignment settings; no grading action, review-approval, LMS-export, membership, template-structure, or operational-settings permission is changed.
- Supersedes: None.
- Superseded by: None.
- Amends: [ADR 0132](0132-ta-exam-creation-settings-and-deletion.md) by making outline/rubric authoring and grading-setup publication permission-configurable instead of uniformly instructor-only.

## Context and problem

Outline and rubric authoring for exams and PDF assignments was uniformly instructor-only. Courses that want TAs to build or maintain grading setup had no way to allow it, and courses differ in how much authoring authority they delegate. The policy needed a course-wide default with a per-assignment override, matching the existing regrade-window inheritance pattern, without weakening unrelated instructor-only boundaries.

## Options considered

- **Keep outline/rubric authoring uniformly instructor-only** — rejected for this product policy because it prevents courses from delegating grading-setup authoring to TAs even where that is the desired workflow.
- **Course-wide default plus nullable per-assignment override, instructor-only writes** — chosen. A null assignment value inherits the course default live, mirroring the regrade-window pattern (ADR 0027); instructors alone can change either setting.
- **Apply the policy to quiz question authoring and code-project tests/criteria as well** — rejected. Those workflows deliberately grant staff-wide authoring by design (the M5 broadening, ADR 0076, and the project boundary, ADR 0055). Because the restrictive course value must be the safe default, applying the policy there would strip existing TA rights by default — a regression — and would conflate distinct permission boundaries.

## Decision

Courses carry `grading_setup_edit_policy` with values `instructors_only` (the default, preserving prior behavior) and `all_staff`. The course settings API exposes the field: any course member can read it; only instructors can change it.

Assignments carry a nullable `grading_setup_edit_policy` override. Null inherits the course default live — later course changes flow through to non-overridden assignments. A dedicated assignment-scoped endpoint (`GET/PATCH .../assignments/<id>/grading-setup-edit-policy/`) returns the override, the course default, the effective value, and whether the caller may author grading setup. GET is member-readable; PATCH is instructor-only regardless of the effective policy.

The effective policy gates outline/rubric authoring and grading-setup publication on the shared exam/PDF outline endpoints: question create/edit/delete/reorder, rubric configuration and entries, rubric copy, and outline publish/unpublish. Instructors always may; TAs may only when the effective policy is `all_staff`.

Unrelated permissions are unchanged: exam template structure, exam/PDF duplication, submission eligibility, operational settings (including regrade windows per ADR 0132), grading actions, review approval, LMS export, staff administration, and quiz/code-project authoring all keep their existing rules.

## Rationale

Defaulting to `instructors_only` preserves the historical behavior exactly, so the feature is strictly opt-in loosening. The nullable-override inheritance pattern is already established for regrade windows and is familiar to staff through analogous UI. Restricting policy writes to instructors even when the policy is `all_staff` prevents privilege escalation: a TA who gains authoring rights cannot use them to widen or narrow the authoring boundary itself.

## Consequences and tradeoffs

- Authoring permission is now data-dependent, so clients cannot infer it from the course role alone. The policy endpoint's `can_edit_grading_setup` flag is the authoritative client input; the outline page and settings pages consume it.
- The policy is per-assignment but the authoring endpoints are shared between exams and PDF assignments, so one override covers both workflows for the same LMS assignment.
- Course settings writes remain instructor-only, so the course-wide default cannot be changed by TAs even when set to `all_staff`.
- Affected documentation, authorization tests, API artifacts, and the staff-permissions reference must distinguish policy-gated authoring from the unchanged instructor-only boundaries.
