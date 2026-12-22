import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ExtensionsPage } from "./ExtensionsPage";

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

const PROJECT = {
  id: 2,
  assignment_id: 5,
  assignment_name: "Project 1",
  points_possible: "10.00",
  state: "published",
  language: "python",
  open_at: "2026-01-01T00:00:00Z",
  due_at: "2026-02-10T23:59:00Z",
  attempt_limit: 3,
  revision: 4,
  active_version: { id: 9, version: 1, published_at: "2026-01-01T00:00:00Z", published_by_email: null },
  combined_total: "10.00",
  points_match: true,
  submitted_count: 1,
  enrolled_count: 2,
};

const EXTENSION = {
  id: 7,
  project_id: 2,
  project_name: "Project 1",
  project_due_at: "2026-02-10T23:59:00Z",
  project_attempt_limit: 3,
  target: { type: "student", id: 11, name: "Ada", members: [] },
  extra_attempts: 2,
  extended_due_at: "2026-02-17T23:59:00Z",
  effective_attempt_limit: 5,
  effective_due_at: "2026-02-17T23:59:00Z",
  created_by_email: "instructor@example.edu",
  created_at: "2026-01-02T00:00:00Z",
  updated_at: "2026-01-02T00:00:00Z",
};

const PDF_ASSIGNMENT = {
  id: 4,
  assignment_id: 9,
  assignment_name: "Worksheet 3",
  points_possible: "10.00",
  open_at: "2026-01-01T00:00:00Z",
  due_at: "2026-02-10T23:59:00Z",
  effective_open_at: "2026-01-01T00:00:00Z",
  effective_due_at: "2026-02-10T23:59:00Z",
  group_submissions: false,
  group_max_size: null,
  state: "published",
  revision: 1,
  published: true,
  submitted_count: 0,
  enrolled_count: 2,
};

const PDF_EXTENSION = {
  id: 21,
  pdf_assignment_id: 4,
  pdf_assignment_name: "Worksheet 3",
  pdf_assignment_due_at: "2026-02-10T23:59:00Z",
  target: { type: "student", id: 11, name: "Ada", members: [] },
  extended_due_at: "2026-02-17T23:59:00Z",
  effective_due_at: "2026-02-17T23:59:00Z",
  created_by_email: "instructor@example.edu",
  created_at: "2026-01-02T00:00:00Z",
  updated_at: "2026-01-02T00:00:00Z",
};

const QUIZ = {
  id: 6,
  assignment_id: 10,
  assignment_name: "Quiz 2",
  points_possible: "10.00",
  open_at: "2026-01-01T00:00:00Z",
  due_at: "2026-02-10T23:59:00Z",
  effective_open_at: "2026-01-01T00:00:00Z",
  effective_due_at: "2026-02-10T23:59:00Z",
  state: "published",
  revision: 1,
  submitted_count: 0,
  enrolled_count: 2,
};

const QUIZ_EXTENSION = {
  id: 31,
  quiz_id: 6,
  quiz_name: "Quiz 2",
  quiz_due_at: "2026-02-10T23:59:00Z",
  target: { type: "student", id: 11, name: "Ada", members: [] },
  extra_time_minutes: 15,
  extended_due_at: "2026-02-17T23:59:00Z",
  effective_due_at: "2026-02-17T23:59:00Z",
  created_by_email: "instructor@example.edu",
  created_at: "2026-01-02T00:00:00Z",
  updated_at: "2026-01-02T00:00:00Z",
};

const ROSTER = {
  count: 2,
  next: null,
  previous: null,
  results: [
    {
      id: "11",
      student_name: "Ada",
      provider_user_id: "p-11",
      sis_user_id: "s-11",
      login_id: "ada",
      state: "active",
      needs_review: false,
      last_synced_at: null,
    },
    {
      id: "12",
      student_name: "Ben",
      provider_user_id: "p-12",
      sis_user_id: "s-12",
      login_id: "ben",
      state: "inactive",
      needs_review: false,
      last_synced_at: null,
    },
  ],
};

function stubFetch({
  role = "instructor",
  canManageExtensions,
  extensions = [EXTENSION],
  pdfExtensions = [] as unknown[],
  quizExtensions = [] as unknown[],
  pdfAssignments = [PDF_ASSIGNMENT] as unknown[],
  quizzes = [QUIZ] as unknown[],
  onPost,
}: {
  role?: string;
  canManageExtensions?: boolean;
  extensions?: unknown[];
  pdfExtensions?: unknown[];
  quizExtensions?: unknown[];
  pdfAssignments?: unknown[];
  quizzes?: unknown[];
  onPost?: (body: unknown) => Response;
} = {}) {
  const requests: { url: string; method: string; body: unknown }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const parsed = init?.body && typeof init.body === "string" ? JSON.parse(init.body) : undefined;
    requests.push({ url, method, body: parsed });
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/courses/1/" && method === "GET") {
      return Promise.resolve(jsonResponse({
          ...COURSE,
          role,
          can_manage_extensions: canManageExtensions ?? role === "instructor",
        }));
    }
    if (url === "/api/v1/courses/1/code-project-extensions/" && method === "GET") {
      return Promise.resolve(jsonResponse(extensions));
    }
    if (url === "/api/v1/courses/1/pdf-assignment-extensions/" && method === "GET") {
      return Promise.resolve(jsonResponse(pdfExtensions));
    }
    if (url === "/api/v1/courses/1/pdf-assignment-extensions/" && method === "POST") {
      return Promise.resolve(jsonResponse(PDF_EXTENSION, 201));
    }
    if (url === "/api/v1/courses/1/quiz-extensions/" && method === "GET") {
      return Promise.resolve(jsonResponse(quizExtensions));
    }
    if (url === "/api/v1/courses/1/quiz-extensions/" && method === "POST") {
      return Promise.resolve(jsonResponse(QUIZ_EXTENSION, 201));
    }
    if (url === "/api/v1/courses/1/quiz-extensions/31/" && method === "PATCH") {
      return Promise.resolve(jsonResponse({ ...QUIZ_EXTENSION, ...parsed }));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/" && method === "GET") {
      return Promise.resolve(jsonResponse(pdfAssignments));
    }
    if (url === "/api/v1/courses/1/quizzes/" && method === "GET") {
      return Promise.resolve(jsonResponse(quizzes));
    }
    if (url === "/api/v1/courses/1/code-project-extensions/" && method === "POST") {
      return Promise.resolve(
        onPost ? onPost(parsed) : jsonResponse({ ...EXTENSION, id: 8 }, 201),
      );
    }
    if (url === "/api/v1/courses/1/code-projects/" && method === "GET") {
      return Promise.resolve(jsonResponse([PROJECT]));
    }
    if (url === "/api/v1/courses/1/roster/" && method === "GET") {
      return Promise.resolve(jsonResponse(ROSTER));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/courses/1/extensions"]}>
      <Routes>
        <Route path="/courses/:courseId/extensions" element={<ExtensionsPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ExtensionsPage", () => {
  it("lists extensions with target, grant, and effective values", async () => {
    stubFetch();
    renderPage();
    expect(await screen.findByText("Project 1")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Extensions", level: 1 })).toBeInTheDocument();
    expect(screen.getByText("Ada")).toBeInTheDocument();
    expect(screen.getByText(/\+2 attempts/)).toBeInTheDocument();
    expect(
      screen.getByText(
        (_content, element) =>
          element?.tagName === "TD" &&
          element.textContent === "5 / Feb 17, 2026, 4:59 PM",
      ),
    ).toBeInTheDocument();
  });

  it("creates a learner extension with extra attempts", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "New project extension" }));
    expect(screen.getByRole("dialog", { name: "New project extension" })).toHaveAttribute(
      "aria-modal",
      "true",
    );
    fireEvent.change(screen.getByLabelText("Code project"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("Student"), { target: { value: "11" } });
    fireEvent.change(screen.getByLabelText("Extra attempts (optional)"), {
      target: { value: "2" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create extension" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) => r.url === "/api/v1/courses/1/code-project-extensions/" && r.method === "POST",
        ),
      ).toBe(true),
    );
    const post = requests.find((r) => r.method === "POST");
    expect(post?.body).toMatchObject({
      project_id: 2,
      target_type: "learner",
      target_id: 11,
      extra_attempts: 2,
      extended_due_at: null,
    });
    // The form resolves student-vs-group scope server-side; it must not
    // fetch project groups or offer a target-type picker.
    expect(
      requests.some((r) => r.url.includes("/code-projects/2/groups/")),
    ).toBe(false);
    expect(screen.queryByLabelText("Target type")).not.toBeInTheDocument();
  });

  it("closes a new-extension dialog with Escape and restores opener focus", async () => {
    stubFetch();
    renderPage();
    await screen.findByText("Project 1");
    const opener = screen.getByRole("button", { name: "New project extension" });
    opener.focus();
    fireEvent.click(opener);
    expect(screen.getByRole("dialog", { name: "New project extension" })).toBeInTheDocument();
    expect(screen.getByLabelText("Code project")).toHaveFocus();

    fireEvent.keyDown(document.activeElement as Element, { key: "Escape" });
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "New project extension" })).not.toBeInTheDocument(),
    );
    expect(opener).toHaveFocus();
  });

  it("hides mutation controls from TAs", async () => {
    stubFetch({ role: "ta" });
    renderPage();
    expect(await screen.findByText("Ada")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New project extension" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New assignment extension" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New quiz extension" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete" })).not.toBeInTheDocument();
  });

  it("shows mutation controls to a TA when the course delegates extension management", async () => {
    stubFetch({ role: "ta", canManageExtensions: true });
    renderPage();
    expect(await screen.findByText("Ada")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New project extension" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New assignment extension" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New quiz extension" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Edit" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete" })).toBeInTheDocument();
  });

  it("lists and creates PDF-assignment extensions", async () => {
    const requests = stubFetch({ pdfExtensions: [PDF_EXTENSION] });
    renderPage();
    expect(await screen.findByText("Worksheet 3")).toBeInTheDocument();
    expect(screen.getByText("Assignments")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "New assignment extension" }));
    expect(screen.getByRole("dialog", { name: "New assignment extension" })).toHaveAttribute(
      "aria-modal",
      "true",
    );
    fireEvent.change(screen.getByLabelText("Assignment"), { target: { value: "4" } });
    fireEvent.change(screen.getByLabelText("Student"), { target: { value: "11" } });
    fireEvent.change(screen.getByLabelText("Extended due date/time"), {
      target: { value: "2026-02-17T10:00" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create extension" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/pdf-assignment-extensions/" && r.method === "POST",
        ),
      ).toBe(true),
    );
    const post = requests.find((r) => r.method === "POST");
    expect(post?.body).toMatchObject({
      pdf_assignment_id: 4,
      target_type: "learner",
      target_id: 11,
      extended_due_at: "2026-02-17T17:00:00.000Z",
    });
  });

  it("lists and creates quiz extensions", async () => {
    const requests = stubFetch({ quizExtensions: [QUIZ_EXTENSION] });
    renderPage();
    expect(await screen.findByText("Quiz 2")).toBeInTheDocument();
    expect(screen.getByText("Quizzes")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "New quiz extension" }));
    expect(screen.getByRole("dialog", { name: "New quiz extension" })).toHaveAttribute(
      "aria-modal",
      "true",
    );
    fireEvent.change(screen.getByLabelText("Quiz"), { target: { value: "6" } });
    fireEvent.change(screen.getByLabelText("Student"), { target: { value: "11" } });
    fireEvent.change(screen.getByLabelText(/Extended due date\/time/), {
      target: { value: "2026-02-17T10:00" },
    });
    fireEvent.change(screen.getByLabelText(/Extra time in minutes/), {
      target: { value: "20" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create extension" }));
    await waitFor(() =>
      expect(
        requests.some((r) => r.url === "/api/v1/courses/1/quiz-extensions/" && r.method === "POST"),
      ).toBe(true),
    );
    const post = requests.find((r) => r.method === "POST");
    expect(post?.body).toMatchObject({
      quiz_id: 6,
      target_type: "learner",
      target_id: 11,
      extra_time_minutes: 20,
      extended_due_at: "2026-02-17T17:00:00.000Z",
    });
  });

  it("edits a quiz extension's total extra time and clears its due date", async () => {
    const requests = stubFetch({ quizExtensions: [QUIZ_EXTENSION] });
    renderPage();
    const grantCell = await screen.findByText(/15 min extra time/);
    const row = grantCell.closest("tr");
    expect(row).not.toBeNull();

    fireEvent.click(within(row as HTMLTableRowElement).getByRole("button", { name: "Edit" }));
    const extraInput = screen.getByLabelText("Extra time in minutes");
    const dueInput = screen.getByLabelText(/Extended due date/);
    const instruction = "Provide extra time, an extended due date, or both.";
    expect(extraInput).toHaveAccessibleDescription(instruction);
    expect(dueInput).toHaveAccessibleDescription(instruction);
    expect(extraInput).toHaveValue(15);
    fireEvent.change(extraInput, { target: { value: "30" } });
    fireEvent.change(dueInput, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(
        requests.some(
          (r) => r.url === "/api/v1/courses/1/quiz-extensions/31/" && r.method === "PATCH",
        ),
      ).toBe(true),
    );
    const patch = requests.find((r) => r.method === "PATCH");
    expect(patch?.body).toEqual({
      extra_time_minutes: 30,
      extended_due_at: null,
    });
  });

  it("creates a quiz extension with extra time and no extended due date", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Project 1");

    fireEvent.click(screen.getByRole("button", { name: "New quiz extension" }));
    fireEvent.change(screen.getByLabelText("Quiz"), { target: { value: "6" } });
    fireEvent.change(screen.getByLabelText("Student"), { target: { value: "11" } });
    fireEvent.change(screen.getByLabelText(/Extra time in minutes/), {
      target: { value: "15" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create extension" }));

    await waitFor(() =>
      expect(
        requests.some((r) => r.url === "/api/v1/courses/1/quiz-extensions/" && r.method === "POST"),
      ).toBe(true),
    );
    const post = requests.find((r) => r.method === "POST");
    expect(post?.body).toMatchObject({
      quiz_id: 6,
      target_type: "learner",
      target_id: 11,
      extra_time_minutes: 15,
      extended_due_at: null,
    });
  });

  it("describes the quiz grant choice and validates a blank grant on submit", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Project 1");

    fireEvent.click(screen.getByRole("button", { name: "New quiz extension" }));
    const instruction = "Provide extra time, an extended due date, or both.";
    expect(screen.getByLabelText(/Extra time in minutes/)).toHaveAccessibleDescription(instruction);
    expect(screen.getByLabelText(/Extended due date\/time/)).toHaveAccessibleDescription(instruction);

    fireEvent.change(screen.getByLabelText("Quiz"), { target: { value: "6" } });
    fireEvent.change(screen.getByLabelText("Student"), { target: { value: "11" } });
    const submit = screen.getByRole("button", { name: "Create extension" });
    expect(submit).toBeEnabled();
    fireEvent.click(submit);

    await waitFor(() =>
      expect(
        screen.getAllByRole("alert").some((element) => element.textContent === instruction),
      ).toBe(true),
    );
    expect(
      requests.some((r) => r.url === "/api/v1/courses/1/quiz-extensions/" && r.method === "POST"),
    ).toBe(false);
  });
});
