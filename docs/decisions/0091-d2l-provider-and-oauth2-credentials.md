# ADR 0091: D2L Brightspace provider and OAuth2 credential kind

- Status: Accepted.
- Source: ADR 0089 (multi-LMS provider abstraction); user direction to add D2L Brightspace with an OAuth2 auth-code flow rather than a user-supplied token.
- Affected phases: Phase 2 LMS integration (P02); grade passback for non-Canvas providers.
- Supersedes: None.
- Superseded by: None.

## Context and problem

ADR 0089 established the provider registry but shipped only Canvas
(`token` credential) and the offline fake (`none`). D2L Brightspace does
not issue long-lived user API tokens for this use case; its supported
integration path is OAuth 2.0 authorization-code flow against
`auth.brightspace.com`, with per-tenant API base URLs
(`https://{institution}.brightspace.com`) and versioned Valence REST
services (`/d2l/api/lp/{v}/`, `/d2l/api/le/{v}/`).

Two gaps had to be closed: a credential kind for redirect-based OAuth
(and the storage/refresh lifecycle that implies), and an adapter mapping
Brightspace's model — where dropbox folders are the assignment/submission
unit and classlist roles are tenant-configurable — onto the normalized
`LMSAdapter` contract.

## Options considered

- **User-supplied API token (Canvas pattern).** Rejected: Brightspace
  does not offer an equivalent durable per-user token for third-party
  REST access; the documented path is OAuth2.
- **OAuth2 client-credentials / JWT grant.** Rejected by the user in
  favor of the authorization-code flow, which ties the connection to a
  real Brightspace user (needed for classlist/submission visibility that
  matches what that user can see in the UI).
- **Authorization-code flow with a deployment-registered OAuth app.**
  Selected. One OAuth app per D2L instance is registered by an admin;
  CornMark stores only the resulting token bundle.

## Decision

- `CredentialKind` gains `"oauth2"`. `credentials_encrypted` holds an
  encrypted JSON bundle `{access_token, refresh_token, expires_at}`,
  written only by `apps/lms.oauth`.
- `LmsConnection.Provider` gains `d2l`; `Status` gains `pending` for
  connections awaiting the OAuth callback.
- `create_connection` for an `oauth2` provider stores a `pending` row
  with no credentials; `GET .../authorize/` returns the provider
  authorize URL (signed, expiring `state` bound to the connection id);
  `GET /api/v1/lms/oauth/callback/` exchanges the code, stores the
  bundle, verifies via `get_self`, and marks the connection
  active/revoked/error. Failures redirect to the SPA with an
  `lms_oauth_error` flag.
- `apps/lms.oauth.refresh_token_bundle` performs refresh-token grant
  under a row lock and always persists the rotated refresh token (D2L
  rotates them). Adapters retry once on 401 after refreshing.
- Client credentials come from deployment settings named by the
  provider's `OAuthConfig` (`D2L_CLIENT_ID`/`D2L_CLIENT_SECRET`);
  `CORNMARK_LMS_OAUTH_REDIRECT_URI` overrides the derived callback URL
  for proxied deployments.
- `apps/lms.d2l.D2LAdapter` implements the full `LMSAdapter` contract:
  whoami, my-enrollments (courses), classlist/paged (roster, role names
  resolved via the roles service), dropbox folders (assignments),
  paged submissions + per-user submission detail (files), bulk grade
  values (scores), authenticated file downloads, and grade-value PUT
  passback through the folder's `GradeItemId`. lp/le API versions are
  discovered at runtime from `/d2l/api/{lp,le}/versions/`.

## Rationale

The auth-code flow is the only D2L path that yields user-scoped access
tokens without admin-issued API keys, and it reuses the existing
owner-scoped connection model: the person who authorizes is the person
whose Brightspace permissions bound what CornMark can see. Keeping the
token bundle inside the existing Fernet-encrypted credential column
avoids a second secret store; making refresh explicit in `oauth.py`
keeps rotation persistence in one place instead of inside the adapter.

Runtime version discovery avoids hardcoding lp/le versions that D2L
deprecates on a schedule; the fallback constants only cover tenants
whose version endpoint is unreachable.

## Consequences and tradeoffs

- Connecting D2L requires an admin-registered OAuth app per D2L
  instance plus `CORNMARK_LMS_ALLOWED_HOSTS` entries for the tenant
  host — setup is heavier than pasting a Canvas token, and is documented
  in `.env.example`/DEVELOPMENT.md.
- The callback relies on the Django session for user binding; the signed
  `state` additionally binds connection id and expires after 10 minutes.
  A forwarded callback cannot activate another user's connection.
- Submission listing is N+1 (paged summary + per-user detail) because
  the paged route lacks file metadata; acceptable for course-scale
  rosters, noted for future optimization.
- Grade passback writes `PointsNumerator` last-write-wins with no
  optimistic concurrency (the API offers none); demo mode still refuses
  all live writes.
- Tenant variability is real: classlist `Username`/`Email` may be hidden,
  role names/IDs are configurable, and the paged-submissions item shape
  is implemented defensively but only mock-tested — live verification
  against a real Brightspace tenant remains pending credentials.
- `gradebook-export` still emits the Canvas importer CSV for all
  providers (ADR 0089 limitation); a second live provider makes a
  provider-aware export format the next required change.
- LTI remains a separate, undesigned credential model; `oauth2` does
  not preclude it.
