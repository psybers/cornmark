import { useEffect, useState } from "react";

import { Link } from "react-router";

import {
  getLearnerRegistration,
  listAllLearnerEnrollments,
  type LearnerEnrollment,
  type LearnerRegistration,
} from "../api/client";

const STATUS_COPY: Record<
  LearnerRegistration["status"],
  { label: string; className: string; detail: string }
> = {
  pending: {
    label: "Awaiting instructor approval",
    className: "text-amber-800",
    detail:
      "Your registration was received and is waiting for a course instructor to approve it.",
  },
  approved: {
    label: "Approved",
    className: "text-emerald-800",
    detail: "Your registration is approved and linked to the course below.",
  },
  rejected: {
    label: "Rejected",
    className: "text-red-800",
    detail:
      "Your registration was not approved. Contact your course instructor if you believe this is a mistake.",
  },
  revoked: {
    label: "Revoked",
    className: "text-red-800",
    detail:
      "Your registration approval was revoked and you no longer have student access. Contact your course instructor.",
  },
};

/**
 * Code-project registration status for the signed-in learner (P14-03,
 * ADR 0038). Renders nothing for staff/unrelated accounts — the learner
 * endpoint 404s for them — and pending registrations never reach this
 * view because they have no login account yet.
 */
export function LearnerStatus() {
  const [registration, setRegistration] = useState<LearnerRegistration | null>(null);
  const [enrollments, setEnrollments] = useState<LearnerEnrollment[]>([]);
  const [checked, setChecked] = useState(false);

  useEffect(() => {
    let cancelled = false;
    getLearnerRegistration()
      .then(async (reg) => {
        if (cancelled) return;
        setRegistration(reg);
        if (reg.status === "approved") {
          try {
            const linked = await listAllLearnerEnrollments();
            if (!cancelled) setEnrollments(linked);
          } catch {
            // Enrollment list is supplementary; the registration's own
            // enrollment summary still renders without it.
          }
        }
      })
      .catch(() => {
        // 404 = not a registered learner (staff, unrelated account);
        // transient failures also stay hidden rather than fabricate state.
      })
      .finally(() => {
        if (!cancelled) setChecked(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (!checked || !registration) {
    return null;
  }

  const status = STATUS_COPY[registration.status];
  if (!status) {
    return null;
  }
  const courses =
    enrollments.length > 0
      ? enrollments
      : registration.enrollment
        ? [
            {
              id: registration.enrollment.id,
              course_id: registration.enrollment.course_id,
              course_name: registration.enrollment.course_name,
              student_name: registration.enrollment.student_name,
              state: registration.enrollment.state,
            },
          ]
        : [];

  return (
    <section
      aria-labelledby="learner-status-heading"
      className="rounded-lg border border-slate-200 bg-white p-6"
    >
      <h2 id="learner-status-heading" className="text-lg font-semibold">
        Code project registration
      </h2>
      <p className={`mt-1 text-sm font-medium ${status.className}`}>
        {status.label}
      </p>
      <p className="mt-1 text-sm text-slate-600">{status.detail}</p>
      {registration.status === "approved" ? (
        courses.length > 0 ? (
          <ul className="mt-3 space-y-1 text-sm text-slate-700">
            {courses.map((e) => (
              <li key={e.id}>
                <span className="font-medium">{e.course_name}</span>
                {" — "}
                {e.student_name}
                {e.state === "inactive" ? " (roster inactive)" : ""}
                {" · "}
                <Link
                  to={`/learner/courses/${e.course_id}/code-projects`}
                  className="text-sky-700 hover:underline"
                >
                  Code projects
                </Link>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-3 text-sm text-slate-600">
            No course link is available yet — contact your instructor if this
            persists.
          </p>
        )
      ) : null}
    </section>
  );
}
