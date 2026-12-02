import { useEffect, useState } from "react";
import { useSearchParams } from "react-router";

import { apiFetch, ApiError } from "../api/client";

type CourseOption = { id: number; name: string };
type AssignmentOption = { id: number; name: string; points_possible: string };
type CoursesResponse = {
  mode?: "course" | "assignment";
  courses?: CourseOption[];
  course?: CourseOption;
  context: { id: string; title: string };
  accept_lineitem?: boolean;
};
type AssignmentsResponse = {
  course: CourseOption;
  accept_lineitem: boolean;
  assignments: AssignmentOption[];
};
type CompleteResponse = { return_url: string; jwt: string };

function submitDeepLink(returnUrl: string, jwt: string) {
  const form = document.createElement("form");
  form.method = "POST";
  form.action = returnUrl;
  // Break out of the platform iframe: a cross-site form POST does not
  // carry the platform's session cookie (SameSite=Lax / third-party
  // cookie blocking), so the platform answers with its login page.
  form.target = "_top";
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
  const [mode, setMode] = useState<"course" | "assignment" | null>(null);
  const [courses, setCourses] = useState<CourseOption[]>([]);
  const [course, setCourse] = useState<CourseOption | null>(null);
  const [assignments, setAssignments] = useState<AssignmentOption[]>([]);
  const [contextTitle, setContextTitle] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");
  const [newPoints, setNewPoints] = useState("100");

  useEffect(() => {
    if (!state) return;
    apiFetch<CoursesResponse>(
      `/api/v1/lti/deep-link/courses/?state=${encodeURIComponent(state)}`,
    )
      .then(async (body) => {
        setContextTitle(body.context.title);
        if (body.mode === "assignment" && body.course) {
          setMode("assignment");
          setCourse(body.course);
          const list = await apiFetch<AssignmentsResponse>(
            `/api/v1/lti/deep-link/assignments/?state=${encodeURIComponent(state)}`,
          );
          setAssignments(list.assignments);
        } else {
          setMode("course");
          setCourses(body.courses ?? []);
        }
      })
      .catch((exc) =>
        setError(exc instanceof ApiError ? exc.message : "Failed to load courses."),
      );
  }, [state]);

  const complete = async (payload: Record<string, unknown>, pendingKey: string) => {
    setPending(pendingKey);
    setError(null);
    try {
      const body = await apiFetch<CompleteResponse>("/api/v1/lti/deep-link/complete/", {
        method: "POST",
        body: JSON.stringify({ state, ...payload }),
      });
      submitDeepLink(body.return_url, body.jwt);
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : "Failed to link the assignment.");
      setPending(null);
    }
  };

  const chooseCourse = (courseId: number) =>
    void complete({ course_id: courseId }, `course-${courseId}`);

  const chooseAssignment = (assignmentId: number) =>
    void complete({ assignment_id: assignmentId }, `assignment-${assignmentId}`);

  const createAssignment = () => {
    const name = newName.trim();
    if (!name) {
      setError("Assignment name is required.");
      return;
    }
    void complete(
      { new_assignment: { name, points_possible: newPoints.trim() || "100" } },
      "new-assignment",
    );
  };

  return (
    <div className="mx-auto max-w-2xl px-4 py-10">
      <h1 className="text-2xl font-semibold text-slate-900">
        {mode === "assignment" ? "Link a CornMark assignment" : "Link a CornMark course"}
      </h1>
      <p className="mt-2 text-sm text-slate-600">
        {mode === "assignment" && course
          ? `Choose which CornMark assignment in ${course.name} to link${
              contextTitle ? ` to ${contextTitle}` : " in your LMS"
            }.`
          : contextTitle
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
      {mode === null && !error && state && (
        <p className="mt-6 text-sm text-slate-600">Loading…</p>
      )}
      {mode === "course" && courses.length === 0 && (
        <p className="mt-6 text-sm text-slate-600">
          You don't instruct any CornMark courses yet.
        </p>
      )}
      {mode === "course" && courses.length > 0 && (
        <ul className="mt-6 space-y-2">
          {courses.map((option) => (
            <li key={option.id}>
              <button
                type="button"
                disabled={pending !== null}
                onClick={() => chooseCourse(option.id)}
                className="w-full rounded-lg border border-slate-300 bg-white px-4 py-3 text-left text-sm font-medium text-slate-900 hover:border-slate-500 disabled:opacity-50"
              >
                {pending === `course-${option.id}` ? "Linking…" : option.name}
              </button>
            </li>
          ))}
        </ul>
      )}
      {mode === "assignment" && (
        <>
          {assignments.length === 0 && !creating && (
            <p className="mt-6 text-sm text-slate-600">
              No unlinked CornMark assignments yet — create one below.
            </p>
          )}
          {assignments.length > 0 && (
            <ul className="mt-6 space-y-2">
              {assignments.map((assignment) => (
                <li key={assignment.id}>
                  <button
                    type="button"
                    disabled={pending !== null}
                    onClick={() => chooseAssignment(assignment.id)}
                    className="w-full rounded-lg border border-slate-300 bg-white px-4 py-3 text-left text-sm font-medium text-slate-900 hover:border-slate-500 disabled:opacity-50"
                  >
                    {pending === `assignment-${assignment.id}`
                      ? "Linking…"
                      : `${assignment.name} (${assignment.points_possible} pts)`}
                  </button>
                </li>
              ))}
            </ul>
          )}
          {creating ? (
            <div className="mt-6 rounded-lg border border-slate-300 bg-white p-4">
              <label className="block text-sm font-medium text-slate-900" htmlFor="dl-new-name">
                New assignment name
              </label>
              <input
                id="dl-new-name"
                type="text"
                value={newName}
                onChange={(event) => setNewName(event.target.value)}
                className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
              />
              <label
                className="mt-3 block text-sm font-medium text-slate-900"
                htmlFor="dl-new-points"
              >
                Points possible
              </label>
              <input
                id="dl-new-points"
                type="text"
                inputMode="decimal"
                value={newPoints}
                onChange={(event) => setNewPoints(event.target.value)}
                className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm"
              />
              <div className="mt-4 flex gap-2">
                <button
                  type="button"
                  disabled={pending !== null}
                  onClick={createAssignment}
                  className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
                >
                  {pending === "new-assignment" ? "Linking…" : "Create & link"}
                </button>
                <button
                  type="button"
                  disabled={pending !== null}
                  onClick={() => setCreating(false)}
                  className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:border-slate-500 disabled:opacity-50"
                >
                  Cancel
                </button>
              </div>
            </div>
          ) : (
            <button
              type="button"
              disabled={pending !== null}
              onClick={() => setCreating(true)}
              className="mt-6 rounded-lg border border-slate-300 bg-white px-4 py-3 text-sm font-medium text-slate-900 hover:border-slate-500 disabled:opacity-50"
            >
              Create a new CornMark assignment
            </button>
          )}
        </>
      )}
    </div>
  );
}
