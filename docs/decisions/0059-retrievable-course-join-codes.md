# ADR 0059: Retrievable course join codes via encrypted token storage

- Status: Accepted (user-directed change; implemented and verified — see `docs/PROGRESS.md`).
- Source: User request — the roster page's student join invite section should show the current invite code. Amends the "raw token returned exactly once" behavior introduced with ADR 0045.
- Affected phases: Phase 14 (student identity/enrollment); no PLAN.md gate changes.
- Supersedes: None (amends ADR 0045's token-handling detail, which remains otherwise in force).
- Superseded by: None.

## Context and problem

`CourseInvite` stored only `token_hash` (SHA-256), so the raw join code could be shown to instructors exactly once — at creation or rotation — and never again. Instructors who missed the one-time link had no way to retrieve the current code short of rotating it (which invalidates codes already shared with students). The product need is a persistent, instructor-visible current code on the roster page.

## Options considered

- **Masked hint** (store e.g. last 4 characters): lets instructors recognize a code but never re-display or copy the full join link. Rejected — does not satisfy showing/copying the current code.
- **Encrypted token storage**: keep `token_hash` for lookup and additionally store the raw token Fernet-encrypted, decrypting it only for instructor-scoped serialization. Selected.
- **Plaintext token storage**: simplest, but puts a live join capability in cleartext in every database backup/dump. Rejected.

## Decision

`CourseInvite` gains `token_encrypted` (TextField, nullable), a Fernet ciphertext of the raw token produced by `apps.lms.crypto` under the existing `CORNMARK_LMS_TOKEN_KEY` deployment key. `create_for_course` and `rotate` populate it; `CourseInviteSerializer` decrypts it into `token`/`invite_path` on every instructor read (GET/PATCH/create/rotate responses). Migration `courses/0010` adds the column and rotates every pre-existing invite — old tokens cannot be recovered from hashes, so each invite receives a fresh code (previously shared codes stop working, identical to a manual rotate). `reencrypt_lms_tokens` was extended to rewrite invite ciphertexts during key rotation. Undecryptable/missing ciphertext serializes as `null` rather than failing the request.

## Rationale

Reusing the existing Fernet infrastructure and managed key avoids a second key to operate and extends the already-documented rotation procedure to invite codes. Hash-based lookup is unchanged, so the public join endpoints, throttling, and uniform-404 anti-enumeration behavior are untouched. Instructor-only serialization matches the existing authorization boundary — the code is already a bearer capability instructors can rotate at will.

## Consequences and tradeoffs

- The join code is now recoverable by anyone who can read the database *and* holds `CORNMARK_LMS_TOKEN_KEY` — a larger blast radius than hash-only storage. Mitigated by the same encryption-at-rest and key-rotation controls as LMS credentials; backups now contain decryptable join codes.
- Deployments using course invites must set `CORNMARK_LMS_TOKEN_KEY` **before running migrations** — `courses/0010` encrypts rotated tokens during the data migration and aborts on a non-empty invite table without it (empty databases are unaffected). Create/rotate without the key now returns a clean 503 (`invite_crypto_unavailable`) rather than a 500.
- Existing invites are rotated by migration `0010`; any codes already distributed before upgrade stop working and must be re-shared from the roster page.
- `SECRET_KEY`/Fernet key loss or rotation without running `reencrypt_lms_tokens` leaves `token`/`invite_path` null; the UI prompts the instructor to rotate.
- Tests: invite lifecycle/GET-null coverage in `test_student_registrations.py`; invite rewrite coverage in `test_reencrypt.py`; a session fixture supplies a throwaway Fernet key where CI does not set `CORNMARK_LMS_TOKEN_KEY`.
