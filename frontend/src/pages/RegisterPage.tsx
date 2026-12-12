import { useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router";

import { ApiError, submitStudentRegistration } from "../api/client";
import { HelpLink } from "../components/HelpLink";
import { usePageTitle } from "../lib/usePageTitle";

const FIELD_IDS = [
  "email",
  "name",
  "student_id",
  "password",
  "confirm-password",
] as const;
type FieldId = (typeof FIELD_IDS)[number];

function FieldErrors({ id, messages }: { id: FieldId; messages?: string[] }) {
  if (!messages?.length) return null;
  return (
    <ul
      id={`${id}-error`}
      role="alert"
      className="mt-1 space-y-0.5 text-sm text-red-700"
    >
      {messages.map((message) => (
        <li key={message}>{message}</li>
      ))}
    </ul>
  );
}

function fieldErrorProps(
  id: FieldId,
  fieldErrors: Partial<Record<FieldId, string[]>>,
) {
  const messages = fieldErrors[id];
  if (!messages?.length) return {};
  return {
    "aria-invalid": true,
    "aria-describedby": `${id}-error`,
  } as const;
}

export function RegisterPage() {
  usePageTitle("Register");

  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [studentId, setStudentId] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [fieldErrors, setFieldErrors] = useState<
    Partial<Record<FieldId, string[]>>
  >({});
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [submitted, setSubmitted] = useState(false);

  function clearFieldError(id: FieldId) {
    setFieldErrors((prev) => {
      if (!prev[id]?.length) return prev;
      const next = { ...prev };
      delete next[id];
      return next;
    });
  }

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setFieldErrors({});
    if (password !== confirmPassword) {
      setFieldErrors({ "confirm-password": ["Passwords do not match."] });
      return;
    }
    setSubmitting(true);
    try {
      await submitStudentRegistration({
        email,
        name,
        password,
        student_id: studentId.trim() || undefined,
      });
      // Uniform 201 whether the email is new or already registered — the
      // pending panel must not claim the submission created anything new
      // (ADR 0038 anti-enumeration).
      setSubmitted(true);
      setPassword("");
      setConfirmPassword("");
    } catch (err) {
      // Input is preserved: controlled state is left untouched on error.
      if (err instanceof ApiError && err.fieldErrors) {
        const known: Partial<Record<FieldId, string[]>> = {};
        const unknown: string[] = [];
        for (const [field, messages] of Object.entries(err.fieldErrors)) {
          if ((FIELD_IDS as readonly string[]).includes(field)) {
            known[field as FieldId] = messages;
          } else {
            unknown.push(`${field}: ${messages.join(" ")}`);
          }
        }
        setFieldErrors(known);
        if (Object.keys(known).length === 0 && unknown.length === 0) {
          setError(err.message);
        } else if (unknown.length > 0) {
          setError(`${err.message} (${unknown.join("; ")})`);
        }
      } else if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Registration failed. Please try again.");
      }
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
          Your student registration was received. It does not grant
          course access by itself. Use the invite code or link from your course
          instructor to request access; you can log in after they approve that
          request.
        </p>
        <p className="mt-4 text-sm text-slate-600">
          <Link to="/join" className="text-sky-700 hover:underline">
            Enter an invite code
          </Link>{" "}
          to request course access. Already approved?{" "}
          <Link to="/login" className="text-sky-700 hover:underline">
            Log in
          </Link>
          .
        </p>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-sm">
      <div className="flex items-center gap-2">
        <h1 className="text-2xl font-bold">Register as a student</h1>
        <HelpLink slug="code-projects-learner" />
      </div>
      <p className="mt-2 text-sm text-slate-600">
        One registration supports access to multiple courses, but registering
        does not grant course access by itself. After registering, use the invite
        code from each course&apos;s instructor to request access.
      </p>
      {/* noValidate: let the API return every field error at once instead of
          the browser blocking submit on the first invalid field. */}
      <form onSubmit={onSubmit} noValidate className="mt-6 space-y-4">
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
            {...fieldErrorProps("email", fieldErrors)}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
          <FieldErrors id="email" messages={fieldErrors.email} />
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
            onChange={(e) => {
              setName(e.target.value);
              clearFieldError("name");
            }}
            {...fieldErrorProps("name", fieldErrors)}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
          <p className="mt-1 text-xs text-slate-500">
            The name your instructor will verify against the course roster.
          </p>
          <FieldErrors id="name" messages={fieldErrors.name} />
        </div>
        <div>
          <label
            htmlFor="student_id"
            className="block text-sm font-medium text-slate-700"
          >
            Student ID <span className="font-normal text-slate-500">(optional)</span>
          </label>
          <input
            id="student_id"
            name="student_id"
            type="text"
            autoComplete="off"
            maxLength={255}
            value={studentId}
            onChange={(e) => {
              setStudentId(e.target.value);
              clearFieldError("student_id");
            }}
            {...fieldErrorProps("student_id", fieldErrors)}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
          <p className="mt-1 text-xs text-slate-500">
            Optional here, but required when you request to join a course.
            After you use it on a join request, it can prefill future
            signed-in join forms.
          </p>
          <FieldErrors id="student_id" messages={fieldErrors.student_id} />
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
            onChange={(e) => {
              setPassword(e.target.value);
              clearFieldError("password");
            }}
            {...fieldErrorProps("password", fieldErrors)}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
          <FieldErrors id="password" messages={fieldErrors.password} />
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
            onChange={(e) => {
              setConfirmPassword(e.target.value);
              clearFieldError("confirm-password");
            }}
            {...fieldErrorProps("confirm-password", fieldErrors)}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
          <FieldErrors
            id="confirm-password"
            messages={fieldErrors["confirm-password"]}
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
        Already approved in another course?{" "}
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
