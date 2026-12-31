import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useId,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { Link, useParams } from "react-router";
import {
  DndContext,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useDroppable,
  useSensor,
  useSensors,
  type DragEndEvent,
} from "@dnd-kit/core";
import {
  SortableContext,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";

import {
  ApiError,
  createOutlineQuestion,
  deleteOutlineQuestion,
  getCourse,
  getAssignmentGradingSetupPolicy,
  getOutline,
  publishOutline,
  unpublishOutline,
  updateOutlineQuestion,
  type Outline,
  type OutlineQuestion,
} from "../api/client";
import {
  FieldErrors,
  fieldErrorProps,
  type FieldErrorMap,
} from "../components/formErrors";
import { HelpLink } from "../components/HelpLink";
import { STAFF_HELP } from "../lib/helpTargets";
import type { ContextualHelpTarget } from "../lib/helpTargets";
import { RubricPanel } from "../components/RubricPanel";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { formatCount, formatPoints } from "../lib/points";

interface TreeNode {
  q: OutlineQuestion;
  children: TreeNode[];
}

/** Ids that cannot accept a drop while a drag is active: the dragged
 * question itself plus all of its descendants. */
const OutlineDragContext = createContext<ReadonlySet<number> | null>(null);

function buildTree(questions: OutlineQuestion[]): TreeNode[] {
  const byId = new Map<number, TreeNode>();
  const roots: TreeNode[] = [];
  for (const q of questions) byId.set(q.id, { q, children: [] });
  for (const q of questions) {
    const node = byId.get(q.id)!;
    if (q.parent_id === null) roots.push(node);
    else byId.get(q.parent_id)?.children.push(node);
  }
  return roots;
}

function errorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    const fieldErrors = e.fieldErrors
      ? Object.entries(e.fieldErrors)
          .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v}`)
          .join("; ")
      : "";
    return fieldErrors ? `${e.message} (${fieldErrors})` : e.message;
  }
  return fallback;
}

/** Lookup maps over the tree: parent id, index within siblings, flat DFS index, sibling lists. */
function useTreeIndex(tree: TreeNode[]) {
  return useMemo(() => {
    const parentOf = new Map<number, number | null>();
    const indexOf = new Map<number, number>();
    const flatIndex = new Map<number, number>();
    const sibs = new Map<string, TreeNode[]>();
    let fi = 0;
    const walk = (nodes: TreeNode[], key: string, pid: number | null) => {
      sibs.set(key, nodes);
      nodes.forEach((n, i) => {
        parentOf.set(n.q.id, pid);
        indexOf.set(n.q.id, i);
        flatIndex.set(n.q.id, fi++);
        walk(n.children, `c-${n.q.id}`, n.q.id);
      });
    };
    walk(tree, "root", null);
    const siblingsOf = (pid: number | null) => sibs.get(pid === null ? "root" : `c-${pid}`) ?? [];
    return { parentOf, indexOf, flatIndex, siblingsOf };
  }, [tree]);
}

type RowHandlers = {
  onMove: (q: OutlineQuestion, dir: -1 | 1) => void;
  onIndent: (q: OutlineQuestion) => void;
  onOutdent: (q: OutlineQuestion) => void;
  onAddChild: (q: OutlineQuestion) => void;
  /** Returns true on success; otherwise the field errors to show inline
   * (empty object when the failure was not field-specific). */
  onSave: (
    q: OutlineQuestion,
    patch: { title?: string; points?: string | null },
  ) => Promise<true | FieldErrorMap>;
  onRequestDelete: (q: OutlineQuestion) => void;
  onConfirmDelete: (q: OutlineQuestion) => void;
  onCancelDelete: () => void;
  onRubricReadyChange: (questionId: number, ready: boolean) => void;
};

function QuestionRow({
  node,
  depth,
  siblings,
  index,
  canEdit,
  canAmend,
  busy,
  confirmingDelete,
  handlers,
  children,
  courseId,
  assignmentId,
}: {
  node: TreeNode;
  depth: number;
  siblings: TreeNode[];
  index: number;
  canEdit: boolean;
  canAmend: boolean;
  busy: boolean;
  confirmingDelete: number | null;
  handlers: RowHandlers;
  children?: ReactNode;
  courseId: string;
  assignmentId: number;
}) {
  const { q } = node;
  const isLeaf = q.descendant_count === 0;
  const [title, setTitle] = useState(q.title);
  const [points, setPoints] = useState(q.points ?? "");
  const [editing, setEditing] = useState(false);
  const [showRubric, setShowRubric] = useState(false);
  const [saveFieldErrors, setSaveFieldErrors] = useState<FieldErrorMap>({});
  const uid = useId();
  const titleId = `${uid}-title`;
  const pointsId = `${uid}-points`;
  const titleRef = useRef<HTMLInputElement>(null);
  const pointsRef = useRef<HTMLInputElement>(null);

  const { attributes, listeners, setNodeRef, transform, transition, isDragging } =
    useSortable({ id: `q-${q.id}`, disabled: !canEdit || busy });

  const prevSibling = index > 0 ? siblings[index - 1] : null;
  const canOutdent = q.parent_id !== null;

  const startEdit = () => {
    setTitle(q.title);
    setPoints(q.points ?? "");
    setEditing(true);
  };

  const commit = async () => {
    const patch: { title?: string; points?: string | null } = {};
    if (title.trim() !== q.title) patch.title = title.trim();
    if (isLeaf) {
      const next = points.trim() === "" ? null : points.trim();
      if (next !== q.points) patch.points = next;
    }
    if (Object.keys(patch).length === 0) {
      setEditing(false);
      return;
    }
    const result = await handlers.onSave(q, patch);
    if (result === true) {
      setSaveFieldErrors({});
      setEditing(false);
      return;
    }
    setSaveFieldErrors(result);
    if (result.title) titleRef.current?.focus();
    else if (result.points) pointsRef.current?.focus();
  };

  return (
    <li
      ref={setNodeRef}
      style={{ transform: CSS.Transform.toString(transform), transition }}
      className={`rounded border border-slate-200 bg-white px-3 py-2 ${isDragging ? "opacity-50" : ""}`}
    >
      <div className="flex flex-wrap items-center gap-2" style={{ paddingLeft: depth * 20 }}>
        {canEdit ? (
          <button
            type="button"
            aria-label={`Drag to reorder ${q.title}`}
            className="inline-flex min-h-6 min-w-6 cursor-grab items-center justify-center rounded px-1 text-slate-600 hover:text-slate-600 focus-visible:outline-2 focus-visible:outline-sky-600"
            {...attributes}
            {...listeners}
          >
            ⠿
          </button>
        ) : null}
        {editing ? (
          <>
            <input
              ref={titleRef}
              id={titleId}
              aria-label={`Title for ${q.title}`}
              value={title}
              onChange={(e) => {
                setTitle(e.target.value);
                setSaveFieldErrors((prev) =>
                  Object.fromEntries(Object.entries(prev).filter(([k]) => k !== "title")),
                );
              }}
              {...fieldErrorProps(titleId, saveFieldErrors.title)}
              className="w-48 rounded border border-slate-300 px-2 py-1 text-sm"
            />
            {isLeaf ? (
              <input
                ref={pointsRef}
                id={pointsId}
                aria-label={`Points for ${q.title}`}
                value={points}
                onChange={(e) => {
                  setPoints(e.target.value);
                  setSaveFieldErrors((prev) =>
                    Object.fromEntries(Object.entries(prev).filter(([k]) => k !== "points")),
                  );
                }}
                {...fieldErrorProps(pointsId, saveFieldErrors.points)}
                placeholder="points"
                className="w-20 rounded border border-slate-300 px-2 py-1 text-sm"
              />
            ) : null}
            <FieldErrors id={titleId} messages={saveFieldErrors.title} className="basis-full space-y-0.5 text-xs text-red-700" />
            <FieldErrors id={pointsId} messages={saveFieldErrors.points} className="basis-full space-y-0.5 text-xs text-red-700" />
            <Button
              variant="primary"
              size="xs"
              type="button"
              onClick={() => void commit()}
              disabled={busy || !title.trim()}
            >
              Save
            </Button>
            <Button
              variant="secondary"
              size="xs"
              type="button"
              onClick={() => setEditing(false)}
            >
              Cancel
            </Button>
          </>
        ) : (
          <>
            <span className="text-sm font-medium text-slate-800">{q.title}</span>
            <span className="text-xs text-slate-600">
              {isLeaf
                ? q.points
                  ? `${formatPoints(q.points)}`
                  : "no points"
                : `total ${formatPoints(q.total_points)}`}
            </span>
            {isLeaf && q.rubric_ready === false ? (
              <span className="rounded bg-amber-100 px-1.5 py-0.5 text-xs text-amber-800">
                Rubric incomplete
              </span>
            ) : null}
            {canEdit ? (
              <Button
                variant="secondary"
                size="xs"
                type="button"
                onClick={startEdit}
              >
                Edit
              </Button>
            ) : null}
            {isLeaf ? (
              <Button
                variant="secondary"
                size="xs"
                type="button"
                aria-expanded={showRubric}
                onClick={() => setShowRubric((v) => !v)}
              >
                Rubric
              </Button>
            ) : null}
          </>
        )}
        {canEdit && !editing ? (
          <span className="ml-auto flex flex-wrap items-center gap-1">
            <Button variant="secondary" size="xs" className="px-1.5 text-slate-600"
              aria-label={`Move ${q.title} up`}
              disabled={busy || index === 0}
              onClick={() => handlers.onMove(q, -1)}
            >
              ↑
            </Button>
            <Button variant="secondary" size="xs" className="px-1.5 text-slate-600"
              aria-label={`Move ${q.title} down`}
              disabled={busy || index === siblings.length - 1}
              onClick={() => handlers.onMove(q, 1)}
            >
              ↓
            </Button>
            <Button variant="secondary" size="xs" className="px-1.5 text-slate-600"
              aria-label={`Indent ${q.title} under previous sibling`}
              disabled={busy || !prevSibling}
              onClick={() => handlers.onIndent(q)}
            >
              Indent
            </Button>
            <Button variant="secondary" size="xs" className="px-1.5 text-slate-600"
              aria-label={`Outdent ${q.title}`}
              disabled={busy || !canOutdent}
              onClick={() => handlers.onOutdent(q)}
            >
              Outdent
            </Button>
            <Button variant="secondary" size="xs" className="px-1.5 text-slate-600"
              onClick={() => handlers.onAddChild(q)}
              disabled={busy}
            >
              + Child
            </Button>
            {confirmingDelete === q.id ? (
              <span className="flex items-center gap-2 rounded border border-red-200 bg-red-50 px-2 py-0.5 text-xs text-red-800">
                {q.descendant_count > 0
                  ? `Delete and its ${q.descendant_count} descendant(s)?`
                  : "Delete?"}
                <Button variant="textDanger" size="xs"
                  type="button"
                  onClick={() => handlers.onConfirmDelete(q)}
                  disabled={busy}
              className="font-semibold">
                  Confirm
                </Button>
                <Button variant="subtle" size="xs" type="button" onClick={handlers.onCancelDelete} >
                  Cancel
                </Button>
              </span>
            ) : (
              <Button variant="secondary" size="xs" className="px-1.5 border-red-200 text-red-700"
                aria-label={`Delete ${q.title}`}
                onClick={() => handlers.onRequestDelete(q)}
                disabled={busy}
              >
                Delete
              </Button>
            )}
          </span>
        ) : null}
      </div>
      {isLeaf && showRubric ? (
        <RubricPanel
          courseId={courseId}
          assignmentId={assignmentId}
          questionId={q.id}
          questionTitle={q.title}
          canEdit={canEdit && !editing}
          canAmend={canAmend && !editing}
          onRubricReadyChange={(ready) => handlers.onRubricReadyChange(q.id, ready)}
        />
      ) : null}
      {children}
    </li>
  );
}

function Group({
  nodes,
  depth,
  canEdit,
  canAmend,
  busy,
  confirmingDelete,
  handlers,
  courseId,
  assignmentId,
}: {
  nodes: TreeNode[];
  depth: number;
  canEdit: boolean;
  canAmend: boolean;
  busy: boolean;
  confirmingDelete: number | null;
  handlers: RowHandlers;
  courseId: string;
  assignmentId: number;
}) {
  return (
    <SortableContext items={nodes.map((n) => `q-${n.q.id}`)} strategy={verticalListSortingStrategy}>
      <ul className="space-y-1">
        {nodes.map((node, index) => (
          <QuestionRow
            key={node.q.id}
            node={node}
            depth={depth}
            siblings={nodes}
            index={index}
            canEdit={canEdit}
            canAmend={canAmend}
            busy={busy}
            confirmingDelete={confirmingDelete}
            handlers={handlers}
            courseId={courseId}
            assignmentId={assignmentId}
          >
            <DropZone id={`c-${node.q.id}`} empty={node.children.length === 0}>
              {node.children.length > 0 ? (
                <Group
                  nodes={node.children}
                  depth={depth + 1}
                  canEdit={canEdit}
                  canAmend={canAmend}
                  busy={busy}
                  confirmingDelete={confirmingDelete}
                  handlers={handlers}
                  courseId={courseId}
                  assignmentId={assignmentId}
                />
              ) : null}
            </DropZone>
          </QuestionRow>
        ))}
      </ul>
    </SortableContext>
  );
}

function DropZone({
  id,
  children,
  label,
  empty = false,
}: {
  id: string;
  children?: ReactNode;
  label?: string;
  empty?: boolean;
}) {
  const forbidden = useContext(OutlineDragContext);
  const zoneParent = id.startsWith("c-") ? Number(id.slice(2)) : null;
  const { setNodeRef, isOver } = useDroppable({
    id,
    disabled: zoneParent !== null && forbidden?.has(zoneParent) === true,
  });
  return (
    <div
      ref={setNodeRef}
      className={`rounded ${empty ? "min-h-2" : ""} ${isOver ? "bg-sky-50 ring-1 ring-sky-300" : ""}`}
    >
      {children}
      {label ? <div className="px-2 py-1 text-center text-xs text-slate-600">{label}</div> : null}
    </div>
  );
}

function TreeView({
  nodes,
  depth,
  canEdit,
  canAmend,
  busy,
  confirmingDelete,
  handlers,
  courseId,
  assignmentId,
}: {
  nodes: TreeNode[];
  depth: number;
  canEdit: boolean;
  canAmend: boolean;
  busy: boolean;
  confirmingDelete: number | null;
  handlers: RowHandlers;
  courseId: string;
  assignmentId: number;
}) {
  return (
    <Group
      nodes={nodes}
      depth={depth}
      canEdit={canEdit}
      canAmend={canAmend}
      busy={busy}
      confirmingDelete={confirmingDelete}
      handlers={handlers}
      courseId={courseId}
      assignmentId={assignmentId}
    />
  );
}

/** Chrome overrides for non-exam consumers (PDF assignments, M7). */
export interface OutlineChrome {
  /** Hide the exam-template link when null/undefined under a chrome override. */
  templateTo?: string | null;
  /** Contextual help for this workflow's outline page. */
  help?: ContextualHelpTarget;
}

export function OutlinePage({
  chrome,
  assignmentId: assignmentIdProp,
}: {
  chrome?: OutlineChrome;
  assignmentId?: number;
} = {}) {
  usePageTitle("Outline");
  const { courseId, assignmentId } = useParams<{ courseId: string; assignmentId: string }>();
  const aid = assignmentIdProp ?? Number(assignmentId);
  const objectNoun = chrome ? "assignment" : "exam";

  const [outline, setOutline] = useState<Outline | null>(null);
  const [isInstructor, setIsInstructor] = useState(false);
  const [canAuthorSetup, setCanAuthorSetup] = useState(false);
  const [timeZone, setTimeZone] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState<number | null>(null);
  const [draggingId, setDraggingId] = useState<number | null>(null);

  const load = useCallback(async () => {
    if (!courseId || !aid) return;
    setLoading(true);
    setError(null);
    try {
      const [doc, course, policy] = await Promise.all([
        getOutline(courseId, aid),
        getCourse(courseId),
        getAssignmentGradingSetupPolicy(courseId, aid),
      ]);
      setOutline(doc);
      setIsInstructor(course.role === "instructor");
      setCanAuthorSetup(policy.can_edit_grading_setup);
      setTimeZone(course.lms_time_zone ?? null);
    } catch (e) {
      setError(errorMessage(e, "Failed to load the outline."));
    } finally {
      setLoading(false);
    }
  }, [courseId, aid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const run = useCallback(async (fn: () => Promise<Outline>) => {
    setBusy(true);
    setActionError(null);
    try {
      setOutline(await fn());
      return true;
    } catch (e) {
      setActionError(errorMessage(e, "The change was rejected."));
      return false;
    } finally {
      setBusy(false);
    }
  }, []);

  const tree = useMemo(() => buildTree(outline?.questions ?? []), [outline]);
  const idx = useTreeIndex(tree);

  /** Parents that would create a cycle: the dragged question and its descendants. */
  const forbiddenDropParents = useMemo(() => {
    if (draggingId === null || !outline) return null;
    const parentById = new Map(outline.questions.map((q) => [q.id, q.parent_id]));
    const forbidden = new Set<number>([draggingId]);
    for (const q of outline.questions) {
      let p = q.parent_id;
      while (p !== null) {
        if (p === draggingId) {
          forbidden.add(q.id);
          break;
        }
        p = parentById.get(p) ?? null;
      }
    }
    return forbidden;
  }, [draggingId, outline]);

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 4 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  /** Insert `activeId` into target sibling group at `insertIndex` (index in the group *with* the node still present). */
  const commitMove = useCallback(
    (activeId: number, targetParent: number | null, members: TreeNode[], insertIndex: number) => {
      if (!courseId) return;
      const currentParent = idx.parentOf.get(activeId) ?? null;
      const without = members.filter((n) => n.q.id !== activeId);
      let pos = insertIndex;
      const activeIdx = members.findIndex((n) => n.q.id === activeId);
      if (activeIdx !== -1 && activeIdx < insertIndex) pos -= 1;
      pos = Math.max(0, Math.min(pos, without.length));
      if (currentParent === targetParent && pos === (idx.indexOf.get(activeId) ?? -1)) return;
      const patch: { parent_id?: number | null; position: number } = { position: pos };
      if (currentParent !== targetParent) patch.parent_id = targetParent;
      void run(() => updateOutlineQuestion(courseId, aid, activeId, patch));
    },
    [courseId, aid, idx, run],
  );

  const handleDragEnd = useCallback(
    (event: DragEndEvent) => {
      const { active, over } = event;
      if (!over) return;
      const activeId = Number(String(active.id).replace(/^q-/, ""));
      const overId = String(over.id);

      if (overId === "root" || overId.startsWith("c-")) {
        const targetParent = overId === "root" ? null : Number(overId.slice(2));
        if (targetParent !== null && forbiddenDropParents?.has(targetParent)) return;
        const members = idx.siblingsOf(targetParent);
        // The root zone sits above the list, so a drop lands at the top;
        // child zones wrap their children, so appending stays last.
        commitMove(activeId, targetParent, members, overId === "root" ? 0 : members.length);
        return;
      }

      const overQid = Number(overId.replace(/^q-/, ""));
      if (overQid === activeId) return;
      const targetParent = idx.parentOf.get(overQid) ?? null;
      if (targetParent !== null && forbiddenDropParents?.has(targetParent)) return;
      const members = idx.siblingsOf(targetParent);
      const overIndex = idx.indexOf.get(overQid) ?? 0;
      // Drop below the over item's midpoint → insert after it.
      const activeRect = active.rect.current.translated;
      const activeCenter =
        (activeRect?.top ?? active.rect.current.initial?.top ?? 0) +
        (active.rect.current.initial?.height ?? 0) / 2;
      const overCenter = over.rect.top + over.rect.height / 2;
      const insertIndex = overIndex + (activeCenter > overCenter ? 1 : 0);
      commitMove(activeId, targetParent, members, insertIndex);
    },
    [idx, commitMove, forbiddenDropParents],
  );

  const handleRubricReadyChange = useCallback((questionId: number, ready: boolean) => {
    setOutline((current) => {
      if (!current) return current;
      let changed = false;
      const questions = current.questions.map((question) => {
        if (question.id !== questionId || question.rubric_ready === ready) return question;
        changed = true;
        return { ...question, rubric_ready: ready };
      });
      return changed ? { ...current, questions } : current;
    });
  }, []);

  const handlers: RowHandlers = {
    onMove: (q, dir) => {
      const p = idx.parentOf.get(q.id) ?? null;
      const sibs = idx.siblingsOf(p);
      const ni = (idx.indexOf.get(q.id) ?? 0) + dir;
      if (ni < 0 || ni >= sibs.length) return;
      void run(() => updateOutlineQuestion(courseId!, aid, q.id, { position: ni }));
    },
    onIndent: (q) => {
      const p = idx.parentOf.get(q.id) ?? null;
      const sibs = idx.siblingsOf(p);
      const prev = sibs[(idx.indexOf.get(q.id) ?? 0) - 1];
      if (!prev) return;
      void run(() => updateOutlineQuestion(courseId!, aid, q.id, { parent_id: prev.q.id }));
    },
    onOutdent: (q) => {
      const p = idx.parentOf.get(q.id);
      if (p === null || p === undefined) return;
      const gp = idx.parentOf.get(p) ?? null;
      const parentIndex = idx.indexOf.get(p) ?? 0;
      void run(() =>
        updateOutlineQuestion(courseId!, aid, q.id, { parent_id: gp, position: parentIndex + 1 }),
      );
    },
    onAddChild: (q) => {
      void run(() =>
        createOutlineQuestion(courseId!, aid, { title: "New question", parent_id: q.id }),
      );
    },
    onSave: async (q, patch) => {
      setBusy(true);
      setActionError(null);
      try {
        setOutline(await updateOutlineQuestion(courseId!, aid, q.id, patch));
        return true as const;
      } catch (e) {
        if (e instanceof ApiError && e.fieldErrors && Object.keys(e.fieldErrors).length > 0) {
          return e.fieldErrors as FieldErrorMap;
        }
        setActionError(errorMessage(e, "The change was rejected."));
        return {};
      } finally {
        setBusy(false);
      }
    },
    onRequestDelete: (q) => setConfirmingDelete(q.id),
    onConfirmDelete: (q) => {
      setConfirmingDelete(null);
      void run(() => deleteOutlineQuestion(courseId!, aid, q.id, q.descendant_count > 0));
    },
    onCancelDelete: () => setConfirmingDelete(null),
    onRubricReadyChange: handleRubricReadyChange,
  };

  if (loading) return <LoadingState label="Loading outline…" />;
  if (error)
    return <ErrorState title="Could not load outline" detail={error} onRetry={() => void load()} />;
  if (!outline) return null;

  const published = outline.published_at != null;
  const gradingStarted = outline.grading_started === true;
  const canEdit = canAuthorSetup && !published;
  const canAmendRubrics = canAuthorSetup && published && gradingStarted;
  const s = outline.summary;
  const maximumLabel = outline.lms_linked ? "LMS maximum" : "max points";
  const missingPoints = outline.questions.filter(
    (q) => q.descendant_count === 0 && q.points === null,
  ).length;
  const complete = s.leaf_count > 0 && s.points_match && missingPoints === 0;

  return (
    <div className="mx-auto space-y-4">
      <div>
        <div className="flex items-start justify-between gap-4">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-2xl font-semibold text-slate-900">Outline</h1>
              <HelpLink {...(chrome?.help ?? STAFF_HELP.examOutline)} />
            </div>
          </div>
          {isInstructor && (chrome ? chrome.templateTo != null : true) ? (
            <Link
              to={chrome?.templateTo ?? `/courses/${courseId}/exams/${aid}/exam-template`}
              className="rounded bg-sky-700 px-3 py-1.5 text-sm text-white hover:bg-sky-800"
            >
              Template →
            </Link>
          ) : null}
        </div>
        <p className="mt-1 text-sm text-slate-600">
          Leaf total <strong>{formatPoints(s.leaf_total)}</strong> / {maximumLabel}{" "}
          <strong>{s.points_possible ? formatPoints(s.points_possible) : "—"}</strong>
          {s.points_match ? " — totals match" : " — totals differ"}
          {!canEdit ? (published ? " (published — unpublish to edit)" : " (read-only)") : ""}
        </p>
        {published ? (
          <p className="mt-1 text-sm text-emerald-700">
            Grading setup published
            {outline.published_by_email ? ` by ${outline.published_by_email}` : ""}
            {outline.published_at
              ? ` at ${formatDateTimeInTimeZone(outline.published_at, timeZone)}`
              : ""}
            {outline.revision != null ? ` · revision ${outline.revision}` : ""}
            {gradingStarted
              ? " — grading has begun; the outline is locked, but rubric items can still be added and relabeled (points, grouping, and deletion stay locked)."
              : " — the outline is locked until it is unpublished."}
          </p>
        ) : null}
      </div>

      <div
        role="status"
        className={`rounded-lg border p-3 text-sm ${
          complete
            ? "border-emerald-200 bg-emerald-50 text-emerald-800"
            : "border-amber-200 bg-amber-50 text-amber-800"
        }`}
      >
        {complete
          ? `Outline complete — ${formatCount(s.leaf_count, "leaf question")} totaling ${formatPoints(s.leaf_total)}.`
          : s.leaf_count === 0
            ? "Add at least one leaf question with points to complete the outline."
            : !s.points_match
              ? `Leaf total ${formatPoints(s.leaf_total)} does not match the ${maximumLabel} ${s.points_possible ? formatPoints(s.points_possible) : "—"}; it must match before publishing.`
              : `${formatCount(missingPoints, "leaf question")} ${missingPoints === 1 ? "has" : "have"} no points; every leaf needs points before publishing.`}
      </div>

      {!published && (s.publish_blockers?.length ?? 0) > 0 ? (
        <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
          <p className="font-medium">Publishing is blocked until:</p>
          <ul className="mt-1 list-disc pl-5">
            {(s.publish_blockers ?? []).map((b) => (
              <li key={b}>{b}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {actionError ? (
        <InlineError panel>{actionError}</InlineError>
      ) : null}

      {canAuthorSetup ? (
        <div className="flex flex-wrap items-center gap-2">
          {canEdit ? (
            <Button
              variant="primary"
              size="md"
              type="button"
              disabled={busy}
              onClick={() =>
                void run(() =>
                  createOutlineQuestion(courseId!, aid, { title: "New question" }),
                )
              }
            >
              + Add question
            </Button>
          ) : null}
          {published ? (
            gradingStarted ? (
              <span className="text-sm text-slate-600">
                Grading has begun — setup is locked.
              </span>
            ) : (
              <Button
                variant="secondary"
                size="md"
                type="button"
                disabled={busy}
                onClick={() => void run(() => unpublishOutline(courseId!, aid))}
              >
                Unpublish grading setup
              </Button>
            )
          ) : (
            <Button variant="secondary" size="md" className="border-emerald-600 text-emerald-700"
              disabled={busy}
              onClick={() => void run(() => publishOutline(courseId!, aid))}
            >
              Publish grading setup
            </Button>
          )}
        </div>
      ) : null}

      {outline.questions.length === 0 ? (
        <EmptyState
          title="No outline yet"
          description={
            canAuthorSetup
              ? `Add questions to build the ${objectNoun} outline.`
              : `An instructor has not built an outline for this ${objectNoun}.`
          }
        />
      ) : (
        <DndContext
          sensors={sensors}
          collisionDetection={closestCenter}
          onDragStart={(e) =>
            setDraggingId(Number(String(e.active.id).replace(/^q-/, "")))
          }
          onDragEnd={(e) => {
            setDraggingId(null);
            handleDragEnd(e);
          }}
          onDragCancel={() => setDraggingId(null)}
        >
          <OutlineDragContext.Provider value={forbiddenDropParents}>
            <DropZone id="root" label="Drop here for top level" />
            <TreeView
              nodes={tree}
              depth={0}
              canEdit={canEdit}
              canAmend={canAmendRubrics}
              busy={busy}
              confirmingDelete={confirmingDelete}
              handlers={handlers}
              courseId={courseId!}
              assignmentId={aid}
            />
          </OutlineDragContext.Provider>
        </DndContext>
      )}
    </div>
  );
}
