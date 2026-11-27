# ADR 0016: LMS credential storage and connection lifecycle

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §2/§4 (encrypted tokens, reconnect state, designated per-course connections, instructor-only import) and Phase 2; [ARCHITECTURE.md](../../ARCHITECTURE.md) open decisions (token encryption/key management, host/redirect/download validation); issue [#13 (P02-01)](https://github.com/psybers/cornmark/issues/13).
- Affected phases: 2 (connection lifecycle, sync/import); 7 (export reuses the same credential path).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Phase 2 needs real provider connections. Open decisions required choosing: how tokens are encrypted at rest and keyed/rotated, which hosts are approved, how redirects/download destinations are validated, and how revocation surfaces to the owner. The connection lifecycle also needed ownership, verification, and deletion semantics that cannot silently destroy course data or swap another instructor's connection.

## Options considered

- **Fernet symmetric encryption with a single env-managed key** (`CORNMARK_LMS_TOKEN_KEY`) and a `key_version` column for future rotation — chosen. Simple, adequate for a self-managed single-tenant deployment, and the version column leaves a rotation path without a key-management service.
- **KMS/envelope encryption or a secrets manager** — deferred: no such infrastructure is selected (ARCHITECTURE.md deployment decision), and introducing one now would be unselected infrastructure.
- **Plaintext or Django `signing`/hash storage** — rejected: tokens are bearer credentials; reversible encryption is required for API calls.
- **Verify token synchronously at create/update** — chosen (confirmed with the requester): no Celery dependency (P02-02), and `status` immediately reflects reality.
- **Deferred verification via jobs** — rejected for this task: reconnect state would be unknown until first sync.
- **Cascade-delete courses when a connection is deleted** — rejected: would destroy imported courses and grading data; `Course.lms_connection` is now `PROTECT` and the API refuses deletion while courses are designated.

## Decision

- Tokens are Fernet-encrypted (`apps/lms/crypto.py`) into `LmsConnection.credentials_encrypted`; `key_version` records the generation. The key comes from `CORNMARK_LMS_TOKEN_KEY`; absence is a configuration error surfaced as a validation failure, never a silent plaintext fallback.
- `CORNMARK_LMS_ALLOWED_HOSTS` is the approved-host allowlist. Canvas `base_url` must be https on an approved host; every file-download URL and every redirect hop is re-validated against the same allowlist, and downloads never carry the Authorization header. Both validators additionally resolve the hostname and reject loopback, private, link-local, multicast, reserved, or unspecified addresses — including hostnames that resolve to them — and fail closed when resolution fails (PLAN.md §network egress rules). Requests are then bound to the validated address literals (`_bound_request` rewrites the dial target to the IP while preserving the `Host` header and TLS `sni_hostname`), closing the DNS-rebinding window between validation and connect; each validated address is tried in turn on transport errors.
- `POST/PATCH /api/v1/lms/connections/` verifies the token synchronously via `get_self()`: success → `active`, auth failure → `revoked`, other provider errors → `error`. `status` is the reconnect signal exposed by the API.
- Connections are owner-scoped (other users get 404). Any authenticated user may manage their own connection; course designation (`services.designate_course_connection`) requires the actor to be a course instructor and the connection owner to be an instructor of that course. Re-designating to a different connection requires explicit `replace=True`; clearing is always permitted for an instructor.
- Demo mode refuses `provider=canvas` connections and `CanvasAdapter.update_grade` raises — live writes stay impossible offline.
- Point values exceeding two decimals are rejected per ADR 0015.

## Rationale

Bearer tokens are the highest-value secret in the system; encrypting at rest with a versioned key, never serializing them, and validating every network destination bounds the blast radius of both DB and SSRF-style attacks. Synchronous verification gives instructors immediate, honest feedback instead of discovering revoked tokens mid-sync.

## Consequences and tradeoffs

- `CORNMARK_LMS_TOKEN_KEY` becomes a required production secret for Canvas use; losing it orphans stored credentials (reconnect required). Documented in `.env.example`/`DEVELOPMENT.md`.
- A create/update request performs one outbound HTTPS call with a 15s timeout; no DB transaction is held across it. Unreachable Canvas yields `status=error`, not a failed request.
- The allowlist is deployment-configured; adding an institution requires a config change — deliberate friction against SSRF.
- `key_version` is written but rotation tooling is future work; a second key version requires a migration path not yet built (recorded as a remaining question).
- Live Canvas compatibility is unverified until credentials/test-course evidence exists; mocked-transport tests cover the contract only.

## Verification

`apps/lms/tests/test_crypto.py`, `test_canvas_adapter.py` (host/download/redirect validation, error mapping, demo refusal), and `test_connections_api.py` (owner scoping, encryption, status mapping, delete protection, designation rules).
