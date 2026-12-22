import { useState, type FormEvent } from "react";

import {
  addCourseObserver,
  revokeCourseObserver,
  updateCourseObserver,
  type CourseObserverGrant,
  type RosterEnrollment,
} from "../api/client";
import { Button } from "./Button";
import { HelpLink } from "./HelpLink";
import { InlineError } from "./states";

function targetSummary(grant: CourseObserverGrant): string {
  if (grant.observe_all) return "All active students in the course";
  if (grant.targets.length === 0) return "No active students selected";
  return grant.targets.map((target) => target.student_name).join(", ");
}

function SelectionCheckboxes({
  students,
  selected,
  onChange,
}: {
  students: RosterEnrollment[];
  selected: Set<number>;
  onChange: (next: Set<number>) => void;
}) {
  return (
    <fieldset className="max-h-56 space-y-1 overflow-y-auto rounded border border-slate-200 p-3">
      <legend className="px-1 text-sm font-medium text-slate-700">Students to observe</legend>
      {students.map((student) => {
        const id = Number(student.id);
        return (
          <label key={student.id} className="flex items-center gap-2 text-sm text-slate-800">
            <input
              type="checkbox"
              checked={selected.has(id)}
              onChange={(event) => {
                const next = new Set(selected);
                if (event.target.checked) next.add(id);
                else next.delete(id);
                onChange(next);
              }}
            />
            <span>{student.student_name}</span>
          </label>
        );
      })}
    </fieldset>
  );
}

/** Instructor-only observer management panel on the course roster page. */
export function ObserverRosterPanel({
  courseId,
  grants,
  activeStudents,
  onChanged,
  onMessage,
}: {
  courseId: string;
  grants: CourseObserverGrant[];
  activeStudents: RosterEnrollment[];
  onChanged: () => void;
  onMessage: (message: string) => void;
}) {
  const [adding, setAdding] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [confirmRevokeId, setConfirmRevokeId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function resetForm() {
    setAdding(false);
    setEditingId(null);
    setConfirmRevokeId(null);
    setName("");
    setEmail("");
    setSelected(new Set());
    setError(null);
  }

  async function submitAdd(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const result = await addCourseObserver(courseId, {
        name,
        email,
        enrollment_ids: [...selected],
      });
      onMessage(
        result.account_created
          ? "Observer added. A password-reset email was queued for the new account."
          : "Observer added using the existing account.",
      );
      resetForm();
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not add observer.");
    } finally {
      setBusy(false);
    }
  }

  async function saveEdit(grant: CourseObserverGrant) {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await updateCourseObserver(courseId, grant.id, [...selected]);
      onMessage("Observer student selection updated.");
      resetForm();
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not update observer.");
    } finally {
      setBusy(false);
    }
  }

  async function revoke(grant: CourseObserverGrant) {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await revokeCourseObserver(courseId, grant.id);
      onMessage("Observer access revoked.");
      resetForm();
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not revoke observer access.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby="observer-roster-heading" className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h2 id="observer-roster-heading" className="text-lg font-semibold text-slate-900">
              Observers
            </h2>
            <HelpLink slug="courses-and-roles" hash="observers" topic="managing observer access" />
          </div>
          <p className="text-sm text-slate-600">
            Observers see selected students&apos; coursework in read-only mode. LMS observers can see all active students.
          </p>
        </div>
        {!adding ? (
          <Button
            variant="secondary"
            size="sm"
            type="button"
            onClick={() => {
              resetForm();
              setAdding(true);
            }}
          >
            Add observer
          </Button>
        ) : null}
      </div>
      {error ? <InlineError>{error}</InlineError> : null}

      {adding ? (
        <form onSubmit={(event) => void submitAdd(event)} className="space-y-3 rounded-md border border-sky-200 bg-sky-50 p-3">
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block text-sm font-medium text-slate-700">
              Observer name
              <input
                required
                value={name}
                onChange={(event) => setName(event.target.value)}
                className="mt-1 w-full rounded border border-slate-300 px-3 py-2"
              />
            </label>
            <label className="block text-sm font-medium text-slate-700">
              Observer email
              <input
                required
                type="email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                className="mt-1 w-full rounded border border-slate-300 px-3 py-2"
              />
            </label>
          </div>
          <SelectionCheckboxes students={activeStudents} selected={selected} onChange={setSelected} />
          <div className="flex gap-2">
            <Button variant="primary" size="sm" type="submit" disabled={busy || selected.size === 0}>
              {busy ? "Adding…" : "Add observer"}
            </Button>
            <Button variant="secondary" size="sm" type="button" disabled={busy} onClick={resetForm}>
              Cancel
            </Button>
          </div>
        </form>
      ) : null}

      {grants.length === 0 ? (
        <p className="text-sm text-slate-600">No observers have access to this course.</p>
      ) : (
        <ul className="divide-y divide-slate-100">
          {grants.map((grant) => {
            const editing = editingId === grant.id;
            return (
              <li key={grant.id} className="py-3">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <p className="font-medium text-slate-900">
                      {grant.user_name}
                      <span className="ml-2 text-sm font-normal text-slate-600">{grant.user_email}</span>
                    </p>
                    <p className="mt-1 text-sm text-slate-600">{targetSummary(grant)}</p>
                    <p className="mt-1 text-xs text-slate-600">
                      {grant.source === "provider" ? "LMS observer" : "Manual observer"} · {grant.state}
                    </p>
                  </div>
                  {grant.source === "manual" ? (
                    <div className="flex gap-2">
                      <Button
                        variant="secondary"
                        size="xs"
                        type="button"
                        onClick={() => {
                          setError(null);
                          setAdding(false);
                          setConfirmRevokeId(null);
                          setEditingId(grant.id);
                          setSelected(new Set(grant.targets.map((target) => target.enrollment_id)));
                        }}
                      >
                        Edit students
                      </Button>
                      {grant.state === "active" ? (
                        <Button
                          variant="danger"
                          size="xs"
                          type="button"
                          onClick={() => {
                            setEditingId(null);
                            setConfirmRevokeId(grant.id);
                          }}
                        >
                          Revoke
                        </Button>
                      ) : null}
                    </div>
                  ) : null}
                </div>
                {editing ? (
                  <div className="mt-3 space-y-3 rounded-md border border-slate-200 bg-slate-50 p-3">
                    <SelectionCheckboxes students={activeStudents} selected={selected} onChange={setSelected} />
                    <div className="flex gap-2">
                      <Button variant="primary" size="sm" type="button" disabled={busy || selected.size === 0} onClick={() => void saveEdit(grant)}>
                        {busy ? "Saving…" : "Save students"}
                      </Button>
                      <Button variant="secondary" size="sm" type="button" disabled={busy} onClick={resetForm}>
                        Cancel
                      </Button>
                    </div>
                  </div>
                ) : null}
                {confirmRevokeId === grant.id ? (
                  <div className="mt-3 space-y-2 rounded-md border border-amber-200 bg-amber-50 p-3">
                    <p className="text-sm text-slate-700">
                      Revoke this observer&apos;s access? They will immediately lose access to the selected students.
                    </p>
                    <div className="flex gap-2">
                      <Button variant="danger" size="sm" type="button" disabled={busy} onClick={() => void revoke(grant)}>
                        {busy ? "Revoking…" : "Yes, revoke access"}
                      </Button>
                      <Button variant="secondary" size="sm" type="button" disabled={busy} onClick={() => setConfirmRevokeId(null)}>
                        Keep access
                      </Button>
                    </div>
                  </div>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
