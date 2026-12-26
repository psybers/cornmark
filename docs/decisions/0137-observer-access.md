# ADR 0137: Observer access to learner-facing workflows

- Status: Accepted.
- Source: User decisions on 2026-12-21 — add course-scoped observers who strictly read what a selected student can see; instructors alone manage manual observer access; an LMS observer role means observing everyone in the course; observers receive no email notifications; LMS-reported observers whose provider login ID is a valid email are backed by a new or reused active passwordless CornMark account, with reset delivery queued for newly created accounts.
- Affected phases: Phase 34 observer access; learner exam/PDF-assignment/quiz/code-project surfaces, roster management, LMS roster synchronization, authentication/account lifecycle, private file authorization.
- Supersedes: None.
- Superseded by: Provider-backed `observe_all` target semantics are superseded by [ADR 0143](0143-lms-observer-explicit-targets.md); the remaining observer access model remains accepted.

> **Amendment notice:** ADR 0143 replaces the provider-backed course-wide
> `observe_all` semantics described below. Provider-backed observers now start
> with zero explicit student targets, and instructors must select observable
> students in CornMark. The rest of this record remains the historical and
> architectural basis for observer access.

## Context and problem

Instructors need a way for people such as parents, guardians, advisors, or institutional support staff to see a student's learner-facing course experience without receiving staff authority or acting as the student. One observer may be responsible for several students, and one student may have several observers. The existing access relationships do not fit:

- `CourseMember` represents course staff authority (instructor/TA), not delegated learner visibility.
- `StudentRegistration`/`CourseJoinRequest` represents a student's own access and constrains one approved login to a roster enrollment.
- Learner-facing endpoints also contain mutations (uploads, quiz attempts/responses, group changes, code submissions, and regrade requests), so merely resolving another enrollment would create a serious integrity/confused-deputy risk.

Provider rosters can contain observer-like roles. The normalized adapter contract previously treated those roles as unmodeled `other` records, and Canvas did not request observer enrollments at all. The product decision is deliberately broader than provider-specific linked-observer mechanics: a provider-reported course observer may observe every active learner in the course. Manual observer access instead names one or more specific students.

## Options considered

- **Reuse student join requests or let observers impersonate the student's account** — rejected. It conflates the student's identity with a delegate, cannot represent multiple observers for one student, complicates audit, and makes write prevention fragile.
- **Add `observer` to `CourseMember`** — rejected. Course membership drives staff querysets and capabilities throughout the application; widening it would risk accidental staff authorization.
- **A separate course-scoped observer grant/target model plus an explicit request-time learner access context** — chosen. The relationship is many-to-many, independently revocable, and can distinguish self access from read-only delegated access.
- **Hide all student action controls for observers** — rejected as the initial presentation rule where a control is part of the learner experience. Controls may remain visible but must be disabled with read-only explanation when feasible; server enforcement is authoritative either way.
- **Treat an unlinked provider observer as observing nobody until staff selects students** — rejected by the approved product rule. Provider observer roles mean course-wide observation. This is intentionally less restrictive than provider-specific linked-observer semantics and is therefore limited to the observer role itself, never inferred from vague `other` roles.
- **Copy learner notification fan-out to observers** — rejected by the approved product rule. Observers receive no CornMark email notifications in this phase.

## Decision

CornMark adds a distinct course-scoped observer access relationship. An observer is a login user with one or more active `CourseObserverGrant` rows; each grant is either:

- **manual**, created and edited only by a course instructor, with explicit target enrollments; or
- **provider-backed**, synchronized from a normalized LMS observer role and marked `observe_all=true`, dynamically covering every active learner enrollment in the course, including learners added by later roster syncs.

Manual grants may cover one or more students. Multiple observers may cover the same student. Grants are evaluated from the database on every request, so deactivation/removal takes effect immediately. Target enrollments must belong to the grant's course and be active to be usable. Provider and manual grants can coexist; effective access is their union, and removing one source does not remove the other.

Observer accounts are ordinary login users but hold no staff authority by virtue of observation. Manual observer addition uses the instructor-initiated passwordless-account mechanics: reuse an eligible active account when the email exists, otherwise create an active passwordless account and queue reset delivery. Provider synchronization follows the same rule when the provider `login_id` is a syntactically valid email address; invalid/missing login IDs do not create access. Existing profile names and credentials are not overwritten. Observer access is orthogonal to staff and learner roles an account may hold elsewhere, while observer mode itself never inherits staff or learner write authority.

Every delegated request explicitly identifies the target enrollment with an `observed_enrollment` query parameter on learner read endpoints. Backend resolution returns a learner access context distinguishing self access from observer access. GET/HEAD observer requests may be enabled endpoint-by-endpoint only after checking their response scope; unsafe methods carrying an observer context are rejected as read-only before the domain mutation runs. Without a valid observer parameter, existing learner authorization is unchanged. Unauthorized targets, revoked grants, inactive enrollments, and cross-course targets fail closed as not found. Malformed observer parameters are validation errors.

The React observer experience uses an explicit observer route namespace with the target enrollment in the URL. If one student is available it selects that student; if several are available the observer picks one and can switch later. A persistent banner identifies the observed student and read-only mode. Learner screens are reused where practical, but action affordances are disabled or hidden with explanatory copy. The observer target is never stored as implicit server-side session state.

Observers receive no learner, staff, or other event email notifications generated because of the observed student's work. Notification preferences remain account-specific and are not proxied through observation.

## Rationale

A separate relationship preserves the security boundary between students, staff, and delegates while matching the approved product behavior. Explicit per-request target resolution avoids hidden-session confused deputies and makes revocation deterministic. Opt-in endpoint enablement is safer than globally assuming every learner endpoint is observer-safe, especially because learner routes mix reads with consequential writes. Dynamic `observe_all` matches the approved LMS-role semantics without requiring staff to maintain a target list as the roster changes. Passwordless account provisioning makes LMS observer enrollment operationally useful while preserving the existing no-password-in-roster and recoverable-reset-delivery boundaries.

## Consequences and tradeoffs

- This feature intentionally exposes exactly what the observed student may see, including in-progress work and group-shared information visible to that student. It is not a released-grades-only parent portal.
- Provider course-wide observation is broader than some LMSes' linked-observer semantics. The decision is explicit and must not be expanded to unrecognized roles.
- Provider `login_id` values are accepted as account emails only when syntactically valid email addresses. A value that is a username rather than an email cannot provision access automatically.
- Automatic account creation during roster sync can queue password-reset/onboarding email for a newly provisioned observer. This is approved behavior, but sync code must use the configured application origin and must not log email addresses or student identifiers.
- Observer read support touches every learner surface, including private file/image/page-text/crop routes. Each endpoint needs authorization regression evidence; file bytes must never rely on frontend hiding.
- Manual grants need serialized instructor-only writes and audit-ready state transitions. Provider grants need full-fetch-then-write reconciliation, independent manual/provider provenance, and no deletion on partial sync failure.
- OpenAPI/generated TypeScript artifacts, roster/help documentation, accessibility evidence, and `docs/PROGRESS.md` verification status must be updated with the implementing change.
