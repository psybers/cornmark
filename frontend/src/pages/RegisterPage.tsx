import { useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router";

import { ApiError, submitStudentRegistration } from "../api/client";
import { HelpLink } from "../components/HelpLink";
import { usePageTitle } from "../lib/usePageTitle";

function errorDetail(err: unknown): string {
  if (err instanceof ApiError) {
    const fieldErrors = err.fieldErrors
      ? Object.entries(err.fieldErrors)
          .map(([field, messages]) => `${field}: ${messages.join(" ")}`)
          .join("; ")
      : "";
    return fieldErrors ? `${err.message} (${fieldErrors})` : err.message;
  }
  return "Registration failed. Please try again.";
}

export function RegisterPage() {
  usePageTitle("Register");

  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [submitted, setSubmitted] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (password !== confirmPassword) {
      setError("Passwords do not match.");
      return;
    }
    setSubmitting(true);
    try {
      await submitStudentRegistration({ email, name, password });
      // Uniform 201 whether the email is new or already registered — the
      // pending panel must not claim the submission created anything new
      // (ADR 0038 anti-enumeration).
      setSubmitted(true);
      setPassword("");
      setConfirmPassword("");
    } catch (err) {
      // Input is preserved: controlled state is left untouched on error.
      setError(errorDetail(err));
    } finally {
      setSubmitting(false);
    }
  }

  if (submitted) {
    return (
      <div className="mx-auto max-w-sm">
        <h1 className="text-2xl font-bold">Registration received</h1>
        <p
          role="status"
          className="mt-4 rounded border border-sky-200 bg-sky-50 px-3 py-2 text-sm text-sky-900"
        >
          Your registration is pending instructor approval. You will be able to
          log in once a course instructor approves it — no further action is
          needed here.
        </p>
        <p className="mt-4 text-sm text-slate-600">
          Already approved?{" "}
          <Link to="/login" className="text-sky-700 hover:underline">
            Log in
          </Link>
          . If you believe this is a mistake, contact your course instructor.
        </p>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-sm">
      <div className="flex items-center gap-2">
        <h1 className="text-2xl font-bold">Register for code projects</h1>
        <HelpLink slug="code-projects-learner" />
      </div>
      <p className="mt-2 text-sm text-slate-600">
        Student accounts are approved by a course instructor before they can be
        used. Registering does not grant access by itself.
      </p>
      <form onSubmit={onSubmit} className="mt-6 space-y-4">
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
          <label htmlFor="name" className="block text-sm font-medium text-slate-700">
            Name
          </label>
          <input
            id="name"
            name="name"
            type="text"
            autoComplete="name"
            required
            maxLength={255}
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
          <p className="mt-1 text-xs text-slate-500">
            The name your instructor will verify against the course roster.
          </p>
        </div>
        <div>
          <label htmlFor="password" className="block text-sm font-medium text-slate-700">
            Password
          </label>
          <input
            id="password"
            name="password"
            type="password"
            autoComplete="new-password"
            required
            minLength={8}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
        </div>
        <div>
          <label
            htmlFor="confirm-password"
            className="block text-sm font-medium text-slate-700"
          >
            Confirm password
          </label>
          <input
            id="confirm-password"
            name="confirm-password"
            type="password"
            autoComplete="new-password"
            required
            minLength={8}
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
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
          {submitting ? "Registering…" : "Register"}
        </button>
      </form>
      <p className="mt-4 text-sm text-slate-600">
        Already have an account?{" "}
        <Link to="/login" className="text-sky-700 hover:underline">
          Log in
        </Link>
        . Have an invite code from your instructor?{" "}
        <Link to="/join" className="text-sky-700 hover:underline">
          Enter it
        </Link>
        .
      </p>
    </div>
  );
}
