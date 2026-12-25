import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { useNavigate, useParams } from "react-router";

import {
  ApiError,
  getJoinInviteInfo,
  getLearnerRegistration,
  getMe,
  joinCourseViaInvite,
  type JoinInviteInfo,
} from "../api/client";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "../components/formErrors";
import { HelpLink } from "../components/HelpLink";
import { LoadingState } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { InlineRouterLink } from "../components/InlineLink";


const JOIN_FIELD_TARGETS = {
  email: { id: "join-email", label: "Email address" },
  name: { id: "join-name", label: "Name" },
  student_id: { id: "join-student-id", label: "Student ID" },
  password: { id: "join-password", label: "Password" },
  confirm_password: { id: "join-confirm", label: "Confirm password" },
} satisfies FieldErrorTargets;

type LoadState =
  | { kind: "loading" }
  | { kind: "missing" }
  | { kind: "ready"; invite: JoinInviteInfo; authenticated: boolean };

/**
 * Public course join-code landing (ADR 0038 amendment). ``/join`` collects
 * an invite code; ``/join/:token`` resolves it and either registers a new
 * student account + join request (anonymous) or attaches a join request
 * to the signed-in learner's existing claim (authenticated).
 */
export function JoinCoursePage() {
  const { token } = useParams<{ token?: string }>();
  const navigate = useNavigate();
  usePageTitle(token ? "Join course" : "Enter invite code");

  const [code, setCode] = useState("");
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [studentId, setStudentId] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const {
    fieldErrors,
    formError,
    setLocalFieldError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("The request failed. Please try again.");
  const [submitting, setSubmitting] = useState(false);
  const [result, setResult] = useState<"pending" | "approved" | null>(null);

  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    Promise.all([
      getJoinInviteInfo(token).catch((e: unknown) => {
        if (e instanceof ApiError && e.status === 404) return null;
        throw e;
      }),
      getMe().then(
        () => true,
        (e: unknown) => {
          if (e instanceof ApiError && e.status === 401) return false;
          throw e;
        },
      ),
    ])
      .then(([invite, authenticated]) => {
        if (cancelled) return;
        setState(
          invite
            ? { kind: "ready", invite, authenticated }
            : { kind: "missing" },
        );
        if (invite && authenticated) {
          // Pre-fill the claimed student ID from the learner's own
          // registration claim (ADR 0110); a missing claim just leaves
          // the field empty.
          getLearnerRegistration()
            .then((registration) => {
              // Don't clobber an ID the learner already typed while the
              // claim was loading.
              if (!cancelled) {
                setStudentId((current) =>
                  current.trim() ? current : (registration.student_id ?? ""),
                );
              }
            })
            .catch(() => {});
        }
      })
      .catch(() => {
        if (!cancelled) setState({ kind: "missing" });
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  function onCodeSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = code.trim();
    if (!trimmed) return;
    // Accept a bare code or a full/pasted join URL.
    const match = trimmed.match(/\/join\/([^/?#]+)/);
    const resolved = match ? decodeURIComponent(match[1]) : trimmed;
    navigate(`/join/${encodeURIComponent(resolved)}`);
  }

  async function submitJoin(body?: {
    email: string;
    name: string;
    password: string;
  }) {
    if (!token) return;
    clearErrors();
    setSubmitting(true);
    try {
      const res = await joinCourseViaInvite(token, {
        student_id: studentId.trim(),
        ...body,
      });
      setResult(res.status === "approved" ? "approved" : "pending");
    } catch (e) {
      applyApiError(e, JOIN_FIELD_TARGETS, "The request failed. Please try again.");
    } finally {
      setSubmitting(false);
    }
  }

  function onRegisterSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    clearErrors();
    if (!studentId.trim()) {
      setLocalFieldError("student_id", "Enter your student ID.");
      return;
    }
    if (password.length < 8) {
      setLocalFieldError("password", "Password must be at least 8 characters.");
      return;
    }
    if (password !== confirmPassword) {
      setLocalFieldError(
        "confirm_password",
        "Re-enter the same password in both fields.",
      );
      return;
    }
    void submitJoin({ email, name, password });
  }

  // --- /join: invite-code entry -------------------------------------------
  if (!token) {
    return (
      <div className="mx-auto max-w-sm">
        <div className="flex items-center gap-2">
          <h1 className="text-2xl font-bold">Enter an invite code</h1>
          <HelpLink slug="courses-and-roles" />
        </div>
        <p className="mt-2 text-sm text-slate-600">
          Course instructors share a join link or code with their students.
          Paste the code or the full link you received.
        </p>
        <form onSubmit={onCodeSubmit} className="mt-6 space-y-4">
          <div>
            <label
              htmlFor="invite-code"
              className="block text-sm font-medium text-slate-700"
            >
              Invite code or link
            </label>
            <input
              id="invite-code"
              name="invite-code"
              type="text"
              required
              autoFocus
              value={code}
              onChange={(e) => setCode(e.target.value)}
              className="mt-1 w-full rounded border border-slate-300 px-3 py-2 font-mono text-sm"
              placeholder="Paste code or https://…/join/…"
            />
          </div>
          <Button
            variant="primary"
            size="lg"
            className="w-full"
            type="submit"
          >
            Continue
          </Button>
        </form>
        <p className="mt-4 text-sm text-slate-600">
          No code?{" "}
          <InlineRouterLink to="/register">
            Create an account
          </InlineRouterLink>{" "}
          first, then enter a code later.
        </p>
      </div>
    );
  }

  // --- /join/:token ---------------------------------------------------------
  if (state.kind === "loading") {
    return <LoadingState label="Loading invite…" />;
  }
  if (state.kind === "missing" || result) {
    return (
      <div className="mx-auto max-w-md">
        <h1 className="text-2xl font-bold">
          {result ? "Join request received" : "Invite unavailable"}
        </h1>
        {result === "pending" ? (
          <p
            role="status"
            className="mt-4 rounded border border-sky-200 bg-sky-50 px-3 py-2 text-sm text-sky-900"
          >
            Your request to join was submitted and is waiting for approval by
            the course instructor or TA. CornMark will email the decision to
            the address you entered — check your spam folder if it does not
            arrive. If this is your first course, you cannot sign in until the
            request is approved; the approval email explains how to sign in or
            reset a forgotten password. If no decision arrives, contact the
            course instructor.
          </p>
        ) : result === "approved" ? (
          <p
            role="status"
            className="mt-4 rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-900"
          >
            You&apos;re approved — your account can now access this course&apos;s
            coursework.
          </p>
        ) : (
          <p className="mt-4 text-sm text-slate-600">
            This invite code is invalid, disabled, or no longer active. Check
            the link with your instructor.
          </p>
        )}
        <p className="mt-4 text-sm text-slate-600">
          {state.kind === "ready" && state.authenticated ? (
            <InlineRouterLink to="/">
              Back to courses
            </InlineRouterLink>
          ) : (
            <>
              Already have an account?{" "}
              <InlineRouterLink to="/login">
                Log in
              </InlineRouterLink>{" "}
              to check your status.
            </>
          )}
        </p>
      </div>
    );
  }

  const { invite, authenticated } = state;

  return (
    <div className="mx-auto max-w-md">
      <h1 className="text-2xl font-bold">Join {invite.course_name}</h1>
      <p className="mt-2 text-sm text-slate-600">
        Student ID is required on every join request.
      </p>
      <p className="mt-1 text-sm text-slate-600">
        {invite.approval_mode === "auto"
          ? "This course auto-approves when exactly one active roster student has a login ID or SIS ID equal to either your email or your student ID. Zero, multiple, or conflicting matches are reviewed by course staff."
          : "An instructor or TA reviews each join request before access is granted."}
      </p>

      <div className="mt-4 space-y-3">
        <FieldErrorSummary errors={fieldErrors} targets={JOIN_FIELD_TARGETS} />
        <FormError message={formError} />
      </div>

      {authenticated ? (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            clearErrors();
            if (!studentId.trim()) {
              setLocalFieldError("student_id", "Enter your student ID.");
              return;
            }
            void submitJoin();
          }}
          noValidate
          className="mt-6 space-y-4"
        >
          <p className="text-sm text-slate-600">
            You&apos;re signed in — requesting to join uses your existing
            account.
          </p>
          <div>
            <label
              htmlFor="join-student-id"
              className="block text-sm font-medium text-slate-700"
            >
              Student ID
            </label>
            <input
              id="join-student-id"
              name="student_id"
              type="text"
              required
              maxLength={255}
              value={studentId}
              onChange={(e) => {
                setStudentId(e.target.value);
                clearFieldError("student_id");
              }}
              {...fieldErrorProps("join-student-id", fieldErrors.student_id)}
              className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
            />
            <p className="mt-1 text-xs text-slate-600">
              The institutional ID course staff will verify against the course
              roster.
            </p>
            <FieldErrors id="join-student-id" messages={fieldErrors.student_id} />
          </div>
          <Button
            variant="primary"
            size="lg"
            className="w-full"
            type="submit"
            disabled={submitting}
          >
            {submitting ? "Submitting…" : "Request to join"}
          </Button>
        </form>
      ) : (
        <form onSubmit={onRegisterSubmit} noValidate className="mt-6 space-y-4">
          {/* noValidate: let the API return every field error at once
              instead of the browser blocking submit on one field. */}
          <div>
            <label
              htmlFor="join-email"
              className="block text-sm font-medium text-slate-700"
            >
              Email address
            </label>
            <input
              id="join-email"
              name="email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
                clearFieldError("email");
              }}
              {...fieldErrorProps("join-email", fieldErrors.email)}
              className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
            />
            <FieldErrors id="join-email" messages={fieldErrors.email} />
          </div>
          <div>
            <label
              htmlFor="join-name"
              className="block text-sm font-medium text-slate-700"
            >
              Name
            </label>
            <input
              id="join-name"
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
              {...fieldErrorProps("join-name", fieldErrors.name)}
              className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
            />
            <p className="mt-1 text-xs text-slate-600">
              The name course staff will verify against the course roster.
            </p>
            <FieldErrors id="join-name" messages={fieldErrors.name} />
          </div>
          <div>
            <label
              htmlFor="join-student-id"
              className="block text-sm font-medium text-slate-700"
            >
              Student ID
            </label>
            <input
              id="join-student-id"
              name="student_id"
              type="text"
              required
              maxLength={255}
              value={studentId}
              onChange={(e) => {
                setStudentId(e.target.value);
                clearFieldError("student_id");
              }}
              {...fieldErrorProps("join-student-id", fieldErrors.student_id)}
              className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
            />
            <p className="mt-1 text-xs text-slate-600">
              The institutional ID course staff will verify against the course
              roster.
            </p>
            <FieldErrors id="join-student-id" messages={fieldErrors.student_id} />
          </div>
          <div>
            <label
              htmlFor="join-password"
              className="block text-sm font-medium text-slate-700"
            >
              Password
            </label>
            <input
              id="join-password"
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
              {...fieldErrorProps("join-password", fieldErrors.password, "join-password-hint")}
              className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
            />
            <p id="join-password-hint" className="mt-1 text-xs text-slate-600">
              At least 8 characters.
            </p>
            <FieldErrors id="join-password" messages={fieldErrors.password} />
          </div>
          <div>
            <label
              htmlFor="join-confirm"
              className="block text-sm font-medium text-slate-700"
            >
              Confirm password
            </label>
            <input
              id="join-confirm"
              name="confirm-password"
              type="password"
              autoComplete="new-password"
              required
              minLength={8}
              value={confirmPassword}
              onChange={(e) => {
                setConfirmPassword(e.target.value);
                clearFieldError("confirm_password");
              }}
              {...fieldErrorProps("join-confirm", fieldErrors.confirm_password)}
              className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
            />
            <FieldErrors id="join-confirm" messages={fieldErrors.confirm_password} />
          </div>
          <Button
            variant="primary"
            size="lg"
            className="w-full"
            type="submit"
            disabled={submitting}
          >
            {submitting ? "Submitting…" : "Submit join request"}
          </Button>
          <p className="text-sm text-slate-600">
            Already registered with this email? Enter the same password above;
            this request will attach to your existing registration. Already
            approved in another course?{" "}
            <InlineRouterLink
              to={`/login?from=${encodeURIComponent(`/join/${token}`)}`}
            >
              Log in
            </InlineRouterLink>{" "}
            first instead.
          </p>
        </form>
      )}
    </div>
  );
}
