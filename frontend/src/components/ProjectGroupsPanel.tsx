import { useCallback, useEffect, useState } from "react";

import {
  ApiError,
  createProjectGroup,
  deleteProjectGroup,
  getProjectGroups,
  setProjectGroupMembers,
  type StaffGroupsDocument,
} from "../api/client";
import { LoadingState } from "./states";

function errorDetail(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    const fieldErrors = e.fieldErrors
      ? Object.entries(e.fieldErrors)
          .map(([field, msgs]) => `${field}: ${msgs.join(" ")}`)
          .join("; ")
      : "";
    return fieldErrors ? `${e.message} (${fieldErrors})` : e.message;
  }
  return e instanceof Error ? e.message : fallback;
}

/**
 * Staff group management for a group-enabled code project (ADR 0064):
 * lists every group with live members, lets staff create groups and
 * replace member rosters, and deletes groups that never received a
 * submission. Membership changes invalidate review approval/export, so
 * the parent refetches after each mutation via ``onChanged``.
 */
export function ProjectGroupsPanel({
  courseId,
  projectId,
  maxSize,
  onChanged,
}: {
  courseId: string;
  projectId: number;
  maxSize: number | null;
  onChanged: () => void;
}) {
  const [doc, setDoc] = useState<StaffGroupsDocument | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editingGroupId, setEditingGroupId] = useState<number | "new" | null>(null);
  const [draftIds, setDraftIds] = useState<Set<number>>(new Set());
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);

  const load = useCallback(async () => {
    try {
      setDoc(await getProjectGroups(courseId, projectId));
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load groups."));
    }
  }, [courseId, projectId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  function startEdit(groupId: number | "new", initial: number[]) {
    setEditingGroupId(groupId);
    setDraftIds(new Set(initial));
    setConfirmDeleteId(null);
  }

  function toggleDraft(enrollmentId: number) {
    setDraftIds((cur) => {
      const next = new Set(cur);
      if (next.has(enrollmentId)) {
        next.delete(enrollmentId);
      } else {
        next.add(enrollmentId);
      }
      return next;
    });
  }

  async function save() {
    if (editingGroupId === null) return;
    setBusy(true);
    setError(null);
    try {
      const ids = [...draftIds];
      if (editingGroupId === "new") {
        await createProjectGroup(courseId, projectId, ids);
      } else {
        await setProjectGroupMembers(courseId, projectId, editingGroupId, ids);
      }
      setEditingGroupId(null);
      await load();
      onChanged();
    } catch (e) {
      setError(errorDetail(e, "Failed to save group."));
    } finally {
      setBusy(false);
    }
  }

  async function remove(groupId: number) {
    setBusy(true);
    setError(null);
    try {
      await deleteProjectGroup(courseId, projectId, groupId);
      setConfirmDeleteId(null);
      await load();
      onChanged();
    } catch (e) {
      setError(errorDetail(e, "Failed to delete group."));
      setConfirmDeleteId(null);
    } finally {
      setBusy(false);
    }
  }

  if (!doc) {
    return error ? (
      <p role="alert" className="text-sm text-red-700">
        {error}
      </p>
    ) : (
      <LoadingState label="Loading groups…" />
    );
  }

  const overLimit =
    maxSize !== null && editingGroupId !== null && draftIds.size > maxSize;

  return (
    <div className="mt-3 space-y-3">
      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}
      {doc.groups.length === 0 ? (
        <p className="text-sm text-slate-500">No groups yet.</p>
      ) : (
        <ul className="space-y-2">
          {doc.groups.map((g) => (
            <li
              key={g.id}
              className="rounded border border-slate-200 px-3 py-2 text-sm"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium">
                  Group #{g.id}
                  <span className="ml-2 text-xs font-normal text-slate-500">
                    {g.members.map((m) => m.name).join(", ") || "no members"}
                  </span>
                </span>
                <span className="flex items-center gap-2">
                  {confirmDeleteId === g.id ? (
                    <>
                      <span className="text-xs text-red-700">Delete?</span>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void remove(g.id)}
                        className="text-xs font-medium text-red-700 hover:underline disabled:opacity-50"
                      >
                        Confirm
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmDeleteId(null)}
                        className="text-xs text-slate-600 hover:underline"
                      >
                        Keep
                      </button>
                    </>
                  ) : (
                    <>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => startEdit(g.id, g.members.map((m) => m.enrollment_id))}
                        className="text-xs text-sky-700 hover:underline disabled:opacity-50"
                      >
                        Edit members
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => setConfirmDeleteId(g.id)}
                        className="text-xs text-red-700 hover:underline disabled:opacity-50"
                      >
                        Delete
                      </button>
                    </>
                  )}
                </span>
              </div>
              {editingGroupId === g.id ? (
                <MemberPicker
                  students={doc.students}
                  selected={draftIds}
                  maxSize={maxSize}
                  onToggle={toggleDraft}
                  onSave={() => void save()}
                  onCancel={() => setEditingGroupId(null)}
                  busy={busy}
                />
              ) : null}
            </li>
          ))}
        </ul>
      )}
      {editingGroupId === "new" ? (
        <div className="rounded border border-slate-200 px-3 py-2">
          <MemberPicker
            students={doc.students.filter((s) => s.group_id === null)}
            selected={draftIds}
            maxSize={maxSize}
            onToggle={toggleDraft}
            onSave={() => void save()}
            onCancel={() => setEditingGroupId(null)}
            busy={busy}
          />
        </div>
      ) : (
        <button
          type="button"
          disabled={busy}
          onClick={() => startEdit("new", [])}
          className="rounded border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          New group
        </button>
      )}
      {overLimit ? (
        <p role="alert" className="text-xs text-red-700">
          Groups are limited to {maxSize} members.
        </p>
      ) : null}
      <p className="text-xs text-slate-500">
        Group members share submissions, attempt limits, and the exported grade.
        Students already in a group must be removed there first.
      </p>
    </div>
  );
}

function MemberPicker({
  students,
  selected,
  maxSize,
  onToggle,
  onSave,
  onCancel,
  busy,
}: {
  students: { enrollment_id: number; name: string; group_id: number | null }[];
  selected: Set<number>;
  maxSize: number | null;
  onToggle: (enrollmentId: number) => void;
  onSave: () => void;
  onCancel: () => void;
  busy: boolean;
}) {
  const overLimit = maxSize !== null && selected.size > maxSize;
  return (
    <div className="mt-2 space-y-2">
      {students.length === 0 ? (
        <p className="text-xs text-slate-500">No eligible students.</p>
      ) : (
        <ul className="grid max-h-48 gap-1 overflow-y-auto sm:grid-cols-2">
          {students.map((s) => (
            <li key={s.enrollment_id}>
              <label className="flex items-center gap-2 text-xs">
                <input
                  type="checkbox"
                  checked={selected.has(s.enrollment_id)}
                  onChange={() => onToggle(s.enrollment_id)}
                  disabled={busy}
                />
                {s.name}
                {s.group_id !== null ? (
                  <span className="text-slate-400">(group #{s.group_id})</span>
                ) : null}
              </label>
            </li>
          ))}
        </ul>
      )}
      <div className="flex items-center gap-2">
        <button
          type="button"
          disabled={busy || overLimit}
          onClick={onSave}
          className="rounded bg-sky-700 px-3 py-1 text-xs font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          Save members
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={onCancel}
          className="text-xs text-slate-600 hover:underline"
        >
          Cancel
        </button>
        <span className="text-xs text-slate-500">{selected.size} selected</span>
      </div>
    </div>
  );
}
