import { useCallback, useEffect, useState } from "react";

import {
  ApiError,
  createCourseInvite,
  getCourseInvite,
  rotateCourseInvite,
  updateCourseInvite,
  type CourseInvite,
  type CourseInviteWithToken,
} from "../api/client";
import { LoadingState } from "./states";

function describeError(err: unknown): string {
  if (err instanceof ApiError) {
    return err.fieldErrors
      ? `${err.message} (${Object.values(err.fieldErrors).flat().join("; ")})`
      : err.message;
  }
  return "The action failed. Please try again.";
}

/**
 * Instructor-only join-invite management for the course roster page
 * (ADR 0038 amendment). The raw join code is shown exactly once — right
 * after creation or rotation — because the API stores only its hash.
 * Rendered only for instructors; the API independently enforces that.
 */
export function CourseInvitePanel({ courseId }: { courseId: string }) {
  const [invite, setInvite] = useState<CourseInvite | null>(null);
  const [exists, setExists] = useState<boolean | null>(null);
  const [freshToken, setFreshToken] = useState<CourseInviteWithToken | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmRotate, setConfirmRotate] = useState(false);

  const load = useCallback(async () => {
    try {
      const inv = await getCourseInvite(courseId);
      setInvite(inv);
      setExists(true);
      setError(null);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        setInvite(null);
        setExists(false);
        setError(null);
      } else {
        setError(e instanceof Error ? e.message : "Failed to load invite.");
      }
    }
  }, [courseId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(describeError(e));
    } finally {
      setBusy(false);
    }
  }

  function onCreate(mode: "manual" | "auto") {
    void run(async () => {
      const created = await createCourseInvite(courseId, mode);
      setFreshToken(created);
      setInvite(created);
      setExists(true);
    });
  }

  function onRotate() {
    void run(async () => {
      const rotated = await rotateCourseInvite(courseId);
      setFreshToken(rotated);
      setConfirmRotate(false);
      await load();
    });
  }

  function onToggleActive() {
    if (!invite) return;
    const enabling = !invite.active;
    void run(async () => {
      const updated = await updateCourseInvite(courseId, {
        active: enabling,
      });
      setInvite(updated);
      // A disabled code is invalid — stop offering its one-time link.
      if (!enabling) {
        setFreshToken(null);
      }
    });
  }

  function onModeChange(mode: "manual" | "auto") {
    if (!invite) return;
    void run(async () => {
      const updated = await updateCourseInvite(courseId, {
        approval_mode: mode,
      });
      setInvite(updated);
    });
  }

  if (exists === null) {
    return <LoadingState label="Loading invite…" />;
  }

  const joinUrl = freshToken
    ? `${window.location.origin}${freshToken.invite_path}`
    : null;

  return (
    <section
      aria-labelledby="course-invite-heading"
      className="rounded-lg border border-slate-200 bg-white p-6"
    >
      <h2 id="course-invite-heading" className="text-lg font-semibold">
        Student join invite
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        Share this course&apos;s join link with students. Anyone with the code
        can request to join; each request still needs your approval unless
        auto-approve is enabled.
      </p>

      {error ? (
        <p role="alert" className="mt-3 rounded bg-red-50 px-3 py-2 text-sm text-red-800">
          {error}
        </p>
      ) : null}

      {freshToken && joinUrl && invite?.active !== false ? (
        <div className="mt-4 rounded border border-emerald-200 bg-emerald-50 p-4">
          <p className="text-sm font-medium text-emerald-900">
            New join link — shown only once. Copy it now.
          </p>
          <p className="mt-2 break-all rounded bg-white px-3 py-2 font-mono text-sm">
            {joinUrl}
          </p>
          <button
            type="button"
            onClick={() => void navigator.clipboard?.writeText(joinUrl)}
            className="mt-2 rounded bg-emerald-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-emerald-800"
          >
            Copy link
          </button>
        </div>
      ) : null}

      {!exists ? (
        <div className="mt-4 space-y-3">
          <p className="text-sm text-slate-600">
            No invite yet. Choose how join requests are handled:
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => onCreate("manual")}
              className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
            >
              Create invite — manual approval
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => onCreate("auto")}
              className="rounded border border-sky-700 px-4 py-2 text-sm font-medium text-sky-700 hover:bg-sky-50 disabled:opacity-50"
            >
              Create invite — auto-approve on roster match
            </button>
          </div>
        </div>
      ) : invite ? (
        <div className="mt-4 space-y-4">
          <dl className="grid gap-3 text-sm sm:grid-cols-2">
            <div>
              <dt className="font-medium text-slate-700">Status</dt>
              <dd className="mt-1">
                {invite.active ? (
                  <span className="text-emerald-800">Active</span>
                ) : (
                  <span className="text-slate-500">Disabled</span>
                )}
              </dd>
            </div>
            <div>
              <dt className="font-medium text-slate-700">Approval mode</dt>
              <dd className="mt-1">
                <select
                  aria-label="Approval mode"
                  value={invite.approval_mode}
                  disabled={busy}
                  onChange={(e) =>
                    onModeChange(e.target.value as "manual" | "auto")
                  }
                  className="rounded border border-slate-300 px-2 py-1 text-sm"
                >
                  <option value="manual">Manual approval</option>
                  <option value="auto">Auto-approve on roster match</option>
                </select>
              </dd>
            </div>
          </dl>
          {invite.approval_mode === "auto" ? (
            <p className="rounded bg-sky-50 px-3 py-2 text-xs text-sky-900">
              Auto-approve links a join request only when exactly one active
              roster enrollment matches the claimed email via login ID or SIS
              ID. Anything else stays in your manual queue.
            </p>
          ) : null}
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={onToggleActive}
              className="rounded border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
            >
              {invite.active ? "Disable code" : "Enable code"}
            </button>
            {confirmRotate ? (
              <>
                <span className="self-center text-xs text-slate-600">
                  Rotate? The current code stops working immediately.
                </span>
                <button
                  type="button"
                  disabled={busy}
                  onClick={onRotate}
                  className="rounded bg-red-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-red-800 disabled:opacity-50"
                >
                  Confirm rotate
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmRotate(false)}
                  className="rounded px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100"
                >
                  Cancel
                </button>
              </>
            ) : (
              <button
                type="button"
                disabled={busy}
                onClick={() => setConfirmRotate(true)}
                className="rounded border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
              >
                Rotate code
              </button>
            )}
          </div>
        </div>
      ) : null}
    </section>
  );
}
