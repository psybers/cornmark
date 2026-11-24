import { useState, type FormEvent } from "react";

import type { ManualCriterion } from "../api/client";

const inputClass =
  "rounded border border-slate-300 px-2 py-1 text-sm";

export interface ManualCriteriaEditorProps {
  criteria: ManualCriterion[];
  revision?: number;
  busy: boolean;
  error: string | null;
  /** Handlers resolve true on success so local input is preserved on error. */
  onCreate: (name: string, maxPoints: string, revision?: number) => Promise<boolean>;
  onUpdate: (
    criterion: ManualCriterion,
    name: string,
    maxPoints: string,
  ) => Promise<boolean>;
  onDelete: (criterion: ManualCriterion) => Promise<boolean>;
  onMove: (criterion: ManualCriterion, direction: -1 | 1) => Promise<boolean>;
}

/**
 * Manual-grading criteria list: add/edit/delete plus reorder. Reordering
 * uses the dedicated endpoint so each criterion's stable_key — the
 * identity Phase 17 uses for score carry-forward — is preserved.
 */
export function ManualCriteriaEditor({
  criteria,
  busy,
  error,
  onCreate,
  onUpdate,
  onDelete,
  onMove,
}: ManualCriteriaEditorProps) {
  const [newName, setNewName] = useState("");
  const [newMax, setNewMax] = useState("");
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editName, setEditName] = useState("");
  const [editMax, setEditMax] = useState("");
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);

  async function handleCreate(event: FormEvent) {
    event.preventDefault();
    if (!newName.trim() || !newMax.trim()) return;
    const ok = await onCreate(newName.trim(), newMax.trim());
    if (ok) {
      setNewName("");
      setNewMax("");
    }
  }

  function startEdit(criterion: ManualCriterion) {
    setEditingId(criterion.id);
    setEditName(criterion.name);
    setEditMax(criterion.max_points);
    setConfirmDeleteId(null);
  }

  async function handleUpdate(criterion: ManualCriterion) {
    if (!editName.trim() || !editMax.trim()) return;
    const ok = await onUpdate(criterion, editName.trim(), editMax.trim());
    if (ok) setEditingId(null);
  }

  return (
    <section aria-labelledby="manual-criteria-heading" className="space-y-3">
      <h2 id="manual-criteria-heading" className="text-lg font-semibold">
        Manual criteria
      </h2>
      <p className="text-sm text-slate-600">
        Staff-awarded points per attempt. Each criterion needs a name and a maximum
        greater than zero; its identity is stable across edits so manual scores carry
        forward on republish.
      </p>
      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}

      {criteria.length === 0 ? (
        <p className="text-sm text-slate-500">No manual criteria yet.</p>
      ) : (
        <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white">
          {criteria.map((criterion, index) => (
            <li key={criterion.id} className="flex flex-wrap items-center gap-2 px-3 py-2">
              {editingId === criterion.id ? (
                <>
                  <label htmlFor={`mc-name-${criterion.id}`} className="sr-only">
                    Criterion name
                  </label>
                  <input
                    id={`mc-name-${criterion.id}`}
                    value={editName}
                    onChange={(e) => setEditName(e.target.value)}
                    className={`${inputClass} flex-1`}
                  />
                  <label htmlFor={`mc-max-${criterion.id}`} className="sr-only">
                    Max points
                  </label>
                  <input
                    id={`mc-max-${criterion.id}`}
                    inputMode="decimal"
                    value={editMax}
                    onChange={(e) => setEditMax(e.target.value)}
                    className={`${inputClass} w-24`}
                  />
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleUpdate(criterion)}
                    className="text-sm text-sky-700 hover:underline disabled:opacity-50"
                  >
                    Save
                  </button>
                  <button
                    type="button"
                    onClick={() => setEditingId(null)}
                    className="text-sm text-slate-600 hover:underline"
                  >
                    Cancel
                  </button>
                </>
              ) : (
                <>
                  <span className="flex-1 text-sm font-medium">{criterion.name}</span>
                  <span className="text-sm text-slate-600">
                    max {criterion.max_points} pts
                  </span>
                  <button
                    type="button"
                    disabled={busy || index === 0}
                    onClick={() => void onMove(criterion, -1)}
                    className="text-sm text-sky-700 hover:underline disabled:text-slate-300"
                    aria-label={`Move ${criterion.name} up`}
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    disabled={busy || index === criteria.length - 1}
                    onClick={() => void onMove(criterion, 1)}
                    className="text-sm text-sky-700 hover:underline disabled:text-slate-300"
                    aria-label={`Move ${criterion.name} down`}
                  >
                    ↓
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => startEdit(criterion)}
                    className="text-sm text-sky-700 hover:underline disabled:opacity-50"
                  >
                    Edit
                  </button>
                  {confirmDeleteId === criterion.id ? (
                    <span className="flex items-center gap-2 text-sm">
                      <span className="text-red-700">Delete this criterion?</span>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => {
                          void onDelete(criterion).then((ok) => {
                            if (ok) setConfirmDeleteId(null);
                          });
                        }}
                        className="font-medium text-red-700 hover:underline"
                      >
                        Confirm
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmDeleteId(null)}
                        className="text-slate-600 hover:underline"
                      >
                        Keep
                      </button>
                    </span>
                  ) : (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => setConfirmDeleteId(criterion.id)}
                      className="text-sm text-red-700 hover:underline disabled:opacity-50"
                    >
                      Delete
                    </button>
                  )}
                </>
              )}
            </li>
          ))}
        </ul>
      )}

      <form
        onSubmit={handleCreate}
        className="flex flex-wrap items-end gap-2"
        aria-label="Add manual criterion"
      >
        <div>
          <label htmlFor="mc-new-name" className="block text-xs font-medium">
            Name
          </label>
          <input
            id="mc-new-name"
            required
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            className={inputClass}
            placeholder="e.g. Code style"
          />
        </div>
        <div>
          <label htmlFor="mc-new-max" className="block text-xs font-medium">
            Max points
          </label>
          <input
            id="mc-new-max"
            required
            inputMode="decimal"
            value={newMax}
            onChange={(e) => setNewMax(e.target.value)}
            className={`${inputClass} w-28`}
            placeholder="5.00"
          />
        </div>
        <button
          type="submit"
          disabled={busy || !newName.trim() || !newMax.trim()}
          className="rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          Add criterion
        </button>
      </form>
    </section>
  );
}
