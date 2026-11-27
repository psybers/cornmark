import { useCallback, useEffect, useState } from "react";

import { Link } from "react-router";

import {
  ApiError,
  getLearnerRegistration,
  type LearnerCourseLink,
  type LearnerRegistration,
} from "../api/client";
import { HelpLink } from "./HelpLink";
import { EmptyState, ErrorState, LoadingState } from "./states";

const STATUS_BADGE: Record<
  LearnerCourseLink["status"],
  { label: string; className: string }
> = {
  pending: { label: "Pending", className: "bg-amber-100 text-amber-800" },
  approved: { label: "Approved", className: "bg-emerald-100 text-emerald-800" },
  rejected: { label: "Rejected", className: "bg-red-100 text-red-800" },
  revoked: { label: "Revoked", className: "bg-red-100 text-red-800" },
};

function CourseLinkCard({ link }: { link: LearnerCourseLink }) {
  const badge = STATUS_BADGE[link.status];
  const accessible =
    link.status === "approved" && link.enrollment_state === "active";
  const name = accessible ? (
    <Link
      to={`/learner/courses/${link.course_id}/code-projects`}
      className="font-semibold text-sky-800 hover:underline"
    >
      {link.course_name}
    </Link>
  ) : (
    <span className="font-semibold text-slate-800">{link.course_name}</span>
  );
  return (
    <li className="flex flex-col rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex items-start justify-between gap-2">
        {name}
        <span
          className={`rounded px-2 py-0.5 text-xs ${badge.className}`}
        >
          {badge.label}
        </span>
      </div>
      {link.student_name ? (
        <p className="mt-1 text-sm text-slate-500">{link.student_name}</p>
      ) : null}
      {link.status === "approved" && link.enrollment_state !== "active" ? (
        <p className="mt-1 text-sm text-slate-500">(roster inactive)</p>
      ) : null}
    </li>
  );
}

/**
 * Homepage course list for signed-in learners (ADR 0038). Students hold no
 * LMS-linked courses — their access comes from course join requests, so the
 * list renders every link on their registration (pending requests awaiting
 * instructor approval plus approved/rejected/revoked decisions) as cards
 * styled like the staff course grid.
 */
export function LearnerCourses() {
  const [registration, setRegistration] =
    useState<LearnerRegistration | null>(null);
  const [checked, setChecked] = useState(false);
  const [failed, setFailed] = useState(false);

  const load = useCallback(async () => {
    setChecked(false);
    setFailed(false);
    try {
      setRegistration(await getLearnerRegistration());
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        // Not a registered learner (staff, unrelated account) — stay hidden
        // rather than fabricate course state.
        setRegistration(null);
      } else {
        setFailed(true);
      }
    } finally {
      setChecked(true);
    }
  }, []);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  if (!checked) {
    return <LoadingState label="Loading your courses…" />;
  }
  if (failed) {
    return (
      <ErrorState
        title="Could not load your courses"
        onRetry={() => void load()}
      />
    );
  }
  if (!registration) {
    return null;
  }

  const links = registration.course_links;
  return (
    <section aria-labelledby="learner-courses-heading" className="space-y-4">
      <div className="flex items-center gap-2">
        <h2 id="learner-courses-heading" className="text-xl font-bold">
          Your courses
        </h2>
        <HelpLink slug="courses-and-roles" />
      </div>
      {links.length === 0 ? (
        <EmptyState
          title="No courses yet"
          description="Enter your course's invite code below to request access."
        />
      ) : (
        <ul
          className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3"
          aria-label="Your course list"
        >
          {links.map((link) => (
            <CourseLinkCard key={link.id} link={link} />
          ))}
        </ul>
      )}
      <p className="text-sm text-slate-600">
        Joining another course?{" "}
        <Link to="/join" className="text-sky-700 hover:underline">
          Enter its invite code
        </Link>
        .
      </p>
    </section>
  );
}
