import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Link,
  Navigate,
  Outlet,
  useLocation,
  useNavigate,
  useParams,
} from "react-router";

import {
  ApiError,
  listObserverCourses,
  type ObserverCourse,
} from "../api/client";
import { HelpLink } from "../components/HelpLink";
import { LearnerCoursework } from "../components/LearnerCoursework";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import {
  clearActiveObservation,
  ObserverContext,
  setActiveObservation,
} from "../lib/observer";
import { usePageTitle } from "../lib/usePageTitle";

function errorDetail(error: unknown, fallback: string): string {
  if (error instanceof ApiError) return error.message;
  return error instanceof Error ? error.message : fallback;
}

function useObserverCourses() {
  const [courses, setCourses] = useState<ObserverCourse[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      setCourses(await listObserverCourses());
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load observed students."));
    }
  }, []);
  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);
  return { courses, error, reload: load };
}

export function ObserverCourseList({ compact = false }: { compact?: boolean }) {
  const { courses, error, reload } = useObserverCourses();
  if (error && !courses) return <ErrorState detail={error} onRetry={() => void reload()} />;
  if (!courses) return <LoadingState label="Loading observed students…" />;
  const available = courses.filter((course) => course.targets.length > 0);
  if (available.length === 0) {
    if (compact) return null;
    return (
      <EmptyState
        title="No observed students"
        description="When an instructor or LMS gives you observer access, the students you can view will appear here."
      />
    );
  }
  return (
    <section aria-labelledby="observer-courses-heading" className="space-y-4">
      <div>
        <div className="flex items-center gap-2">
          <h2 id="observer-courses-heading" className={compact ? "text-xl font-semibold" : "text-2xl font-bold"}>
            Observed students
          </h2>
          <HelpLink slug="observing-students" />
        </div>
        <p className="text-sm text-slate-600">
          Choose a student to view their coursework in read-only mode.
        </p>
      </div>
      <ul className="grid gap-3 sm:grid-cols-2">
        {available.map((course) => {
          const first = course.targets[0];
          const to =
            course.targets.length === 1
              ? `/observer/courses/${course.id}/students/${first.enrollment_id}`
              : `/observer/courses/${course.id}`;
          return (
            <li key={course.id} className="rounded-lg border border-slate-200 bg-white p-4">
              <h3 className="font-semibold text-slate-900">{course.name}</h3>
              <p className="mt-1 text-sm text-slate-600">
                {course.targets.length === 1
                  ? `Observing ${first.student_name}`
                  : `${course.targets.length} students available`}
              </p>
              <Link
                to={to}
                className="mt-3 inline-block rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800"
              >
                {course.targets.length === 1 ? "Open student view" : "Choose a student"}
              </Link>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

export function ObserverHomePage() {
  usePageTitle("Observed students");
  return (
    <div className="space-y-6">
      <section aria-labelledby="observer-heading">
        <div className="flex items-center gap-2">
          <h1 id="observer-heading" className="text-2xl font-bold">
            Observer access
          </h1>
          <HelpLink slug="observing-students" />
        </div>
        <p className="text-slate-600">
          View a student&apos;s coursework exactly as they see it. Observer mode is read-only.
        </p>
      </section>
      <ObserverCourseList />
    </div>
  );
}

export function ObserverCoursePickerPage() {
  const { courseId } = useParams<{ courseId: string }>();
  const { courses, error, reload } = useObserverCourses();
  usePageTitle("Choose student");
  const course = courses?.find((row) => row.id === courseId) ?? null;

  if (error && !courses) return <ErrorState detail={error} onRetry={() => void reload()} />;
  if (!courses) return <LoadingState label="Loading students…" />;
  if (!course || course.targets.length === 0) {
    return (
      <EmptyState
        title="No students available"
        description="This observer access is unavailable or currently has no active students."
        action={
          <Link to="/observer" className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800">
            Back to observed students
          </Link>
        }
      />
    );
  }
  if (course.targets.length === 1) {
    return (
      <Navigate
        to={`/observer/courses/${course.id}/students/${course.targets[0].enrollment_id}`}
        replace
      />
    );
  }
  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-bold">{course.name}</h1>
        <p className="text-slate-600">Choose which student you want to observe.</p>
      </div>
      <ul className="grid gap-3 sm:grid-cols-2">
        {course.targets.map((target) => (
          <li key={target.enrollment_id}>
            <Link
              to={`/observer/courses/${course.id}/students/${target.enrollment_id}`}
              className="block rounded-lg border border-slate-200 bg-white p-4 font-medium text-slate-900 hover:border-sky-300 hover:bg-sky-50"
            >
              {target.student_name}
              <span className="mt-1 block text-sm font-normal text-slate-600">
                Open read-only student view
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function ObserverStudentLayout() {
  const { courseId, enrollmentId } = useParams<{ courseId: string; enrollmentId: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const { courses, error, reload } = useObserverCourses();
  const enrollmentNumber = Number(enrollmentId);
  const course = courses?.find((row) => row.id === courseId) ?? null;
  const target = course?.targets.find((row) => row.enrollment_id === enrollmentNumber) ?? null;
  usePageTitle(target ? `Observing ${target.student_name}` : "Observed student");

  useEffect(() => {
    return () => clearActiveObservation();
  }, []);

  const suffix = useMemo(() => {
    const marker = `/observer/courses/${courseId}/students/${enrollmentId}`;
    return location.pathname.startsWith(marker) ? location.pathname.slice(marker.length) : "";
  }, [courseId, enrollmentId, location.pathname]);

  if (error && !courses) return <ErrorState detail={error} onRetry={() => void reload()} />;
  if (!courses) return <LoadingState label="Loading student access…" />;
  if (!course || !target || !courseId) {
    return (
      <EmptyState
        title="Student unavailable"
        description="This observed student is no longer available. Choose another student if one is available."
        action={
          <Link to="/observer" className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800">
            Back to observed students
          </Link>
        }
      />
    );
  }

  // Children issue their API reads during their own effects. Set the
  // request-local target before rendering them so even the first read carries
  // the explicit observed_enrollment parameter.
  setActiveObservation(courseId, target.enrollment_id);
  const contextValue = {
    courseId,
    enrollmentId: target.enrollment_id,
    studentName: target.student_name,
    targets: course.targets,
    readOnly: true as const,
  };

  return (
    <ObserverContext.Provider value={contextValue}>
      <div className="space-y-6">
        <section
          aria-labelledby="observer-mode-heading"
          className="rounded-lg border border-sky-200 bg-sky-50 p-4"
        >
          <div className="flex flex-wrap items-center gap-3">
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <h2 id="observer-mode-heading" className="font-semibold text-sky-950">
                  Observing {target.student_name} — read-only
                </h2>
                <HelpLink slug="observing-students" hash="what-you-cannot-do" topic="what observers cannot do" />
              </div>
              <p className="text-sm text-sky-900">
                You can view this student&apos;s coursework but cannot submit or change anything.
              </p>
            </div>
            {course.targets.length > 1 ? (
              <label className="flex items-center gap-2 text-sm font-medium text-sky-950">
                Student
                <select
                  aria-label="Switch observed student"
                  className="rounded border border-sky-300 bg-white px-2 py-1 text-slate-900"
                  value={target.enrollment_id}
                  onChange={(event) =>
                    navigate(
                      `/observer/courses/${courseId}/students/${event.target.value}${suffix}`,
                    )
                  }
                >
                  {course.targets.map((row) => (
                    <option key={row.enrollment_id} value={row.enrollment_id}>
                      {row.student_name}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            <Link
              to="/observer"
              className="rounded border border-sky-300 bg-white px-3 py-1.5 text-sm font-medium text-sky-900 hover:bg-sky-100"
            >
              All observed students
            </Link>
          </div>
        </section>
        <Outlet />
      </div>
    </ObserverContext.Provider>
  );
}

export function ObserverCourseworkPage() {
  const { courseId } = useParams<{ courseId: string }>();
  if (!courseId) return null;
  return <LearnerCoursework courseId={courseId} />;
}
