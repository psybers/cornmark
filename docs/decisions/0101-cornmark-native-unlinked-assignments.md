# ADR 0101: CornMark-native unlinked assignments and LTI assignment linking

- Status: Accepted.
- Source: Instructor requirement — LTI courses need CornMark-side assignment creation before any LMS counterpart exists, with later linking via LTI deep link; LMS grade export and submission import stay disabled while unlinked.
- Affected phases: LMS provider surface (post-P02), LTI launch/deep-link flow, assignment model.
- Supersedes: None.
- Superseded by: None.
- Amends: [ADR 0099](0099-lti-assignment-sync-via-ags-lineitems.md) — AGS lineitems may now claim a CornMark-native assignment via the deep-link `lineItem.resourceId`; [ADR 0100](0100-context-aware-lti-deep-linking.md) — the linked-context auto-complete is replaced by an assignment-linking picker step.

## Context and problem

ADR 0099 syncs platform assignments/lineitems into CornMark `Assignment` rows, so every CornMark assignment corresponds to an existing LMS object. Instructors running LTI courses, however, want to design CornMark content (exam, quiz, PDF assignment, code project) *before* the platform assignment exists — e.g. building a quiz inside CornMark and only then surfacing it in the LMS gradebook. Two gaps followed:

1. **No CornMark-native assignment.** `Assignment.external_assignment_id` is non-null and sync-owned; there was no way to create an assignment that provider sync would not own or delete.
2. **No assignment-level deep link.** ADR 0100's picker only chose a *course*; an already-linked context auto-completed the deep link with no way to say *which* CornMark assignment the new platform placement should represent.

## Options considered

1. **Nullable `external_assignment_id` + `lms_linked` flag.** Rejected — a null external id would ripple through every provider-id comparison, export destination, and sync upsert path.
2. **Separate `LocalAssignment` model.** Rejected — duplicates the entire assignment surface (submissions, outline, feature profiles) for no benefit; all CornMark features key off `Assignment`.
3. **Generated local key + `lms_linked` flag (selected).** Unlinked rows keep a non-null `external_assignment_id` (`cm-local-<uuid>`) that provider sync never emits, so the existing `unique(course, external_assignment_id)` constraint and upsert-only sync are preserved unchanged. `lms_linked=False` marks the link state explicitly.
4. **Link via platform-initiated lineitem creation only.** Rejected — platforms that support AGS deep-link `lineItem` declarations create the gradebook column as part of the same deep-link operation; requiring a second CornMark-side "create lineitem" step is redundant and unavailable on platforms without that endpoint flow.

## Decision

- **`Assignment.lms_linked`** (`BooleanField`, default `True`; existing rows backfill as linked). CornMark-native assignments are created only for LTI-linked courses via `POST /api/v1/courses/<id>/assignments/local/` (instructor-only) or inline in the deep-link picker; both go through `apps.lms.services.create_unlinked_assignment`, which requires `course.lti_link` and writes `external_assignment_id = "cm-local-<uuid>"`, `lms_linked=False`.
- **Deep-link picker gains an assignment step.** `LtiDeepLinkCoursesView` returns `mode="assignment"` when the signed picker state's `(deployment, context_id)` is bound to a course the launching user instructs; `GET lti/deep-link/assignments/` lists that course's `lms_linked=False` assignments. `LtiDeepLinkCompleteView` accepts `assignment_id` (existing unlinked) or `new_assignment` (name + points, created unlinked then returned). Unlinked contexts keep the course picker unchanged.
- **Content item carries the binding.** The returned `ltiResourceLink` echoes `custom.cornmark_course_id` and `custom.cornmark_assignment_id`, and — when the platform's deep-linking settings advertise `accept_lineitem` — an AGS `lineItem` declaration (`label`, `scoreMaximum`, `resourceId = "cornmark-assignment-<pk>"`, `tag = "cornmark"`).
- **Two converging bind paths.** (a) *Launch:* `_bind_custom_assignment` on `LtiResourceLinkRequest` resolves the custom assignment id, verifies course membership and instructor role, resolves the launch's AGS lineitem (`endpoint.lineitem` per spec, `lineitem.id` fallback), and binds. (b) *Sync:* `LtiAdapter.list_assignments` reads each lineitem's `resourceId`; a `cornmark-assignment-<pk>` value claims the matching unlinked assignment via the same `lti.bind_assignment_to_lineitem` operation.
- **`bind_assignment_to_lineitem`** atomically sets `external_assignment_id = "lti-li-<pk>"`, `lms_linked=True`, anchors `LtiLineItem.assignment`, and deletes an *unclaimed* synced placeholder for the same lineitem. A placeholder is unclaimed only when it has `ingestion_mode="lms_submissions"` and no submissions, outline questions, exam packets, config revisions, answer configs/runs, review approvals, export batches, or bound feature profile (exam template, quiz, PDF assignment, code project, grade release, outline publication). Any real content raises `LMSProviderError` — a conflict is never silently merged.
- **LMS-dependent behavior is gated on `lms_linked`.** `_export_destination` returns `None` for unlinked assignments in grading, projects, and quizzes export paths (existing start/recheck logic then refuses with a not-linked error); `_submission_import_item_keys` and the locked `sync_submission_import` recheck exclude unlinked assignments. Everything else — setup, uploads/scans, grading, review, CSV downloads — works unchanged. Unlinked assignments default to `published=True` (no LMS visibility flag exists).
- **Launch landing** resolves the custom assignment id when the lineitem claim is absent or unbound, so the first instructor launch lands on the assignment's setup page.
- **Claim parsing fix:** `lineitem_id_from_claims` now reads the single lineitem URL from the AGS `.../claim/endpoint` object's `lineitem` field per spec, keeping the non-standard `.../claim/lineitem` object as fallback.

## Rationale

Keeping `external_assignment_id` non-null avoids touching every provider-id code path, while the generated `cm-local-` prefix makes local rows impossible to confuse with provider ids and invisible to upsert sync. Binding through the platform's own lineitem (declared at deep-link time, echoed at launch, or claimed at AGS sync) means the gradebook column and the CornMark assignment converge on one `LtiLineItem` anchor — the same identity model ADR 0099 established — rather than inventing a second linkage. The placeholder rule preserves the "never silently overwrite grading data" invariant from PLAN.md §3.

## Consequences and tradeoffs

- **Bind is instructor-only and best-effort at launch.** `_bind_custom_assignment` logs and ignores failures so a launch still lands; a failed bind can be retried by relaunching or by the next AGS sync claiming the `resourceId`. Learners can never trigger a bind.
- **Sync claim failure is skipped, not fatal.** A `resourceId` conflicting with real CornMark content causes that lineitem to be skipped for that sync pass (no duplicate assignment is upserted); the conflict surfaces as a missing synced assignment rather than data loss.
- **Unlinked rows survive sync.** Provider sync is upsert-only and never emits `cm-local-` ids, so local assignments are never deleted or renamed by sync.
- **UX.** The picker shows unlinked assignments (including ones already configured with exam/quiz/PDF/project content — linking is independent of feature setup) plus a create-new form; the course overview shows an "Unlinked" badge and a "New assignment" action for LTI courses; setup page offers all four content types including the previously missing Quiz option.
- **Migration.** `0022_assignment_lms_linked` adds the column with `default=True`; no backfill needed.
- **Docs** — `docs/lti-platform-setup.md` and `docs/PROGRESS.md` updated; ADR 0099/0100 amended via links above.
