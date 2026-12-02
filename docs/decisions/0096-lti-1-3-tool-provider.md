# ADR 0096: LTI 1.3 tool provider — launches, deep linking, NRPS roster, AGS passback

- Status: Accepted.
- Source: ADR 0089 deferred LTI pending this design; user direction to support LTI alongside the REST providers, with launches + Advantage services, deep-linking course binding, and AGS grade passback.
- Affected phases: LMS provider surface (post-P02), grade export path.
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0097](0097-lti-launch-course-auto-provisioning.md) — instructor launches into unlinked contexts now auto-provision the course (the deferral noted below is resolved); [ADR 0098](0098-lti-assignment-sync-via-ags-lineitems.md) — assignment sync adopts platform AGS lineitems (the "no adoptable assignment list" assumption is superseded).

## Context and problem

ADR 0089 established that LTI 1.3 is a different integration shape: CornMark acts as an **LTI tool** launched by a platform (Canvas, Moodle, Blackboard, etc.) per course context, not as a REST client holding per-instructor tokens. The platform authenticates launches with signed JWTs; roster and grade data move through LTI Advantage services (NRPS, AGS) rather than the REST APIs the existing adapters call.

Open questions carried from ADR 0089: whether LTI uses `LmsConnection` or a separate entity; how launches map to `Course`/roster; whether AGS passback fits `update_grade`; and per-provider capability differences.

## Options considered

1. **Separate `LtiDeployment`/`LtiCourseLink` models with no `LmsConnection`.** Cleanest domain model, but `Student.connection`, `Course.lms_connection`, roster sync, submission import, and the export path are all keyed to `LmsConnection` — adopting LTI would fork every consumer.
2. **`LmsConnection`-anchored LTI (selected).** One `LmsConnection(provider="lti")` per platform deployment, shared by all course links on that deployment. Reuses the entire sync/export pipeline: `Course.lms_connection` + `external_course_id=context_id`, `Student`/`Enrollment` scoping, `adapter_for_connection`, `update_grade`.
3. **Per-instructor LTI connections.** Rejected — duplicates `Student`/`Enrollment` rows per instructor for the same platform context and misrepresents a platform-level trust relationship as a user credential.

## Decision

**Deployment model.** `LtiDeployment` (new model) registers one platform: `issuer`, `client_id`, optional `deployment_id`, platform OIDC endpoints (`auth_login_url`, `auth_token_url`), platform JWKS (`jwks_url` or static public key), status, creator. Each deployment owns exactly one `LmsConnection(provider="lti", base_url=issuer)` — created alongside it — which serves as the sync-scope anchor; its `credentials_encrypted` holds non-secret deployment JSON (endpoint URLs, deployment id). Deployments are managed by staff (Django admin initially); instructors never see them as "connections" in the REST sense.

**Course binding.** `LtiCourseLink` binds a `Course` to `(deployment, context_id)` and caches the per-context Advantage endpoints captured at launch (NRPS members URL, AGS lineitems/results URLs). Binding happens through **LTI Deep Linking**: an instructor launches CornMark with `LtiDeepLinkingRequest`, picks an existing CornMark course in a picker page, and the tool returns a signed `DeepLinkingResponse` JWT to the platform's `deep_link_return_url`. The link is idempotent per `(deployment, context_id)` and per course.

**Launch flow.** Standard LTI 1.3 third-party-initiated OIDC: `GET /api/v1/lti/login/` validates `iss`/`client_id`/`lti_deployment_id` against a deployment, stores a signed cookie (deployment pk + nonce + target URI), and redirects to the platform auth endpoint. `POST /api/v1/lti/launch/` validates the `id_token` (RS256 via platform JWKS, `iss`/`aud`/`exp`/`nonce`), then dispatches on `message_type`: `LtiResourceLinkRequest` → resolve the course link, apply role claims (instructor/administrator → `CourseMember`; learner roles → existing-user session binding by email), redirect into the course; `LtiDeepLinkingRequest` → serve the picker. The tool's own RSA keypair lives in settings (`CORNMARK_LTI_TOOL_PRIVATE_KEY` PEM + `CORNMARK_LTI_TOOL_KID`); `GET /api/v1/lti/jwks.json` publishes the public JWKS for platform registration.

**Roster.** `LtiAdapter.list_roster(context_id)` fetches the link's NRPS members URL using an OAuth2 client-credentials token (`private_key_jwt` client assertion signed with the tool key, cached per deployment). NRPS `user_id` becomes `provider_user_id`, `name`/`email`/`roles` map to the normalized `ProviderUser` shape; the existing `sync_course_roster` pipeline does all upsert/reconcile work unchanged.

**Assignments & grade passback.** LTI has no provider-side assignment list CornMark can adopt blindly: AGS lineitems are tool-created. `LtiAdapter.list_assignments` returns the link's existing AGS lineitems so metadata sync keeps `Assignment` rows in step; new graded work requires an explicit lineitem-creation step (instructor action) that POSTs `{lineitems_url}` and stores the returned lineitem id in `Assignment.external_assignment_id`. `update_grade` PUTs an AGS score (`{scoreGiven, scoreMaximum, userId, timestamp}`) to the lineitem's results URL — the existing export pipeline (`export_grade_item` → `adapter.update_grade`) is reused unchanged, including SENT/UNCERTAIN/FAILED semantics.

**Submissions/files.** LTI carries no submission content; `list_submissions`/`get_file` raise `LMSProviderError` (unsupported). Learner work reaches CornMark through its own surfaces (code projects, quizzes, PDF uploads, scanned exams), consistent with the existing model where `ingestion_mode` is CornMark-owned.

**Capabilities.** `ProviderSpec` gains a `capabilities` notion is deferred — the LTI adapter simply implements the subset it supports and raises typed errors elsewhere; consumers already handle `LMSProviderError`.

## Rationale

Reusing `LmsConnection` as the sync anchor is the smallest change that preserves every existing guarantee: owner-scoped credential storage, PROTECT course linkage, roster reconciliation, export eligibility rechecks, and audit. Deep linking is the standard mechanism for tool↔course binding and needs no manual ID pasting. AGS is the only standardized grade passback; NRPS the only roster service. `private_key_jwt` client assertions are the LTI 1.3-standard service authentication.

## Consequences and tradeoffs

- One shared `LmsConnection` per deployment means roster `Student` rows dedupe correctly across all linked courses of that platform; the connection's `owner` is the deployment creator and the row is hidden from the normal connections UI (provider `lti` excluded there or shown read-only).
- Learner launches require an existing CornMark account matched by email claim; no auto-provisioning (consistent with "learner roster records are not login users" — but LTI learners *are* login users launching the tool, so email-match-or-deny is the v1 rule; a future ADR may add JIT provisioning). Residual risk: the `email` claim is platform-asserted and platforms vary in email verification — `email_verified` is honored when present, and deactivated accounts (`is_active=False`) are refused, but there is no durable platform `sub`→user binding yet.
- The platform-echoed `custom.cornmark_course_id` claim is **not** authorization: a resource-link launch honoring it requires the launching user to hold an instructor `CourseMember` on that course (same rule as the deep-link picker), all mutations happen only after the user resolves, and duplicate course↔context bindings return a clean error (`LtiCourseLink.course` is OneToOne).
- Deep linking binds to *existing* CornMark courses only; auto-provisioning courses from context claims is deferred.
- AGS score passback assumes platforms grant the tool lineitem/results scopes at registration; capability negotiation per deployment is deferred.
- The tool private key is a deployment secret (`CORNMARK_LTI_TOOL_PRIVATE_KEY`); rotation requires updating the platform registration's JWKS — documented ops procedure.
- Live verification requires a real platform (e.g. a dev Canvas/Moodle tenant) with the tool registered; all flows are mock-tested until then.
- Affected docs: DEVELOPMENT.md (LTI setup/registration), `.env.example`, `docs/live-lms-verification.md`, PROGRESS.md. No PLAN.md change — LTI was already in the deferred-LMS scope now being delivered.
