# ADR 0003: Django sessions and course-scoped authorization

- Status: Accepted for implementation planning; implementation not yet verified.
- Source: [PLAN.md](../../PLAN.md), sections 2–4 and 6–8; established user decisions reflected there.
- Affected phases: 0–1, 10.
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark needs controlled staff accounts and course-specific access without creating student login accounts from roster imports.

## Options considered

The discussion considered administrator invitations, public registration with course invitations, and institutional login. The user instead specified that the Django superadmin creates all users. The plan selects Django sessions; it does not select browser bearer-token authentication.

## Decision

Use Django authentication and database-backed sessions, Argon2id hashing, secure cookies, and CSRF protection including login. Only the Django superadmin creates login users. Instructor/TA permissions belong to course membership; instructors add existing users.

## Rationale

This implements the confirmed onboarding policy and uses the selected framework’s authentication facilities without hand-rolled session cryptography.

## Consequences and tradeoffs

No signup or account-creating invitations. Imported students remain separate. Every course API/file/job action requires authorization; staff/superuser flags do not imply ordinary course access. Session lifetimes, throttles, and operational credential handoff details remain to be configured.
