# ADR 0028: Rubric copy semantics (P05-02)

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §5 tasks ("copying rubrics only from courses the instructor can access; copy structure into new IDs; reject incompatible scoring settings") and Phase 5 gate; issue [#33 (P05-02)](https://github.com/psybers/cornmark/issues/33); user-approved choices (replace-entire-rubric, member-readable sources, mode-conflict-only rejection).
- Affected phases: 5 (rubric builder; the Phase 5 gate's "order survives copying" and "unauthorized copying fails" criteria).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Instructors reuse rubric layouts across assignments and courses.
P05-02 must let them copy a leaf question's rubric into another leaf's
draft configuration, with course-scoped authorization and rejection of
incompatible scoring settings.

Three choices were consequential: what "copy" does to the target's
existing rubric, which source courses are eligible, and what counts as
"incompatible scoring settings".

## Options considered

- **Merge/append entries** — preserves target work but produces
  ambiguous mixed-mode layouts and complicates order guarantees.
- **Entries-only copy** — leaves target mode/bounds untouched; the
  copied signed items could violate the target's mode.
- **Replace entire rubric** (user-selected) — target entries are
  replaced by fresh-ID copies of the source tree and the source's
  mode/bounds/dormant base are copied too, giving one coherent result.
- **Source scope**: member-readable courses (user-selected, consistent
  with rubric GET being member-scoped) vs instructor-role-only sources.
- **Compatibility**: mode conflicts only (user-selected) vs any config
  mismatch vs always-overwrite.

## Decision

`POST .../outline/questions/{id}/rubric/copy/` with
`{source_course_id, source_assignment_id, source_question_id}` calls
`services.copy_rubric`, which under both assignment row locks (pk order):

- requires the target leaf to be a draft (published → 409, same lock as
  other rubric mutations) and leaf-scoped;
- requires membership in the source course (any role — member-readable,
  matching rubric read scope); non-members get 404 like unrelated users;
- rejects a scoring-mode mismatch between target and source — PLAN.md
  requires incompatible scoring settings be rejected until resolved,
  and the approved reading (recorded in PLAN.md Phase 5) defines
  incompatibility as a mode mismatch; manual mode on either side is
  rejected because manual scoring has no rubric structure to copy or
  receive. The instructor resolves a mismatch by aligning the target
  mode via the rubric config PATCH, then retrying;
- deletes the target's entries and clones the source item/group tree
  into fresh IDs preserving sibling order and parent structure;
- copies `scoring_mode` (guaranteed equal at this point),
  `manual_base`, `allow_negative`, `allow_over_max`, then re-validates
  the effective base against the *target* leaf's points and copied
  flags — incompatible settings (e.g. a dormant base exceeding the
  target maximum without `allow_over_max`) reject the entire copy
  atomically.

The UI exposes a "Copy rubric…" picker in the per-leaf `RubricPanel`:
course → assignment → leaf-question selects populated from the
member-scoped list/outline endpoints, with a replace-semantics warning.

## Rationale

Replace-entire-rubric gives the instructor a predictable result — the
target ends up identical in structure to the source — and sidesteps
merge semantics PLAN.md does not define. Member-readable sources match
the existing read authorization (rubric GET is already member-scoped);
the write side stays instructor-only on the target. Mode-mismatch-only
rejection keeps the rule explainable and satisfies PLAN.md's "reject
incompatible scoring settings until resolved": sign consistency is
guaranteed by construction (copied entries always match the copied
mode), and the only remaining incompatibility — a dormant manual base
vs the target's bounds — is caught by re-validation. PLAN.md Phase 5
was amended to record this approved narrowing of "incompatible scoring
settings."

## Consequences and tradeoffs

- Copying is destructive to the target's existing rubric by design;
  the UI warns explicitly and the operation is atomic (all-or-nothing).
- A source's dormant `manual_base` is copied; if it violates the
  target's bounds the whole copy is rejected — the instructor must
  adjust the source base/flags or the target leaf maximum first.
- Manual-mode questions can neither donate nor receive rubrics; there
  is no structure to copy.
- A scoring-mode mismatch (e.g. additive target, deductive source)
  rejects with an actionable error until the instructor aligns the
  target mode via the rubric config PATCH — this is the PLAN.md
  "until resolved" path. Note the resolution may require clearing
  sign-incompatible entries first, since mode switches re-validate
  entry signs.
- Bounds flags (`allow_negative`/`allow_over_max`) and the dormant
  `manual_base` are *not* treated as incompatible settings — they are
  copied with the rubric; only the base's compatibility with the
  target leaf's maximum is re-validated.
- Cross-course copies lock two assignments; pk-ordered locking avoids
  deadlock. Same-course copies are a degenerate case of the same path.
- Copy does not copy the question title/points — only rubric
  configuration, per the issue's "rubric structure" scope.
- Published *sources* are copyable (read-only reference); published
  *targets* reject with 409 until unpublished.

## Verification

- `pytest apps/assignments` — 66 passed (6 copy tests: structure/
  order/new-ID preservation, mode-mismatch rejection and resolution,
  manual-mode rejection both sides, non-leaf source,
  incompatible-base atomic rejection, API authz matrix).
- Frontend: 48 vitest tests (2 new picker tests); tsc/lint/build clean.
- OpenAPI + `schema.d.ts` regenerated; drift check clean post-commit.
- Live browser evidence deferred to the P05-GATE run.

## References

- [PLAN.md](../../PLAN.md) §5, Phase 5 gate.
- ADR 0027 (rubric model this copies), ADR 0026 (publication lock the
  target copy respects).
- `backend/apps/assignments/services.py::copy_rubric`,
  `frontend/src/components/RubricPanel.tsx`.
- Issue [#33](https://github.com/psybers/cornmark/issues/33).
- Phase evidence: [docs/PROGRESS.md](../PROGRESS.md).

## Affected gates

Phase 5 gate criteria "grouped/standalone items retain order after
copying" and "unauthorized copying fails" — implementation evidence
recorded; gate verdict belongs to P05-GATE (#35).
