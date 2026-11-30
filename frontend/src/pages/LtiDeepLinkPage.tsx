import { useEffect, useState } from "react";
import { useSearchParams } from "react-router";

import { apiFetch, ApiError } from "../api/client";

type CourseOption = { id: number; name: string };
type CoursesResponse = {
  courses: CourseOption[];
  context: { id: string; title: string };
};
type CompleteResponse = { return_url: string; jwt: string };

function submitDeepLink(returnUrl: string, jwt: string) {
  const form = document.createElement("form");
  form.method = "POST";
  form.action = returnUrl;
  const input = document.createElement("input");
  input.type = "hidden";
  input.name = "JWT";
  input.value = jwt;
  form.appendChild(input);
  document.body.appendChild(form);
  form.submit();
}

export function LtiDeepLinkPage() {
  const [params] = useSearchParams();
  const state = params.get("state") ?? "";
  const [courses, setCourses] = useState<CourseOption[] | null>(null);
  const [contextTitle, setContextTitle] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState<number | null>(null);

  useEffect(() => {
    if (!state) return;
    apiFetch<CoursesResponse>(
      `/api/v1/lti/deep-link/courses/?state=${encodeURIComponent(state)}`,
    )
      .then((body) => {
        setCourses(body.courses);
        setContextTitle(body.context.title);
      })
      .catch((exc) =>
        setError(exc instanceof ApiError ? exc.message : "Failed to load courses."),
      );
  }, [state]);

  const choose = async (courseId: number) => {
    setPending(courseId);
    setError(null);
    try {
      const body = await apiFetch<CompleteResponse>("/api/v1/lti/deep-link/complete/", {
        method: "POST",
        body: JSON.stringify({ state, course_id: courseId }),
      });
      submitDeepLink(body.return_url, body.jwt);
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : "Failed to link the course.");
      setPending(null);
    }
  };

  return (
    <main className="mx-auto max-w-2xl px-4 py-10">
      <h1 className="text-2xl font-semibold text-slate-900">Link a CornMark course</h1>
      <p className="mt-2 text-sm text-slate-600">
        {contextTitle
          ? `Choose which CornMark course to link to ${contextTitle} in your LMS.`
          : "Choose which CornMark course to link in your LMS."}
      </p>
      {error && (
        <p role="alert" className="mt-4 rounded bg-red-50 px-3 py-2 text-sm text-red-800">
          {error}
        </p>
      )}
      {!state && !error && (
        <p role="alert" className="mt-4 rounded bg-red-50 px-3 py-2 text-sm text-red-800">
          Missing deep-link state.
        </p>
      )}
      {courses === null && !error && state && (
        <p className="mt-6 text-sm text-slate-600">Loading your courses…</p>
      )}
      {courses !== null && courses.length === 0 && (
        <p className="mt-6 text-sm text-slate-600">
          You don't instruct any CornMark courses yet.
        </p>
      )}
      {courses !== null && courses.length > 0 && (
        <ul className="mt-6 space-y-2">
          {courses.map((course) => (
            <li key={course.id}>
              <button
                type="button"
                disabled={pending !== null}
                onClick={() => void choose(course.id)}
                className="w-full rounded-lg border border-slate-300 bg-white px-4 py-3 text-left text-sm font-medium text-slate-900 hover:border-slate-500 disabled:opacity-50"
              >
                {pending === course.id ? "Linking…" : course.name}
              </button>
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}
