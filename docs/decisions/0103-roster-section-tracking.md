# ADR 0103: Roster section tracking via LMS sync and LTI launch claims

- Status: Accepted.
- Source: Instructor request — roster sync should capture provider section information where available; LTI courses have no roster-wide section source, so the field stays unknown until a learner launches and a platform-supplied claim updates it.
- Affected phases: LMS provider surface (post-P02), LTI launch flow, course roster page.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Instructors want to see which course section each roster student belongs to. PLAN.md requires roster sync to preserve provider identifiers and flag enrollment/identity changes for review, but says nothing about sections; no provider data was previously modeled.

The two roster paths differ fundamentally:

- **REST adapters** (Canvas, D2L, Moodle, Blackboard) call provider APIs. Canvas enrollments carry `course_section_id`, and `/courses/:id/sections` resolves names; the other providers' current roster calls expose no section/grouping data worth modeling (Moodle "groups" are a different concept and were not requested).
- **LTI** roster comes from NRPS, whose membership object has no section field (IMS spec). The only per-user channel is the signed launch `id_token`, which carries whatever custom claims the platform is configured to send.

## Options considered

1. **Section on `ProviderUser` + `Enrollment.section` text column (selected).** Adapters emit provider section labels; sync stores a display-ready string on the enrollment. Simple, provider-neutral, and sufficient for the roster page.
2. **Normalized `Section` table + FK.** Rejected for now — sections are display/reference data, not a domain entity; no grading or authorization rule consumes them. A table can be added later if section-scoped features appear.
3. **LTI: platform-agnostic standard claim.** None exists — NRPS has no section field and LTI core claims carry only context id/title/label. Rejected as impossible.
4. **LTI: CornMark custom claim `custom.cornmark_section`.** Selected — platforms that support LTI custom parameters (e.g. Canvas custom parameters) can be configured to send a section id/name; CornMark reads it at launch. Best-effort by nature.
5. **LTI: infer section from NRPS or AGS.** Rejected — neither service exposes section data.

## Decision

- `ProviderUser` gains `sections: tuple[str, ...]` — display-ready section labels (names where the provider resolves them, ids otherwise). Canvas `list_roster` collects each user's `course_section_id` values, resolves names via a cached `/courses/:id/sections` lookup, and emits names (falling back to ids). D2L, Moodle, Blackboard, the fake adapter's unmodified fixtures, and `LtiAdapter` emit empty tuples where no section data exists.
- `Enrollment` gains `section` (`CharField(255)`, blank default) storing the comma-joined section labels. Roster sync updates it on change and sets `needs_review`, matching the existing identity/state-change review rule. Reconciliation does not clear it — a student absent from the roster is already `inactive`.
- On `LtiResourceLinkRequest`, `lti.decode_custom_section(claims)` reads `custom.cornmark_section`; when present, the launching user's learner enrollment in that course (via `learner_enrollment_for`) has `section` updated, with `needs_review` on change. Staff launches and users without an approved learner enrollment are ignored. Deep-linking launches do not update it.
- The roster API exposes `section` on each enrollment; the roster page shows a Section column.

## Rationale

Storing a single display string keeps the feature cheap and honest: providers disagree on section identity (Canvas ids vs names vs nothing), and no downstream rule needs a stable key yet. Flagging changes for review preserves the PLAN.md invariant that roster-observed changes surface to instructors rather than silently rewriting records. The LTI claim path reuses the already-verified, already-parsed launch claims and the existing learner-enrollment resolution — no new trust surface beyond what deep-link custom claims already establish (platform-signed, instructor-gated where it matters).

## Consequences and tradeoffs

- **Coverage is provider-dependent.** Only Canvas populates sections today; other REST providers and NRPS leave the field blank. The column renders "—" for unknown.
- **LTI is best-effort and per-launch.** Section appears only for learners who launch the tool *and* only when the platform is configured to send `custom.cornmark_section`; it can go stale between launches and is absent for students who never launch. This is documented as a known limitation, not a bug.
- **Multi-section students** store all labels joined in one string; there is no per-section membership model.
- **Claim trust.** `cornmark_section` is platform-asserted display data — it is never used for authorization, matching how context title/label are treated.
- **Migration.** Adds one nullable-equivalent (`blank`) column to `enrollments`; no backfill — existing rows show unknown until the next sync/launch.
- **Docs** — `docs/lti-platform-setup.md` documents the custom-parameter configuration; `docs/PROGRESS.md` and this index updated.
