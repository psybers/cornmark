# ADR 0102: Provider staff roster caching and the merged roster page

- Status: Accepted.
- Source: Instructor requirement — the course roster page must list TAs and instructors alongside learners for every provider, including LMS REST adapters and LTI NRPS.
- Affected phases: P02-04 roster sync surface; roster page presentation.
- Supersedes: None.
- Superseded by: None.

## Context and problem

`lms.roster_sync` fetched the full provider roster but persisted only `role == "student"` records as `Student`/`Enrollment`; instructor/TA rows were discarded after membership inference for the sync actor. The roster page therefore showed learners only, and there was no cached record of provider-reported staff — for REST providers or for LTI users who never launched.

`CourseMember` cannot fill the gap: it requires a CornMark login `User`, and PLAN.md keeps membership instructor-managed rather than inferred from provider roles. Provider staff without accounts still belong on the roster as reference data.

## Options considered

1. **Frontend merge of `/members/` only.** Rejected — misses provider staff who hold no CornMark account (the common case for Canvas TAs and LTI users who never launch).
2. **Store provider staff as `Student`/`Enrollment`.** Rejected — active enrollments drive grading denominators, export snapshots, and group candidate lists; staff must never enter that pipeline.
3. **New cached `StaffEnrollment` entity populated by roster sync.** Selected — mirrors the `Enrollment` cache discipline without touching learner/grading paths.

## Decision

`apps.lms.StaffEnrollment` caches one row per `(course, connection, provider_user_id)` for provider roles `instructor`/`ta`, populated inside `sync_course_roster`'s existing full-fetch-then-write transaction. Staff wins when a provider reports the same user id under both learner and staff roles. Absent active rows reconcile to `inactive`; `other` roles are never cached. Staff rows never create users or `CourseMember` rows.

`GET /api/v1/courses/{id}/roster/staff/` exposes the cache to any course member (same authorization as `/roster/`). The roster page renders one table — provider staff, CornMark members, and learner enrollments — with a Role column. A provider staff row whose `login_id` matches a member's email merges into a single row showing the member's role (CornMark is authoritative for access) with provider IDs/state.

## Rationale

Both the REST adapters and `LtiAdapter` (NRPS) already normalize staff roles onto `ProviderUser`, so one sync path covers Canvas/D2L/Moodle/Blackboard/fake and LTI identically. Caching matches the established roster pattern (immutable provider identity, reconciliation, no login-user creation) and keeps provider-reported staff visibly distinct from instructor-managed membership.

## Consequences and tradeoffs

- Provider staff appear only after a successful full roster sync; courses never synced show members only.
- Dedup between provider staff and members relies on `login_id` == account email; providers that report non-email logins show both rows rather than risk a wrong merge.
- Staff↔student provider role transitions reconcile to one active and one inactive row per `provider_user_id`; the roster page suppresses the inactive side so the person renders once under their current role. The demo seed populates `StaffEnrollment` for the fake provider's staff fixtures so demo mode matches post-sync state.
- Staff rows carry no `needs_review` flag — there is no identity-matching workflow for staff.
- Inactive provider staff remain listed (marked Inactive) for reference, matching enrollment reconciliation.
