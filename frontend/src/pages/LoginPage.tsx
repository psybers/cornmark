import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { useLocation, useNavigate } from "react-router";

import { ApiError, getAppConfig, login } from "../api/client";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "../components/formErrors";
import { HelpLink } from "../components/HelpLink";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { InlineRouterLink } from "../components/InlineLink";

const LOGIN_FIELD_TARGETS = {
  email: { id: "email", label: "Email address" },
  password: { id: "password", label: "Password" },
} satisfies FieldErrorTargets;

function internalPath(value: string | null | undefined): string | null {
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.startsWith("/\\")) return null;
  return value;
}

export function LoginPage() {
  usePageTitle("Log in");
  const navigate = useNavigate();
  const location = useLocation();
  const state = location.state as
    | { from?: string; sessionExpired?: boolean }
    | null;
  const queryFrom = internalPath(new URLSearchParams(location.search).get("from"));
  const from = internalPath(state?.from) ?? queryFrom ?? "/";
  const sessionExpired = state?.sessionExpired === true;

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const {
    fieldErrors,
    formError,
    setFieldErrors,
    setFormError,
    clearFieldError,
    clearErrors,
  } = useFormErrors("Login failed. Please try again.");
  const [submitting, setSubmitting] = useState(false);
  const [demoMode, setDemoMode] = useState(false);

  useEffect(() => {
    let cancelled = false;
    getAppConfig()
      .then((config) => {
        if (!cancelled) setDemoMode(config.demo_mode);
      })
      .catch(() => {
        // Config is advisory only; a failed fetch just hides the notice.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    clearErrors();
    const localErrors: Record<string, string[]> = {};
    if (!email.trim()) {
      localErrors.email = ["Enter your email address."];
    } else if (!/^\S+@\S+\.\S+$/.test(email.trim())) {
      localErrors.email = ["Enter a valid email address."];
    }
    if (!password) {
      localErrors.password = ["Enter your password."];
    }
    if (Object.keys(localErrors).length > 0) {
      setFieldErrors(localErrors);
      return;
    }
    setSubmitting(true);
    try {
      await login(email.trim(), password);
      navigate(from, { replace: true });
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : "Login failed. Please try again.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="mx-auto max-w-sm">
      <div className="flex items-center gap-2">
        <h1 className="text-2xl font-bold">Log in</h1>
        <HelpLink slug="welcome" />
      </div>
      <p className="mt-2 text-sm text-slate-600">
        Instructor and TA accounts are created by your administrator. Students
        can self-register, then request course access with an invite code.
      </p>
      {demoMode ? (
        <div className="mt-3 rounded border border-sky-200 bg-sky-50 px-3 py-2 text-sm text-sky-900">
          <p className="font-medium">Demo mode is enabled.</p>
          <p className="mt-1">
            Seeded demo accounts — password <code>cornmark-demo</code> (unless the seed was run
            with a custom <code>--password</code>):
          </p>
          <ul className="mt-1 list-inside list-disc">
            <li>
              <code className="break-all">instructor@demo.cornmark.com</code> — instructor
            </li>
            <li>
              <code className="break-all">ta@demo.cornmark.com</code> — teaching assistant
            </li>
            <li>
              <code className="break-all">blake.student@demo.cornmark.com</code> — learner
            </li>
          </ul>
        </div>
      ) : null}
      {sessionExpired ? (
        <p
          role="status"
          className="mt-3 rounded border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800"
        >
          Your session expired — please log in again.
        </p>
      ) : null}
      {/* noValidate: validation errors render through the shared field-error
          wiring (summary + per-field messages) instead of native bubbles. */}
      <form onSubmit={onSubmit} className="mt-6 space-y-4" noValidate>
        <FieldErrorSummary errors={fieldErrors} targets={LOGIN_FIELD_TARGETS} />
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
        <div>
          <label htmlFor="password" className="block text-sm font-medium text-slate-700">
            Password
          </label>
          <input
            id="password"
            name="password"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => {
              setPassword(e.target.value);
              clearFieldError("password");
            }}
            {...fieldErrorProps("password", fieldErrors.password)}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
          <FieldErrors id="password" messages={fieldErrors.password} />
        </div>
        <FormError message={formError} />
        <Button
          variant="primary"
          size="lg"
          className="w-full"
          type="submit"
          disabled={submitting}
        >
          {submitting ? "Logging in…" : "Log in"}
        </Button>
      </form>
      <p className="mt-4 text-sm text-slate-600">
        <InlineRouterLink to="/forgot-password">
          Forgot your password?
        </InlineRouterLink>
      </p>
      <p className="mt-2 text-sm text-slate-600">
        New student?{" "}
        <InlineRouterLink to="/register">
          Register as a student
        </InlineRouterLink>
      </p>
    </div>
  );
}
