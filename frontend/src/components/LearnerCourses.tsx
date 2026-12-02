import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import type { KeyboardEvent } from "react";

import { Link, useSearchParams } from "react-router";

import {
  ApiError,
  getLearnerRegistration,
  type LearnerCourseLink,
  type LearnerRegistration,
} from "../api/client";
import { LearnerCoursework } from "./LearnerCoursework";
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

function isAccessible(link: LearnerCourseLink): boolean {
  return link.status === "approved" && link.enrollment_state === "active";
}

function CourseLinkCard({ link }: { link: LearnerCourseLink }) {
  const badge = STATUS_BADGE[link.status];
  return (
    <li className="flex flex-col rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex items-start justify-between gap-2">
        <span className="font-semibold text-slate-800">{link.course_name}</span>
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
 * LMS-linked courses — their access comes from course join requests. Courses
 * with an approved, active roster link become tabs whose panels show that
 * course's coursework; the selected course is kept in the `course` query
 * param so detail-page links can reopen the right tab. Pending, rejected,
 * revoked, and inactive-roster links remain visible as status cards below
 * the tabs.
 */
export function LearnerCourses() {
  const [registration, setRegistration] =
    useState<LearnerRegistration | null>(null);
  const [checked, setChecked] = useState(false);
  const [failed, setFailed] = useState(false);
  const [searchParams, setSearchParams] = useSearchParams();
  const tabIdBase = useId();
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);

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
  const accessibleLinks = links.filter(isAccessible);
  const otherLinks = links.filter((link) => !isAccessible(link));
  const requestedCourseId = searchParams.get("course");
  const selectedLink =
    accessibleLinks.find((link) => link.course_id === requestedCourseId) ??
    accessibleLinks[0];
  const selectedIndex = selectedLink
    ? accessibleLinks.findIndex((link) => link.id === selectedLink.id)
    : -1;
  const panelId = `${tabIdBase}-panel`;

  function selectCourse(index: number) {
    const link = accessibleLinks[index];
    if (!link) return;
    const next = new URLSearchParams(searchParams);
    next.set("course", link.course_id);
    setSearchParams(next, { replace: true });
  }

  function handleTabKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    let nextIndex: number | null = null;
    if (event.key === "ArrowRight") {
      nextIndex = (index + 1) % accessibleLinks.length;
    } else if (event.key === "ArrowLeft") {
      nextIndex = (index - 1 + accessibleLinks.length) % accessibleLinks.length;
    } else if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = accessibleLinks.length - 1;
    }
    if (nextIndex === null) return;
    event.preventDefault();
    selectCourse(nextIndex);
    tabRefs.current[nextIndex]?.focus();
  }

  return (
    <section aria-labelledby="learner-courses-heading" className="space-y-6">
      <div className="flex items-center gap-2">
        <h2 id="learner-courses-heading" className="text-xl font-bold">
          Your courses
        </h2>
        <HelpLink slug="courses-and-roles" />
      </div>
      <p className="text-sm text-slate-600">
        Joining another course?{" "}
        <Link to="/join" className="text-sky-700 hover:underline">
          Enter its invite code
        </Link>
        .
      </p>
      {links.length === 0 ? (
        <EmptyState
          title="No courses yet"
          description="Enter your course's invite code above to request access."
        />
      ) : (
        <>
          {accessibleLinks.length > 0 ? (
            <div className="space-y-4">
              <div
                role="tablist"
                aria-label="Your courses"
                className="flex flex-wrap gap-x-4 gap-y-1 border-b border-slate-200"
              >
                {accessibleLinks.map((link, index) => {
                  const selected = index === selectedIndex;
                  return (
                    <button
                      key={link.id}
                      ref={(element) => {
                        tabRefs.current[index] = element;
                      }}
                      id={`${tabIdBase}-tab-${index}`}
                      type="button"
                      role="tab"
                      aria-selected={selected}
                      aria-controls={panelId}
                      tabIndex={selected ? 0 : -1}
                      onClick={() => selectCourse(index)}
                      onKeyDown={(event) => handleTabKeyDown(event, index)}
                      className={`-mb-px border-b-2 px-1 pb-2 text-sm font-medium ${
                        selected
                          ? "border-sky-600 text-sky-700"
                          : "border-transparent text-slate-600 hover:border-slate-300 hover:text-slate-900"
                      }`}
                    >
                      {link.course_name}
                    </button>
                  );
                })}
              </div>
              <div
                id={panelId}
                role="tabpanel"
                aria-labelledby={`${tabIdBase}-tab-${selectedIndex}`}
                tabIndex={0}
              >
                {selectedLink ? (
                  <LearnerCoursework
                    key={selectedLink.course_id}
                    courseId={selectedLink.course_id}
                  />
                ) : null}
              </div>
            </div>
          ) : null}
          {otherLinks.length > 0 ? (
            <section
              aria-labelledby="learner-course-links-heading"
              className="space-y-3"
            >
              <h3
                id="learner-course-links-heading"
                className="text-base font-semibold"
              >
                {accessibleLinks.length > 0
                  ? "Other course links"
                  : "Course links"}
              </h3>
              <ul
                className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3"
                aria-label="Your course list"
              >
                {otherLinks.map((link) => (
                  <CourseLinkCard key={link.id} link={link} />
                ))}
              </ul>
            </section>
          ) : null}
        </>
      )}
    </section>
  );
}
