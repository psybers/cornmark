import { useCallback, useEffect, useState } from "react";

import {
  ApiError,
  createCourseInvite,
  getCourseInvite,
  rotateCourseInvite,
  updateCourseInvite,
  type CourseInvite,
} from "../api/client";
import { CopyIconButton } from "./CopyIconButton";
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
 * (ADR 0038 amendment, ADR 0059). The API returns the current code on
 * every read — it is stored Fernet-encrypted server-side — so the panel
 * always shows the live join link/code, not just once after creation.
 * Rendered only for instructors; the API independently enforces that.
 */
export function CourseInvitePanel({
  courseId,
  hasLms,
}: {
  courseId: string;
  /** Whether the course has an LMS connection. Disconnected courses have
   * no roster to auto-match against, so auto-approve is not offered
   * (ADR 0109). */
  hasLms: boolean;
}) {
  const [invite, setInvite] = useState<CourseInvite | null>(null);
  const [exists, setExists] = useState<boolean | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmRotate, setConfirmRotate] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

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

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 2000);
    return () => clearTimeout(t);
  }, [toast]);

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
      setInvite(created);
      setExists(true);
    });
  }

  function onRotate() {
    void run(async () => {
      const rotated = await rotateCourseInvite(courseId);
      setInvite(rotated);
      setConfirmRotate(false);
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

  const joinUrl =
    invite?.invite_path && invite.token
      ? `${window.location.origin}${invite.invite_path}`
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

      {!exists ? (
        <div className="mt-4 space-y-3">
          <p className="text-sm text-slate-600">
            {hasLms
              ? "No invite yet. Choose how join requests are handled:"
              : "No invite yet. This course has no LMS roster, so join requests always go to your manual queue:"}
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
            {hasLms ? (
              <button
                type="button"
                disabled={busy}
                onClick={() => onCreate("auto")}
                className="rounded border border-sky-700 px-4 py-2 text-sm font-medium text-sky-700 hover:bg-sky-50 disabled:opacity-50"
              >
                Create invite — auto-approve on roster match
              </button>
            ) : null}
          </div>
        </div>
      ) : invite ? (
        <div className="mt-4 space-y-4">
          {joinUrl && invite.token ? (
            <div className="rounded border border-slate-200 bg-slate-50 p-4">
              <p className="text-sm font-medium text-slate-700">Current join code</p>
              <div className="mt-2 flex items-start gap-2 rounded bg-white px-3 py-2">
                <p className="min-w-0 flex-1 break-all font-mono text-sm">
                  {invite.token}
                </p>
                <CopyIconButton
                  label="Copy invite code"
                  value={invite.token}
                  onCopied={() => setToast("Invite code copied to clipboard")}
                />
              </div>
              <div className="mt-2 flex items-start gap-2 rounded bg-white px-3 py-2">
                <p className="min-w-0 flex-1 break-all font-mono text-xs text-slate-600">
                  {joinUrl}
                </p>
                <CopyIconButton
                  label="Copy link"
                  value={joinUrl}
                  onCopied={() => setToast("Join link copied to clipboard")}
                />
              </div>
              {invite.active === false ? (
                <p className="mt-2 text-xs text-slate-500">
                  This code is disabled and will not accept join requests
                  until re-enabled.
                </p>
              ) : null}
            </div>
          ) : (
            <p className="rounded bg-amber-50 px-3 py-2 text-sm text-amber-800">
              The current code can&apos;t be displayed — the stored code could
              not be decrypted. Rotate the code to generate a new one.
            </p>
          )}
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
                  <option value="auto" disabled={!hasLms}>
                    Auto-approve on roster match
                  </option>
                </select>
              </dd>
            </div>
          </dl>
          {invite.approval_mode === "auto" ? (
            <p className="rounded bg-sky-50 px-3 py-2 text-xs text-sky-900">
              Auto-approve links a join request only when exactly one active
              roster enrollment has a login ID or SIS ID equal to either the
              claimed email or the claimed student ID. Zero, multiple, or
              conflicting matches stay in your manual queue.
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

      {toast ? (
        <div
          role="status"
          className="fixed bottom-4 left-1/2 z-50 -translate-x-1/2 rounded-md bg-slate-900 px-4 py-2 text-sm text-white shadow-lg"
        >
          {toast}
        </div>
      ) : null}
    </section>
  );
}
