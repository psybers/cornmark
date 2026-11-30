# ADR 0089: Multi-LMS provider abstraction

- Status: Accepted (abstraction implemented; additional providers and LTI remain unimplemented).
- Source: PLAN.md §1 (LMS adapter scope), §2 (LMS contract and sync behavior), §3 (`LmsConnection`); user direction to plan for D2L Brightspace, Moodle, Blackboard, and LTI alongside Canvas.
- Affected phases: Post-release enhancement; no current gate. Touches every phase that consumes `apps.lms` (sync, grading export, code-project and quiz export).
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark was built Canvas-first. PLAN.md scopes the first release to "Canvas REST API v1 through an LMS adapter" and explicitly defers "additional LMS implementations," but the product direction is to support other LMSes — realistically D2L Brightspace, Moodle, and Blackboard, plus LTI 1.3 tool-provider launches — without re-plumbing every consumer.

Before this change the seam existed (`LMSAdapter` protocol + normalized records in `apps/lms/adapter.py`) but provider knowledge leaked into shared code: `services.py` and `registry.py` hard-coded per-provider branches for credentials, demo-mode gating, and base-URL validation; `ProviderUser.role` carried Canvas enrollment vocabulary (`teacher`/`ta`/`student`) that sync code mapped through a Canvas-specific table; and stored/API vocabulary hard-coded Canvas (`ingestion_mode="canvas_submissions"`, `source_type="canvas"`, `canvas-export` route, `canvas_open_at`/`canvas_due_at` serializer fields).

LTI is a materially different integration shape: platform/deployment key pairs, OIDC third-party launches, per-context (course) authorization, and AGS grade passback — not a per-instructor bearer token against a REST API. Any abstraction must not foreclose that path.

## Options considered

1. **Status quo plus docs.** Keep Canvas branches and document the seam. Rejected: every new provider would require editing shared lifecycle/sync code, and Canvas vocabulary would keep leaking into normalized types.
2. **Provider plugin registry + normalized vocabulary (chosen).** A `ProviderSpec` registry owns everything provider-specific at the connection boundary (credential kind, demo-mode policy, base-URL validation, adapter factory); the adapter contract speaks normalized roles and records; stored values and API fields use provider-neutral names.
3. **Lowest-common-denominator API.** Design the contract around the intersection of all target providers up front. Rejected: speculative — LTI's launch/context model and each REST provider's quirks are not yet known well enough to freeze a smaller contract; the current typed protocol already normalizes the needed surface.

## Decision

- `apps/lms/providers.py` registers a `ProviderSpec` per provider key: display `name`, `credential` kind (`token` today; extensible to LTI key material), `demo_allowed` policy, optional `validate_base_url`, optional `default_base_url`, and `build_adapter`. `services.py`/`registry.py` are spec-driven; adding a provider means registering a spec, a `LmsConnection.Provider` choice, and an `LMSAdapter` implementation.
- `/api/v1/config/` exposes non-sensitive provider metadata (`key`, `name`, `credential`, `demo_allowed`, `default_base_url`) so the frontend renders provider choices dynamically instead of hard-coding `"canvas" | "fake"`.
- `ProviderUser.role` is a normalized `ProviderRole` (`instructor`/`ta`/`student`/`other`); adapters map provider vocabularies at the edge. `instructor`/`ta` align with `CourseMember.Role`; `other` is ignored for membership and roster import.
- Stored and wire vocabulary is provider-neutral: `ingestion_mode="lms_submissions"`, `SubmissionVersion.SourceType.LMS` (`"lms"`), `lms_open_at`/`lms_due_at` serializer fields, `gradebook-export` route. Migration `lms.0016` rewrites existing rows (`canvas_submissions`→`lms_submissions`, `canvas`→`lms`).
- The Canvas gradebook-import CSV keeps its Canvas-specific name/format — it is genuinely a Canvas artifact; other providers get their own export formats behind the same review surface. Note the renamed `gradebook-export` endpoint currently emits the Canvas importer format regardless of the course's provider — acceptable while Canvas is the only real provider, but it must become provider-aware (or the download hidden for unsupported providers) before a second live provider ships.
- Comments/docstrings that described generic mechanisms now say "LMS"/"provider"; references to Canvas remain only where they describe the Canvas provider itself.

## Rationale

The adapter protocol already normalized the data plane (courses, assignments, roster, submissions, files, grade passback); the missing piece was the control plane. A spec registry mirrors how the runner languages are abstracted (`ProjectLanguage`/`LanguageRuntime` per ADR 0051) and keeps PLAN.md's rule that Python owns provider rules while React consumes the versioned API.

Normalized roles remove the last provider-vocabulary leak: membership inference (`_MEMBER_ROLE_MAP`) and roster import (`role == "student"`) now work for any provider whose adapter maps correctly, including LTI role claims.

Keeping `credentials_encrypted` an opaque blob means LTI deployments can later store key pairs/JWKS material in the same field without a schema change; whether LTI connections are per-instructor `LmsConnection` rows or a separate platform/deployment model remains an open design question (below).

## Consequences and tradeoffs

- Adding a REST-token provider (Moodle, Blackboard, Brightspace) is now: adapter module + spec entry + provider choice + tests. No shared-code edits.
- LTI 1.3 is **not** implemented and is not fully designed here. Open questions for a future ADR: whether LTI uses `LmsConnection` (per-instructor, token-kind credentials) or a separate deployment/platform entity; how launches map to `Course`/`CourseMember` (context claims vs. roster sync); whether AGS line-item/score passback fits the existing `update_grade` contract or needs a parallel path; grade passback capability negotiation per provider (not all targets may support every capability — a `capabilities` notion on `ProviderSpec` is the expected extension point).
- The provider-neutral rename is an API/storage breaking change handled by migration `lms.0016` and regenerated OpenAPI/types; external consumers of `/api/v1` must update `canvas-export`→`gradebook-export`, `canvas_open_at`/`canvas_due_at`→`lms_open_at`/`lms_due_at`, and `ingestion_mode`/`source_type` values.
- `ProviderUser.role="other"` is new: adapters must map learner-equivalent roles to `student` explicitly or those users are skipped by roster import.
- Verification: provider registry/roles covered by existing lms suite (192 tests) plus contract drift check; no live-provider verification possible without credentials (unchanged release blocker).
