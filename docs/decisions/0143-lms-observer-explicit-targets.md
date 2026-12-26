# ADR 0143: LMS observers require explicit student targets

- Status: Accepted.
- Source: User decision on 2026-12-25 — LMS observers are added as CornMark observers but by default observe nobody; course staff must edit the observer to indicate which student or students to observe.
- Affected phases: Phase 34 observer access; LMS roster synchronization, roster management, authorization, migration/recovery, and observer/help frontend copy.
- Supersedes: The provider-backed `observe_all` target semantics in [ADR 0137](0137-observer-access.md).
- Superseded by: None.

## Context and problem

ADR 0137 synchronized a provider-reported observer, parent, guardian, or mentor role into a course-wide `observe_all` grant that dynamically exposed every active learner in the course. That behavior was broader than some providers' linked-observer semantics and gave access before course staff confirmed which students the observer was responsible for.

The replacement product rule is intentionally conservative: the LMS role may provision the observer identity and sign-in path, but it must not itself disclose student coursework. A staff member must explicitly choose the observed students inside CornMark.

## Options considered

- **Keep provider course-wide observation** — rejected by the new user decision because LMS enrollment alone exposes too much student data without a CornMark-specific selection.
- **Model provider linked-observer relationships** — rejected for this change. CornMark's normalized roster contract does not carry provider-specific observer-to-student links, and the approved rule does not depend on them.
- **Provision the LMS observer with no targets and require explicit staff selection** — chosen. Synchronization still makes the operationally correct account/grant available, while visibility remains staff-controlled and auditable.
- **Delete provider grants when the LMS role disappears** — rejected. The existing lifecycle/audit model remains: sync deactivates provider-backed access without deleting history, and partial roster fetches are non-destructive.

## Decision

All observer visibility is explicit-target based. `CourseObserverGrant` no longer has an `observe_all` mode; `CourseObserverTarget` rows are the only way an observer can resolve a student target. Both manual and provider-backed grants may have zero targets, in which case the observer can sign in but sees no students.

LMS roster synchronization continues to normalize explicit observer/parent/guardian/mentor-style roles and, when the provider login ID is a valid email address, reuse or create the active passwordless login account and provider-backed grant. A newly provisioned provider grant starts with zero targets. Synchronization owns only the provider grant's identity and active/inactive lifecycle; it does not overwrite the staff-selected target list on subsequent syncs. Invalid or missing provider login IDs still provision nothing.

Course instructors manage observer target selections. Active provider-backed grants are editable through the same roster observer endpoint used for manual grants, including saving an empty list to return the observer to the no-student state. Provider-backed grants cannot be revoked through the manual revocation endpoint because their lifecycle is provider-owned; when the LMS stops reporting the role, a complete roster sync deactivates the grant. Editing an inactive provider-backed grant cannot locally reactivate it. Manual observer grants retain their existing instructor-owned add/edit/revoke behavior, including reactivation by editing. This decision does not delegate observer management to TAs.

Dropping `observe_all` is also the migration path for existing installations: provider-backed rows that previously acted course-wide lose that automatic visibility because no target rows were created for the old dynamic mode. Staff must explicitly select students before those observers can view coursework again.

## Rationale

Explicit targets are the least-privilege interpretation of an LMS observer role. They prevent broad student-data exposure merely because a provider uses coarse course-level observer enrollment semantics, while retaining the operational benefit of synchronized account provisioning and lifecycle reconciliation.

Keeping target selection staff-managed and untouched by roster sync separates two concerns: the LMS decides whether the person currently holds the observer role, and CornMark course instructors decide which students that person may observe. Preserving the provider grant row and audit history across deactivation keeps reconciliation explainable without letting local edits override the provider lifecycle.

## Consequences and tradeoffs

- Staff must perform an explicit roster action before LMS-provisioned observers become useful. This is intentional, but institutions expecting automatic parent access need operational instructions.
- If a student is added to the course later, no observer covers that student automatically; an instructor must update each relevant observer selection.
- Provider-backed target selections survive routine resynchronization. If the provider role disappears the grant becomes inactive immediately; if the same provider role later becomes active again, the staff-selected targets remain associated with that provider identity unless staff changed them.
- Empty target lists are valid and necessary, so validation that requires at least one student remains appropriate only for initial manual observer creation, not for target replacement.
- Existing installations experience a privacy-preserving behavior break: former course-wide LMS observers observe nobody until instructors assign targets.
- Verification must prove zero default visibility, explicit-target-only authorization, instructor editing/clearing of provider targets, inactive-provider edit rejection, manual/provider lifecycle independence, target preservation across sync, migration correctness, frontend editing affordances, help copy, and generated contract drift.
