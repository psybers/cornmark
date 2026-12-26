"""Outline services (P04-01, PLAN.md §3).

Owns the draft-outline invariants: questions form one tree per
assignment, parents derive points from descendant leaves, positions are
unique per sibling group, reparenting cannot create cycles or cross
assignment links, and leaf point input is a bounded two-decimal Decimal.

Mutations serialize on the assignment row lock so sibling renumbering
and cycle checks cannot interleave. Authorization (member read,
instructor write) is enforced at the API layer.
"""

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from django.db import transaction
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assignments.models import (
    ConfigurationRevision,
    OutlinePublication,
    Question,
    RubricEntry,
)
from apps.courses import regrade_windows
from apps.courses.models import Course
from apps.lms.assignment_points import (
    MAX_POINTS,
    POINT_QUANTUM,
    update_unlinked_assignment_points_possible,
)
from apps.lms.models import Assignment
from config.exceptions import ConflictError

ZERO = Decimal("0")

# Parked positions must exceed any real sibling index (groups are far
# smaller than this) so phase-1 writes can never collide with live
# positions; phase-2 then assigns dense finals. The per-group unique
# constraints are non-deferrable, so every rewrite goes through
# ``_rewrite_positions``.
_POSITION_OFFSET = 10_000_000


def _validate_points(points: Any) -> Decimal | None:
    """Reject non-decimal, negative, non-finite, or >2dp point input."""
    if points is None:
        return None
    if isinstance(points, str):
        try:
            points = Decimal(points)
        except InvalidOperation:
            raise exceptions.ValidationError(
                {"points": "Points must be a decimal number."}
            ) from None
    if not isinstance(points, Decimal) or not points.is_finite():
        raise exceptions.ValidationError({"points": "Points must be a decimal number."})
    if points < 0:
        raise exceptions.ValidationError({"points": "Points cannot be negative."})
    if points != points.quantize(POINT_QUANTUM):
        raise exceptions.ValidationError({"points": "Points allow at most two decimal places."})
    if points > MAX_POINTS:
        raise exceptions.ValidationError({"points": "Points exceed the supported maximum."})
    return points.quantize(POINT_QUANTUM)


def _lock_assignment(assignment: Assignment) -> None:
    Assignment.objects.select_for_update().get(pk=assignment.pk)


def _lock_quiz_or_project_profile(assignment: Assignment) -> None:
    """Serialize quiz/project maximum edits with learner-work creation."""
    for relation in ("quiz", "code_project"):
        profile = getattr(assignment, relation, None)
        if profile is not None:
            type(profile).objects.select_for_update().get(pk=profile.pk)


def update_assignment_regrade_window(
    *,
    assignment: Assignment,
    regrade_request_window_days: Any = None,
    regrade_request_window_days_set: bool = False,
    regrade_request_window_unlimited: bool | None = None,
    regrade_request_window_unlimited_set: bool = False,
    points_possible: Any = None,
    points_possible_set: bool = False,
) -> Assignment:
    """Apply the exam/assignment regrade-request window override.

    ``days=None`` with the set flag clears the override so the assessment
    inherits the course default live; ``0`` disables requests and a
    positive value sets a whole-day window. ``unlimited`` is independent
    and wins over the day count while set.
    """
    with transaction.atomic():
        _lock_quiz_or_project_profile(assignment)
        locked = Assignment.objects.select_for_update().get(pk=assignment.pk)
        fields: list[str] = []
        if regrade_request_window_days_set:
            locked.regrade_request_window_days = regrade_windows.validate_regrade_window_days(
                regrade_request_window_days, field="regrade_request_window_days"
            )
            fields.append("regrade_request_window_days")
        if regrade_request_window_unlimited_set:
            locked.regrade_request_window_unlimited = bool(regrade_request_window_unlimited)
            fields.append("regrade_request_window_unlimited")
        if points_possible_set:
            updated_assignment = update_unlinked_assignment_points_possible(
                assignment=locked,
                points_possible=points_possible,
            )
            locked.points_possible = updated_assignment.points_possible
        if fields:
            locked.save(update_fields=fields)
        return locked


def update_assignment_grading_setup_edit_policy(
    *, assignment: Assignment, policy: str | None, policy_set: bool
) -> Assignment:
    """Apply the assignment grading-setup authoring override.

    ``None`` clears the override so the assignment inherits the course
    policy live. Validation of the choice belongs to the API serializer;
    the service only owns the row-locking write.
    """
    if not policy_set:
        return assignment
    with transaction.atomic():
        locked = Assignment.objects.select_for_update().get(pk=assignment.pk)
        locked.grading_setup_edit_policy = policy
        locked.save(update_fields=["grading_setup_edit_policy"])
        return locked


def _ensure_unpublished(assignment: Assignment) -> None:
    """Reject draft edits while grading setup is published.

    Unpublish first (allowed until grading exists — the grading-aware
    guard is P05-03/P06 scope, ADR 0026). Quiz-linked assignments carry
    their own question model (M8) and never use the exam outline.
    """
    if hasattr(assignment, "quiz"):
        raise ConflictError("Quiz assignments do not use the exam outline.")
    if OutlinePublication.objects.filter(assignment=assignment).exists():
        raise ConflictError("Unpublish the grading setup before editing the outline.")


def _rubric_entries_editable(assignment: Assignment) -> bool:
    """Guard rubric-entry mutations; True means post-grading amendment mode.

    Unpublished drafts edit freely. While published but before grading
    begins, entries still require unpublish-first like every other
    configuration mutation. Once grading has begun the publication is
    locked, but score-neutral amendments stay available: graders select
    rubric items by row id and every save recomputes from the live
    entries, so *adding* entries and renaming/reordering existing ones
    cannot change any persisted score. Points, reparenting, and
    deletion stay locked because they would alter or invalidate saved
    results (PLAN.md §3, ADR 0067).
    """
    if not OutlinePublication.objects.filter(assignment=assignment).exists():
        return False
    assignment.refresh_from_db()
    if not _grading_started(assignment):
        raise ConflictError("Unpublish the grading setup before editing the outline.")
    return True


def _load_nodes(assignment_id: int) -> dict[int, Question]:
    return {
        q.id: q
        for q in Question.objects.filter(assignment_id=assignment_id).order_by("position", "id")
    }


def _children_map(nodes: dict[int, Question]) -> dict[int | None, list[Question]]:
    children: dict[int | None, list[Question]] = {}
    for node in nodes.values():
        children.setdefault(node.parent_id, []).append(node)
    for group in children.values():
        group.sort(key=lambda n: (n.position, n.id))
    return children


def leaf_questions_in_outline_order(assignment_id: int) -> list[Question]:
    """Leaf questions (no children) in outline pre-order.

    Parents are traversed but not returned; siblings sort by
    ``(position, id)`` within their group — the same order
    ``outline_document`` emits. ``position`` is only meaningful per
    sibling group, so a flat ``order_by("position")`` would interleave
    unrelated branches. Nodes unreachable from a root (which the
    service layer prevents) are appended in ``(position, id)`` order so
    no question is silently dropped.
    """
    nodes = _load_nodes(assignment_id)
    children = _children_map(nodes)
    ordered: list[Question] = []
    seen: set[int] = set()

    def visit(node: Question) -> None:
        seen.add(node.id)
        kids = children.get(node.id)
        if not kids:
            ordered.append(node)
            return
        for child in kids:
            visit(child)

    for root in children.get(None, []):
        visit(root)
    leftovers = [n for n in nodes.values() if n.id not in seen and not children.get(n.id)]
    ordered.extend(sorted(leftovers, key=lambda n: (n.position, n.id)))
    return ordered


def _is_descendant(
    ancestor: Question, node: Question, children: dict[int | None, list[Question]]
) -> bool:
    """True when ``node`` sits anywhere below ``ancestor`` in the tree."""
    stack = [ancestor.id]
    seen = {ancestor.id}
    while stack:
        for child in children.get(stack.pop(), []):
            if child.id == node.id:
                return True
            if child.id not in seen:
                seen.add(child.id)
                stack.append(child.id)
    return False


class _PositionedNode(Protocol):
    """Structural type shared by Question and RubricEntry tree nodes."""

    id: int
    position: int

    def save(self, *args: Any, **kwargs: Any) -> None: ...


def _subtree_ids(
    node: _PositionedNode,
    children: Mapping[int | None, Sequence[_PositionedNode]],
) -> set[int]:
    result: set[int] = set()
    stack = list(children.get(node.id, []))
    while stack:
        current = stack.pop()
        if current.id not in result:
            result.add(current.id)
            stack.extend(children.get(current.id, []))
    return result


def _resolve_parent(
    assignment: Assignment, parent_id: int | None, nodes: dict[int, Question]
) -> Question | None:
    """Return the parent node, enforcing same-assignment scoping.

    A parent id that does not resolve inside this assignment's outline
    is rejected without revealing whether it exists elsewhere.
    """
    if parent_id is None:
        return None
    parent = nodes.get(parent_id)
    if parent is None or parent.assignment_id != assignment.id:
        raise exceptions.ValidationError(
            {"parent_id": "Parent question not found in this outline."}
        )
    return parent


def _rewrite_positions(members: list[_PositionedNode]) -> None:
    """Assign dense positions ``0..n-1`` to one sibling group, in order.

    ``members`` must be the complete desired membership of the group.
    Phase 1 parks every member at ``_POSITION_OFFSET + i`` (injective,
    and clear of any real position), phase 2 writes the dense finals —
    so the non-deferrable per-group unique constraint never sees a
    transient duplicate.
    """
    for i, node in enumerate(members):
        node.position = _POSITION_OFFSET + i
        node.save(update_fields=["position"])
    for i, node in enumerate(members):
        node.position = i
        node.save(update_fields=["position", "updated_at"])


def _has_rubric_config(question: Question) -> bool:
    """True when a leaf carries rubric configuration worth preserving.

    A leaf that gains a child becomes a parent; rubric config is
    leaf-scoped, so the transition is rejected rather than stranding
    (or silently discarding) the configuration. Course-default values
    that were inherited at creation and never explicitly configured do
    not count — they are not instructor choices worth preserving.
    """
    inherited_only = question.rubric_defaults_inherited and question.manual_base is None
    if not inherited_only and (
        question.scoring_mode != "additive"
        or question.manual_base is not None
        or question.allow_negative
        or question.allow_over_max
    ):
        return True
    return RubricEntry.objects.filter(question=question).exists()


def create_question(
    *,
    assignment: Assignment,
    title: str,
    points: Any = None,
    parent_id: int | None = None,
    position: int | None = None,
) -> Question:
    """Create a node in the assignment's outline.

    ``position`` is an index within the target sibling group; ``None``
    appends. A parent that still carries leaf points rejects the new
    child — callers must clear ``points`` explicitly first so no point
    value is silently discarded (parent totals are derived).
    """
    clean_points = _validate_points(points)
    with transaction.atomic():
        _lock_assignment(assignment)
        _ensure_unpublished(assignment)
        nodes = _load_nodes(assignment.id)
        parent = _resolve_parent(assignment, parent_id, nodes)
        if parent is not None and parent.points is not None:
            raise exceptions.ValidationError(
                {"parent_id": "Clear the parent's points before adding child questions."}
            )
        if parent is not None and _has_rubric_config(parent):
            raise exceptions.ValidationError(
                {
                    "parent_id": (
                        "Remove the parent's rubric configuration before adding child questions."
                    )
                }
            )
        parent_key = parent.id if parent else None
        course = Course.objects.get(pk=assignment.course_id)

        siblings = _children_map(nodes).get(parent_key, [])
        index = len(siblings) if position is None else max(0, min(int(position), len(siblings)))

        node = Question.objects.create(
            assignment=assignment,
            parent=parent,
            title=title,
            points=clean_points,
            scoring_mode=course.rubric_default_scoring_mode,
            allow_negative=course.rubric_default_allow_negative,
            allow_over_max=course.rubric_default_allow_over_max,
            rubric_defaults_inherited=True,
            # Temporary park value; _rewrite_positions assigns the real
            # dense position immediately after.
            position=_POSITION_OFFSET * 2,
        )
        nodes[node.id] = node
        _rewrite_positions([*siblings[:index], node, *siblings[index:]])
        # ADR 0058: a new leaf applies to every existing exam version
        # by default; instructors opt versions out afterwards.
        from apps.exams.services import sync_applicable_question

        sync_applicable_question(assignment=assignment, question_id=node.id, present=True)
    return node


def update_question(
    *,
    question: Question,
    title: str | None = None,
    points: Any = None,
    points_set: bool = False,
    parent_id: int | None = None,
    parent_set: bool = False,
    position: int | None = None,
    position_set: bool = False,
) -> Question:
    """Apply a partial outline edit under the assignment lock.

    Reparenting rejects cycles (the new parent may not be the node
    itself or one of its descendants). Setting ``points`` on a node that
    already has children is rejected — parent totals cannot be edited
    independently. A node that gains a child elsewhere keeps its own
    points only while it remains a leaf.
    """
    clean_points = _validate_points(points) if points_set else None
    with transaction.atomic():
        _lock_assignment(question.assignment)
        _ensure_unpublished(question.assignment)
        nodes = _load_nodes(question.assignment_id)
        node = nodes[question.id]
        children = _children_map(nodes)

        new_parent = node.parent
        if parent_set:
            new_parent = _resolve_parent(question.assignment, parent_id, nodes)
            if new_parent is not None and (
                new_parent.id == node.id or _is_descendant(node, new_parent, children)
            ):
                raise exceptions.ValidationError(
                    {"parent_id": "Cannot move a question inside itself or its descendants."}
                )
            if new_parent is not None and new_parent.points is not None:
                raise exceptions.ValidationError(
                    {"parent_id": "Clear the parent's points before moving a question under it."}
                )
            if new_parent is not None and _has_rubric_config(new_parent):
                raise exceptions.ValidationError(
                    {
                        "parent_id": (
                            "Remove the parent's rubric configuration before "
                            "moving a question under it."
                        )
                    }
                )

        if points_set:
            if children.get(node.id) and clean_points is not None:
                raise exceptions.ValidationError(
                    {"points": "Parent questions derive points from their children."}
                )
            # A leaf maximum is the manual base's upper bound (invariant
            # 6); lowering it must not strand a stored base — reject so the
            # instructor adjusts the base or allow_over_max first.
            if node.manual_base is not None:
                _validate_manual_base(
                    node.manual_base,
                    allow_negative=node.allow_negative,
                    allow_over_max=node.allow_over_max,
                    leaf_max=clean_points,
                )
            node.points = clean_points
        if title is not None:
            node.title = title

        if parent_set or position_set:
            old_parent_id = node.parent_id
            target_parent_id = new_parent.id if new_parent else None
            target_siblings = [s for s in children.get(target_parent_id, []) if s.id != node.id]
            if position_set and position is not None:
                index = max(0, min(int(position), len(target_siblings)))
            else:
                index = len(target_siblings)

            node.parent = new_parent
            # Park in the target scope so the parent change cannot
            # transiently duplicate a sibling's position; the rewrite
            # below assigns the real dense position.
            node.position = _POSITION_OFFSET * 2
            fields = {"parent", "position", "updated_at"}
            if title is not None:
                fields.add("title")
            if points_set:
                fields.add("points")
            node.save(update_fields=fields)

            _rewrite_positions([*target_siblings[:index], node, *target_siblings[index:]])
            if old_parent_id != target_parent_id:
                _rewrite_positions([s for s in children.get(old_parent_id, []) if s.id != node.id])
        else:
            fields = {"updated_at"}
            if title is not None:
                fields.add("title")
            if points_set:
                fields.add("points")
            node.save(update_fields=fields)
    return node


def delete_question(*, question: Question, confirm_subtree: bool = False) -> int:
    """Delete a node and its descendants; returns the descendant count.

    Deleting a parent removes its whole subtree, so callers must pass
    ``confirm_subtree=True`` after an explicit impact confirmation when
    descendants exist (Phase 4 gate; the UI preview is P04-02).
    """
    with transaction.atomic():
        _lock_assignment(question.assignment)
        _ensure_unpublished(question.assignment)
        nodes = _load_nodes(question.assignment_id)
        node = nodes[question.id]
        children = _children_map(nodes)
        subtree = _subtree_ids(node, children)
        if subtree and not confirm_subtree:
            raise exceptions.ValidationError(
                {
                    "detail": (
                        f"This question has {len(subtree)} descendant "
                        "question(s); confirm subtree deletion."
                    )
                }
            )
        parent_id = node.parent_id
        # Leaf ids leaving the outline must leave every version's
        # applicable set too (ADR 0058).
        leaf_ids = [nid for nid in subtree | {node.id} if nid in nodes and not children.get(nid)]
        node.delete()
        nodes.pop(node.id, None)
        _rewrite_positions([s for s in children.get(parent_id, []) if s.id != node.id])
        from apps.exams.services import sync_applicable_question

        for leaf_id in leaf_ids:
            sync_applicable_question(
                assignment=question.assignment, question_id=leaf_id, present=False
            )
    return len(subtree)


def _fill_totals(
    node: Question,
    children: dict[int | None, list[Question]],
    totals: dict[int, tuple[Decimal, int]],
) -> tuple[Decimal, int]:
    """Post-order fill of ``(subtree leaf-point total, descendant count)``."""
    kids = children.get(node.id, [])
    if not kids:
        totals[node.id] = (node.points or ZERO, 0)
        return totals[node.id]
    total = ZERO
    count = 0
    for child in kids:
        child_total, child_count = _fill_totals(child, children, totals)
        total += child_total
        count += 1 + child_count
    totals[node.id] = (total, count)
    return totals[node.id]


def _decimal_str(value: Decimal) -> str:
    return str(value.quantize(POINT_QUANTUM))


def outline_document(
    assignment: Assignment,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return the outline as a flat depth-first node list plus summary.

    Nodes carry ``parent_id`` and ``depth`` so clients can rebuild the
    tree; ordering is pre-order (each parent precedes its children,
    siblings by position). ``total_points`` is the derived leaf-point
    sum of the subtree and ``descendant_count`` supports delete-impact
    previews.
    """
    nodes = _load_nodes(assignment.id)
    children = _children_map(nodes)
    totals: dict[int, tuple[Decimal, int]] = {}
    for root in children.get(None, []):
        _fill_totals(root, children, totals)

    # Rubric readiness (P05-03): a leaf is publish-ready when it is
    # manual-scored or has at least one rubric *item* — groups alone
    # organize but do not satisfy readiness. One aggregate query.
    leaf_ids = [n.id for n in nodes.values() if not children.get(n.id)]
    item_leaf_ids = (
        set(
            RubricEntry.objects.filter(
                question_id__in=leaf_ids, kind=RubricEntry.Kind.ITEM
            ).values_list("question_id", flat=True)
        )
        if leaf_ids
        else set()
    )
    leaf_states: dict[int, tuple[str, bool, bool]] = {
        node.id: (
            node.scoring_mode,
            node.manual_base is not None,
            node.id in item_leaf_ids,
        )
        for node in nodes.values()
        if not children.get(node.id)
    }

    def rubric_ready(node: Question) -> bool | None:
        if children.get(node.id):
            return None
        mode, manual_base_set, has_item = leaf_states[node.id]
        if mode == "manual":
            return manual_base_set
        return has_item

    flat: list[dict[str, Any]] = []

    def visit(node: Question, depth: int) -> None:
        total, count = totals[node.id]
        flat.append(
            {
                "id": node.id,
                "parent_id": node.parent_id,
                "title": node.title,
                "points": _decimal_str(node.points) if node.points is not None else None,
                "position": node.position,
                "depth": depth,
                "total_points": _decimal_str(total),
                "descendant_count": count,
                "rubric_ready": rubric_ready(node),
            }
        )
        for child in children.get(node.id, []):
            visit(child, depth + 1)

    for root in children.get(None, []):
        visit(root, 0)

    leaf_total = sum((totals[n.id][0] for n in children.get(None, [])), ZERO)
    leaf_count = sum(1 for n in nodes.values() if not children.get(n.id))
    possible = assignment.points_possible
    summary: dict[str, Any] = {
        "leaf_total": _decimal_str(leaf_total),
        "leaf_count": leaf_count,
        "question_count": len(nodes),
        "points_possible": _decimal_str(possible) if possible is not None else None,
        "points_match": possible is not None and leaf_total == possible,
    }
    summary["publish_blockers"] = _publication_blockers(
        flat, summary, leaf_states, lms_linked=assignment.lms_linked
    )
    return flat, summary


def _publication_blockers(
    questions: list[dict[str, Any]],
    summary: dict[str, Any],
    leaf_states: dict[int, tuple[str, bool, bool]],
    *,
    lms_linked: bool,
) -> list[str]:
    """Collect publish-blocking problems (PLAN.md §3 publish rule, P05-03).

    A publishable setup needs at least one positive-point leaf, every
    leaf pointed and rubric-ready (manual-scored with a base score or
    >=1 rubric item), and a leaf total exactly equal to the assignment maximum
    — the Phase 4 gate's "mismatch cannot be published" plus the Phase 5
    gate's "incomplete leaves fail" criteria.
    """
    problems: list[str] = []
    if summary["leaf_count"] == 0:
        problems.append("the outline has no leaf questions")
    missing = sum(1 for q in questions if q["descendant_count"] == 0 and q["points"] is None)
    if missing:
        problems.append(f"{missing} leaf question(s) have no points")
    if Decimal(summary["leaf_total"]) <= ZERO:
        problems.append("the outline has no positive-point leaf")
    manual_missing = sum(
        1
        for mode, manual_base_set, _has_item in leaf_states.values()
        if mode == "manual" and not manual_base_set
    )
    if manual_missing:
        problems.append(f"{manual_missing} manual-scored leaf question(s) have no base score")
    unready = sum(
        1
        for mode, _manual_base_set, has_item in leaf_states.values()
        if mode != "manual" and not has_item
    )
    if unready:
        problems.append(
            f"{unready} leaf question(s) have no rubric items and are not manual-scored"
        )
    if not summary["points_match"]:
        possible = summary["points_possible"] or "unknown"
        maximum_label = "LMS maximum points" if lms_linked else "maximum points"
        problems.append(
            f"leaf total {summary['leaf_total']} does not match the {maximum_label} {possible}"
        )
    return problems


def configuration_snapshot(assignment: Assignment) -> dict[str, Any]:
    """Self-contained JSON snapshot of the published grading setup.

    Captures every question's identity, position, points, scoring mode,
    bounds policy, and dormant manual base plus each leaf's rubric
    entry tree (fresh-read IDs, DFS order) — the authoritative
    configuration P06 grading validates selections against. Built only
    at publish time; stored immutably on ``ConfigurationRevision``.
    """
    flat, summary = outline_document(assignment)
    questions = {q.id: q for q in Question.objects.filter(assignment=assignment)}
    by_question: dict[int, list[RubricEntry]] = {}
    for entry in RubricEntry.objects.filter(question__assignment=assignment).order_by(
        "question_id", "position", "id"
    ):
        by_question.setdefault(entry.question_id, []).append(entry)

    def snapshot_entries(question_id: int) -> list[dict[str, Any]]:
        entries = {e.id: e for e in by_question.get(question_id, [])}
        children = _entry_children_map(entries)
        out: list[dict[str, Any]] = []

        def visit(node: RubricEntry, depth: int) -> None:
            out.append(
                {
                    "id": node.id,
                    "parent_id": node.parent_id,
                    "kind": node.kind,
                    "title": node.title,
                    "description": node.description,
                    "points": _decimal_str(node.points) if node.points is not None else None,
                    "position": node.position,
                    "depth": depth,
                }
            )
            for child in children.get(node.id, []):
                visit(child, depth + 1)

        for root in children.get(None, []):
            visit(root, 0)
        return out

    snapshot_questions: list[dict[str, Any]] = []
    for node in flat:
        q = questions[node["id"]]
        snapshot_questions.append(
            {
                "id": q.id,
                "parent_id": q.parent_id,
                "title": q.title,
                "points": _decimal_str(q.points) if q.points is not None else None,
                "position": q.position,
                "scoring_mode": q.scoring_mode,
                "manual_base": (_decimal_str(q.manual_base) if q.manual_base is not None else None),
                "allow_negative": q.allow_negative,
                "allow_over_max": q.allow_over_max,
                "entries": (snapshot_entries(q.id) if node["descendant_count"] == 0 else []),
            }
        )
    return {
        "assignment_id": assignment.id,
        "points_possible": summary["points_possible"],
        "questions": snapshot_questions,
    }


def _grading_started(assignment: Assignment) -> bool:
    """Whether grading has begun for the assignment.

    P06-02 sets ``assignment.grading_started_at`` atomically with the
    first saved grading result, inside the same ``_lock_assignment``
    row lock every configuration mutation takes — so the flag cannot
    race a config change (ARCHITECTURE.md, ADR 0029). Callers must
    refresh the instance after locking before trusting this.
    """
    return assignment.grading_started_at is not None


def publish_outline(*, assignment: Assignment, actor: User) -> OutlinePublication:
    """Validate and publish an immutable configuration revision.

    Whole-assignment validation runs under the assignment row lock:
    positive leaf structure, per-leaf points, rubric/manual readiness
    for every leaf, and exact LMS-total agreement. Each successful
    publish appends a ``ConfigurationRevision`` snapshot (never updated
    or deleted) and points the publication at it, so saved grading
    work keeps its meaning across later draft edits and republishes.
    Once grading has begun both publish and unpublish are refused —
    the published configuration is locked (PLAN.md §3).
    """
    with transaction.atomic():
        _lock_assignment(assignment)
        assignment.refresh_from_db()
        if hasattr(assignment, "quiz"):
            raise ConflictError("Quiz assignments do not use the exam outline.")
        if _grading_started(assignment):
            raise ConflictError("Grading has begun; the published configuration is locked.")
        _flat, summary = outline_document(assignment)
        problems = summary["publish_blockers"]
        if problems:
            raise exceptions.ValidationError(
                {"detail": "Cannot publish grading setup: " + "; ".join(problems) + "."}
            )
        snapshot = configuration_snapshot(assignment)
        now = timezone.now()
        last = (
            ConfigurationRevision.objects.filter(assignment=assignment)
            .order_by("-revision")
            .values_list("revision", flat=True)
            .first()
        )
        revision = ConfigurationRevision.objects.create(
            assignment=assignment,
            revision=(last or 0) + 1,
            snapshot=snapshot,
            published_at=now,
            published_by=actor,
        )
        publication, _created = OutlinePublication.objects.update_or_create(
            assignment=assignment,
            defaults={
                "active_revision": revision,
                "published_at": now,
                "published_by": actor,
            },
        )
    return publication


def unpublish_outline(*, assignment: Assignment) -> None:
    """Remove the active publication so the draft can be edited again.

    Allowed only before grading exists (PLAN.md §3); once grading
    begins the published configuration stays locked. Configuration
    revisions are retained either way — they are audit history.
    """
    with transaction.atomic():
        _lock_assignment(assignment)
        assignment.refresh_from_db()
        if _grading_started(assignment):
            raise ConflictError("Cannot unpublish grading setup after grading has begun.")
        OutlinePublication.objects.filter(assignment=assignment).delete()


def publication_for(assignment: Assignment) -> OutlinePublication | None:
    return (
        OutlinePublication.objects.filter(assignment=assignment)
        .select_related("active_revision")
        .first()
    )


# --- Rubric configuration (P05-01, PLAN.md §3 invariants 4-6) ---

SCORING_MODES = ("additive", "deductive", "manual")


def _ensure_leaf(question: Question) -> None:
    """Only leaves carry rubric configuration (invariant 4-5)."""
    if Question.objects.filter(parent=question).exists():
        raise exceptions.ValidationError(
            {"detail": "Only leaf questions have rubric configuration."}
        )


def _validate_item_points(points: Any, mode: str) -> Decimal:
    """Signed rubric-item points: bounded decimal whose sign matches mode.

    Additive leaves take nonnegative awards; deductive leaves take
    nonpositive penalties. Groups never carry points.
    """
    if points is None:
        raise exceptions.ValidationError({"points": "Rubric items require points."})
    if isinstance(points, str):
        try:
            points = Decimal(points)
        except InvalidOperation:
            raise exceptions.ValidationError(
                {"points": "Points must be a decimal number."}
            ) from None
    if not isinstance(points, Decimal) or not points.is_finite():
        raise exceptions.ValidationError({"points": "Points must be a decimal number."})
    if points != points.quantize(POINT_QUANTUM):
        raise exceptions.ValidationError({"points": "Points allow at most two decimal places."})
    if abs(points) > MAX_POINTS:
        raise exceptions.ValidationError({"points": "Points exceed the supported maximum."})
    quantized: Decimal = points.quantize(POINT_QUANTUM)
    if mode == "additive" and quantized < ZERO:
        raise exceptions.ValidationError(
            {"points": "Additive rubric items require nonnegative points."}
        )
    if mode == "deductive" and quantized > ZERO:
        raise exceptions.ValidationError(
            {"points": "Deductive rubric items require nonpositive points."}
        )
    return quantized


def _validate_manual_base(
    base: Any,
    *,
    allow_negative: bool,
    allow_over_max: bool,
    leaf_max: Decimal | None,
) -> Decimal | None:
    """Manual-mode base score: a bounded decimal governed by the leaf's
    bounds policies (PLAN.md §3 invariant 6).

    Unlike outline ``points``, a manual base may be negative when the
    instructor enabled ``allow_negative``, and may exceed the leaf
    maximum when ``allow_over_max`` is set; otherwise it must stay
    within ``[0, leaf maximum]``.
    """
    if base is None:
        return None
    if isinstance(base, str):
        try:
            base = Decimal(base)
        except InvalidOperation:
            raise exceptions.ValidationError(
                {"manual_base": "Manual base must be a decimal number."}
            ) from None
    if not isinstance(base, Decimal) or not base.is_finite():
        raise exceptions.ValidationError({"manual_base": "Manual base must be a decimal number."})
    if base != base.quantize(POINT_QUANTUM):
        raise exceptions.ValidationError(
            {"manual_base": "Manual base allows at most two decimal places."}
        )
    if abs(base) > MAX_POINTS:
        raise exceptions.ValidationError(
            {"manual_base": "Manual base exceeds the supported maximum."}
        )
    quantized: Decimal = base.quantize(POINT_QUANTUM)
    if quantized < ZERO and not allow_negative:
        raise exceptions.ValidationError(
            {"manual_base": "Manual base cannot be negative unless Allow negative is enabled."}
        )
    if leaf_max is not None and quantized > leaf_max and not allow_over_max:
        raise exceptions.ValidationError(
            {
                "manual_base": (
                    "Manual base exceeds the leaf maximum unless Allow over max is enabled."
                )
            }
        )
    return quantized


def _entries_map(question: Question) -> dict[int, RubricEntry]:
    return {
        e.id: e for e in RubricEntry.objects.filter(question=question).order_by("position", "id")
    }


def _entry_children_map(
    entries: dict[int, RubricEntry],
) -> dict[int | None, list[RubricEntry]]:
    children: dict[int | None, list[RubricEntry]] = {}
    for entry in entries.values():
        children.setdefault(entry.parent_id, []).append(entry)
    for group in children.values():
        group.sort(key=lambda n: (n.position, n.id))
    return children


def _item_points_sign_ok(entries: dict[int, RubricEntry], mode: str) -> bool:
    """True when every item entry's points sign already fits ``mode``."""
    for entry in entries.values():
        if entry.kind != RubricEntry.Kind.ITEM or entry.points is None:
            continue
        if mode == "additive" and entry.points < ZERO:
            return False
        if mode == "deductive" and entry.points > ZERO:
            return False
    return True


def update_rubric_config(
    *,
    question: Question,
    scoring_mode: str | None = None,
    scoring_mode_set: bool = False,
    manual_base: Any = None,
    manual_base_set: bool = False,
    allow_negative: bool | None = None,
    allow_over_max: bool | None = None,
) -> Question:
    """Apply a partial rubric-config edit under the assignment lock.

    Mode rules (invariant 4-5): ``manual`` requires a numeric base
    score and forbids rubric entries; ``additive``/``deductive`` reject
    a mode switch that would invalidate existing item signs. Bounds
    policies are independent instructor flags (invariant 6).
    """
    with transaction.atomic():
        _lock_assignment(question.assignment)
        _ensure_unpublished(question.assignment)
        question.refresh_from_db()
        _ensure_leaf(question)
        entries = _entries_map(question)
        # Bounds policies are validated against their *effective* values so
        # a single PATCH can enable a flag and use it (e.g. negative base).
        eff_allow_negative = (
            allow_negative if allow_negative is not None else question.allow_negative
        )
        eff_allow_over_max = (
            allow_over_max if allow_over_max is not None else question.allow_over_max
        )
        # The *effective* base is re-validated on every config write so a
        # flag or mode change cannot strand a stored base that violates
        # the new policy (invariant 6). A dormant base on a non-manual
        # leaf is still held to the same rule — no invalid states persist.
        base_input = manual_base if manual_base_set else question.manual_base
        clean_base = _validate_manual_base(
            base_input,
            allow_negative=eff_allow_negative,
            allow_over_max=eff_allow_over_max,
            leaf_max=question.points,
        )

        mode: str = question.scoring_mode
        if scoring_mode_set:
            if scoring_mode is None or scoring_mode not in SCORING_MODES:
                raise exceptions.ValidationError({"scoring_mode": "Unknown scoring mode."})
            mode = scoring_mode

        effective_base = clean_base
        if mode == "manual":
            if effective_base is None:
                raise exceptions.ValidationError(
                    {"manual_base": "Manual scoring requires a numeric base score."}
                )
            if entries:
                raise exceptions.ValidationError(
                    {"detail": "Remove rubric items before switching to manual scoring."}
                )
        if (
            scoring_mode_set
            and mode in ("additive", "deductive")
            and not _item_points_sign_ok(entries, mode)
        ):
            raise exceptions.ValidationError(
                {
                    "scoring_mode": (
                        f"Existing rubric items do not fit {mode} mode; "
                        "fix their signs or remove them first."
                    )
                }
            )

        if scoring_mode_set:
            question.scoring_mode = mode
        if manual_base_set:
            question.manual_base = clean_base
        if allow_negative is not None:
            question.allow_negative = allow_negative
        if allow_over_max is not None:
            question.allow_over_max = allow_over_max
        config_changed = (
            scoring_mode_set
            or manual_base_set
            or allow_negative is not None
            or allow_over_max is not None
        )
        if config_changed:
            question.rubric_defaults_inherited = False
        question.save(
            update_fields=[
                f
                for f, changed in (
                    ("scoring_mode", scoring_mode_set),
                    ("manual_base", manual_base_set),
                    ("allow_negative", allow_negative is not None),
                    ("allow_over_max", allow_over_max is not None),
                    ("rubric_defaults_inherited", config_changed),
                )
                if changed
            ]
            + ["updated_at"]
        )
    return question


def _resolve_entry_parent(
    question: Question, parent_id: int | None, entries: dict[int, RubricEntry]
) -> RubricEntry | None:
    """Return the parent entry; only groups may contain rubric items."""
    if parent_id is None:
        return None
    parent = entries.get(parent_id)
    if parent is None:
        raise exceptions.ValidationError(
            {"parent_id": "Parent rubric entry not found for this question."}
        )
    if parent.kind != RubricEntry.Kind.GROUP:
        raise exceptions.ValidationError({"parent_id": "Only rubric groups can contain items."})
    return parent


def create_rubric_entry(
    *,
    question: Question,
    kind: str,
    title: str,
    description: str = "",
    points: Any = None,
    parent_id: int | None = None,
    position: int | None = None,
) -> RubricEntry:
    """Create a rubric block (item or group) on a leaf question.

    Items require signed points matching the leaf's scoring mode;
    groups organize only and never carry points or children of their
    own kind (no nested groups — depth is capped at two levels).
    """
    with transaction.atomic():
        _lock_assignment(question.assignment)
        _rubric_entries_editable(question.assignment)
        question.refresh_from_db()
        _ensure_leaf(question)
        if kind not in RubricEntry.Kind.values:
            raise exceptions.ValidationError({"kind": "Unknown rubric entry kind."})
        entries = _entries_map(question)
        parent = _resolve_entry_parent(question, parent_id, entries)
        if kind == RubricEntry.Kind.GROUP and parent is not None:
            raise exceptions.ValidationError({"parent_id": "Rubric groups cannot be nested."})
        if question.scoring_mode == "manual":
            raise exceptions.ValidationError(
                {"detail": "Manual-scored leaves do not use rubric items."}
            )
        clean_points = (
            _validate_item_points(points, question.scoring_mode)
            if kind == RubricEntry.Kind.ITEM
            else None
        )
        if kind == RubricEntry.Kind.GROUP and points is not None:
            raise exceptions.ValidationError({"points": "Rubric groups do not carry points."})

        parent_key = parent.id if parent else None
        siblings = _entry_children_map(entries).get(parent_key, [])
        index = len(siblings) if position is None else max(0, min(int(position), len(siblings)))

        entry = RubricEntry.objects.create(
            question=question,
            parent=parent,
            kind=kind,
            title=title,
            description=description,
            points=clean_points,
            position=_POSITION_OFFSET * 2,
        )
        entries[entry.id] = entry
        _rewrite_positions([*siblings[:index], entry, *siblings[index:]])
    return entry


def update_rubric_entry(
    *,
    entry: RubricEntry,
    title: str | None = None,
    description: str | None = None,
    points: Any = None,
    points_set: bool = False,
    parent_id: int | None = None,
    parent_set: bool = False,
    position: int | None = None,
    position_set: bool = False,
) -> RubricEntry:
    """Apply a partial rubric-entry edit under the assignment lock.

    ``kind`` is immutable after creation. Reparenting follows the same
    rules as creation (groups only, no nested groups); item points are
    re-validated against the leaf's current scoring mode.

    Once grading has begun only score-neutral fields may change:
    titles, descriptions, and sibling order. Points and reparenting
    alter what saved results compute to, so they stay locked with the
    rest of the published configuration (ADR 0067).
    """
    with transaction.atomic():
        _lock_assignment(entry.question.assignment)
        amending = _rubric_entries_editable(entry.question.assignment)
        if amending and (points_set or parent_set):
            raise ConflictError(
                "Grading has begun; rubric item points and grouping are "
                "locked. Only titles, descriptions, and order can change."
            )
        entry.question.refresh_from_db()
        _ensure_leaf(entry.question)
        entries = _entries_map(entry.question)
        node = entries[entry.id]
        children = _entry_children_map(entries)

        new_parent = node.parent
        if parent_set:
            new_parent = _resolve_entry_parent(entry.question, parent_id, entries)
            if node.kind == RubricEntry.Kind.GROUP and new_parent is not None:
                raise exceptions.ValidationError({"parent_id": "Rubric groups cannot be nested."})
            if new_parent is not None and new_parent.id == node.id:
                raise exceptions.ValidationError({"parent_id": "An entry cannot parent itself."})

        if points_set:
            if node.kind == RubricEntry.Kind.GROUP:
                if points is not None:
                    raise exceptions.ValidationError(
                        {"points": "Rubric groups do not carry points."}
                    )
            else:
                node.points = _validate_item_points(points, entry.question.scoring_mode)

        if title is not None:
            node.title = title
        if description is not None:
            node.description = description

        if parent_set or position_set:
            old_parent_id = node.parent_id
            target_parent_id = new_parent.id if new_parent else None
            target_siblings = [s for s in children.get(target_parent_id, []) if s.id != node.id]
            if position_set and position is not None:
                index = max(0, min(int(position), len(target_siblings)))
            else:
                index = len(target_siblings)

            node.parent = new_parent
            node.position = _POSITION_OFFSET * 2
            fields = {"parent", "position", "updated_at"}
            if title is not None:
                fields.add("title")
            if description is not None:
                fields.add("description")
            if points_set:
                fields.add("points")
            node.save(update_fields=fields)

            _rewrite_positions([*target_siblings[:index], node, *target_siblings[index:]])
            if old_parent_id != target_parent_id:
                _rewrite_positions([s for s in children.get(old_parent_id, []) if s.id != node.id])
        else:
            fields = {"updated_at"}
            if title is not None:
                fields.add("title")
            if description is not None:
                fields.add("description")
            if points_set:
                fields.add("points")
            node.save(update_fields=fields)
    return node


def delete_rubric_entry(*, entry: RubricEntry, confirm_subtree: bool = False) -> int:
    """Delete a rubric entry; group deletes take their items with them.

    ``confirm_subtree`` mirrors the outline guard: deleting a group
    removes its items, so callers confirm the impact explicitly.
    """
    with transaction.atomic():
        _lock_assignment(entry.question.assignment)
        _ensure_unpublished(entry.question.assignment)
        entries = _entries_map(entry.question)
        node = entries[entry.id]
        children = _entry_children_map(entries)
        subtree = _subtree_ids(node, children)
        if subtree and not confirm_subtree:
            raise exceptions.ValidationError(
                {
                    "detail": (
                        f"This rubric group has {len(subtree)} item(s); confirm subtree deletion."
                    )
                }
            )
        parent_id = node.parent_id
        node.delete()
        entries.pop(node.id, None)
        _rewrite_positions([s for s in children.get(parent_id, []) if s.id != node.id])
    return len(subtree)


def rubric_document(question: Question) -> dict[str, Any]:
    """Return the leaf's rubric config plus a flat DFS entry list."""
    entries = _entries_map(question)
    children = _entry_children_map(entries)

    flat: list[dict[str, Any]] = []

    def visit(node: RubricEntry, depth: int) -> None:
        flat.append(
            {
                "id": node.id,
                "parent_id": node.parent_id,
                "kind": node.kind,
                "title": node.title,
                "description": node.description,
                "points": _decimal_str(node.points) if node.points is not None else None,
                "position": node.position,
                "depth": depth,
            }
        )
        for child in children.get(node.id, []):
            visit(child, depth + 1)

    for root in children.get(None, []):
        visit(root, 0)

    return {
        "scoring_mode": question.scoring_mode,
        "manual_base": (
            _decimal_str(question.manual_base) if question.manual_base is not None else None
        ),
        "allow_negative": question.allow_negative,
        "allow_over_max": question.allow_over_max,
        "ready": (question.scoring_mode == "manual" and question.manual_base is not None)
        or any(e["kind"] == "item" for e in flat),
        "entries": flat,
    }


def copy_rubric(*, target: Question, source: Question) -> Question:
    """Replace ``target``'s rubric with a copy of ``source``'s (P05-02).

    Copies the whole rubric — scoring mode, bounds flags, dormant manual
    base, and the item/group tree — into fresh entry IDs preserving
    order and parent structure. A scoring-mode mismatch between target
    and source is rejected until the instructor aligns the target mode
    (PLAN.md Phase 5: "reject incompatible scoring settings until
    resolved"); manual-mode questions on either side are likewise
    rejected because manual scoring has no rubric structure to copy or
    receive. Bounds flags and the dormant manual base are copied as part
    of the operation, and the copied base is re-validated against the
    *target* leaf's points and copied flags; incompatible settings
    reject the whole copy atomically. Source publication state does not
    matter — copying only reads the source.
    """
    with transaction.atomic():
        # Lock both assignments in pk order so cross-course copies cannot
        # deadlock against each other. ORDER BY is required: an unordered
        # pk__in scan gives Postgres no lock-acquisition order, so
        # opposite-direction copies could lock the same rows in different
        # orders. (LockRows evaluates after Sort, so order_by fixes it.)
        locked = {
            a.pk: a
            for a in Assignment.objects.select_for_update()
            .filter(pk__in={target.assignment_id, source.assignment_id})
            .order_by("pk")
        }
        target_assignment = locked[target.assignment_id]
        _ensure_unpublished(target_assignment)
        target.refresh_from_db()
        source.refresh_from_db()
        _ensure_leaf(target)
        if Question.objects.filter(parent=source).exists():
            raise exceptions.ValidationError({"source": "Source question must be a leaf."})
        if target.scoring_mode == "manual":
            raise exceptions.ValidationError(
                {
                    "detail": (
                        "Target question uses manual scoring; switch its mode "
                        "before copying a rubric."
                    )
                }
            )
        if source.scoring_mode == "manual":
            raise exceptions.ValidationError(
                {"detail": "Manual-scored questions have no rubric items to copy."}
            )
        if target.scoring_mode != source.scoring_mode:
            raise exceptions.ValidationError(
                {
                    "detail": (
                        f"Target scoring mode '{target.scoring_mode}' differs "
                        f"from source '{source.scoring_mode}'. Update the "
                        "target rubric mode before copying."
                    )
                }
            )

        source_entries = _entries_map(source)
        source_children = _entry_children_map(source_entries)
        RubricEntry.objects.filter(question=target).delete()

        def clone(node: RubricEntry, parent: RubricEntry | None, position: int) -> None:
            new = RubricEntry.objects.create(
                question=target,
                parent=parent,
                kind=node.kind,
                title=node.title,
                description=node.description,
                points=node.points,
                position=position,
            )
            for i, child in enumerate(source_children.get(node.id, [])):
                clone(child, new, i)

        for i, root in enumerate(source_children.get(None, [])):
            clone(root, None, i)

        target.scoring_mode = source.scoring_mode
        target.manual_base = source.manual_base
        target.allow_negative = source.allow_negative
        target.allow_over_max = source.allow_over_max
        target.rubric_defaults_inherited = False
        # The copied base must satisfy the *target* leaf's bounds —
        # incompatible settings fail before anything commits.
        _validate_manual_base(
            target.manual_base,
            allow_negative=target.allow_negative,
            allow_over_max=target.allow_over_max,
            leaf_max=target.points,
        )
        target.save(
            update_fields=[
                "scoring_mode",
                "manual_base",
                "allow_negative",
                "allow_over_max",
                "rubric_defaults_inherited",
                "updated_at",
            ]
        )
    return target


def duplicate_outline(
    *, source_assignment: Assignment, target_assignment: Assignment
) -> dict[int, int]:
    """Deep-copy an assignment's outline onto a fresh target assignment.

    Copies every ``Question`` node — title, points, scoring
    configuration, and position — plus each leaf's ``RubricEntry``
    tree, preserving hierarchy and sibling order. Returns a mapping of
    source question IDs to the newly created question IDs so callers
    (exam templates) can remap stored references.

    Only the outline tree is copied: no outline publication,
    configuration revisions, grading state, or history. The target
    must not already have questions. Runs inside the caller's
    transaction or its own.
    """
    with transaction.atomic():
        locked = {
            a.pk: a
            for a in Assignment.objects.select_for_update()
            .filter(pk__in={source_assignment.pk, target_assignment.pk})
            .order_by("pk")
        }
        source = locked[source_assignment.pk]
        target = locked[target_assignment.pk]
        if Question.objects.filter(assignment=target).exists():
            raise ConflictError("Target assignment already has an outline.")

        source_questions = list(Question.objects.filter(assignment=source))
        id_map: dict[int, Question] = {}
        remaining = {q.id: q for q in source_questions}
        while remaining:
            ready = [
                qid for qid, q in remaining.items() if q.parent_id is None or q.parent_id in id_map
            ]
            if not ready:
                raise ConflictError("Source outline contains a cycle.")
            for qid in ready:
                src = remaining.pop(qid)
                id_map[qid] = Question.objects.create(
                    assignment=target,
                    parent=id_map[src.parent_id] if src.parent_id is not None else None,
                    title=src.title,
                    points=src.points,
                    scoring_mode=src.scoring_mode,
                    manual_base=src.manual_base,
                    allow_negative=src.allow_negative,
                    allow_over_max=src.allow_over_max,
                    # The flag means the fields still hold *the course's*
                    # defaults; across courses the copied values are the
                    # source course's defaults, so the copy counts as
                    # explicit configuration on the target.
                    rubric_defaults_inherited=(
                        src.rubric_defaults_inherited and source.course_id == target.course_id
                    ),
                    position=src.position,
                )

        for src in source_questions:
            entries = list(RubricEntry.objects.filter(question=src))
            if not entries:
                continue
            entry_map: dict[int, RubricEntry] = {}
            remaining_entries = {e.id: e for e in entries}
            while remaining_entries:
                ready = [
                    eid
                    for eid, e in remaining_entries.items()
                    if e.parent_id is None or e.parent_id in entry_map
                ]
                if not ready:
                    raise ConflictError("Source rubric contains a cycle.")
                for eid in ready:
                    src_entry = remaining_entries.pop(eid)
                    entry_map[eid] = RubricEntry.objects.create(
                        question=id_map[src.id],
                        parent=(
                            entry_map[src_entry.parent_id]
                            if src_entry.parent_id is not None
                            else None
                        ),
                        kind=src_entry.kind,
                        title=src_entry.title,
                        description=src_entry.description,
                        points=src_entry.points,
                        position=src_entry.position,
                    )

    return {src_id: node.id for src_id, node in id_map.items()}
