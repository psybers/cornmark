import { useState } from "react";
import type { FormEvent } from "react";

import { ApiError, changePassword } from "../api/client";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "./formErrors";
import { HelpLink } from "./HelpLink";
import { useSavedFeedback } from "../lib/useSavedFeedback";


const PASSWORD_FIELD_TARGETS = {
  current_password: { id: "password-current", label: "Current password" },
  new_password: { id: "password-new", label: "New password" },
  new_password_confirm: { id: "password-confirm", label: "Confirm new password" },
} satisfies FieldErrorTargets;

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
  const {
    fieldErrors,
    formError,
    setLocalFieldError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Password change failed. Please try again.");
  const formValues = [currentPassword, newPassword, confirmPassword];
  const savedFeedback = useSavedFeedback(formValues);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    clearErrors();
    savedFeedback.reset();
    if (newPassword.length < 8) {
      setLocalFieldError("new_password", "Password must be at least 8 characters.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setLocalFieldError(
        "new_password_confirm",
        "Re-enter the same new password in both fields.",
      );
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
      savedFeedback.markSaved(["", "", ""]);
    } catch (err) {
      // /auth/* responses are exempt from the client's automatic
      // unauthenticated redirect, so an expired session surfaces here as a
      // raw 401 — route it through the same event AppShell listens for.
      if (err instanceof ApiError && err.status === 401) {
        window.dispatchEvent(new CustomEvent("cornmark:unauthenticated"));
        return;
      }
      applyApiError(err, PASSWORD_FIELD_TARGETS, "Password change failed. Please try again.");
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
        className="flex max-w-2xl flex-wrap items-start gap-3"
        onSubmit={(event) => void handleSubmit(event)}
      >
        <div className="w-full">
          <FieldErrorSummary errors={fieldErrors} targets={PASSWORD_FIELD_TARGETS} />
        </div>
        <label className="grow text-sm">
          <span className="mb-1 block text-slate-600">Current password</span>
          <input
            id="password-current"
            type="password"
            autoComplete="current-password"
            required
            value={currentPassword}
            onChange={(e) => {
              setCurrentPassword(e.target.value);
              clearFieldError("current_password");
            }}
            {...fieldErrorProps("password-current", fieldErrors.current_password)}
            className="w-full rounded border border-slate-300 px-3 py-2"
          />
          <FieldErrors id="password-current" messages={fieldErrors.current_password} />
        </label>
        <label className="grow text-sm">
          <span className="mb-1 block text-slate-600">New password</span>
          <input
            id="password-new"
            type="password"
            autoComplete="new-password"
            required
            minLength={8}
            value={newPassword}
            onChange={(e) => {
              setNewPassword(e.target.value);
              clearFieldError("new_password");
            }}
            {...fieldErrorProps("password-new", fieldErrors.new_password, "password-new-hint")}
            className="w-full rounded border border-slate-300 px-3 py-2"
          />
          <p id="password-new-hint" className="mt-1 text-xs text-slate-600">
            At least 8 characters.
          </p>
          <FieldErrors id="password-new" messages={fieldErrors.new_password} />
        </label>
        <label className="grow text-sm">
          <span className="mb-1 block text-slate-600">Confirm new password</span>
          <input
            id="password-confirm"
            type="password"
            autoComplete="new-password"
            required
            minLength={8}
            value={confirmPassword}
            onChange={(e) => {
              setConfirmPassword(e.target.value);
              clearFieldError("new_password_confirm");
            }}
            {...fieldErrorProps("password-confirm", fieldErrors.new_password_confirm)}
            className="w-full rounded border border-slate-300 px-3 py-2"
          />
          <FieldErrors id="password-confirm" messages={fieldErrors.new_password_confirm} />
        </label>
        <button
          type="submit"
          disabled={saving}
          className="mt-6 rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
        >
          {saving ? "Changing…" : "Change password"}
        </button>
      </form>
      {savedFeedback.saved ? (
        <p role="status" className="text-sm font-medium text-emerald-700">
          Password changed.
        </p>
      ) : null}
      <FormError message={formError} className="text-sm font-medium text-red-700" />
    </section>
  );
}
