# ADR 0025: Draft outline tree on Assignment with service-enforced invariants

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 (Question model, outline invariants 1–3), Phase 4 tasks and gate; [ARCHITECTURE.md](../../ARCHITECTURE.md) "Configuration and grading"; issue [#29 (P04-01)](https://github.com/psybers/cornmark/issues/29).
- Affected phases: 4 (outline configuration); 5 consumes the draft for publication.
- Supersedes: None.
- Superseded by: None.

## Context and problem

P04-01 must persist the assignment's draft outline — a nested
leaf/parent question tree — and enforce the PLAN.md §3 invariants:
only leaves are graded, parent points derive from descendants and
cannot be edited independently, reparenting cannot create cycles or
cross-assignment references, positions order siblings, and point input
is a bounded two-decimal Decimal. The LMS-total mismatch must be
visible, and TA configuration writes must be rejected.

Open modeling questions: whether questions hang off the `Assignment`
directly or off a configuration-revision entity (PLAN.md §3 lists
"Assignment configuration revision" on Question, and ARCHITECTURE.md
assigns "configuration revisions" to this app), and how sibling
positions stay consistent under the non-deferrable unique constraints
Django allows.

## Options considered

- **Questions FK directly to `Assignment` as the mutable draft;
  publication snapshots into immutable revisions in P05-03.** Minimal
  surface for P04-01; the draft needs no revision machinery until
  publish/unpublish exists.
- **A dedicated draft/published revision entity now, with questions
  scoped to it.** More faithful to the §3 wording up front, but adds an
  entity whose only current state is "draft" and forces every outline
  read/write through a revision lookup before P05 defines revision
  semantics (immutability, unpublish rules, first-save locking).
- **DB-enforced cycle prevention.** Not expressible in PostgreSQL
  constraints; service-layer checks under a row lock are the standard
  approach.

## Decision

`Question` rows FK to `lms.Assignment` directly and constitute the
draft outline. A node is a leaf iff it has no children; `points`
(Decimal 8,2, nullable) is stored only on leaves. Parent/child
structure, positions, and point rules are enforced in
`apps/assignments/services.py` inside `transaction.atomic()` with the
assignment row locked (`select_for_update`), which serializes all
outline edits for that assignment. The API exposes the tree plus a
`summary` (`leaf_total`, `leaf_count`, `points_possible`,
`points_match`) so the LMS-total mismatch is visible now.
Publish-blocking enforcement was originally deferred to P05-03; the
Phase 4 gate deadlock was resolved by [ADR 0026](0026-minimal-outline-publication-guard.md),
which added a minimal publish guard (`OutlinePublication` +
publish/unpublish endpoints rejecting `points_match == false`) ahead
of the full publication model. Immutable published revisions and
complete publish validation remain P05-03 scope.

Specific rules:

- **Positions** are dense per sibling group (top-level included),
  unique via two partial `UniqueConstraint`s (Django cannot defer
  constraints with conditions). Every structural edit rewrites the
  affected groups through park-then-assign (`_POSITION_OFFSET`), so the
  non-deferrable constraints never see transient duplicates.
- **Points on parents**: setting non-null `points` on a node with
  children is rejected. Nesting under a node that still carries points
  is also rejected — the caller must clear `points` explicitly first,
  so no configured value is silently discarded.
- **Cycles/cross-assignment**: reparenting rejects the node itself,
  its descendants, and any parent id that does not resolve inside the
  same assignment's outline (no cross-scope existence leak).
- **Subtree delete** requires `?confirm_subtree=true` when descendants
  exist; each node exposes `descendant_count` for the P04-02 deletion
  preview.
- **Reads** are open to any course member (instructors and TAs); all
  mutations are instructor-only. Mutations return the fresh outline
  document so the editor never reconciles partial state.
- **API shape**: the outline is a flat depth-first node list carrying
  `parent_id`, `depth`, `position`, derived `total_points`, and
  `descendant_count`, plus a `summary` block — clients rebuild the tree
  themselves. A nested payload was rejected because recursive OpenAPI
  components do not generate usable TypeScript client types.

## Rationale

The draft-on-assignment model matches how the outline is actually
edited (continuously, before publication) and defers revision
machinery to the phase that defines it (P05-03), avoiding speculative
schema. Service-layer enforcement under the assignment lock is the
only viable mechanism for tree invariants and matches the established
service-boundary pattern. Rejecting rather than auto-clearing parent
points keeps point values explicit — consistent with the project's
no-silent-mutation conventions.

## Consequences and tradeoffs

- P05-03 must snapshot/copy the draft into immutable configuration
  revisions at publish time and extend publish validation with
  rubric/manual readiness. The gate's "cannot be published" criterion
  is already enforced by the ADR 0026 minimal guard
  (`OutlinePublication` rejects `points_match == false` and locks draft
  edits while published); P05-03 supersedes that single record with
  revision entities — the current schema deliberately does not
  pre-bake revision linkage, so expect an additive migration then.
- Scoring mode, rubric items/groups, and bounds policy remain P05-01
  scope and are absent from the model; adding them later is additive.
- Outline edits are synchronous request-path work (no Celery job);
  appropriate for small tree mutations. Bulk outline import, if ever
  needed, would be a job.
- The park-then-assign renumbering costs O(group size) writes per
  structural edit; acceptable at outline scale and keeps positions dense
  for stable UI ordering.
- Mutation responses return the whole outline; fine for expected tree
  sizes, revisit if outlines grow large.

## Verification

`apps/assignments/tests/test_outline.py` (17 tests) covers derived
totals and LMS mismatch, dense positions/insert/reorder, subtree moves,
cycle/self/cross-assignment rejection, point validation (negative,
>2dp, non-finite, oversized, parent rejection), subtree-delete
confirmation, and API authorization (login, member read, TA write 403,
non-member 404, cross-assignment/cross-course 404).
