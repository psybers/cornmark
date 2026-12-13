import { useState } from "react";
import type { FormEvent } from "react";
import { Link, useParams } from "react-router";

import { confirmPasswordReset } from "../api/client";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "../components/formErrors";
import { usePageTitle } from "../lib/usePageTitle";

const RESET_PASSWORD_FIELD_TARGETS = {
  new_password: { id: "new-password", label: "New password" },
  new_password_confirm: { id: "confirm-password", label: "Confirm new password" },
} satisfies FieldErrorTargets;

export function ResetPasswordPage() {
  usePageTitle("Choose a new password");
  const { uid = "", token = "" } = useParams<{ uid: string; token: string }>();
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const {
    fieldErrors,
    formError,
    setFieldErrors,
    setLocalFieldError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Password reset failed. Please try again.");
  const [submitting, setSubmitting] = useState(false);
  const [complete, setComplete] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    clearErrors();
    const localErrors: Record<string, string[]> = {};
    if (password.length < 8) {
      localErrors.new_password = ["Password must be at least 8 characters."];
    }
    if (Object.keys(localErrors).length > 0) {
      setFieldErrors(localErrors);
      return;
    }
    if (password !== confirmPassword) {
      setLocalFieldError("new_password_confirm", "Passwords do not match.");
      return;
    }
    setSubmitting(true);
    try {
      await confirmPasswordReset({
        uid,
        token,
        new_password: password,
        new_password_confirm: confirmPassword,
      });
      setComplete(true);
    } catch (err) {
      applyApiError(
        err,
        RESET_PASSWORD_FIELD_TARGETS,
        "Password reset failed. Please try again.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  if (complete) {
    return (
      <div className="mx-auto max-w-sm">
        <h1 className="text-2xl font-bold">Password reset</h1>
        <p
          role="status"
          className="mt-4 rounded border border-sky-200 bg-sky-50 px-3 py-2 text-sm text-sky-900"
        >
          Your password has been reset. You can now log in with the new password.
        </p>
        <p className="mt-4 text-sm text-slate-600">
          <Link to="/login" className="text-sky-700 underline underline-offset-2">
            Log in
          </Link>
        </p>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-sm">
      <h1 className="text-2xl font-bold">Choose a new password</h1>
      <form onSubmit={onSubmit} className="mt-6 space-y-4" noValidate>
        <FieldErrorSummary errors={fieldErrors} targets={RESET_PASSWORD_FIELD_TARGETS} />
        <div>
          <label htmlFor="new-password" className="block text-sm font-medium text-slate-700">
            New password
          </label>
          <input
            id="new-password"
            name="new_password"
            type="password"
            autoComplete="new-password"
            required
            minLength={8}
            value={password}
            onChange={(e) => {
              setPassword(e.target.value);
              clearFieldError("new_password");
            }}
            {...fieldErrorProps("new_password", fieldErrors.new_password, "password-hint")}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
          <p id="password-hint" className="mt-1 text-xs text-slate-600">
            At least 8 characters.
          </p>
          <FieldErrors id="new-password" messages={fieldErrors.new_password} />
        </div>
        <div>
          <label htmlFor="confirm-password" className="block text-sm font-medium text-slate-700">
            Confirm new password
          </label>
          <input
            id="confirm-password"
            name="new_password_confirm"
            type="password"
            autoComplete="new-password"
            required
            minLength={8}
            value={confirmPassword}
            onChange={(e) => {
              setConfirmPassword(e.target.value);
              clearFieldError("new_password_confirm");
            }}
            {...fieldErrorProps(
              "new_password_confirm",
              fieldErrors.new_password_confirm,
            )}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
          <FieldErrors
            id="confirm-password"
            messages={fieldErrors.new_password_confirm}
          />
        </div>
        <FormError message={formError} />
        <button
          type="submit"
          disabled={submitting}
          className="w-full rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-60"
        >
          {submitting ? "Resetting…" : "Reset password"}
        </button>
      </form>
      <p className="mt-4 text-sm text-slate-600">
        Need a new link?{" "}
        <Link to="/forgot-password" className="text-sky-700 underline underline-offset-2">
          Request another reset
        </Link>
      </p>
    </div>
  );
}
