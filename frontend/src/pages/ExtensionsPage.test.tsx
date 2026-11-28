import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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

const GROUPS = {
  groups: [{ id: 4, members: [{ enrollment_id: 11, name: "Ada" }] }],
  students: [{ enrollment_id: 11, name: "Ada", group_id: 4 }],
};

function stubFetch({
  role = "instructor",
  extensions = [EXTENSION],
  onPost,
}: {
  role?: string;
  extensions?: unknown[];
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
      return Promise.resolve(jsonResponse({ ...COURSE, role }));
    }
    if (url === "/api/v1/courses/1/code-project-extensions/" && method === "GET") {
      return Promise.resolve(jsonResponse(extensions));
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
    if (url === "/api/v1/courses/1/code-projects/2/groups/" && method === "GET") {
      return Promise.resolve(jsonResponse(GROUPS));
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
    expect(screen.getByText("Ada")).toBeInTheDocument();
    expect(screen.getByText(/\+2 attempts/)).toBeInTheDocument();
    expect(
      screen.getByText(
        (_content, element) =>
          element?.tagName === "TD" &&
          element.textContent === "5 / Feb 17, 2026, 4:59 PM",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Extensions" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("creates a student extension with extra attempts", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Project 1");
    fireEvent.click(screen.getByRole("button", { name: "New extension" }));
    fireEvent.change(screen.getByLabelText("Code project"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("Student"), { target: { value: "student:11" } });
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
      target_type: "student",
      target_id: 11,
      extra_attempts: 2,
      extended_due_at: null,
    });
  });

  it("creates a group extension after loading project groups", async () => {
    const requests = stubFetch({ extensions: [] });
    renderPage();
    await screen.findByText("No extensions yet");
    fireEvent.click(screen.getByRole("button", { name: "New extension" }));
    fireEvent.change(screen.getByLabelText("Code project"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("Target type"), { target: { value: "group" } });
    await waitFor(() =>
      expect(
        requests.some(
          (r) => r.url === "/api/v1/courses/1/code-projects/2/groups/" && r.method === "GET",
        ),
      ).toBe(true),
    );
    fireEvent.change(screen.getByLabelText("Project group"), { target: { value: "group:4" } });
    fireEvent.change(screen.getByLabelText("Extra attempts (optional)"), {
      target: { value: "1" },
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
      target_type: "group",
      target_id: 4,
      extra_attempts: 1,
    });
  });

  it("hides mutation controls from TAs", async () => {
    stubFetch({ role: "ta" });
    renderPage();
    expect(await screen.findByText("Ada")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New extension" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete" })).not.toBeInTheDocument();
  });
});
