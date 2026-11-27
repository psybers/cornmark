import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "../App";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const COURSE = {
  id: "c1",
  name: "Bio 101",
  role: "instructor",
  has_lms: true,
  lms_connection: null,
  last_sync_at: null,
  last_sync_error: "",
  sync_stale: false,
};

const JOB = {
  id: "j1",
  kind: "lms.course_metadata",
  status: "pending",
  total_items: 1,
  completed_items: 0,
  error: "",
  created_at: "2026-01-01T00:00:00Z",
  started_at: null,
  finished_at: null,
};

function stubApi(overrides: Record<string, unknown> = {}) {
  const routes: Record<string, unknown> = {
    "/api/v1/auth/me/": {
      id: 1,
      email: "instructor@example.edu",
      first_name: "Ada",
      last_name: "Instructor",
    },
    "/api/v1/courses/": { count: 1, next: null, previous: null, results: [COURSE] },
    "/api/v1/lms/connections/": { count: 0, next: null, previous: null, results: [] },
    "/api/v1/courses/c1/jobs/": { count: 0, next: null, previous: null, results: [] },
    "/api/v1/courses/c1/assignments/": {
      count: 1,
      next: null,
      previous: null,
      results: [
        {
          id: "a1",
          name: "Quiz 1",
          points_possible: "10.00",
          published: true,
          external_assignment_id: "ext-1",
          has_template: true,
          has_batches: true,
          has_confirmed_matches: true,
          has_grades: true,
          has_code_project: false,
        },
      ],
    },
    "/api/v1/courses/c1/": { ...COURSE },
    ...overrides,
  };
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    const key = Object.keys(routes).find((k) => url === k || url.startsWith(`${k}?`) || url.startsWith(`${k}/`));
    const body = key ? routes[key] : { detail: "not found", code: "not_found", request_id: "t" };
    const isError = typeof body === "object" && body !== null && "code" in body && body.code === "unauthenticated";
    return Promise.resolve(jsonResponse(body, isError ? 401 : 200));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderApp(path = "/") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  stubApi();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("CoursesPage", () => {
  it("renders cached courses with sync state on load", async () => {
    renderApp("/");
    expect(await screen.findByRole("link", { name: "Bio 101" })).toBeInTheDocument();
    expect(screen.getByText("Never synced")).toBeInTheDocument();
  });

  it("shows empty state when no courses", async () => {
    stubApi({ "/api/v1/courses/": { count: 0, next: null, previous: null, results: [] } });
    renderApp("/");
    expect(await screen.findByText("No courses yet")).toBeInTheDocument();
  });

  it("explicit sync posts a job; active job disables repeat sync", async () => {
    const user = userEvent.setup();
    const fetchMock = stubApi({
      "/api/v1/courses/c1/jobs/": { count: 0, next: null, previous: null, results: [] },
    });
    renderApp("/");
    const button = await screen.findByRole("button", { name: /sync assignments/i });
    await user.click(button);
    await waitFor(() =>
      expect(
        (fetchMock.mock.calls as unknown as [string, RequestInit?][]).some(
          ([url, init]) =>
            url === "/api/v1/courses/c1/jobs/" && init?.method === "POST",
        ),
      ).toBe(true),
    );
  });

  it("does not create a duplicate job while one is active", async () => {
    const fetchMock = stubApi({
      "/api/v1/courses/c1/jobs/": {
        count: 1,
        next: null,
        previous: null,
        results: [{ ...JOB, status: "running", total_items: 4, completed_items: 2 }],
      },
    });
    renderApp("/");
    const button = await screen.findByRole("button", { name: /syncing/i });
    expect(button).toBeDisabled();
    const posts = (fetchMock.mock.calls as unknown as [string, RequestInit?][]).filter(
      ([url, init]) => url.includes("/jobs/") && init?.method === "POST",
    );
    expect(posts.length).toBe(0);
  });

  it("flags stale cached data", async () => {
    stubApi({
      "/api/v1/courses/": {
        count: 1,
        next: null,
        previous: null,
        results: [
          {
            ...COURSE,
            last_sync_at: "2020-01-01T00:00:00Z",
            sync_stale: true,
          },
        ],
      },
    });
    renderApp("/");
    expect(await screen.findByText(/Stale — last synced/)).toBeInTheDocument();
  });

  it("groups courses under their LMS connection", async () => {
    stubApi({
      "/api/v1/lms/connections/": {
        count: 2,
        next: null,
        previous: null,
        results: [
          {
            id: "1",
            provider: "canvas",
            base_url: "https://canvas.example.edu",
            status: "active",
            last_synced_at: null,
            created_at: "2026-01-01T00:00:00Z",
          },
          {
            id: "2",
            provider: "fake",
            base_url: "fake://offline",
            status: "active",
            last_synced_at: null,
            created_at: "2026-01-01T00:00:00Z",
          },
        ],
      },
      "/api/v1/courses/": {
        count: 3,
        next: null,
        previous: null,
        results: [
          { ...COURSE, id: "c1", name: "Canvas Course", lms_connection: "1" },
          { ...COURSE, id: "c2", name: "Fake Course", lms_connection: "2" },
          {
            ...COURSE,
            id: "c3",
            name: "Manual Course",
            has_lms: false,
            lms_connection: null,
          },
        ],
      },
      "/api/v1/courses/c2/jobs/": { count: 0, next: null, previous: null, results: [] },
      "/api/v1/courses/c3/jobs/": { count: 0, next: null, previous: null, results: [] },
    });
    renderApp("/");
    const canvasSection = await screen.findByRole("region", {
      name: /lms connection canvas/i,
    });
    expect(
      within(canvasSection).getByRole("link", { name: "Canvas Course" }),
    ).toBeInTheDocument();
    expect(
      within(canvasSection).queryByRole("link", { name: "Fake Course" }),
    ).not.toBeInTheDocument();

    const fakeSection = screen.getByRole("region", { name: /lms connection fake/i });
    expect(
      within(fakeSection).getByRole("link", { name: "Fake Course" }),
    ).toBeInTheDocument();

    const unlinkedSection = screen.getByRole("region", {
      name: /not linked to an lms/i,
    });
    expect(
      within(unlinkedSection).getByRole("link", { name: "Manual Course" }),
    ).toBeInTheDocument();
  });

  it("shows progress for an active sync job", async () => {
    stubApi({
      "/api/v1/courses/c1/jobs/": {
        count: 1,
        next: null,
        previous: null,
        results: [{ ...JOB, status: "running", total_items: 4, completed_items: 2 }],
      },
    });
    renderApp("/");
    expect(await screen.findByText(/Syncing… 2\/4/)).toBeInTheDocument();
  });
});

describe("CourseDetailPage", () => {
  it("renders the cached assignment table", async () => {
    renderApp("/courses/c1");
    expect(await screen.findByRole("cell", { name: "Quiz 1" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "10.00" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "Published" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Bio 101" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "← Courses" })).toHaveAttribute("href", "/");
    const courseNav = screen.getByRole("navigation", { name: "Course sections" });
    expect(within(courseNav).getAllByRole("link").map((link) => link.textContent)).toEqual([
      "Assignments",
      "Code projects",
      "Roster",
    ]);
    expect(screen.getByRole("link", { name: "Assignments" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: "Roster" })).toHaveAttribute(
      "href",
      "/courses/c1/roster",
    );
    expect(screen.getByRole("link", { name: "Code projects" })).toHaveAttribute(
      "href",
      "/courses/c1/code-projects",
    );
  });

  it("hides assignments already mapped to a code project", async () => {
    stubApi({
      "/api/v1/courses/c1/assignments/": {
        count: 2,
        next: null,
        previous: null,
        results: [
          {
            id: "11",
            name: "Quiz 1",
            points_possible: "10.00",
            published: true,
            external_assignment_id: "ext-1",
            has_template: true,
            has_batches: true,
            has_confirmed_matches: true,
            has_grades: true,
            has_code_project: false,
          },
          {
            id: "12",
            name: "Build a parser",
            points_possible: "20.00",
            published: true,
            external_assignment_id: "ext-2",
            has_template: false,
            has_batches: false,
            has_confirmed_matches: false,
            has_grades: false,
            has_code_project: true,
          },
        ],
      },
    });
    renderApp("/courses/c1");

    expect(await screen.findByRole("cell", { name: "Quiz 1" })).toBeInTheDocument();
    expect(screen.queryByRole("cell", { name: "Build a parser" })).not.toBeInTheDocument();
  });

  it("disables phase links until the previous phase has data", async () => {
    stubApi({
      "/api/v1/courses/c1/assignments/": {
        count: 1,
        next: null,
        previous: null,
        results: [
          {
            id: "a1",
            name: "Quiz 1",
            points_possible: "10.00",
            published: true,
            external_assignment_id: "ext-1",
            has_template: false,
            has_batches: false,
            has_confirmed_matches: false,
            has_grades: false,
            has_code_project: false,
          },
        ],
      },
    });
    renderApp("/courses/c1");
    await screen.findByRole("cell", { name: "Quiz 1" });
    // Outline and Template stay reachable; later phases are disabled.
    expect(
      screen.getByRole("link", { name: "Outline" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Template" }),
    ).toBeInTheDocument();
    for (const label of ["Batches", "Matches", "Grading", "Review"]) {
      expect(
        screen.queryByRole("link", { name: label }),
      ).not.toBeInTheDocument();
      expect(screen.getByText(label)).toHaveAttribute("aria-disabled", "true");
    }
  });
});
