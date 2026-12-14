# ADR 0100: Context-aware LTI deep linking and item-level launch landing

- Status: Accepted.
- Source: Instructor feedback during live Canvas verification — re-picking the CornMark course for an already-linked context is redundant, and launches should open the matching CornMark item rather than the course overview.
- Affected phases: LMS provider surface (post-P02), LTI launch/deep-link flow.
- Supersedes: None.
- Superseded by: None.
- Amends: [ADR 0096](0096-lti-1-3-tool-provider.md) — deep linking now auto-completes for already-linked contexts and resource-link launches resolve an item-level landing page; the rest of ADR 0096 stands.
- Amended by: [ADR 0101](0101-cornmark-native-unlinked-assignments.md) — the linked-context auto-complete is replaced by an assignment-linking picker step; item-level landing additionally resolves the deep-linked `custom` assignment id.

## Context and problem

Two gaps showed up once deep linking worked end-to-end on Canvas:

1. **Redundant course picker.** Every `LtiDeepLinkingRequest` sent the instructor to `/lti/deep-link` to pick a CornMark course — even when the launch's context was already bound to one via `LtiCourseLink`. The picker exists to *choose* a course; with nothing to choose it is friction.
2. **Course-level landing only.** Every `LtiResourceLinkRequest` redirected to `/courses/<id>` regardless of which platform assignment was launched. Once ADR 0099 made platform assignments sync as `Assignment` rows anchored to `LtiLineItem`s, the launch could resolve *which* CornMark assignment the placement represents.

## Options considered

1. **Keep the course picker always; add an assignment picker on top.** Rejected by the instructor — when the context is already linked there is no course decision to make, and a second picker adds a round trip for no information gain.
2. **Auto-complete deep links for linked contexts + resolve the launch target from the AGS lineitem claim (selected).** The `LtiDeepLinkingRequest` handler checks `LtiCourseLink(deployment, context_id)`; when it exists and the launcher instructs that course, CornMark returns an auto-submitting `DeepLinkingResponse` form directly — no picker. Unlinked contexts (and launchers who don't instruct the linked course) keep the picker. On `LtiResourceLinkRequest`, the launch's `lineitem` claim is normalized through `_service_url` and matched to `LtiLineItem.lineitem_id`; the anchored `Assignment` (via `LtiLineItem.assignment` or the `lti-li-<pk>` external id) determines the landing page.

## Decision

- `_deep_linking` auto-completes when `(deployment, context_id)` is linked and the launching user is an instructor of the linked course; the JWT/content-item construction is shared with `LtiDeepLinkCompleteView` (`_deep_link_jwt`, `_deep_link_content_item`). The auto-submit page sets `xframe_options_exempt` — it renders inside the platform iframe. `_error_page` is exempt for the same reason.
- `_resource_link` redirects via `_launch_landing_path`: **CornMark membership** (not the platform role claim) picks the surface — instructors land on `/courses/<cid>/assignments/<aid>/setup`, TAs on `/courses/<cid>` (setup APIs are instructor-only), and everyone else on the bound content's take-it page (`/learner/courses/<cid>/exams/<aid>` for exam templates, `/quizzes/<quiz_id>`, `/assignments/<pdf_id>`, `/code-projects/<project_id>`); unresolvable launches keep `/courses/<cid>`. The `LtiLineItem.assignment` back-link is verified to belong to the launch course before use.
- `_deep_linking` rejects inactive users and requires `deep_link_return_url` to be `https` (localhost `http` allowed for dev platforms) since it is echoed into an auto-submit form.

## Rationale

Auto-linking removes a pointless step in the common case (context already bound) while preserving the picker for first-time binds to a *chosen* course. Item-level landing makes a deep-linked Canvas assignment behave like the thing it represents — an instructor clicking it reaches that assignment's setup, a student reaches the take-it page — matching how REST-provider courses already feel. The lineitem claim is the platform-asserted binding between the placement and the synced `Assignment`, so no new CornMark-side mapping step is required.

## Consequences and tradeoffs

- **Auto-link trusts the existing link.** The instructor-membership check mirrors the picker's rule; a non-instructor launcher falls back to the picker rather than being bound silently.
- **Item resolution is best-effort.** Platforms that don't send the `lineitem` claim, or whose lineitem isn't synced yet, get the course overview — identical to prior behavior. Canvas sends the claim for gradable placements; whether it covers every placement type is unverified live.
- **Learner landing requires bound content.** An assignment with no exam/quiz/PDF/code-project bound falls back to the course page for learners too.
- **Landing is navigation-only.** All API authorization is unchanged — a wrong guess at most shows a page whose APIs deny it.
- **`_error_page` is now frameable everywhere it is used** — acceptable because every caller is a platform-facing LTI view rendered inside the iframe; no CornMark-session page uses it.
- **Docs** — `docs/lti-platform-setup.md` step 4/5 updated; ADR 0096 amended.

## Amendment: assignment terminology normalization (2026-12-13)

The learner PDF-assignment contract and browser namespace were later normalized from `pdf-assignments` to `assignments` as terminology cleanup. The resource semantics, authorization, grade-release behavior, and profile-id keying described in this ADR are unchanged; endpoint examples in this document use the current `assignments` spelling. Staff administration endpoints remain under the PDF-assignment profile namespace.
