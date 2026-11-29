# ADR 0079: Quiz images — private storage, upload validation, and serving authorization

- Status: Accepted — implemented and verified through the Phase 26 gate (see `docs/PROGRESS.md` P26-GATE entry).
- Source: PLAN.md §1 (M8), Phase 26; issue #350.
- Affected phases: 26–28 (M8 acceptance gates).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Quiz question bodies are Markdown and must support inline images. The bytes are untrusted instructor uploads that learners will render while taking a published quiz, so they need the same private-storage and authorization discipline as PDFs and answer crops — never public asset URLs, never path traversal, and no leakage of draft content to students.

## Options considered

- **Storage backend.** Chosen: the existing `apps.storage` private file store with server-generated `quiz-images/<course>/<quiz>/<uuid>.<ext>` object keys — the same write-once, content-keyed pattern as submission files and OCR crops. Alternatives rejected: Django `ImageField`/media root (public-by-default serving model, wrong boundary) and a dedicated object store (no benefit at this scale; the store interface already allows a future backend swap).
- **Authorization for serving.** Chosen: course staff (any `CourseMember`, matching the question-authoring rights) always; approved learners holding an active roster-backed enrollment *only while the quiz is `published`*. Alternatives rejected: staff-only serving (breaks the learner quiz form in Phase 27) and enrollment-only without the publish gate (would leak draft question content to students early).
- **Upload validation.** Chosen: 5 MiB cap enforced before multipart parsing (Content-Length pre-check plus bounded read, same as PDF uploads), content-type allowlist (PNG/JPEG/GIF/WebP) *and* magic-byte signature verification so declared types cannot smuggle other content, `nosniff` + private immutable caching on serve. Alternatives rejected: trusting the client content type (insufficient) and re-encoding/stripping metadata via Pillow (adds a dependency and destroys legitimate content for no security gain — bytes are served with their stored type under `nosniff`).
- **Reference integrity.** Chosen: question bodies and the quiz description embed the serving URL `/api/v1/courses/<c>/quizzes/<q>/images/<id>/`; `QuizImage` rows are the authorization record. DELETE is staff-only and refused while *any* question body or quiz description references the image — the check is deliberately unscoped because the absolute serving path resolves from any quiz, and it runs under the quiz row lock that serializes question mutations so a concurrent edit cannot slip a reference past the guard (authors remove the Markdown reference first). Rows deleted through any path leave their object to the `cleanup_private_files` sweep, which now counts `QuizImage.object_key` as referenced.
- **Revision interaction.** Chosen: image upload/delete does *not* bump `Quiz.revision` — images are immutable content addressed by their own row id, not part of the question document or its CAS surface.

## Decision

- `QuizImage` stores `object_key`, verified `content_type`, `size_bytes`, `sha256`, original `filename`, and `created_by`; bytes are immutable.
- Upload is staff-only multipart; serving is staff-or-enrolled-learner-on-published-quiz; delete is staff-only with a referenced-body guard.
- The P26-03 Markdown editor inserts the returned `url` into question `body`.

## Rationale

Reusing the private store and the crop-PNG serving pattern keeps one storage/authorization boundary for all private bytes and avoids a second serving stack. The publish gate on learner access is the minimal rule that lets Phase 27 render images without exposing draft quizzes.

## Consequences and tradeoffs

- Images are per-quiz, not per-course reusable assets; an image used in two quizzes must be uploaded twice. Acceptable for quiz authoring scope.
- Orphaned uploads (never referenced, or row deleted) are reclaimed only by the periodic cleanup sweep with its min-age grace — same tradeoff as every other private artifact.
- The serving URL embeds sequential row ids; they are opaque enough given the authorization check, and no student identifiers are involved.
- SVG and other active content types are excluded by the allowlist — quiz images are raster-only.

## Verification

Implementation verification is recorded in `docs/PROGRESS.md` (P26-02): `apps/quizzes/tests/test_images.py` covers upload type/size/signature validation, staff-only upload, staff-vs-learner serving across draft/published states, outsider 404s, and the referenced-delete guard.
