import { useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router";

import { requestPasswordReset } from "../api/client";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "../components/formErrors";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";

const FORGOT_PASSWORD_FIELD_TARGETS = {
  email: { id: "email", label: "Email address" },
} satisfies FieldErrorTargets;

export function ForgotPasswordPage() {
  usePageTitle("Reset password");
  const [email, setEmail] = useState("");
  const {
    fieldErrors,
    formError,
    setFieldErrors,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Password reset request failed. Please try again.");
  const [submitting, setSubmitting] = useState(false);
  const [submitted, setSubmitted] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    clearErrors();
    const localErrors: Record<string, string[]> = {};
    if (!email.trim()) {
      localErrors.email = ["Enter your email address."];
    } else if (!/^\S+@\S+\.\S+$/.test(email.trim())) {
      localErrors.email = ["Enter a valid email address."];
    }
    if (Object.keys(localErrors).length > 0) {
      setFieldErrors(localErrors);
      return;
    }
    setSubmitting(true);
    try {
      await requestPasswordReset({ email: email.trim() });
      setSubmitted(true);
    } catch (err) {
      applyApiError(
        err,
        FORGOT_PASSWORD_FIELD_TARGETS,
        "Password reset request failed. Please try again.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="mx-auto max-w-sm">
      <h1 className="text-2xl font-bold">Reset password</h1>
      {submitted ? (
        <div
          role="status"
          className="mt-4 rounded border border-sky-200 bg-sky-50 px-3 py-2 text-sm text-sky-900"
        >
          If an account exists for that email address, a password reset link
          has been sent. The link expires after a limited time.
        </div>
      ) : (
        <>
          <p className="mt-2 text-sm text-slate-600">
            Enter the email address for your account. For security, the response
            is the same whether or not the address has an account.
          </p>
          <form onSubmit={onSubmit} className="mt-6 space-y-4" noValidate>
            <FieldErrorSummary
              errors={fieldErrors}
              targets={FORGOT_PASSWORD_FIELD_TARGETS}
            />
            <div>
              <label htmlFor="email" className="block text-sm font-medium text-slate-700">
                Email address
              </label>
              <input
                id="email"
                name="email"
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => {
                  setEmail(e.target.value);
                  clearFieldError("email");
                }}
                {...fieldErrorProps("email", fieldErrors.email)}
                className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
              />
              <FieldErrors id="email" messages={fieldErrors.email} />
            </div>
            <FormError message={formError} />
            <Button
              variant="primary"
              size="lg"
              className="w-full"
              type="submit"
              disabled={submitting}
            >
              {submitting ? "Sending…" : "Send reset link"}
            </Button>
          </form>
        </>
      )}
      <p className="mt-4 text-sm text-slate-600">
        <Link to="/login" className="text-sky-700 underline underline-offset-2">
          Back to log in
        </Link>
      </p>
    </div>
  );
}
