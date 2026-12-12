import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";

import {
  ApiError,
  copyRubric,
  createRubricEntry,
  deleteRubricEntry,
  getOutline,
  getRubric,
  listAllAssignments,
  listAllCourses,
  updateRubricConfig,
  updateRubricEntry,
  type Assignment,
  type Course,
  type Outline,
  type Rubric,
  type RubricEntry,
} from "../api/client";
import { LoadingState } from "./states";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "./formErrors";
import { pointsLabel } from "../lib/points";

interface Props {
  courseId: string;
  assignmentId: number;
  questionId: number;
  questionTitle: string;
  canEdit: boolean;
  /** Published + grading begun: score-neutral amendments only (ADR 0067). */
  canAmend?: boolean;
}

type ConfigDraft = {
  scoring_mode: "additive" | "deductive" | "manual";
  manual_base: string;
  allow_negative: boolean;
  allow_over_max: boolean;
};

function draftFrom(rubric: Rubric): ConfigDraft {
  return {
    scoring_mode: rubric.scoring_mode as ConfigDraft["scoring_mode"],
    manual_base: rubric.manual_base ?? "",
    allow_negative: rubric.allow_negative,
    allow_over_max: rubric.allow_over_max,
  };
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

interface EntryNode {
  entry: RubricEntry;
  children: EntryNode[];
}

function buildEntryTree(entries: RubricEntry[]): EntryNode[] {
  const byId = new Map<number, EntryNode>();
  const roots: EntryNode[] = [];
  for (const e of entries) byId.set(e.id, { entry: e, children: [] });
  for (const e of entries) {
    const node = byId.get(e.id)!;
    if (e.parent_id === null) roots.push(node);
    else byId.get(e.parent_id)?.children.push(node);
  }
  return roots;
}

const MODE_LABELS: Record<string, string> = {
  additive: "Additive",
  deductive: "Deductive",
  manual: "Manual",
};

export function RubricPanel({
  courseId,
  assignmentId,
  questionId,
  questionTitle,
  canEdit,
  canAmend = false,
}: Props) {
  const [rubric, setRubric] = useState<Rubric | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const {
    fieldErrors,
    formError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("The change was rejected.");
  const [busy, setBusy] = useState(false);

  // Config draft stays null until the user edits, so failed saves and
  // unrelated entry mutations never clobber typed-but-unsaved values.
  const [draft, setDraft] = useState<ConfigDraft | null>(null);
  const config = draft ?? (rubric ? draftFrom(rubric) : null);

  const [editingEntry, setEditingEntry] = useState<{
    id: number;
    title: string;
    points: string;
    description: string;
  } | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);

  // Amendment mode (grading begun): new entries need an explicit points
  // value up front because item points lock immediately after creation.
  const [pendingAdd, setPendingAdd] = useState<{
    kind: "item" | "group";
    parentId: number | null;
  } | null>(null);
  const [addTitle, setAddTitle] = useState("");
  const [addPoints, setAddPoints] = useState("");

  // Copy-rubric picker state (P05-02).
  const [showPicker, setShowPicker] = useState(false);
  const [courses, setCourses] = useState<Course[]>([]);
  const [assignments, setAssignments] = useState<Assignment[]>([]);
  const [sourceOutline, setSourceOutline] = useState<Outline | null>(null);
  const [srcCourseId, setSrcCourseId] = useState("");
  const [srcAssignmentId, setSrcAssignmentId] = useState<number | null>(null);
  const [srcQuestionId, setSrcQuestionId] = useState<number | null>(null);
  const [pickerLoading, setPickerLoading] = useState(false);
  const [pickerError, setPickerError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setRubric(await getRubric(courseId, assignmentId, questionId));
    } catch (e) {
      setError(errorMessage(e, "Failed to load the rubric."));
    } finally {
      setLoading(false);
    }
  }, [courseId, assignmentId, questionId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const run = useCallback(
    async (
      fn: () => Promise<Rubric>,
      targets: FieldErrorTargets = {},
      message = "The change was rejected.",
    ) => {
      setBusy(true);
      clearErrors();
      try {
        setRubric(await fn());
        return true;
      } catch (e) {
        applyApiError(e, targets, message);
        return false;
      } finally {
        setBusy(false);
      }
    },
    [applyApiError, clearErrors],
  );

  const configTargets: FieldErrorTargets = {
    scoring_mode: { id: "rubric-scoring-mode", label: "Scoring mode" },
    manual_base: { id: "rubric-manual-base", label: "Base score" },
  };
  const editEntryTargets: FieldErrorTargets = {
    title: { id: "rubric-edit-title", label: "Title" },
    points: { id: "rubric-edit-points", label: "Points" },
    description: { id: "rubric-edit-description", label: "Description" },
  };
  const addEntryTargets: FieldErrorTargets = {
    title: { id: "rubric-add-title", label: "New entry title" },
    points: { id: "rubric-add-points", label: "New item points" },
  };
  const copyTargets: FieldErrorTargets = {
    source_course_id: { id: "rubric-copy-course", label: "Course" },
    source_assignment_id: { id: "rubric-copy-assignment", label: "Assignment" },
    source_question_id: { id: "rubric-copy-question", label: "Question" },
  };

  const saveConfig = () => {
    if (!config) return;
    const body: Record<string, unknown> = {
      scoring_mode: config.scoring_mode,
      allow_negative: config.allow_negative,
      allow_over_max: config.allow_over_max,
    };
    if (config.scoring_mode === "manual") {
      body.manual_base = config.manual_base.trim() === "" ? null : config.manual_base.trim();
    }
    void run(
      () => updateRubricConfig(courseId, assignmentId, questionId, body),
      configTargets,
      "The rubric settings were rejected.",
    ).then(
      (ok) => {
        if (ok) setDraft(null);
      },
    );
  };

  const addEntry = (kind: "item" | "group", parentId: number | null = null) => {
    void run(() =>
      createRubricEntry(courseId, assignmentId, questionId, {
        kind,
        title: kind === "item" ? "New item" : "New group",
        description: "",
        points: kind === "item" ? "0.00" : null,
        parent_id: parentId,
      }),
    );
  };

  const startAdd = (kind: "item" | "group", parentId: number | null = null) => {
    clearErrors();
    if (amend) {
      setPendingAdd({ kind, parentId });
      setAddTitle("");
      setAddPoints("");
    } else {
      addEntry(kind, parentId);
    }
  };

  const submitAdd = () => {
    if (!pendingAdd || !addTitle.trim()) return;
    const isItem = pendingAdd.kind === "item";
    if (isItem && addPoints.trim() === "") return;
    void run(
      () =>
        createRubricEntry(courseId, assignmentId, questionId, {
          kind: pendingAdd.kind,
          title: addTitle.trim(),
          description: "",
          points: isItem ? addPoints.trim() : null,
          parent_id: pendingAdd.parentId,
        }),
      addEntryTargets,
      "The rubric entry was rejected.",
    ).then((ok) => {
      if (ok) setPendingAdd(null);
    });
  };

  const moveEntry = (node: EntryNode, siblings: EntryNode[], dir: -1 | 1) => {
    const index = siblings.findIndex((n) => n.entry.id === node.entry.id);
    const target = index + dir;
    if (target < 0 || target >= siblings.length) return;
    void run(() =>
      updateRubricEntry(courseId, assignmentId, questionId, node.entry.id, {
        position: target,
      }),
    );
  };

  const indentEntry = (node: EntryNode, siblings: EntryNode[]) => {
    const index = siblings.findIndex((n) => n.entry.id === node.entry.id);
    const prev = index > 0 ? siblings[index - 1] : null;
    if (!prev || prev.entry.kind !== "group" || node.entry.kind !== "item") return;
    void run(() =>
      updateRubricEntry(courseId, assignmentId, questionId, node.entry.id, {
        parent_id: prev.entry.id,
      }),
    );
  };

  const outdentEntry = (node: EntryNode, allTop: EntryNode[]) => {
    if (node.entry.kind !== "item" || node.entry.parent_id === null) return;
    const groupIndex = allTop.findIndex((n) => n.entry.id === node.entry.parent_id);
    void run(() =>
      updateRubricEntry(courseId, assignmentId, questionId, node.entry.id, {
        parent_id: null,
        position: groupIndex + 1,
      }),
    );
  };

  const commitEntry = async (entry: RubricEntry) => {
    if (!editingEntry || editingEntry.id !== entry.id) return;
    const patch: Record<string, unknown> = {};
    if (editingEntry.title.trim() !== entry.title) patch.title = editingEntry.title.trim();
    if (editingEntry.description !== entry.description)
      patch.description = editingEntry.description;
    if (entry.kind === "item" && !amend) {
      const next = editingEntry.points.trim();
      if (next !== (entry.points ?? "")) patch.points = next;
    }
    if (Object.keys(patch).length === 0) {
      setEditingEntry(null);
      return;
    }
    if (
      await run(
        () => updateRubricEntry(courseId, assignmentId, questionId, entry.id, patch),
        editEntryTargets,
        "The rubric entry was rejected.",
      )
    ) {
      setEditingEntry(null);
    }
  };

  const requestDelete = (entry: RubricEntry, childCount: number) => {
    if (childCount > 0) {
      setConfirmDeleteId(entry.id);
    } else {
      void run(() => deleteRubricEntry(courseId, assignmentId, questionId, entry.id));
    }
  };

  const openPicker = async () => {
    clearErrors();
    setShowPicker(true);
    setPickerError(null);
    setPickerLoading(true);
    try {
      setCourses(await listAllCourses());
    } catch (e) {
      setPickerError(errorMessage(e, "Failed to load courses."));
    } finally {
      setPickerLoading(false);
    }
  };

  const pickCourse = async (cid: string) => {
    setSrcCourseId(cid);
    setSrcAssignmentId(null);
    setSrcQuestionId(null);
    setAssignments([]);
    setSourceOutline(null);
    if (!cid) return;
    setPickerLoading(true);
    setPickerError(null);
    try {
      setAssignments(await listAllAssignments(cid));
    } catch (e) {
      setPickerError(errorMessage(e, "Failed to load assignments."));
    } finally {
      setPickerLoading(false);
    }
  };

  const pickAssignment = async (aid: number | null) => {
    setSrcAssignmentId(aid);
    setSrcQuestionId(null);
    setSourceOutline(null);
    if (aid === null || !srcCourseId) return;
    setPickerLoading(true);
    setPickerError(null);
    try {
      setSourceOutline(await getOutline(srcCourseId, aid));
    } catch (e) {
      setPickerError(errorMessage(e, "Failed to load the source outline."));
    } finally {
      setPickerLoading(false);
    }
  };

  const sourceLeaves = useMemo(
    () =>
      (sourceOutline?.questions ?? []).filter(
        (q) =>
          q.descendant_count === 0 &&
          !(srcCourseId === courseId && srcAssignmentId === assignmentId && q.id === questionId),
      ),
    [sourceOutline, srcCourseId, srcAssignmentId, courseId, assignmentId, questionId],
  );

  const doCopy = () => {
    if (!srcCourseId || srcAssignmentId === null || srcQuestionId === null) return;
    void run(
      () =>
        copyRubric(courseId, assignmentId, questionId, {
          source_course_id: Number(srcCourseId),
          source_assignment_id: srcAssignmentId,
          source_question_id: srcQuestionId,
        }),
      copyTargets,
      "The rubric copy was rejected.",
    ).then((ok) => {
      if (ok) {
        setShowPicker(false);
        setDraft(null);
      }
    });
  };

  const amend = canAmend && !canEdit;
  const entriesEditable = canEdit || amend;

  const tree = useMemo(() => buildEntryTree(rubric?.entries ?? []), [rubric]);

  const renderEntry = (node: EntryNode, siblings: EntryNode[], depth: number): ReactNode => {
    const { entry } = node;
    const index = siblings.findIndex((n) => n.entry.id === entry.id);
    const isEditing = editingEntry?.id === entry.id;
    const prev = index > 0 ? siblings[index - 1] : null;
    const childCount = node.children.length;
    const confirming = confirmDeleteId === entry.id;

    return (
      <li
        key={entry.id}
        className="rounded border border-slate-200 bg-slate-50 px-2 py-1.5"
        style={{ marginLeft: depth * 20 }}
      >
        {isEditing ? (
          <div className="flex flex-wrap items-center gap-2">
            <input
              id="rubric-edit-title"
              aria-label={`Title for ${entry.title}`}
              value={editingEntry!.title}
              onChange={(e) => {
                setEditingEntry({ ...editingEntry!, title: e.target.value });
                clearFieldError("title");
              }}
              {...fieldErrorProps("rubric-edit-title", fieldErrors.title)}
              className="w-48 rounded border border-slate-300 px-2 py-1 text-sm"
            />
            <FieldErrors id="rubric-edit-title" messages={fieldErrors.title} />
            {entry.kind === "item" ? (
              <input
                id="rubric-edit-points"
                aria-label={`Points for ${entry.title}`}
                value={editingEntry!.points}
                disabled={amend}
                onChange={(e) => {
                  setEditingEntry({ ...editingEntry!, points: e.target.value });
                  clearFieldError("points");
                }}
                {...fieldErrorProps("rubric-edit-points", fieldErrors.points)}
                className="w-24 rounded border border-slate-300 px-2 py-1 text-sm disabled:bg-slate-100"
              />
            ) : null}
            {entry.kind === "item" ? (
              <FieldErrors id="rubric-edit-points" messages={fieldErrors.points} />
            ) : null}
            <input
              id="rubric-edit-description"
              aria-label={`Description for ${entry.title}`}
              value={editingEntry!.description}
              onChange={(e) => {
                setEditingEntry({ ...editingEntry!, description: e.target.value });
                clearFieldError("description");
              }}
              {...fieldErrorProps("rubric-edit-description", fieldErrors.description)}
              placeholder="description (optional)"
              className="w-56 rounded border border-slate-300 px-2 py-1 text-sm"
            />
            <FieldErrors id="rubric-edit-description" messages={fieldErrors.description} />
            <button
              type="button"
              onClick={() => void commitEntry(entry)}
              disabled={busy || !editingEntry!.title.trim()}
              className="rounded bg-sky-600 px-2 py-1 text-xs font-medium text-white disabled:opacity-50"
            >
              Save
            </button>
            <button
              type="button"
              onClick={() => setEditingEntry(null)}
              className="rounded border border-slate-300 px-2 py-1 text-xs text-slate-600"
            >
              Cancel
            </button>
          </div>
        ) : (
          <div className="flex flex-wrap items-center gap-2">
            <span
              className={`rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${
                entry.kind === "group"
                  ? "bg-violet-100 text-violet-800"
                  : "bg-sky-100 text-sky-800"
              }`}
            >
              {entry.kind === "group" ? "Group" : "Item"}
            </span>
            <span className="text-sm font-medium text-slate-800">{entry.title}</span>
            {entry.kind === "item" ? (
              <span className="text-xs text-slate-500">
                {entry.points ? `${entry.points} ${pointsLabel(entry.points)}` : "—"}
              </span>
            ) : null}
            {entry.description ? (
              <span className="text-xs text-slate-500">{entry.description}</span>
            ) : null}
            {entriesEditable ? (
              <span className="ml-auto flex flex-wrap items-center gap-1">
                <button
                  type="button"
                  aria-label={`Move ${entry.title} up`}
                  disabled={busy || index === 0}
                  onClick={() => moveEntry(node, siblings, -1)}
                  className="rounded border border-slate-300 px-1.5 py-0.5 text-xs text-slate-600 disabled:opacity-40"
                >
                  ↑
                </button>
                <button
                  type="button"
                  aria-label={`Move ${entry.title} down`}
                  disabled={busy || index === siblings.length - 1}
                  onClick={() => moveEntry(node, siblings, 1)}
                  className="rounded border border-slate-300 px-1.5 py-0.5 text-xs text-slate-600 disabled:opacity-40"
                >
                  ↓
                </button>
                {canEdit && entry.kind === "item" && depth === 0 ? (
                  <button
                    type="button"
                    aria-label={`Group ${entry.title} under previous group`}
                    disabled={busy || prev?.entry.kind !== "group"}
                    onClick={() => indentEntry(node, siblings)}
                    className="rounded border border-slate-300 px-1.5 py-0.5 text-xs text-slate-600 disabled:opacity-40"
                  >
                    Group
                  </button>
                ) : null}
                {canEdit && entry.kind === "item" && entry.parent_id !== null ? (
                  <button
                    type="button"
                    aria-label={`Move ${entry.title} out of its group`}
                    disabled={busy}
                    onClick={() => outdentEntry(node, tree)}
                    className="rounded border border-slate-300 px-1.5 py-0.5 text-xs text-slate-600 disabled:opacity-40"
                  >
                    Ungroup
                  </button>
                ) : null}
                <button
                  type="button"
                  aria-label={`Edit ${entry.title}`}
                  disabled={busy}
                  onClick={() => {
                    clearErrors();
                    setEditingEntry({
                      id: entry.id,
                      title: entry.title,
                      points: entry.points ?? "",
                      description: entry.description,
                    });
                  }}
                  className="rounded border border-slate-300 px-1.5 py-0.5 text-xs text-slate-600 disabled:opacity-40"
                >
                  Edit
                </button>
                {canEdit ? (
                  confirming ? (
                  <span className="flex items-center gap-1 rounded border border-red-200 bg-red-50 px-2 py-0.5 text-xs text-red-800">
                    {childCount > 0
                      ? `Delete group and its ${childCount} item(s)?`
                      : "Delete?"}
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => {
                        setConfirmDeleteId(null);
                        void run(() =>
                          deleteRubricEntry(
                            courseId,
                            assignmentId,
                            questionId,
                            entry.id,
                            childCount > 0,
                          ),
                        );
                      }}
                      className="font-semibold hover:underline"
                    >
                      Confirm
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmDeleteId(null)}
                      className="hover:underline"
                    >
                      Cancel
                    </button>
                  </span>
                  ) : (
                    <button
                      type="button"
                      aria-label={`Delete ${entry.title}`}
                      disabled={busy}
                      onClick={() => requestDelete(entry, childCount)}
                      className="rounded border border-red-200 px-1.5 py-0.5 text-xs text-red-700 disabled:opacity-40"
                    >
                      Delete
                    </button>
                  )
                ) : null}
              </span>
            ) : null}
          </div>
        )}
        {entry.kind === "group" ? (
          <div className="mt-1">
            {node.children.length > 0 ? (
              <ul className="space-y-1">
                {node.children.map((child) =>
                  renderEntry(child, node.children, depth + 1),
                )}
              </ul>
            ) : (
              <p className="px-1 text-xs text-slate-400">No items in this group.</p>
            )}
            {entriesEditable ? (
              <button
                type="button"
                disabled={busy}
                onClick={() => startAdd("item", entry.id)}
                className="mt-1 rounded border border-slate-300 px-1.5 py-0.5 text-xs text-slate-600 disabled:opacity-40"
              >
                + Item in group
              </button>
            ) : null}
          </div>
        ) : null}
      </li>
    );
  };

  if (loading) return <LoadingState label="Loading rubric…" />;
  if (error)
    return (
      <p role="alert" className="rounded border border-red-200 bg-red-50 p-2 text-sm text-red-800">
        {error}
      </p>
    );
  if (!rubric || !config) return null;

  const isManual = rubric.scoring_mode === "manual";
  const activeErrorTargets: FieldErrorTargets = {
    ...configTargets,
    ...(pendingAdd ? addEntryTargets : editEntryTargets),
    ...copyTargets,
  };

  return (
    <div
      role="region"
      aria-label={`Rubric for ${questionTitle}`}
      className="mt-2 rounded-lg border border-slate-200 bg-slate-50 p-3"
    >
      <h3 className="text-sm font-semibold text-slate-800">
        Rubric — {MODE_LABELS[rubric.scoring_mode] ?? rubric.scoring_mode}
      </h3>
      {amend ? (
        <p className="mt-1 text-xs text-slate-500">
          Grading has begun — you can add items and edit titles, descriptions,
          and order. Points, grouping, and deletion are locked.
        </p>
      ) : null}

      {rubric.ready ? null : (
        <p className="mt-1 text-xs text-amber-700">
          This leaf is not publish-ready: manual leaves need a base score, and
          other leaves need at least one rubric item.
        </p>
      )}

      <div className="mt-2 flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-xs text-slate-600">
          Scoring mode
          <select
            id="rubric-scoring-mode"
            aria-label="Scoring mode"
            value={config.scoring_mode}
            disabled={!canEdit || busy}
            onChange={(e) => {
              setDraft({
                ...config,
                scoring_mode: e.target.value as ConfigDraft["scoring_mode"],
              });
              clearFieldError("scoring_mode");
            }}
            {...fieldErrorProps("rubric-scoring-mode", fieldErrors.scoring_mode)}
            className="rounded border border-slate-300 px-2 py-1 text-sm"
          >
            <option value="additive">Additive (start at 0, awards ≥ 0)</option>
            <option value="deductive">Deductive (start at max, penalties ≤ 0)</option>
            <option value="manual">Manual (instructor enters base score)</option>
          </select>
          <FieldErrors id="rubric-scoring-mode" messages={fieldErrors.scoring_mode} />
        </label>
        {config.scoring_mode === "manual" ? (
          <label className="flex flex-col gap-1 text-xs text-slate-600">
            Base score
            <input
              id="rubric-manual-base"
              aria-label="Manual base score"
              value={config.manual_base}
              disabled={!canEdit || busy}
              onChange={(e) => {
                setDraft({ ...config, manual_base: e.target.value });
                clearFieldError("manual_base");
              }}
              {...fieldErrorProps("rubric-manual-base", fieldErrors.manual_base)}
              placeholder="0.00"
              className="w-24 rounded border border-slate-300 px-2 py-1 text-sm"
            />
            <FieldErrors id="rubric-manual-base" messages={fieldErrors.manual_base} />
          </label>
        ) : null}
        <label className="flex items-center gap-1 text-xs text-slate-600">
          <input
            type="checkbox"
            aria-label="Allow negative scores"
            checked={config.allow_negative}
            disabled={!canEdit || busy}
            onChange={(e) => setDraft({ ...config, allow_negative: e.target.checked })}
          />
          Allow negative
        </label>
        <label className="flex items-center gap-1 text-xs text-slate-600">
          <input
            type="checkbox"
            aria-label="Allow scores above maximum"
            checked={config.allow_over_max}
            disabled={!canEdit || busy}
            onChange={(e) => setDraft({ ...config, allow_over_max: e.target.checked })}
          />
          Allow over max
        </label>
        {canEdit ? (
          <button
            type="button"
            disabled={busy}
            onClick={saveConfig}
            className="rounded bg-sky-600 px-3 py-1 text-xs font-medium text-white disabled:opacity-50"
          >
            Save rubric settings
          </button>
        ) : null}
      </div>

      <FieldErrorSummary
        errors={fieldErrors}
        targets={activeErrorTargets}
      />
      <FormError message={formError} className="mt-2 rounded border border-red-200 bg-red-50 p-2 text-sm text-red-800" />

      {isManual ? (
        <p className="mt-3 text-sm text-slate-600">
          Manual scoring is configured — rubric items are disabled for this question.
        </p>
      ) : (
        <div className="mt-3">
          {tree.length === 0 ? (
            <p className="text-sm text-slate-500">No rubric items yet.</p>
          ) : (
            <ul className="space-y-1">{tree.map((n) => renderEntry(n, tree, 0))}</ul>
          )}
          {pendingAdd ? (
            <div className="mt-2 flex flex-wrap items-center gap-2 rounded border border-slate-200 bg-white p-2">
              <span className="text-xs text-slate-600">
                New {pendingAdd.kind}
                {pendingAdd.parentId !== null
                  ? ` in "${
                      rubric.entries.find((e) => e.id === pendingAdd.parentId)?.title ??
                      "group"
                    }"`
                  : ""}
              </span>
              <input
                id="rubric-add-title"
                aria-label="New rubric entry title"
                value={addTitle}
                onChange={(e) => {
                  setAddTitle(e.target.value);
                  clearFieldError("title");
                }}
                {...fieldErrorProps("rubric-add-title", fieldErrors.title)}
                placeholder="Title"
                className="w-44 rounded border border-slate-300 px-2 py-1 text-sm"
              />
              <FieldErrors id="rubric-add-title" messages={fieldErrors.title} />
              {pendingAdd.kind === "item" ? (
                <input
                  id="rubric-add-points"
                  aria-label="New rubric item points"
                  value={addPoints}
                  onChange={(e) => {
                    setAddPoints(e.target.value);
                    clearFieldError("points");
                  }}
                  {...fieldErrorProps("rubric-add-points", fieldErrors.points)}
                  placeholder="Points"
                  className="w-24 rounded border border-slate-300 px-2 py-1 text-sm"
                />
              ) : null}
              {pendingAdd.kind === "item" ? (
                <FieldErrors id="rubric-add-points" messages={fieldErrors.points} />
              ) : null}
              <button
                type="button"
                disabled={
                  busy ||
                  !addTitle.trim() ||
                  (pendingAdd.kind === "item" && addPoints.trim() === "")
                }
                onClick={submitAdd}
                className="rounded bg-sky-600 px-2 py-1 text-xs font-medium text-white disabled:opacity-50"
              >
                Add
              </button>
              <button
                type="button"
                onClick={() => setPendingAdd(null)}
                className="rounded border border-slate-300 px-2 py-1 text-xs text-slate-600"
              >
                Cancel
              </button>
            </div>
          ) : null}
          {entriesEditable ? (
            <div className="mt-2 flex flex-wrap gap-2">
              <button
                type="button"
                disabled={busy}
                onClick={() => startAdd("item")}
                className="rounded border border-slate-300 px-2 py-1 text-xs text-slate-600 disabled:opacity-40"
              >
                + Add item
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => startAdd("group")}
                className="rounded border border-slate-300 px-2 py-1 text-xs text-slate-600 disabled:opacity-40"
              >
                + Add group
              </button>
              {canEdit ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void openPicker()}
                  className="rounded border border-slate-300 px-2 py-1 text-xs text-slate-600 disabled:opacity-40"
                >
                  Copy rubric…
                </button>
              ) : null}
            </div>
          ) : null}
          {canEdit && showPicker ? (
            <div className="mt-2 rounded border border-slate-200 bg-white p-2">
              <p className="text-xs font-medium text-slate-700">
                Copy rubric from another leaf question — this replaces the current
                rubric entirely. The target's scoring mode must already match the
                source's; bounds flags and manual base are copied.
              </p>
              {pickerError ? (
                <p role="alert" className="mt-1 text-xs text-red-700">
                  {pickerError}
                </p>
              ) : null}
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <label className="flex flex-col gap-0.5 text-xs text-slate-600">
                  Course
                  <select
                    id="rubric-copy-course"
                    aria-label="Source course"
                    value={srcCourseId}
                    disabled={pickerLoading || busy}
                    onChange={(e) => {
                      clearFieldError("source_course_id");
                      void pickCourse(e.target.value);
                    }}
                    {...fieldErrorProps("rubric-copy-course", fieldErrors.source_course_id)}
                    className="rounded border border-slate-300 px-2 py-1 text-sm"
                  >
                    <option value="">Select…</option>
                    {courses.map((c) => (
                      <option key={c.id} value={String(c.id)}>
                        {c.name}
                      </option>
                    ))}
                  </select>
                  <FieldErrors id="rubric-copy-course" messages={fieldErrors.source_course_id} />
                </label>
                <label className="flex flex-col gap-0.5 text-xs text-slate-600">
                  Assignment
                  <select
                    id="rubric-copy-assignment"
                    aria-label="Source assignment"
                    value={srcAssignmentId ?? ""}
                    disabled={pickerLoading || busy || !srcCourseId}
                    onChange={(e) => {
                      clearFieldError("source_assignment_id");
                      void pickAssignment(e.target.value === "" ? null : Number(e.target.value));
                    }}
                    {...fieldErrorProps("rubric-copy-assignment", fieldErrors.source_assignment_id)}
                    className="rounded border border-slate-300 px-2 py-1 text-sm"
                  >
                    <option value="">Select…</option>
                    {assignments.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.name}
                      </option>
                    ))}
                  </select>
                  <FieldErrors id="rubric-copy-assignment" messages={fieldErrors.source_assignment_id} />
                </label>
                <label className="flex flex-col gap-0.5 text-xs text-slate-600">
                  Question
                  <select
                    id="rubric-copy-question"
                    aria-label="Source question"
                    value={srcQuestionId ?? ""}
                    disabled={pickerLoading || busy || srcAssignmentId === null}
                    onChange={(e) => {
                      setSrcQuestionId(e.target.value === "" ? null : Number(e.target.value));
                      clearFieldError("source_question_id");
                    }}
                    {...fieldErrorProps("rubric-copy-question", fieldErrors.source_question_id)}
                    className="rounded border border-slate-300 px-2 py-1 text-sm"
                  >
                    <option value="">Select…</option>
                    {sourceLeaves.map((q) => (
                      <option key={q.id} value={q.id}>
                        {q.title}
                      </option>
                    ))}
                  </select>
                  <FieldErrors id="rubric-copy-question" messages={fieldErrors.source_question_id} />
                </label>
                <button
                  type="button"
                  disabled={busy || pickerLoading || srcQuestionId === null}
                  onClick={doCopy}
                  className="rounded bg-sky-600 px-3 py-1 text-xs font-medium text-white disabled:opacity-50"
                >
                  Copy rubric
                </button>
                <button
                  type="button"
                  onClick={() => setShowPicker(false)}
                  className="rounded border border-slate-300 px-2 py-1 text-xs text-slate-600"
                >
                  Cancel
                </button>
              </div>
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
}

export default RubricPanel;
