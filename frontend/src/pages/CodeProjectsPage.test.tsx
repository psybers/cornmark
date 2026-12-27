import { fireEvent, render, screen, waitFor, within} from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CodeProjectsPage } from "./CodeProjectsPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const COURSE = {
  id: "1",
  name: "Bio 101",
  role: "instructor",
  has_lms: true,
  lms_connection: null,
  lms_time_zone: "America/Denver",
  last_sync_at: null,
  last_sync_error: "",
  last_roster_sync_at: null,
  sync_stale: false,
};

const PROJECT_LIST_ITEM = {
  id: 2,
  assignment_id: 5,
  assignment_name: "Project 1",
  points_possible: "10.00",
  state: "draft",
  language: "python",
  open_at: null,
  due_at: null,
  attempt_limit: 3,
  revision: 0,
  active_version: null,
  combined_total: "10.00",
  points_match: true,
  submitted_count: 2,
  enrolled_count: 5,
};

const ASSIGNMENTS = {
  results: [
    {
      id: "5",
      name: "Project 1",
      points_possible: "10.00",
      published: true,
      external_assignment_id: "ext-5",
      // Also exam-linked: the "already a project" reason must win.
      has_template: true,
      has_code_project: true,
      has_batches: false,
      has_confirmed_matches: false,
      has_grades: false,
      unlock_at: null,
      due_at: null,
    },
    {
      id: "6",
      name: "Project 2",
      points_possible: "20.00",
      published: true,
      external_assignment_id: "ext-6",
      has_template: false,
      has_code_project: false,
      has_batches: false,
      has_confirmed_matches: false,
      has_grades: false,
      unlock_at: "2026-02-01T10:00:00Z",
      due_at: "2026-02-10T23:59:00Z",
    },
    {
      id: "7",
      name: "Midterm Exam",
      points_possible: "50.00",
      published: true,
      external_assignment_id: "ext-7",
      has_template: true,
      has_code_project: false,
      has_batches: false,
      has_confirmed_matches: false,
      has_grades: false,
      unlock_at: null,
      due_at: null,
    },
    {
      id: "8",
      name: "Weekly Quiz",
      points_possible: "5.00",
      published: true,
      external_assignment_id: "ext-8",
      has_template: false,
      has_code_project: false,
      has_quiz: true,
      has_batches: false,
      has_confirmed_matches: false,
      has_grades: false,
      unlock_at: null,
      due_at: null,
    },
  ],
  next: null,
};

const DEFAULT_LANGUAGES = [
  {
    name: "python",
    label: "Python",
    required_packages_placeholder: "numpy>=1.26\npandas",
  },
  {
    name: "java",
    label: "Java",
    required_packages_placeholder: "com.google.guava:guava:33.3.1-jre",
  },
  {
    name: "c",
    label: "C",
    required_packages_placeholder: "(C projects do not support external packages)",
  },
  {
    name: "cpp",
    label: "C++",
    required_packages_placeholder: "(C++ projects do not support external packages)",
  },
];

const COURSES = {
  results: [
    { ...COURSE, id: "1", name: "Bio 101", role: "instructor" },
    {
      id: "2",
      name: "Bio 102",
      role: "instructor",
      has_lms: true,
      lms_connection: null,
      lms_time_zone: "America/Denver",
      last_sync_at: null,
      last_sync_error: "",
      last_roster_sync_at: null,
      sync_stale: false,
    },
  ],
  next: null,
};

const OTHER_COURSE_PROJECTS = [
  {
    ...PROJECT_LIST_ITEM,
    id: 8,
    assignment_id: 21,
    assignment_name: "Project 1 (spring)",
    state: "published",
    active_version: { id: 3, version: 1, published_at: "2026-01-01T00:00:00Z", published_by_email: "instructor@example.com" },
  },
];

const OTHER_COURSE_ASSIGNMENTS = {
  results: [
    {
      id: "21",
      name: "Project 1 (fall)",
      points_possible: "10.00",
      published: true,
      external_assignment_id: "ext-21",
      has_template: false,
      has_code_project: false,
      has_batches: false,
      has_confirmed_matches: false,
      has_grades: false,
      unlock_at: null,
      due_at: null,
    },
  ],
  next: null,
};

const SYNC_PROMPTS = [
  {
    id: 31,
    project_id: 2,
    assignment_id: 5,
    assignment_name: "Project 1",
    field: "due_at",
    provider_value: "2026-03-08T12:00:00+00:00",
    previous_provider_value: "2026-03-01T12:00:00+00:00",
    project_value: null,
    created_at: "2026-03-01T00:00:00Z",
  },
  {
    id: 32,
    project_id: 2,
    assignment_id: 5,
    assignment_name: "Project 1",
    field: "points_possible",
    provider_value: "20.00",
    previous_provider_value: "10.00",
    project_value: null,
    created_at: "2026-03-01T00:00:00Z",
  },
];

function stubFetch(
  onPost?: (body: unknown) => Response,
  languages = DEFAULT_LANGUAGES,
  syncPrompts: unknown[] = [],
  projects: unknown[] = [PROJECT_LIST_ITEM],
  course: unknown = COURSE,
  courseRows: unknown = COURSES,
  assignments: unknown = ASSIGNMENTS,
) {
  const requests: { url: string; method: string; body: unknown }[] = [];
  const remainingPrompts = [...syncPrompts];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const parsed = init?.body && typeof init.body === "string" ? JSON.parse(init.body) : undefined;
    requests.push({ url, method, body: parsed });
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/courses/" && method === "GET") {
      return Promise.resolve(jsonResponse(courseRows));
    }
    if (url === "/api/v1/courses/2/code-projects/" && method === "GET") {
      return Promise.resolve(jsonResponse(OTHER_COURSE_PROJECTS));
    }
    if (url === "/api/v1/courses/2/assignments/" && method === "GET") {
      return Promise.resolve(jsonResponse(OTHER_COURSE_ASSIGNMENTS));
    }
    if (url === "/api/v1/courses/1/code-projects/duplicate/" && method === "POST") {
      return Promise.resolve(jsonResponse({ id: 11 }, 201));
    }
    if (url === "/api/v1/courses/2/code-projects/duplicate/" && method === "POST") {
      return Promise.resolve(jsonResponse({ id: 12 }, 201));
    }
    if (url === "/api/v1/courses/1/" && method === "GET") {
      return Promise.resolve(jsonResponse(course));
    }
    if (url === "/api/v1/courses/1/assignments/local/" && method === "POST") {
      return Promise.resolve(jsonResponse({ id: "42", name: "New project" }, 201));
    }
    if (url === "/api/v1/courses/1/code-languages/" && method === "GET") {
      return Promise.resolve(jsonResponse(languages));
    }
    if (url === "/api/v1/courses/1/code-projects/" && method === "GET") {
      return Promise.resolve(jsonResponse(projects));
    }
    if (url === "/api/v1/courses/1/code-projects/" && method === "POST") {
      return Promise.resolve(
        onPost ? onPost(parsed) : jsonResponse({ id: 9 }, 201),
      );
    }
    if (url === "/api/v1/courses/1/assignments/" && method === "GET") {
      return Promise.resolve(jsonResponse(assignments));
    }
    if (url === "/api/v1/courses/1/code-project-sync-prompts/" && method === "GET") {
      return Promise.resolve(jsonResponse([...remainingPrompts]));
    }
    const resolvePrompt = (promptId: number, response: unknown) => {
      const idx = remainingPrompts.findIndex((p) => (p as { id: number }).id === promptId);
      if (idx >= 0) remainingPrompts.splice(idx, 1);
      return Promise.resolve(jsonResponse(response));
    };
    if (url === "/api/v1/courses/1/code-project-sync-prompts/31/resolve/" && method === "POST") {
      return resolvePrompt(31, SYNC_PROMPTS[0]);
    }
    if (url === "/api/v1/courses/1/code-project-sync-prompts/32/resolve/" && method === "POST") {
      return resolvePrompt(32, SYNC_PROMPTS[1]);
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderPage(path = "/courses/1/code-projects") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/courses/:courseId/code-projects" element={<CodeProjectsPage />} />
        <Route path="/courses/:courseId/code-projects/:projectId" element={<div>Project detail</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("CodeProjectsPage", () => {
  it("lists projects with state and points", async () => {
    const gradedAssignments = {
      results: (ASSIGNMENTS.results as Record<string, unknown>[]).map((a) =>
        a.id === "5" ? { ...a, has_submissions: true, has_grades: true } : a,
      ),
      next: null,
    };
    stubFetch(undefined, DEFAULT_LANGUAGES, [], [
      { ...PROJECT_LIST_ITEM, state: "published" },
    ], COURSE, COURSES, gradedAssignments);
    renderPage();
    expect(await screen.findByText("Project 1")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Code projects", level: 1 })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Code Project" })).toHaveClass("whitespace-nowrap");
    expect(screen.getByText("Project 1").closest("td")).toHaveClass("whitespace-nowrap");
    expect(screen.queryByRole("columnheader", { name: "Attempts" })).not.toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Points" })).toBeInTheDocument();
    expect(
      screen.queryByRole("columnheader", { name: "Configured / LMS max" }),
    ).not.toBeInTheDocument();
    expect(screen.getByText("10.00 pts")).toBeInTheDocument();
    expect(screen.getByText("10.00 pts").closest("td")).toHaveClass("whitespace-nowrap");
    expect(screen.getByRole("columnheader", { name: "Actions" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Tests (completed)" })).toHaveAttribute(
      "href",
      "/courses/1/code-projects/2/tests",
    );
    expect(screen.getByRole("link", { name: "Submissions (completed)" })).toHaveAttribute(
      "href",
      "/courses/1/code-projects/2/submissions",
    );
    expect(screen.getByRole("link", { name: "Grading (completed)" })).toHaveAttribute(
      "href",
      "/courses/1/code-projects/2/grading",
    );
    expect(screen.getByRole("link", { name: "Review (current step)" })).toHaveAttribute(
      "href",
      "/courses/1/code-projects/2/review",
    );
    expect(screen.getByText("2 / 5")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Submissions progress" })).toHaveAttribute(
      "aria-valuenow",
      "40",
    );    const duplicate = screen.getByRole("button", { name: "Duplicate / import" });
    const create = screen.getByRole("button", { name: "New code project" });
    expect(duplicate.compareDocumentPosition(create) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("locks downstream steps for a draft project with no submissions", async () => {
    const quietAssignments = {
      results: (ASSIGNMENTS.results as Record<string, unknown>[]).map((a) => ({
        ...a,
        has_grades: false,
        has_submissions: false,
      })),
      next: null,
    };
    stubFetch(undefined, DEFAULT_LANGUAGES, [], [
      { ...PROJECT_LIST_ITEM, state: "draft", submitted_count: 0 },
    ], COURSE, COURSES, quietAssignments);
    renderPage();
    expect(await screen.findByText("Project 1")).toBeInTheDocument();
    expect(screen.getByText("Draft")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Tests (current step)" })).toBeInTheDocument();
    const row = screen.getByText("Project 1").closest("tr");
    expect(row).not.toBeNull();
    for (const step of ["Submissions", "Grading", "Review"]) {
      expect(screen.queryByRole("link", { name: step })).not.toBeInTheDocument();
      expect(within(row as HTMLElement).getByText(step)).toBeInTheDocument();
    }
    // The first locked step names the remedy as persistent visible text.
    expect(screen.getByText("Publish the project")).toBeInTheDocument();
  });

  it("shows published projects as published/open/closed by schedule", async () => {
    const now = Date.now();
    const day = 24 * 60 * 60 * 1000;
    const iso = (ms: number) => new Date(ms).toISOString();
    const base = {
      ...PROJECT_LIST_ITEM,
      state: "published",
      active_version: {
        id: 3,
        version: 1,
        published_at: iso(now - day),
        published_by_email: "instructor@example.com",
      },
    };
    stubFetch(undefined, DEFAULT_LANGUAGES, [], [
      { ...base, id: 2, assignment_name: "Upcoming", open_at: iso(now + day), due_at: iso(now + 2 * day) },
      { ...base, id: 3, assignment_name: "Live", open_at: iso(now - day), due_at: iso(now + day) },
      { ...base, id: 4, assignment_name: "Past", open_at: iso(now - 2 * day), due_at: iso(now - day) },
      { ...base, id: 5, assignment_name: "No dates", open_at: null, due_at: null },
    ]);
    renderPage();
    expect(await screen.findByText("Upcoming")).toBeInTheDocument();
    expect(screen.getByText("Published (v1)")).toBeInTheDocument();
    // "Live" and "No dates" are both inside their (open) window.
    expect(screen.getAllByText("Open")).toHaveLength(2);
    expect(screen.getByText("Closed")).toBeInTheDocument();
  });

  it("creates a project linked to an existing assignment", async () => {
    const requests = stubFetch((body) =>
      jsonResponse({ id: 9, ...(body as object) }, 201),
    );
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "New code project" }));
    expect(screen.getByRole("dialog", { name: "New code project" })).toHaveAttribute(
      "aria-modal",
      "true",
    );
    fireEvent.change(screen.getByLabelText(/LMS assignment/), {
      target: { value: "6" },
    });
    fireEvent.change(screen.getByLabelText("Language"), { target: { value: "python" } });
    fireEvent.change(screen.getByLabelText("Attempt limit"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText(/Required packages/), {
      target: { value: "numpy>=1.26\npandas" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await waitFor(() =>
      expect(
        requests.some((r) => r.url.endsWith("/code-projects/") && r.method === "POST"),
      ).toBe(true),
    );
    const post = requests.find((r) => r.method === "POST");
    expect(post?.body).toMatchObject({
      assignment_id: 6,
      language: "python",
      attempt_limit: 2,
      required_packages: ["numpy>=1.26", "pandas"],
    });
    // Successful create navigates to the project editor.
    expect(await screen.findByText("Project detail")).toBeInTheDocument();
  });

  it("creates a project with a new CornMark assignment on a disconnected course", async () => {
    const requests = stubFetch(undefined, DEFAULT_LANGUAGES, [], [PROJECT_LIST_ITEM], {
      ...COURSE,
      has_lms: false,
      lms_provider: null,
    });
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "New code project" }));
    // Disconnected courses default to a new CornMark assignment.
    expect(await screen.findByLabelText("Assignment name")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Assignment name"), {
      target: { value: "Sprint project" },
    });
    fireEvent.change(screen.getByLabelText("Language"), { target: { value: "python" } });
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await waitFor(() => {
      const localPost = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/assignments/local/" &&
          r.method === "POST",
      );
      expect(localPost?.body).toMatchObject({
        name: "Sprint project",
        points_possible: "100",
      });
      const post = requests.find(
        (r) => r.url === "/api/v1/courses/1/code-projects/" && r.method === "POST",
      );
      expect(post?.body).toMatchObject({ assignment_id: 42, language: "python" });
    });
  });

  it("hides the new-assignment option for TAs on a disconnected course", async () => {
    stubFetch(undefined, DEFAULT_LANGUAGES, [], [PROJECT_LIST_ITEM], {
      ...COURSE,
      role: "ta",
      has_lms: false,
      lms_provider: null,
    });
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "New code project" }));
    const select = (await screen.findByLabelText("Assignment")) as HTMLSelectElement;
    expect(
      Array.from(select.options).some((o) => o.value === "__new_local__"),
    ).toBe(false);
  });

  it("keeps Create project disabled until a language is picked", async () => {
    stubFetch();
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "New code project" }));
    const submit = screen.getByRole("button", { name: "Create project" });
    expect(submit).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/LMS assignment/), {
      target: { value: "6" },
    });
    expect(submit).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Language"), { target: { value: "python" } });
    expect(submit).toBeEnabled();
  });

  it("shows the selected language's required-packages placeholder", async () => {
    stubFetch();
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "New code project" }));
    const packages = screen.getByLabelText(/Required packages/) as HTMLTextAreaElement;
    expect(packages.placeholder).toBe("");
    fireEvent.change(screen.getByLabelText("Language"), { target: { value: "python" } });
    expect(packages.placeholder).toBe("numpy>=1.26\npandas");
    fireEvent.change(screen.getByLabelText("Language"), { target: { value: "java" } });
    expect(packages.placeholder).toBe("com.google.guava:guava:33.3.1-jre");
  });

  it("hides required packages for C and posts an empty list", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "New code project" }));
    fireEvent.change(screen.getByLabelText(/LMS assignment/), {
      target: { value: "6" },
    });
    fireEvent.change(screen.getByLabelText("Language"), { target: { value: "c" } });
    expect(screen.queryByLabelText(/Required packages/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await waitFor(() =>
      expect(
        requests.some((r) => r.url.endsWith("/code-projects/") && r.method === "POST"),
      ).toBe(true),
    );
    const post = requests.find((r) => r.method === "POST");
    expect(post?.body).toMatchObject({ language: "c", required_packages: [] });
  });

  it("hides required packages for C++ and posts an empty list", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "New code project" }));
    fireEvent.change(screen.getByLabelText(/LMS assignment/), {
      target: { value: "6" },
    });
    fireEvent.change(screen.getByLabelText("Language"), { target: { value: "cpp" } });
    expect(screen.queryByLabelText(/Required packages/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await waitFor(() =>
      expect(
        requests.some((r) => r.url.endsWith("/code-projects/") && r.method === "POST"),
      ).toBe(true),
    );
    const post = requests.find((r) => r.method === "POST");
    expect(post?.body).toMatchObject({ language: "cpp", required_packages: [] });
  });

  it("disables already-linked assignments in the selector", async () => {
    stubFetch();
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "New code project" }));
    const select = screen.getByLabelText(/LMS assignment/) as HTMLSelectElement;
    const linked = Array.from(select.options).find((o) => o.value === "5");
    expect(linked?.disabled).toBe(true);
    expect(linked?.textContent).toContain("already a project");
    expect(linked?.textContent).not.toContain("already an exam");
  });

  it("disables assignments already attached to an exam", async () => {
    stubFetch();
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "New code project" }));
    const select = screen.getByLabelText(/LMS assignment/) as HTMLSelectElement;
    const exam = Array.from(select.options).find((o) => o.value === "7");
    expect(exam?.disabled).toBe(true);
    expect(exam?.textContent).toContain("already an exam");
    const available = Array.from(select.options).find((o) => o.value === "6");
    expect(available?.disabled).toBe(false);
  });

  it("disables assignments already attached to a quiz", async () => {
    stubFetch();
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "New code project" }));
    const select = screen.getByLabelText(/LMS assignment/) as HTMLSelectElement;
    const quiz = Array.from(select.options).find((o) => o.value === "8");
    expect(quiz?.disabled).toBe(true);
    expect(quiz?.textContent).toContain("already a quiz");
  });

  it("prefills open/due dates from the selected assignment in the course timezone", async () => {
    stubFetch();
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "New code project" }));
    const openInput = screen.getByLabelText(/Opens at/) as HTMLInputElement;
    const dueInput = screen.getByLabelText(/Due at/) as HTMLInputElement;
    expect(openInput.value).toBe("");
    expect(dueInput.value).toBe("");
    fireEvent.change(screen.getByLabelText(/LMS assignment/), {
      target: { value: "6" },
    });
    // Course tz is America/Denver: 10:00Z -> 03:00 MST, 23:59Z -> 16:59 MST.
    expect(openInput.value).toBe("2026-02-01T03:00");
    expect(dueInput.value).toBe("2026-02-10T16:59");
  });

  it("opens the create form with the assignment preselected via query params", async () => {
    stubFetch();
    renderPage("/courses/1/code-projects?new=1&assignment=6");
    await screen.findByText("Project 1");
    const select = (await screen.findByLabelText(
      /LMS assignment/,
    )) as HTMLSelectElement;
    expect(select.value).toBe("6");
    // LMS dates are prefilled in the course timezone like a manual pick.
    expect((screen.getByLabelText(/Opens at/) as HTMLInputElement).value).toBe(
      "2026-02-01T03:00",
    );
    expect((screen.getByLabelText(/Due at/) as HTMLInputElement).value).toBe(
      "2026-02-10T16:59",
    );
  });

  it("does not preselect an already-mapped assignment via query params", async () => {
    stubFetch();
    renderPage("/courses/1/code-projects?new=1&assignment=7");
    await screen.findByText("Project 1");
    const select = (await screen.findByLabelText(
      /LMS assignment/,
    )) as HTMLSelectElement;
    expect(select.value).toBe("");
  });

  it("keeps project package import available to a TA with no instructor roles", async () => {
    stubFetch(undefined, DEFAULT_LANGUAGES, [], [PROJECT_LIST_ITEM], { ...COURSE, role: "ta" }, {
      results: [{ ...COURSE, id: "1", role: "ta" }],
      next: null,
    });
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));
    expect(screen.getByText("Import from a CornMark package file instead")).toBeInTheDocument();
  });

  it("lets a TA duplicate from another course they instruct", async () => {
    const requests = stubFetch(undefined, DEFAULT_LANGUAGES, [], [PROJECT_LIST_ITEM], { ...COURSE, role: "ta" }, {
      results: [
        { ...COURSE, id: "1", name: "Bio 101", role: "ta" },
        { ...COURSE, id: "2", name: "Bio 102", role: "instructor" },
      ],
      next: null,
    });
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));

    const sourceCourse = screen.getByLabelText("Source course") as HTMLSelectElement;
    expect(sourceCourse.value).toBe("2");
    expect(Array.from(sourceCourse.options).map((o) => o.value)).toEqual(["2"]);
    const targetCourse = screen.getByLabelText("Target course") as HTMLSelectElement;
    expect(targetCourse.value).toBe("1");

    const sourceSelect = (await screen.findByLabelText(/Code project to copy/)) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceSelect.options).some((o) => o.value === "8")).toBe(true),
    );
    fireEvent.change(sourceSelect, { target: { value: "8" } });
    const targetSelect = screen.getByLabelText("LMS assignment") as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(targetSelect.options).some((o) => o.value === "6")).toBe(true),
    );
    fireEvent.change(targetSelect, { target: { value: "6" } });
    fireEvent.click(screen.getByRole("button", { name: "Duplicate project" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/code-projects/duplicate/" &&
            r.method === "POST" &&
            (r.body as { source_project_id?: number }).source_project_id === 8,
        ),
      ).toBe(true),
    );
  });

  it("duplicates a project within the same course", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));
    expect(screen.getByRole("dialog", { name: "Duplicate a project" })).toHaveAttribute(
      "aria-modal",
      "true",
    );
    // Source course defaults to the current course; its projects load.
    const sourceSelect = (await screen.findByLabelText(/Code project to copy/)) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceSelect.options).some((o) => o.value === "2")).toBe(true),
    );
    fireEvent.change(sourceSelect, { target: { value: "2" } });
    const targetSelect = screen.getByLabelText("LMS assignment") as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(targetSelect.options).some((o) => o.value === "6")).toBe(true),
    );
    fireEvent.change(targetSelect, { target: { value: "6" } });
    fireEvent.click(screen.getByRole("button", { name: "Duplicate project" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) => r.url === "/api/v1/courses/1/code-projects/duplicate/" && r.method === "POST",
        ),
      ).toBe(true),
    );
    const post = requests.find((r) => r.url.endsWith("/duplicate/"));
    expect(post?.body).toEqual({ source_project_id: 2, assignment_id: 6 });
    expect(await screen.findByText("Project detail")).toBeInTheDocument();
  });

  it("duplicates a project from another course into the current one", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));
    const sourceCourse = (await screen.findByLabelText("Source course")) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceCourse.options).some((o) => o.value === "2")).toBe(true),
    );
    fireEvent.change(sourceCourse, { target: { value: "2" } });
    const sourceSelect = (await screen.findByLabelText(/Code project to copy/)) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceSelect.options).some((o) => o.value === "8")).toBe(true),
    );
    fireEvent.change(sourceSelect, { target: { value: "8" } });
    fireEvent.change(screen.getByLabelText("Target course"), { target: { value: "1" } });
    const targetSelect = screen.getByLabelText("LMS assignment") as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(targetSelect.options).some((o) => o.value === "6")).toBe(true),
    );
    fireEvent.change(targetSelect, { target: { value: "6" } });
    fireEvent.click(screen.getByRole("button", { name: "Duplicate project" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) => r.url === "/api/v1/courses/1/code-projects/duplicate/" && r.method === "POST",
        ),
      ).toBe(true),
    );
    const post = requests.find((r) => r.url.endsWith("/duplicate/"));
    expect(post?.body).toEqual({ source_project_id: 8, assignment_id: 6 });
  });

  it("duplicates into a different target course and navigates there", async () => {
    const requests = stubFetch();
    render(
      <MemoryRouter initialEntries={["/courses/1/code-projects"]}>
        <Routes>
          <Route path="/courses/:courseId/code-projects" element={<CodeProjectsPage />} />
          <Route
            path="/courses/:courseId/code-projects/:projectId"
            element={<div>Project detail</div>}
          />
        </Routes>
      </MemoryRouter>,
    );
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));
    const sourceSelect = (await screen.findByLabelText(/Code project to copy/)) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceSelect.options).some((o) => o.value === "2")).toBe(true),
    );
    fireEvent.change(sourceSelect, { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("Target course"), { target: { value: "2" } });
    const targetSelect = screen.getByLabelText("LMS assignment") as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(targetSelect.options).some((o) => o.value === "21")).toBe(true),
    );
    fireEvent.change(targetSelect, { target: { value: "21" } });
    fireEvent.click(screen.getByRole("button", { name: "Duplicate project" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) => r.url === "/api/v1/courses/2/code-projects/duplicate/" && r.method === "POST",
        ),
      ).toBe(true),
    );
    const post = requests.find((r) => r.url.endsWith("/duplicate/"));
    expect(post?.body).toEqual({ source_project_id: 2, assignment_id: 21 });
    expect(await screen.findByText("Project detail")).toBeInTheDocument();
  });

  it("shows LMS change prompts and resolves each per change", async () => {
    const requests = stubFetch(undefined, DEFAULT_LANGUAGES, SYNC_PROMPTS);
    renderPage();
    expect(await screen.findByText("LMS changes to review")).toBeInTheDocument();
    // Date prompt offers accept/keep; points prompt warns + links.
    expect(screen.getByText(/Due date changed in the LMS/)).toBeInTheDocument();
    expect(screen.getByText(/Points changed in the LMS/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open project" })).toHaveAttribute(
      "href",
      "/courses/1/code-projects/2",
    );

    fireEvent.click(screen.getByRole("button", { name: "Use LMS due date" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/code-project-sync-prompts/31/resolve/" &&
            r.method === "POST" &&
            (r.body as { action?: string })?.action === "accept",
        ),
      ).toBe(true),
    );
    // Resolved prompt leaves the panel; the points warning remains.
    await waitFor(() =>
      expect(screen.queryByText(/Due date changed in the LMS/)).not.toBeInTheDocument(),
    );
    expect(screen.getByText(/Points changed in the LMS/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/code-project-sync-prompts/32/resolve/" &&
            r.method === "POST" &&
            (r.body as { action?: string })?.action === "dismiss",
        ),
      ).toBe(true),
    );
    await waitFor(() =>
      expect(screen.queryByText("LMS changes to review")).not.toBeInTheDocument(),
    );
  });

  it("duplicates a project into a new CornMark assignment on a disconnected course", async () => {
    const disconnectedCourse = { ...COURSE, has_lms: false, lms_provider: null };
    const requests = stubFetch(
      undefined,
      DEFAULT_LANGUAGES,
      [],
      [PROJECT_LIST_ITEM],
      disconnectedCourse,
      { results: [disconnectedCourse], next: null },
    );
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));

    const sourceSelect = (await screen.findByLabelText(/Code project to copy/)) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceSelect.options).some((o) => o.value === "2")).toBe(true),
    );
    fireEvent.change(sourceSelect, { target: { value: "2" } });

    const targetSelect = screen.getByLabelText("Assignment") as HTMLSelectElement;
    expect(screen.queryByLabelText("LMS assignment")).not.toBeInTheDocument();
    await waitFor(() =>
      expect(Array.from(targetSelect.options).some((o) => o.value === "6")).toBe(true),
    );
    fireEvent.change(screen.getByLabelText("Assignment name"), {
      target: { value: "Copied project" },
    });
    fireEvent.change(screen.getByLabelText("Points possible"), {
      target: { value: "25" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Duplicate project" }));

    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/assignments/local/" &&
            r.method === "POST" &&
            (r.body as { name?: string }).name === "Copied project",
        ),
      ).toBe(true),
    );
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/code-projects/duplicate/" &&
            r.method === "POST" &&
            (r.body as { assignment_id?: number }).assignment_id === 42,
        ),
      ).toBe(true),
    );
    expect(await screen.findByText("Project detail")).toBeInTheDocument();
  });
});
