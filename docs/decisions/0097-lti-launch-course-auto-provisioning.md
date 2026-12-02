# ADR 0097: LTI launches auto-provision linked courses

- Status: Accepted.
- Source: User direction — LTI launches should auto-create courses like the connection-sync path does, rather than requiring deep linking for every course.
- Affected phases: LMS provider surface (post-P02), LTI launch flow.
- Supersedes: None (amends the auto-provisioning deferral in [ADR 0096](0096-lti-1-3-tool-provider.md)).
- Superseded by: None.

## Context and problem

ADR 0096 deferred course auto-provisioning: launches into an unlinked LTI context errored with "use deep-linking," and binding required either a `LtiDeepLinkingRequest` placement or a manually created `LtiCourseLink`. That made every course setup a two-system dance and left platforms without deep-linking placements unable to onboard at all.

The REST sync path already establishes the intended semantics: a provider-verified **instructor** may cause a course to be created (`sync_connection_metadata` → `_create_course`), while TA/unverified actors never create or mutate courses (PLAN.md authorization rules). LTI launch claims carry equivalent role information, so the same rule can be applied at launch time.

## Options considered

1. **Keep deep-linking/manual binding only (status quo).** Rejected by user direction; poor onboarding and impossible on platforms without deep-link placements.
2. **Auto-provision on any staff launch (instructor or TA/administrator).** Rejected — mirrors nothing in the sync path; course creation is instructor-only there, and "importing a course requires an instructor connection" is a PLAN.md rule.
3. **Auto-provision on instructor-role launches only (selected).** Matches the sync rule exactly: `roles_from_claims` already normalizes Instructor/Administrator → `instructor`; TeachingAssistant → `ta` and learner/other roles still get the existing not-linked errors.

## Decision

When a resource-link launch resolves no course — no honored `custom.cornmark_course_id`, no existing `LtiCourseLink` for `(deployment, context_id)` — and the launch role maps to `instructor`, CornMark now:

1. Reuses an existing course matching the institution-scoped dedup triple `(lms_provider="lti", lms_institution=connection.base_url, external_course_id=context_id)` when present (same dedup `_find_course` uses for REST providers), else creates one named from the context `title` (fallback `label`, then `context_id`) with `lms_connection` = the deployment's connection.
2. Creates/refreshes the `LtiCourseLink` and points the course's sync anchor at the deployment connection + context id, exactly as before.
3. Grants the launching user instructor `CourseMember` via the existing `_ensure_membership`.
4. Enqueues `lms.course_metadata` + `lms.roster_sync` jobs on **first bind** — i.e. whenever the launch creates the `LtiCourseLink` (auto-provisioned, deep-linked, or manually linked course) — so NRPS roster and AGS lineitem sync populate without a manual sync click. Enqueue failures are logged, never fail the launch.

Non-instructor launches into unlinked contexts keep the existing behavior (404 for learners/other, guidance error is removed for instructors since auto-provisioning replaces it). Deep linking and manual `LtiCourseLink` creation remain supported for binding to a specifically chosen existing course.

`Course.lms_institution` for LTI is now written as `deployment.connection.base_url` (the normalized issuer) consistently — launch previously wrote the raw `deployment.issuer`, which could diverge from the dedup key whenever the issuer had a path, port, or casing differences.

## Rationale

- Mirrors the established, PLAN.md-sanctioned sync semantics: instructor-verified actors may create courses; everyone else cannot.
- The launch `roles` claim is platform-asserted, but so is every LTI identity signal — the same trust level as the email-match account binding ADR 0096 already accepted. The custom `cornmark_course_id` claim remains non-authoritative (instructor-membership check unchanged).
- Institution-scoped dedup means two instructors launching the same platform context converge on one CornMark course, and a course already bound to a *different* context still fails cleanly via the OneToOne constraint.
- Enqueuing the standard sync jobs reuses the NRPS/AGS pipelines unchanged; `create_job` dedupes active jobs and the jobs only fire on first bind, not every launch.

## Consequences and tradeoffs

- First instructor launch into a platform course self-provisions a CornMark course named from platform-supplied context claims — untrusted display text, so the name is stored as plain data (same treatment as synced course names).
- A platform admin who can place/launch the tool with an instructor role claim can create CornMark courses — bounded by the fact that they must also control a CornMark account whose email matches the platform email claim, and they become its instructor. This is the same authority sync already grants verified instructors.
- Auto-provisioned courses carry no `lms_time_zone`/term/year (LTI context claims don't provide them); settings remain instructor-editable.
- Deep linking is no longer *required* but remains the way to bind a context to a pre-existing course deliberately.
- Affected docs: this ADR, ADR 0096 (amendment note), `docs/lti-platform-setup.md`, `docs/PROGRESS.md`, DEVELOPMENT.md LTI bullet. No PLAN.md change — course creation by verified instructors is already the established sync behavior.
