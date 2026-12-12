import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router";

import { ApiError, getAppConfig, login } from "../api/client";
import { HelpLink } from "../components/HelpLink";
import { usePageTitle } from "../lib/usePageTitle";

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
  const [error, setError] = useState<string | null>(null);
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
    setSubmitting(true);
    setError(null);
    try {
      await login(email, password);
      navigate(from, { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Login failed. Please try again.");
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
              <code>instructor@demo.cornmark.com</code> — instructor
            </li>
            <li>
              <code>ta@demo.cornmark.com</code> — teaching assistant
            </li>
            <li>
              <code>blake.student@demo.cornmark.com</code> — learner
            </li>
          </ul>
        </div>
      ) : null}
      {sessionExpired ? (
        <p
          role="status"
          className="mt-3 rounded border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800"
        >
          Your session expired — please sign in again.
        </p>
      ) : null}
      <form onSubmit={onSubmit} className="mt-6 space-y-4" noValidate={false}>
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
            onChange={(e) => setEmail(e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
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
            onChange={(e) => setPassword(e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
        </div>
        {error ? (
          <p role="alert" className="rounded bg-red-50 px-3 py-2 text-sm text-red-800">
            {error}
          </p>
        ) : null}
        <button
          type="submit"
          disabled={submitting}
          className="w-full rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-60"
        >
          {submitting ? "Logging in…" : "Log in"}
        </button>
      </form>
      <p className="mt-4 text-sm text-slate-600">
        New student?{" "}
        <Link to="/register" className="text-sky-700 hover:underline">
          Register as a student
        </Link>
      </p>
    </div>
  );
}
