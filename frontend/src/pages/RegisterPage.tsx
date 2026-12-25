import { useState } from "react";
import type { FormEvent } from "react";

import { submitStudentRegistration } from "../api/client";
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

const REGISTER_FIELD_TARGETS = {
  email: { id: "email", label: "Email address" },
  name: { id: "name", label: "Name" },
  student_id: { id: "student_id", label: "Student ID" },
  password: { id: "password", label: "Password" },
  "confirm-password": { id: "confirm-password", label: "Confirm password" },
} satisfies FieldErrorTargets;

export function RegisterPage() {
  usePageTitle("Register");

  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [studentId, setStudentId] = useState("");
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
  } = useFormErrors("Registration failed. Please try again.");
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
    if (!name.trim()) localErrors.name = ["Enter your name."];
    if (password.length < 8) {
      localErrors.password = ["Password must be at least 8 characters."];
    }
    if (Object.keys(localErrors).length > 0) {
      setFieldErrors(localErrors);
      return;
    }
    if (password !== confirmPassword) {
      setLocalFieldError("confirm-password", "Passwords do not match.");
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
      applyApiError(err, REGISTER_FIELD_TARGETS, "Registration failed. Please try again.");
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
          Your student registration was received. It does not grant course
          access by itself. Use your instructor&apos;s invite code or link to
          request access. For a first course, you cannot sign in until an
          instructor or TA approves that request. CornMark will email the
          decision to the address you entered; check your spam folder if you
          do not see it.
        </p>
        <p className="mt-4 text-sm text-slate-600">
          <InlineRouterLink to="/join">
            Enter an invite code
          </InlineRouterLink>{" "}
          to request course access. Already approved?{" "}
          <InlineRouterLink to="/login">
            Log in
          </InlineRouterLink>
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
        You can use one registration to request access to multiple courses,
        but registering does not grant course access by itself. Use the invite
        code from each course&apos;s instructor to request access.
      </p>
      {/* noValidate: let the API return every field error at once instead of
          the browser blocking submit on the first invalid field. */}
      <form onSubmit={onSubmit} noValidate className="mt-6 space-y-4">
        <FieldErrorSummary errors={fieldErrors} targets={REGISTER_FIELD_TARGETS} />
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
            {...fieldErrorProps("name", fieldErrors.name)}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
          <p className="mt-1 text-xs text-slate-600">
            The name your instructor will verify against the course roster.
          </p>
          <FieldErrors id="name" messages={fieldErrors.name} />
        </div>
        <div>
          <label
            htmlFor="student_id"
            className="block text-sm font-medium text-slate-700"
          >
            Student ID <span className="font-normal text-slate-600">(optional)</span>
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
            {...fieldErrorProps("student_id", fieldErrors.student_id)}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
          <p className="mt-1 text-xs text-slate-600">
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
            {...fieldErrorProps("password", fieldErrors.password, "password-hint")}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
          <p id="password-hint" className="mt-1 text-xs text-slate-600">
            At least 8 characters.
          </p>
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
            {...fieldErrorProps("confirm-password", fieldErrors["confirm-password"])}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
          />
          <FieldErrors
            id="confirm-password"
            messages={fieldErrors["confirm-password"]}
          />
        </div>
        <FormError message={formError} />
        <Button
          variant="primary"
          size="lg"
          className="w-full"
          type="submit"
          disabled={submitting}
        >
          {submitting ? "Registering…" : "Register"}
        </Button>
      </form>
      <p className="mt-4 text-sm text-slate-600">
        Already approved in another course?{" "}
        <InlineRouterLink to="/login">
          Log in
        </InlineRouterLink>
        . Have an invite code from your instructor?{" "}
        <InlineRouterLink to="/join">
          Enter it
        </InlineRouterLink>
        .
      </p>
    </div>
  );
}
