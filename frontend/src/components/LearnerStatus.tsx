import { useEffect, useState } from "react";

import { Link } from "react-router";

import {
  getLearnerRegistration,
  listAllLearnerEnrollments,
  type LearnerCourseLink,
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
      "At least one of your course join requests is waiting for an instructor to approve it.",
  },
  approved: {
    label: "Approved",
    className: "text-emerald-800",
    detail: "Your account is approved for the courses listed below.",
  },
  rejected: {
    label: "Rejected",
    className: "text-red-800",
    detail:
      "A course join request was not approved. Contact your course instructor if you believe this is a mistake.",
  },
  revoked: {
    label: "Revoked",
    className: "text-red-800",
    detail:
      "Your course access was revoked and you no longer have student access. Contact your course instructor.",
  },
};

const LINK_STATUS_LABEL: Record<LearnerCourseLink["status"], string> = {
  pending: "Awaiting approval",
  approved: "Approved",
  rejected: "Rejected",
  revoked: "Revoked",
};

/**
 * Code-project registration status for the signed-in learner (P14-03,
 * ADR 0038 + multi-course amendment). One account can hold join requests
 * across several courses; each is decided independently. Renders nothing
 * for staff/unrelated accounts — the learner endpoint 404s for them —
 * and pending registrations never reach this view because they have no
 * login account yet.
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
            // Enrollment list is supplementary; the course links still render.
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

  const openLinks = registration.course_links;
  const courses = enrollments.length > 0
    ? enrollments
    : openLinks
        .filter((l) => l.status === "approved" && l.enrollment_id)
        .map((l) => ({
          id: l.enrollment_id as string,
          course_id: l.course_id,
          course_name: l.course_name,
          student_name: l.student_name ?? "",
          state: l.enrollment_state ?? "active",
        }));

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

      {openLinks.length > 0 ? (
        <ul className="mt-3 space-y-1 text-sm text-slate-700">
          {openLinks.map((link) => (
            <li key={link.id}>
              <span className="font-medium">{link.course_name}</span>
              {" — "}
              <span>{LINK_STATUS_LABEL[link.status] ?? link.status}</span>
              {link.status === "approved" && link.enrollment_state !== "active" ? (
                " (roster inactive)"
              ) : null}
              {link.status === "approved" && link.enrollment_state === "active" ? (
                <>
                  {" · "}
                  <Link
                    to={`/learner/courses/${link.course_id}/code-projects`}
                    className="text-sky-700 hover:underline"
                  >
                    Code projects
                  </Link>
                </>
              ) : null}
            </li>
          ))}
        </ul>
      ) : registration.status === "approved" && courses.length > 0 ? (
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
      ) : null}

      <p className="mt-3 text-sm text-slate-600">
        Joining another course?{" "}
        <Link to="/join" className="text-sky-700 hover:underline">
          Enter its invite code
        </Link>
        .
      </p>
    </section>
  );
}
