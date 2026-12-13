import { useCallback, useEffect, useState } from "react";

import { ApiError, type StaffGroupsDocument, type StaffStudent } from "../api/client";
import { LoadingState } from "./states";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  useFormErrors,
} from "./formErrors";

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
 * Group endpoints share the ADR 0064 shapes across code projects and PDF
 * assignments; callers inject the four course-scoped operations so the
 * panel stays domain-agnostic.
 */
export interface GroupsApi {
  load: () => Promise<StaffGroupsDocument>;
  create: (memberEnrollmentIds: number[]) => Promise<unknown>;
  setMembers: (groupId: number, memberEnrollmentIds: number[]) => Promise<unknown>;
  remove: (groupId: number) => Promise<void>;
}

/**
 * Staff group management for a group-enabled assignment (ADR 0064):
 * lists every group with live members, lets staff create groups and
 * replace member rosters, and deletes groups that never received a
 * submission. Membership changes invalidate review approval/export, so
 * the parent refetches after each mutation via ``onChanged``.
 */
export function GroupsPanel({
  api,
  maxSize,
  onChanged,
}: {
  api: GroupsApi;
  maxSize: number | null;
  onChanged: () => void;
}) {
  const [doc, setDoc] = useState<StaffGroupsDocument | null>(null);
  const [error, setError] = useState<string | null>(null);
  const {
    fieldErrors: memberErrors,
    formError: memberFormError,
    clearErrors: clearMemberErrors,
    applyApiError: applyMemberApiError,
  } = useFormErrors("Failed to save group.");
  const [busy, setBusy] = useState(false);
  const [editingGroupId, setEditingGroupId] = useState<number | "new" | null>(null);
  const [draftIds, setDraftIds] = useState<Set<number>>(new Set());
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);

  const load = useCallback(async () => {
    try {
      setDoc(await api.load());
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load groups."));
    }
  }, [api]);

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
    clearMemberErrors();
    try {
      const ids = [...draftIds];
      if (editingGroupId === "new") {
        await api.create(ids);
      } else {
        await api.setMembers(editingGroupId, ids);
      }
      setEditingGroupId(null);
      await load();
      onChanged();
    } catch (e) {
      applyMemberApiError(e, { member_enrollment_ids: { id: "group-member-picker", label: "Group members" } }, "Failed to save group.");
    } finally {
      setBusy(false);
    }
  }

  async function addToGroup(student: StaffStudent, groupId: number) {
    // If this group's member editor is open, fold the student into its
    // draft instead of PUT-ing now — a later "Save members" replaces the
    // whole roster and would silently drop a separately-added member.
    if (editingGroupId === groupId) {
      setDraftIds((cur) => new Set(cur).add(student.enrollment_id));
      return;
    }
    const group = doc?.groups.find((g) => g.id === groupId);
    if (!group) return;
    setBusy(true);
    setError(null);
    clearMemberErrors();
    try {
      await api.setMembers(groupId, [
        ...group.members.map((m) => m.enrollment_id),
        student.enrollment_id,
      ]);
      await load();
      onChanged();
    } catch (e) {
      applyMemberApiError(e, { member_enrollment_ids: { id: "group-member-picker", label: "Group members" } }, "Failed to add student to group.");
    } finally {
      setBusy(false);
    }
  }

  async function remove(groupId: number) {
    setBusy(true);
    setError(null);
    try {
      await api.remove(groupId);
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
  const ungrouped = doc.students.filter((s) => s.group_id === null);

  return (
    <div className="mt-3 space-y-3">
      <FieldErrorSummary
        errors={memberErrors}
        targets={{ member_enrollment_ids: { id: "group-member-picker", label: "Group members" } }}
      />
      <FormError message={memberFormError} className="text-sm text-red-700" />
      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}
      {doc.groups.length === 0 ? (
        <p className="text-sm text-slate-600">No groups yet.</p>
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
                  <span className="ml-2 text-xs font-normal text-slate-600">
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
                  currentGroupId={g.id}
                  selected={draftIds}
                  maxSize={maxSize}
                  onToggle={toggleDraft}
                  onSave={() => void save()}
                  onCancel={() => setEditingGroupId(null)}
                  busy={busy}
                  errors={memberErrors.member_enrollment_ids}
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
            errors={memberErrors.member_enrollment_ids}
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
      {ungrouped.length > 0 ? (
        <div className="rounded border border-slate-200 px-3 py-2">
          <h3 className="text-sm font-medium">
            Not in a group ({ungrouped.length})
          </h3>
          <p className="mt-0.5 text-xs text-slate-600">
            Students who haven't joined a group yet — for example when a
            teammate forgot to add them.
          </p>
          {doc.groups.length === 0 ? (
            <p className="mt-2 text-xs text-slate-600">
              Create a group first, then add students here.
            </p>
          ) : (
            <ul className="mt-2 space-y-1">
              {ungrouped.map((s) => (
                <li
                  key={s.enrollment_id}
                  className="flex flex-wrap items-center justify-between gap-2 text-sm"
                >
                  <span>{s.name}</span>
                  <select
                    aria-label={`Add ${s.name} to a group`}
                    value=""
                    disabled={busy}
                    onChange={(e) => {
                      const groupId = Number(e.target.value);
                      if (groupId) void addToGroup(s, groupId);
                    }}
                    className="rounded border border-slate-300 px-2 py-1 text-xs disabled:opacity-50"
                  >
                    <option value="">Add to group…</option>
                    {doc.groups.map((g) => {
                      const full =
                        maxSize !== null && g.members.length >= maxSize;
                      return (
                        <option key={g.id} value={g.id} disabled={full}>
                          Group #{g.id} ({g.members.length}
                          {maxSize !== null ? `/${maxSize}` : ""})
                          {full ? " — full" : ""}
                        </option>
                      );
                    })}
                  </select>
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : null}
      {overLimit ? (
        <p role="alert" className="text-xs text-red-700">
          Groups are limited to {maxSize} members.
        </p>
      ) : null}
      <p className="text-xs text-slate-600">
        Group members share submissions, attempt limits, and the exported grade.
        Students already in a group must be removed there first.
      </p>
    </div>
  );
}

function MemberPicker({
  students,
  currentGroupId = null,
  selected,
  maxSize,
  onToggle,
  onSave,
  onCancel,
  busy,
  errors = undefined,
}: {
  students: { enrollment_id: number; name: string; group_id: number | null }[];
  currentGroupId?: number | null;
  selected: Set<number>;
  maxSize: number | null;
  onToggle: (enrollmentId: number) => void;
  onSave: () => void;
  onCancel: () => void;
  busy: boolean;
  errors?: string[];
}) {
  const overLimit = maxSize !== null && selected.size > maxSize;
  return (
    <fieldset
      id="group-member-picker"
      aria-describedby={errors?.length ? "group-member-picker-errors" : undefined}
      className="mt-2 space-y-2"
    >
      <legend className="sr-only">Group members</legend>
      {students.length === 0 ? (
        <p className="text-xs text-slate-600">No eligible students.</p>
      ) : (
        <ul className="grid max-h-48 gap-1 overflow-y-auto sm:grid-cols-2">
          {students.map((s) => {
            // A student locked into another group can't move here —
            // staff must empty that group first (the API rejects it).
            const lockedElsewhere =
              s.group_id !== null && s.group_id !== currentGroupId;
            return (
              <li key={s.enrollment_id}>
                <label
                  className={`flex items-center gap-2 text-xs ${
                    lockedElsewhere ? "text-slate-600" : ""
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={selected.has(s.enrollment_id)}
                    onChange={() => onToggle(s.enrollment_id)}
                    disabled={busy || lockedElsewhere}
                  />
                  {s.name}
                  {s.group_id !== null ? (
                    <span className="text-slate-600">
                      (group #{s.group_id}
                      {lockedElsewhere ? " — remove there first" : ""})
                    </span>
                  ) : null}
                </label>
              </li>
            );
          })}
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
        <span className="text-xs text-slate-600">{selected.size} selected</span>
      </div>
      <FieldErrors id="group-member-picker" messages={errors} />
    </fieldset>
  );
}
