# LTI 1.3 platform setup

Step-by-step guide for connecting CornMark to an LTI 1.3 platform (Canvas, Moodle, Blackboard, etc.) as a **tool**. Design rationale lives in [ADR 0096](decisions/0096-lti-1-3-tool-provider.md); this document is the operational procedure.

CornMark never stores platform credentials for LTI. The platform launches CornMark with signed `id_token` JWTs; roster data comes from NRPS (Names & Role Provisioning) and grade passback uses AGS (Assignment and Grade Services) lineitems/scores. All flows are currently verified against mocks only — expect per-platform field differences on first live use.

## Prerequisites

- A **publicly reachable HTTPS URL** for CornMark. The platform's servers must be able to reach:
  - `GET  /api/v1/lti/jwks.json` (public tool JWKS)
  - `GET|POST /api/v1/lti/login/` (OIDC login initiation — platforms may send either method)
  - `POST /api/v1/lti/launch/` (launch endpoint — also the Redirect/Target URI you register)

  `localhost` will not work for cloud-hosted platforms. Use a tunnel (ngrok, Cloudflare Tunnel, Tailscale Funnel) or a deployed instance, and set `CORNMARK_LTI_TOOL_ISSUER` if the public URL differs from what Django sees behind the proxy.

- A CornMark **staff/superuser account** whose email you control — staff register deployments (step 3) and their platform email must match their CornMark account email for launches (step 5).
- CornMark **courses already created** only if you intend to bind contexts to specific existing courses via deep linking — instructor launches otherwise auto-provision courses (step 4, ADR 0097).

## Step 1 — Tool key and JWKS endpoint

The tool signs Deep Linking responses and OAuth2 `private_key_jwt` client assertions with an RSA keypair. The private key is a deployment secret; the public half is served at `/api/v1/lti/jwks.json`.

1. Generate a key if you don't have one:

   ```bash
   openssl genrsa 2048
   ```

2. Put it in `.env` as `CORNMARK_LTI_TOOL_PRIVATE_KEY`. Env files cannot carry real newlines — paste the PEM on one line with literal `\n` escapes:

   ```
   CORNMARK_LTI_TOOL_PRIVATE_KEY=-----BEGIN PRIVATE KEY-----\nMIIE...\n-----END PRIVATE KEY-----\n
   ```

   Optional: `CORNMARK_LTI_TOOL_KID` (default `cornmark-lti-1`) is the key id published in the JWKS — set it if you will rotate keys; `CORNMARK_LTI_TOOL_ISSUER` overrides the public issuer when behind a proxy.

3. Rebuild/restart so the container picks it up (`docker compose up -d --build`), then verify:

   ```bash
   curl -s https://<public-host>/api/v1/lti/jwks.json | python3 -m json.tool
   ```

   Expect a JWKS document with one RSA key (`kty: RSA`, `kid` = `CORNMARK_LTI_TOOL_KID`, `use: sig`, `alg: RS256`). A 503 here means the private key is missing or malformed — check the env var reached the container.

## Step 2 — Register CornMark in the platform

Create an LTI 1.3 tool/key registration in the platform's admin area. Exact menu names vary; the fields are standard.

**Canvas:** generate the registration JSON instead of typing fields —

```bash
docker compose exec web python manage.py lti_platform_config --base-url https://<public-host>
```

(`--base-url` defaults to `CORNMARK_LTI_TOOL_ISSUER` when set.) Then Admin → Developer Keys → **+ Key → LTI Key** → set the configuration method to **Paste JSON** → paste the command's output → Save. The document already contains the launch/login/JWKS URLs, the AGS + NRPS scopes, and two placements: `assignment_selection` (issues an `LtiDeepLinkingRequest` — used for course linking in step 4) and `course_navigation` (ordinary resource-link launch). Canvas assigns the key's **Client ID** on save — copy it for step 3 — and each course installation gets a **Deployment ID** you will need for step 3's `deployment_id` (Canvas emits it as the `lti_deployment_id` claim; CornMark matches it exactly). Enable the key per course under Settings → Apps.

For platforms without a paste-JSON option (or manual entry), the fields are:

| CornMark value | Notes |
|---|---|
| **Client ID** | You choose this for manual entry (e.g. `cornmark`); Canvas assigns one automatically when using Paste JSON. It must exactly match the `client_id` you register in step 3. |
| **Issuer** | The platform's LTI issuer identifier — for Canvas cloud `https://canvas.instructure.com`; for self-hosted instances, the instance URL configured as the LTI issuer. This must exactly match the `issuer` in step 3 and the `iss` claim in launch tokens. |
| **Redirect / Target URI (launch URL)** | `https://<public-host>/api/v1/lti/launch/` |
| **Login / OIDC Initiation URL** | `https://<public-host>/api/v1/lti/login/` |
| **JWKS URL** | `https://<public-host>/api/v1/lti/jwks.json` |
| **Scopes** | Request AGS + NRPS (same list the generated JSON emits): `https://purl.imsglobal.org/spec/lti-ags/scope/lineitem`, `https://purl.imsglobal.org/spec/lti-ags/scope/lineitem.readonly`, `https://purl.imsglobal.org/spec/lti-ags/scope/score`, `https://purl.imsglobal.org/spec/lti-ags/scope/result.readonly` (optional), `https://purl.imsglobal.org/spec/lti-nrps/scope/contextmembership.readonly` |

**Manual-entry walkthrough (Canvas or other platforms):** Admin → Developer Keys → **+ Key → LTI Key** → manual entry. Fill in the fields above, then note the key's **Deployment ID** — Canvas emits it as the `lti_deployment_id` claim in launches, and CornMark matches it exactly (see the `deployment_id` note in step 3). Save the key, then in each course enable it under Settings → Apps (or place it where you want launches to originate).

You will also need the platform's **OIDC endpoints** for step 3:

- `auth_login_url` — the platform's OIDC authorization endpoint (where CornMark redirects the browser to start login).
- `auth_token_url` — the platform's OAuth2 token endpoint.
- `jwks_url` — the platform's public JWKS endpoint (used to verify launch `id_token` signatures). Some platforms only publish a static public key — use `public_key_pem` instead in that case.

For Canvas cloud these are typically `https://canvas.instructure.com/api/lti/authorize_redirect`, `https://canvas.instructure.com/login/oauth2/token`, and `https://canvas.instructure.com/api/lti/security/jwks` — **confirm against your test instance**; self-hosted Canvas uses its own host and may differ.

## Step 3 — Register the deployment in CornMark

This creates an `LtiDeployment` row plus its paired `LmsConnection(provider="lti")` anchor atomically. **Use the service, not the Django admin** — the admin cannot create the paired connection.

```bash
docker compose exec web python manage.py shell <<'EOF'
from django.contrib.auth import get_user_model
from apps.lms.services import create_lti_deployment

create_lti_deployment(
    owner=get_user_model().objects.get(username="you"),
    name="Test Canvas",
    issuer="https://canvas.instructure.com",          # must match step 2 exactly
    client_id="cornmark",                              # must match step 2 exactly
    auth_login_url="https://canvas.instructure.com/api/lti/authorize_redirect",
    auth_token_url="https://canvas.instructure.com/login/oauth2/token",
    deployment_id="<value from the platform's lti_deployment_id claim, or empty>",
    jwks_url="https://canvas.instructure.com/api/lti/security/jwks",
)
EOF
```

Field notes:

- `issuer` must be an `https://` URL; CornMark normalizes it for the connection's `base_url`. It must equal the `iss` claim the platform sends.
- `client_id` must equal the `aud` claim (your registered client id).
- **`deployment_id` is an exact-match filter.** If the platform sends an `lti_deployment_id` claim (Canvas does — it's the developer key's deployment ID), the stored value must equal it character-for-character. If the platform never sends the claim, leave it empty (`""`). A mismatch produces "Unknown LTI deployment" (404) at `/api/v1/lti/login/` — this is the most common first-launch failure.
- `jwks_url` **or** `public_key_pem` is required for launch verification (one of them; JWKS preferred).
- `status` defaults to `active`; set `"disabled"` to take a deployment offline without deleting it.
- `owner` is recorded for audit only — the deployment is platform-level, shared by all linked courses.

Deployments are visible read-only in Django admin under LMS → LTI deployments (useful for checking `context_id`s after a launch attempt).

## Step 4 — Link a platform course to a CornMark course

A `LtiCourseLink` binds `(deployment, context_id)` ↔ `Course` and caches the per-context NRPS/AGS endpoint URLs from launch claims. **Instructor launches auto-provision** (ADR 0097): the first time an instructor-role user launches a platform course that isn't linked yet, CornMark creates a course named from the platform's context title, binds it, grants the launcher instructor membership, and enqueues roster/assignment sync — no deep linking or manual step required. Courses deduplicate on `(provider, institution, external_course_id)`, so a second instructor launching the same context lands in the same course.

Deep linking and manual links remain for the cases auto-provisioning doesn't cover — chiefly binding a context to a *specific existing* CornMark course:

### Option A — LTI Deep Linking (bind to a chosen course)

The launching user must be an **instructor** of the target CornMark course and have a CornMark account whose email matches their platform email.

1. In the platform, launch CornMark through a placement that issues an `LtiDeepLinkingRequest` (e.g. Canvas content-item/assignment deep-link flow — Canvas does not send this for ordinary launches).
2. CornMark checks whether the launch's context is already linked: if so, and the launching user instructs the linked course, the picker shows an **assignment step** — link an existing CornMark-native (unlinked) assignment or create a new one (ADR 0101). Otherwise it redirects to `/lti/deep-link?state=…`, which lists the launching instructor's CornMark courses.
3. For a linked context, pick an unlinked assignment or create one (name + points); the SPA auto-submits a signed `DeepLinkingResponse` JWT to the platform's `deep_link_return_url`. The content item carries `custom.cornmark_course_id`, `custom.cornmark_assignment_id`, and — when the platform accepts lineitems — an AGS `lineItem` declaration (`label`, `scoreMaximum`, `resourceId = cornmark-assignment-<pk>`) so the platform creates the gradebook column in the same operation. For an unlinked context, pick the course as before; the platform stores `custom.cornmark_course_id`.
4. On subsequent resource-link launches, CornMark honors those claims (only for verified course instructors), creates/refreshes the `LtiCourseLink`, binds the named assignment to the placement's AGS lineitem (flipping it to `lms_linked=True`), and redirects to the bound item's page — staff land on the assignment's setup page, learners on the bound exam/quiz/PDF/code-project take-it page; otherwise `/courses/<id>` (ADRs 0100/0101). AGS sync can also bind the assignment earlier via the lineitem's `resourceId`.

Deep linking binds **existing** courses only — use it when you want the context attached to a course you already set up (e.g. with rubrics and assignments) rather than a freshly auto-provisioned one.

### Option B — Manual link (fallback)

If the platform doesn't support deep-linking placements and you don't want auto-provisioning, create the link directly:

```python
from apps.lms.models import LtiCourseLink, LtiDeployment
from apps.courses.models import Course

deployment = LtiDeployment.objects.get(name="Test Canvas")
course = Course.objects.get(name="...")
LtiCourseLink.objects.create(
    course=course,
    deployment=deployment,
    context_id="<platform course context id>",
    created_by=course.instructor_set.first(),  # any staff user; informational
)
```

`context_id` is the platform's course-context identifier from launch claims — for Canvas course launches this is typically the numeric course ID. The NRPS/AGS endpoint fields can stay blank: the first successful launch refreshes them from claims. One course can only be bound to one context and vice versa (OneToOne + unique constraint).

## Step 5 — Launch and use

**First launch:** open the CornMark tool placement in the linked platform course.

- CornMark runs OIDC login → platform auth → signed `id_token` → `/api/v1/lti/launch/`.
- The launching user's **platform email claim** is matched (case-insensitive) to a CornMark account. `email_verified=false` claims and `is_active=false` accounts are refused. There is no account auto-provisioning — create the CornMark account first.
- Staff launches auto-create `CourseMember` (instructor/TA by role claim). Learner launches do **not** create memberships — learners reach course work through the normal learner enrollment flow.
- An **instructor-role** launch into a not-yet-linked context auto-creates the CornMark course and enqueues roster/assignment sync (ADR 0097). TA/learner launches into unlinked contexts get a 404 — an instructor must launch (or link manually) first.
- On success you're redirected into CornMark with a Django session — to the launched assignment's page when the placement's AGS lineitem or deep-link `custom` claim resolves to a CornMark assignment (ADRs 0100/0101), otherwise `/courses/<id>`.

**Roster sync:** run the course's roster sync as usual — `LtiAdapter.list_roster` fetches the link's NRPS members URL using OAuth2 `private_key_jwt` client assertions signed with the tool key. Note: connection-level sync (`POST /api/v1/lms/connections/<id>/sync/`) is refused for `provider="lti"` — the deployment connection is a sync-scope anchor only, not a discoverable REST connection.

**Section information (optional, ADR 0103):** NRPS has no section field, so LTI rosters leave the Section column blank until a learner launches with a platform-configured custom parameter. To populate it, configure the tool placement with a custom parameter named `cornmark_section` whose value is the launcher's section id or name (platform-dependent — e.g. Canvas custom parameters can reference course/section variables where supported). CornMark reads it from `custom.cornmark_section` on each resource-link launch and updates that learner's enrollment section, flagging the change for instructor review. Section data is display-only, coverage is limited to learners who launch, and it can go stale between launches.

**Assignment sync:** run the course's assignment/metadata sync as usual — `LtiAdapter.list_assignments` GETs the link's AGS lineitems endpoint, through which the platform exposes its gradable assignments (Canvas returns one lineitem per assignment). Each lineitem is anchored to an `LtiLineItem` row and synced into `Assignment` rows exactly like REST providers, so exams/quizzes/code projects map onto unmapped LMS assignments the usual way. A lineitem whose `resourceId` is `cornmark-assignment-<pk>` instead claims the matching CornMark-native unlinked assignment (ADR 0101). AGS lineitems carry no published flag or availability dates, so those fields stay at defaults for LTI courses.

**CornMark-native (unlinked) assignments:** instructors can also create assignments directly in CornMark for LTI courses — "New assignment" on the course overview, or "Create a new CornMark assignment" in the deep-link picker. These rows carry `lms_linked=False` and a generated `cm-local-` external id; provider sync never touches them. While unlinked, **LMS grade export and submission import are disabled** (the assignment table shows an "Unlinked" badge); all other CornMark features — exam/quiz/PDF/code-project setup, uploads, grading, review — work normally. Linking happens via the assignment deep-link flow above (or the next AGS sync claiming the declared `resourceId`), after which export/import behave like any synced assignment. Note: binding requires the platform to advertise `accept_lineitem` on the deep-link request (or to echo the lineitem in launch claims) — a platform that does neither leaves the assignment unlinked, since no AGS lineitem exists to bind to.

**Grade passback:** once an exam/quiz/project is mapped to a synced assignment, the normal export path POSTs AGS scores to the lineitem's results URL with the same SENT/UNCERTAIN/FAILED semantics as REST providers. To push a CornMark-created assignment *to* the platform instead, an instructor can call:

```bash
curl -X POST https://<public-host>/api/v1/courses/<course_id>/lti/lineitems/ \
  -H 'Content-Type: application/json' \
  -b '<session cookie>' \
  -d '{"name": "Exam 1", "points_possible": "100.00"}'
```

This POSTs the lineitem to the platform and creates a CornMark `Assignment` atomically. There is no UI for this yet. Afterwards, the normal export path (`update_grade`) POSTs AGS scores to the lineitem's results URL with the same SENT/UNCERTAIN/FAILED semantics as REST providers.

**Submissions:** LTI carries no submission content — learner work reaches CornMark through its own surfaces (code projects, quizzes, PDF uploads, scanned exams).

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| `/api/v1/lti/jwks.json` → 503 | `CORNMARK_LTI_TOOL_PRIVATE_KEY` missing/malformed in the container; check `.env` newline-escape format and rebuild |
| "Unknown LTI deployment" (404) at login | `issuer`, `client_id`, or `deployment_id` mismatch — the login lookup is an exact-match filter on all three; inspect the platform's launch params/`id_token` claims |
| "LTI login state expired or invalid" | Launch took >10 min, cookie blocked (needs `Secure`+`SameSite=None` over HTTPS), or the flow was restarted mid-OIDC |
| "LTI login state mismatch" | `state` param/cookie desync — relaunch from the platform |
| "No CornMark account matches this LMS user's email" | Platform `email` claim doesn't match a CornMark account (case-insensitive), `email_verified=false`, or account inactive — fix the account; CornMark accounts are never auto-provisioned |
| "This LMS course is not linked to CornMark" (404) | Launching user isn't an instructor-role user (TA/learner) — auto-provisioning is instructor-only; have an instructor launch first or create the `LtiCourseLink` manually. Check `context_id` in admin |
| "already linked to a different CornMark course" / "already linked to another LMS context" | OneToOne bindings — remove/repoint the existing `LtiCourseLink` or `custom.cornmark_course_id` claim |
| NRPS/AGS calls fail | Service URLs are constrained to the deployment issuer host; check platform scopes were granted and `auth_token_url`/`jwks_url` are correct |
| Deep-link picker empty | The launching user isn't an instructor of any CornMark course — picker only lists instructor courses |
| Deep link shows an assignment picker | The context is already linked and you instruct the linked course — pick/create a CornMark assignment to link (ADR 0101) |
| Launch opens the course page instead of an assignment | The placement's AGS lineitem claim and `custom` assignment claim are both absent or unmatched — the assignment may not be synced/linked yet, or the platform didn't send the claims |

## Known limitations (v1)

- All platform interactions are mock-tested; first live use may surface per-platform claim/endpoint differences (noted in PROGRESS.md).
- No durable platform `sub`→user binding — identity is email-claim matching (ADR 0096 documents the residual risk). Course auto-provisioning trusts the platform-asserted instructor role claim the same way (ADR 0097).
- NRPS pagination uses the `page` parameter (single-page v1 assumption); verify against your platform.
- Section info is launch-claim-only and best-effort: absent unless the platform is configured to send `custom.cornmark_section`, and only refreshed when that learner next launches (ADR 0103).
- AGS capability negotiation per deployment is deferred; the tool requests the scopes above at registration.
- Tool key rotation requires updating the platform registration's JWKS — re-register or update the key in the platform admin.
