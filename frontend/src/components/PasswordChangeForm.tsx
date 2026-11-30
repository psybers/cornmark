import { useState } from "react";
import type { FormEvent } from "react";

import { ApiError, changePassword } from "../api/client";
import { HelpLink } from "./HelpLink";

function errorDetail(err: unknown): string {
  if (err instanceof ApiError) {
    const fieldMessages = Object.values(err.fieldErrors ?? {})
      .flat()
      .join(" ");
    return fieldMessages || err.message;
  }
  return err instanceof Error ? err.message : "Something went wrong.";
}

/**
 * Change-password form shared by the staff settings page and the
 * learner-only settings page. The new password is typed twice; the API
 * re-validates the confirmation server-side.
 */
export function PasswordChangeForm() {
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setSaved(false);
    if (newPassword !== confirmPassword) {
      setError("The new passwords do not match.");
      return;
    }
    setSaving(true);
    try {
      await changePassword({
        current_password: currentPassword,
        new_password: newPassword,
        new_password_confirm: confirmPassword,
      });
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setSaved(true);
    } catch (err) {
      // /auth/* responses are exempt from the client's automatic
      // unauthenticated redirect, so an expired session surfaces here as a
      // raw 401 — route it through the same event AppShell listens for.
      if (err instanceof ApiError && err.status === 401) {
        window.dispatchEvent(new CustomEvent("cornmark:unauthenticated"));
        return;
      }
      setError(errorDetail(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section aria-labelledby="password-heading" className="space-y-4">
      <div className="flex items-center gap-2">
        <h2 id="password-heading" className="text-2xl font-bold">
          Change password
        </h2>
        <HelpLink slug="account-settings" />
      </div>
      <p className="text-slate-600">
        Enter your current password, then choose a new one. Other signed-in
        sessions are signed out when the password changes.
      </p>
      <form
        className="flex max-w-2xl flex-wrap items-end gap-3"
        onSubmit={(event) => void handleSubmit(event)}
      >
        <label className="grow text-sm">
          <span className="mb-1 block text-slate-600">Current password</span>
          <input
            type="password"
            autoComplete="current-password"
            required
            value={currentPassword}
            onChange={(e) => {
              setCurrentPassword(e.target.value);
              setSaved(false);
            }}
            className="w-full rounded border border-slate-300 px-3 py-2"
          />
        </label>
        <label className="grow text-sm">
          <span className="mb-1 block text-slate-600">New password</span>
          <input
            type="password"
            autoComplete="new-password"
            required
            value={newPassword}
            onChange={(e) => {
              setNewPassword(e.target.value);
              setSaved(false);
            }}
            className="w-full rounded border border-slate-300 px-3 py-2"
          />
        </label>
        <label className="grow text-sm">
          <span className="mb-1 block text-slate-600">Confirm new password</span>
          <input
            type="password"
            autoComplete="new-password"
            required
            value={confirmPassword}
            onChange={(e) => {
              setConfirmPassword(e.target.value);
              setSaved(false);
            }}
            className="w-full rounded border border-slate-300 px-3 py-2"
          />
        </label>
        <button
          type="submit"
          disabled={saving}
          className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
        >
          {saving ? "Changing…" : "Change password"}
        </button>
      </form>
      {saved ? (
        <p role="status" className="text-sm font-medium text-emerald-700">
          Password changed.
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="text-sm font-medium text-red-700">
          {error}
        </p>
      ) : null}
    </section>
  );
}
