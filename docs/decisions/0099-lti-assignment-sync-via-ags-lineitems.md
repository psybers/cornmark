# ADR 0099: LTI assignment sync via AGS lineitems

- Status: Accepted.
- Source: Live Canvas verification — instructors expect the same "sync assignments → map exam/quiz/project" flow as REST providers; ADR 0096's "no adoptable assignment list" assumption left LTI courses with "No unmapped LMS assignments are available."
- Affected phases: LMS provider surface (post-P02), grade export path.
- Supersedes: None.
- Superseded by: None.
- Amends: [ADR 0096](0096-lti-1-3-tool-provider.md) — the "Assignments & grade passback" paragraph's claim that LTI has no provider-side assignment list is superseded; the rest of ADR 0096 stands.
- Amended by: [ADR 0101](0101-cornmark-native-unlinked-assignments.md) — AGS lineitems may claim a CornMark-native unlinked assignment via the deep-link `lineItem.resourceId`.

## Context and problem

ADR 0096 assumed AGS lineitems are purely tool-created, so `LtiAdapter.list_assignments` only returned `LtiLineItem` rows CornMark itself had POSTed — meaning metadata sync never imported platform assignments and the exam/quiz/project "unmapped LMS assignments" picker stayed empty for LTI courses.

In practice platforms expose their gradable assignments **as** AGS lineitems: Canvas's `GET {lineitems_url}` returns one lineitem per assignment (`id` = lineitem URL, `label` = assignment name, `scoreMaximum` = points). The lineitem `id` is exactly the URL `update_grade` already POSTs scores to, so the platform list is adoptable after all — it just needed an `LtiLineItem` anchor per lineitem so the 255-char `external_assignment_id` cap still holds.

## Options considered

1. **Keep tool-created-only lineitems; add a separate "adopt platform assignment" endpoint** (the ADR 0096 design). Rejected — it forces instructors to create assignments in CornMark and push them out, the reverse of every other provider's flow, and still can't see platform-side assignments.
2. **`GET` the AGS lineitems collection in `list_assignments`, anchoring each lineitem to an `LtiLineItem` row (selected).** The emitted `provider_assignment_id` stays `lti-li-<pk>`, so sync upserts `Assignment` rows, the unmapped-assignment pickers work unchanged, and `update_grade` resolves the same key to the same lineitem URL.

## Decision

`LtiAdapter.list_assignments` now calls `ags_lineitems(link)` — a `GET` on the link's cached `ags_lineitems_url` with `lineitem`/`lineitem.readonly` service scopes — and maps each returned lineitem:

- `get_or_create(LtiLineItem, link=link, lineitem_id=<lineitem id URL>)`, refreshing `label`/`score_maximum` when the platform values change (new `UniqueConstraint(link, lineitem_id)`).
- Emits `ProviderAssignment(provider_assignment_id="lti-li-<pk>", name=label, points_possible=scoreMaximum, published=True)`.
- Back-fills `LtiLineItem.assignment` once the synced `Assignment` row exists.

The existing `POST /courses/<id>/lti/lineitems/` endpoint still works for tool-created lineitems; those appear in the same GET response and dedupe to the same `LtiLineItem` row.

## Rationale

This makes LTI behave identically to REST providers: assignment sync populates `Assignment` rows, instructors map exams/quizzes/projects onto unmapped ones, and grade passback flows through the unchanged `update_grade` → AGS `/results` path. No new endpoints, models-of-record, or frontend changes were needed — only the adapter's source of truth changed.

## Consequences and tradeoffs

- **Published state is unknown.** AGS lineitems carry no published flag, so `published=True` always; an instructor could map an unpublished platform assignment. Accepted v1 limitation (Canvas does not expose it via AGS).
- **`unlock_at`/`due_at` are not populated** — lineitems don't carry the assignment availability window, so project date prefill gets `None` for LTI courses.
- **Lineitem `scoreMaximum` precision** is stored quantized to 2 decimals on `LtiLineItem`, while the raw value flows to sync so the ADR 0015 >2-decimal rejection still applies per record.
- **Malformed platform lineitems are skipped, not fatal.** Lineitems with missing/unparseable/non-finite `scoreMaximum`, off-host or overlong `id` URLs, or duplicate ids are dropped per-record so one bad platform row cannot fail the whole course sync; they simply never become `Assignment` rows.
- **Orphaned `LtiLineItem` rows** persist if a platform deletes a lineitem — sync never deletes absent records (same upsert-only semantics as other providers); grade writes to a deleted lineitem surface as provider errors at export.
- **Scope requirement:** the platform token now needs `lineitem`/`lineitem.readonly` in addition to `score` for passback; developer keys already requesting AGS scopes cover this.
- Affected docs: `docs/lti-platform-setup.md` (assignment sync + grade passback sections), `docs/PROGRESS.md`.
