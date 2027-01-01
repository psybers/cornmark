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

const CONNECTION = {
  id: "1",
  provider: "fake",
  base_url: "fake://offline",
  status: "active",
  last_synced_at: null,
  created_at: "2026-01-01T00:00:00Z",
};

const JOB = {
  id: "j1",
  kind: "lms.connection_metadata",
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
    "/api/v1/courses/c1/exam-attention/": [],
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
          grading_complete: true,
          has_code_project: false,
        },
      ],
    },
    "/api/v1/courses/c1/": { ...COURSE },
    "/api/v1/courses/c1/roster/": { count: 0, next: null, previous: null, results: [] },
    "/api/v1/courses/c1/roster/staff/": { count: 0, next: null, previous: null, results: [] },
    "/api/v1/courses/c1/code-projects/": [],
    "/api/v1/courses/c1/pdf-assignments/": [],
    "/api/v1/courses/c1/quizzes/": [],
    "/api/v1/courses/c1/code-project-sync-prompts/": [],
    "/api/v1/courses/c1/registrations/": {
      count: 0,
      next: null,
      previous: null,
      results: [],
    },
    ...overrides,
  };
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    const key = Object.keys(routes)
      .sort((a, b) => b.length - a.length)
      .find((k) => url === k || url.startsWith(`${k}?`) || url.startsWith(`${k}/`));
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
  it("renders course cards without assignment sync controls", async () => {
    renderApp("/");
    expect(await screen.findByRole("link", { name: "Bio 101" })).toBeInTheDocument();
    expect(screen.getByText("instructor")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /sync assignments/i }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText("Never synced")).not.toBeInTheDocument();
  });

  it("shows a Canvas-changes badge on courses with pending sync prompts", async () => {
    stubApi({
      "/api/v1/courses/": {
        count: 2,
        next: null,
        previous: null,
        results: [
          { ...COURSE, pending_sync_prompt_count: 2 },
          {
            ...COURSE,
            id: "c2",
            name: "Chemistry 202",
            pending_sync_prompt_count: 1,
          },
        ],
      },
    });
    renderApp("/");

    const badge = await screen.findByRole("link", {
      name: "2 LMS changes to review",
    });
    expect(badge).toHaveAttribute("href", "/courses/c1");
    expect(
      screen.getByRole("link", { name: "1 LMS change to review" }),
    ).toHaveAttribute("href", "/courses/c2");
  });

  it("polls for updates while idle so badges stay fresh", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fetchMock = stubApi();
    renderApp("/");
    await screen.findByRole("link", { name: "Bio 101" });
    const courseCalls = () =>
      (fetchMock.mock.calls as unknown as [string][]).filter(
        ([url]) => url === "/api/v1/courses/",
      ).length;
    const before = courseCalls();
    await vi.advanceTimersByTimeAsync(31_000);
    await waitFor(() => expect(courseCalls()).toBeGreaterThan(before));
  });

  it("polls quickly while a course sync is in progress", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fetchMock = stubApi({
      "/api/v1/courses/": {
        count: 1,
        next: null,
        previous: null,
        results: [{ ...COURSE, sync_in_progress: true }],
      },
    });
    renderApp("/");
    await screen.findByRole("link", { name: "Bio 101" });
    const courseCalls = () =>
      (fetchMock.mock.calls as unknown as [string][]).filter(
        ([url]) => url === "/api/v1/courses/",
      ).length;
    const before = courseCalls();
    await vi.advanceTimersByTimeAsync(3_100);
    await waitFor(() => expect(courseCalls()).toBeGreaterThan(before));
  });

  it("shows empty state when no courses", async () => {
    stubApi({ "/api/v1/courses/": { count: 0, next: null, previous: null, results: [] } });
    renderApp("/");
    expect(await screen.findByText("No courses yet")).toBeInTheDocument();
  });

  it("creates a disconnected course and navigates to it", async () => {
    const user = userEvent.setup();
    const created = {
      ...COURSE,
      id: "c9",
      name: "Study Hall",
      has_lms: false,
      lms_provider: "",
    };
    const posts: { url: string; body: unknown }[] = [];
    const base = stubApi({
      "/api/v1/courses/": { count: 0, next: null, previous: null, results: [] },
    });
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url === "/api/v1/courses/" && init?.method === "POST") {
          posts.push({ url, body: init.body ? JSON.parse(String(init.body)) : null });
          return Promise.resolve(jsonResponse(created, 201));
        }
        return (
          base as unknown as (
            input: RequestInfo | URL,
            init?: RequestInit,
          ) => Promise<Response>
        )(input, init);
      }),
    );
    renderApp("/");

    await user.click(await screen.findByRole("button", { name: "New course" }));
    await user.type(screen.getByLabelText("Name"), "Study Hall");
    await user.click(screen.getByRole("button", { name: "Create course" }));

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body).toMatchObject({ name: "Study Hall" });
    await waitFor(() =>
      expect(
        (base.mock.calls as unknown as [string][]).some(([url]) =>
          url.startsWith("/api/v1/courses/c9/"),
        ),
      ).toBe(true),
    );
  });

  it("explicit connection sync posts a job", async () => {
    const user = userEvent.setup();
    const fetchMock = stubApi({
      "/api/v1/lms/connections/": {
        count: 1,
        next: null,
        previous: null,
        results: [CONNECTION],
      },
      "/api/v1/courses/": {
        count: 1,
        next: null,
        previous: null,
        results: [{ ...COURSE, lms_connection: "1" }],
      },
      "/api/v1/lms/connections/1/jobs/": {
        count: 0,
        next: null,
        previous: null,
        results: [],
      },
    });
    renderApp("/");
    const button = await screen.findByRole("button", { name: /sync courses/i });
    await user.click(button);
    await waitFor(() =>
      expect(
        (fetchMock.mock.calls as unknown as [string, RequestInit?][]).some(
          ([url, init]) =>
            url === "/api/v1/lms/connections/1/sync/" && init?.method === "POST",
        ),
      ).toBe(true),
    );
  });

  it("does not create a duplicate connection job while one is active", async () => {
    const fetchMock = stubApi({
      "/api/v1/lms/connections/": {
        count: 1,
        next: null,
        previous: null,
        results: [CONNECTION],
      },
      "/api/v1/courses/": {
        count: 1,
        next: null,
        previous: null,
        results: [{ ...COURSE, lms_connection: "1" }],
      },
      "/api/v1/lms/connections/1/jobs/": {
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
      ([url, init]) => url.includes("/sync/") && init?.method === "POST",
    );
    expect(posts.length).toBe(0);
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
      "/api/v1/lms/connections/1/jobs/": { count: 0, next: null, previous: null, results: [] },
      "/api/v1/lms/connections/2/jobs/": { count: 0, next: null, previous: null, results: [] },
    });
    renderApp("/");
    const lmsSection = await screen.findByRole("region", {
      name: /lms connection canvas/i,
    });
    expect(
      within(lmsSection).getByRole("link", { name: "Canvas Course" }),
    ).toBeInTheDocument();
    expect(
      within(lmsSection).queryByRole("link", { name: "Fake Course" }),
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

  it("groups courses on hidden connections as linked, not unlinked", async () => {
    // LTI deployment connections are excluded from /lms/connections/ (ADR
    // 0096) and a course may sit on another instructor's connection —
    // both have an lms_connection matching no listed connection and must
    // not land in the "Not linked to an LMS" bucket.
    stubApi({
      "/api/v1/lms/connections/": { count: 0, next: null, previous: null, results: [] },
      "/api/v1/courses/": {
        count: 3,
        next: null,
        previous: null,
        results: [
          {
            ...COURSE,
            id: "c1",
            name: "LTI Course",
            lms_connection: "9",
            lms_provider: "lti",
          },
          {
            ...COURSE,
            id: "c2",
            name: "Shared Canvas Course",
            lms_connection: "8",
            lms_provider: "canvas",
          },
          {
            ...COURSE,
            id: "c3",
            name: "Manual Course",
            has_lms: false,
            lms_connection: null,
            lms_provider: null,
          },
        ],
      },
    });
    renderApp("/");
    const ltiSection = await screen.findByRole("region", {
      name: /linked via lti/i,
    });
    expect(
      within(ltiSection).getByRole("link", { name: "LTI Course" }),
    ).toBeInTheDocument();
    const sharedSection = screen.getByRole("region", {
      name: /linked to a shared connection/i,
    });
    expect(
      within(sharedSection).getByRole("link", { name: "Shared Canvas Course" }),
    ).toBeInTheDocument();
    const unlinkedSection = screen.getByRole("region", {
      name: /not linked to an lms/i,
    });
    expect(
      within(unlinkedSection).getByRole("link", { name: "Manual Course" }),
    ).toBeInTheDocument();
    expect(
      within(unlinkedSection).queryByRole("link", { name: "LTI Course" }),
    ).not.toBeInTheDocument();
    expect(screen.getByText(/1 course not linked to an LMS/)).toBeInTheDocument();
  });

  it("shows progress for an active connection sync job", async () => {
    stubApi({
      "/api/v1/lms/connections/": {
        count: 1,
        next: null,
        previous: null,
        results: [CONNECTION],
      },
      "/api/v1/courses/": {
        count: 1,
        next: null,
        previous: null,
        results: [{ ...COURSE, lms_connection: "1" }],
      },
      "/api/v1/lms/connections/1/jobs/": {
        count: 1,
        next: null,
        previous: null,
        results: [{ ...JOB, status: "running", total_items: 4, completed_items: 2 }],
      },
    });
    renderApp("/");
    expect(await screen.findByText(/Syncing… 2\/4/)).toBeInTheDocument();
  });

  it("shows the last connection sync time", async () => {
    stubApi({
      "/api/v1/lms/connections/": {
        count: 1,
        next: null,
        previous: null,
        results: [{ ...CONNECTION, last_synced_at: "2026-01-02T00:00:00Z" }],
      },
      "/api/v1/courses/": {
        count: 1,
        next: null,
        previous: null,
        results: [{ ...COURSE, lms_connection: "1" }],
      },
      "/api/v1/lms/connections/1/jobs/": { count: 0, next: null, previous: null, results: [] },
    });
    renderApp("/");
    expect(await screen.findByText(/Synced /)).toBeInTheDocument();
  });
});

describe("CourseExamsPage", () => {
  it("renders the cached assignment table", async () => {
    renderApp("/courses/c1/exams");
    expect(await screen.findByRole("cell", { name: "Quiz 1 Open" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "10.00 pts" })).toBeInTheDocument();
    expect(screen.getByText("Open")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Exams", level: 1 })).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.queryByRole("heading", { name: "Bio 101" })).not.toBeInTheDocument();
    const courseNav = screen.getByRole("navigation", { name: "Course sections" });
    expect(within(courseNav).getAllByRole("link").map((link) => link.textContent)).toEqual([
      "Overview",
      "Roster",
      "Exams",
      "Assignments",
      "Quizzes",
      "Code projects",
      "Extensions",
      "Settings",
    ]);
    expect(screen.getByRole("link", { name: "Exams" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: "Overview" })).toHaveAttribute(
      "href",
      "/courses/c1",
    );
    expect(screen.getByRole("link", { name: "Roster" })).toHaveAttribute(
      "href",
      "/courses/c1/roster",
    );
    expect(screen.getByRole("link", { name: "Code projects" })).toHaveAttribute(
      "href",
      "/courses/c1/code-projects",
    );
    expect(screen.getByRole("link", { name: "Extensions" })).toHaveAttribute(
      "href",
      "/courses/c1/extensions",
    );
    expect(
      screen.queryByRole("button", { name: /sync/i }),
    ).not.toBeInTheDocument();
  });

  it("lists only exam-mapped assignments", async () => {
    stubApi({
      "/api/v1/courses/c1/assignments/": {
        count: 5,
        next: null,
        previous: null,
        results: [
          {
            id: "11",
            name: "Midterm Exam",
            points_possible: "50.00",
            published: true,
            external_assignment_id: "ext-1",
            has_template: true,
            has_batches: true,
            has_confirmed_matches: true,
            has_outline: true,
            has_grades: false,
            has_code_project: false,
          },
          {
            id: "12",
            name: "Canvas outline exam",
            points_possible: "40.00",
            published: true,
            external_assignment_id: "ext-2",
            has_template: false,
            has_batches: false,
            has_confirmed_matches: false,
            has_outline: true,
            has_grades: false,
            has_code_project: false,
          },
          {
            id: "13",
            name: "Canvas graded quiz",
            points_possible: "10.00",
            published: true,
            external_assignment_id: "ext-3",
            has_template: false,
            has_batches: false,
            has_confirmed_matches: false,
            has_outline: false,
            has_grades: true,
            grading_complete: true,
            has_code_project: false,
          },
          {
            id: "14",
            name: "Build a parser",
            points_possible: "20.00",
            published: true,
            external_assignment_id: "ext-4",
            has_template: false,
            has_batches: false,
            has_confirmed_matches: false,
            has_outline: false,
            has_grades: false,
            has_code_project: true,
          },
          {
            id: "15",
            name: "Weekly quiz",
            points_possible: "10.00",
            published: true,
            external_assignment_id: "ext-5",
            has_template: false,
            has_batches: false,
            has_confirmed_matches: false,
            has_outline: false,
            has_grades: false,
            has_code_project: false,
          },
        ],
      },
    });
    renderApp("/courses/c1/exams");

    expect(await screen.findByRole("cell", { name: "Midterm Exam Open" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "Canvas outline exam Open" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "Canvas graded quiz Open" })).toBeInTheDocument();
    expect(screen.queryByRole("cell", { name: "Build a parser" })).not.toBeInTheDocument();
    expect(screen.queryByRole("cell", { name: "Weekly quiz" })).not.toBeInTheDocument();
  });

  it("disables phase links until scan, match, and grade data exists", async () => {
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
            has_template: true,
            has_batches: false,
            has_confirmed_matches: false,
            has_grades: false,
            has_code_project: false,
          },
        ],
      },
    });
    renderApp("/courses/c1/exams");
    await screen.findByRole("cell", { name: "Quiz 1 Open" });
    // Outline, Template, and Batches stay reachable once the template
    // exists; later phases are disabled.
    expect(
      screen.getByRole("link", { name: "Outline (current step)" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Template (completed)" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Batches (current step)" }),
    ).toBeInTheDocument();
    for (const label of ["Matches", "Grading", "Review"]) {
      expect(
        screen.queryByRole("link", { name: label }),
      ).not.toBeInTheDocument();
      expect(screen.getByText(label)).toHaveAttribute("aria-disabled", "true");
      expect(screen.getByText(label)).not.toHaveAttribute("title");
    }
    // The blocker phase's remediation is persistent visible text in the
    // page, not a tooltip; transitively locked phases carry their reason in
    // visually-hidden text instead of repeating visible noise.
    expect(
      screen.getByText("Upload and split a scan batch"),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("Confirm at least one packet match"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByText("Save at least one grade"),
    ).not.toBeInTheDocument();
    expect(
      screen.getAllByText("(locked: complete the earlier phases first)"),
    ).toHaveLength(2);
  });

  it("shows New exam guidance when no exams are mapped", async () => {
    stubApi({
      "/api/v1/courses/c1/assignments/": {
        count: 1,
        next: null,
        previous: null,
        results: [
          {
            id: "13",
            name: "Weekly quiz",
            points_possible: "10.00",
            published: true,
            external_assignment_id: "ext-3",
            has_template: false,
            has_batches: false,
            has_confirmed_matches: false,
            has_outline: false,
            has_grades: false,
            has_code_project: false,
          },
        ],
      },
    });
    renderApp("/courses/c1/exams");

    expect(await screen.findByText("No exams yet")).toBeInTheDocument();
    expect(
      screen.getByText("Use New exam to map coursework to CornMark exam grading."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New exam" })).toBeInTheDocument();
  });

  it("opens the New exam form with only unmapped coursework", async () => {
    const user = userEvent.setup();
    stubApi({
      "/api/v1/courses/c1/assignments/": {
        count: 5,
        next: null,
        previous: null,
        results: [
          {
            id: "11",
            name: "Midterm Exam",
            points_possible: "50.00",
            published: true,
            external_assignment_id: "ext-1",
            has_template: true,
            has_batches: false,
            has_confirmed_matches: false,
            has_outline: true,
            has_grades: false,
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
            has_outline: false,
            has_grades: false,
            has_code_project: true,
          },
          {
            id: "13",
            name: "Final Exam",
            points_possible: "100.00",
            published: true,
            external_assignment_id: "ext-3",
            has_template: false,
            has_batches: false,
            has_confirmed_matches: false,
            has_outline: false,
            has_grades: false,
            has_code_project: false,
          },
          {
            id: "14",
            name: "Canvas outline exam",
            points_possible: "40.00",
            published: true,
            external_assignment_id: "ext-4",
            has_template: false,
            has_batches: false,
            has_confirmed_matches: false,
            has_outline: true,
            has_grades: false,
            has_code_project: false,
          },
          {
            id: "15",
            name: "Canvas graded quiz",
            points_possible: "10.00",
            published: true,
            external_assignment_id: "ext-5",
            has_template: false,
            has_batches: false,
            has_confirmed_matches: false,
            has_outline: false,
            has_grades: true,
            grading_complete: true,
            has_code_project: false,
          },
        ],
      },
    });
    renderApp("/courses/c1/exams");

    await user.click(await screen.findByRole("button", { name: "New exam" }));
    const select = screen.getByLabelText("Coursework") as HTMLSelectElement;
    expect(Array.from(select.options).map((option) => option.value)).toEqual([
      "",
      "13",
    ]);
    expect(screen.getByRole("button", { name: "Continue to template" })).toBeDisabled();
  });

  it("continues from New exam to the selected assignment's template page", async () => {
    const user = userEvent.setup();
    const fetchMock = stubApi({
      "/api/v1/courses/c1/assignments/": {
        count: 2,
        next: null,
        previous: null,
        results: [
          {
            id: "11",
            name: "Midterm Exam",
            points_possible: "50.00",
            published: true,
            external_assignment_id: "ext-1",
            has_template: true,
            has_batches: false,
            has_confirmed_matches: false,
            has_grades: false,
            has_code_project: false,
          },
          {
            id: "13",
            name: "Final Exam",
            points_possible: "100.00",
            published: true,
            external_assignment_id: "ext-3",
            has_template: false,
            has_batches: false,
            has_confirmed_matches: false,
            has_grades: false,
            has_code_project: false,
          },
        ],
      },
    });
    renderApp("/courses/c1/exams");

    await user.click(await screen.findByRole("button", { name: "New exam" }));
    await user.selectOptions(screen.getByLabelText("Coursework"), "13");
    await user.click(screen.getByRole("button", { name: "Continue to template" }));

    await waitFor(() =>
      expect(
        (fetchMock.mock.calls as unknown as [string, RequestInit?][]).some(
          ([url]) => url === "/api/v1/courses/c1/assignments/13/exam-template/",
        ),
      ).toBe(true),
    );
  });

  it("shows the New exam action to a TA and keeps package import available", async () => {
    const taCourse = { ...COURSE, role: "ta" };
    stubApi({
      "/api/v1/courses/c1/": taCourse,
      "/api/v1/courses/": { count: 1, next: null, previous: null, results: [taCourse] },
    });
    renderApp("/courses/c1/exams");

    expect(await screen.findByRole("cell", { name: "Quiz 1 Open" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New exam" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));
    expect(screen.getByText("Import from a CornMark package file instead")).toBeInTheDocument();
  });
});

describe("CourseOverviewPage", () => {
  it("shows roster/join stats, mapping badges, and coursework workflows", async () => {
    stubApi({
      "/api/v1/courses/c1/": {
        ...COURSE,
        description: "Course overview description",
      },
      "/api/v1/courses/c1/assignments/": {
        count: 6,
        next: null,
        previous: null,
        results: [
          {
            id: "11",
            name: "Midterm",
            points_possible: "50.00",
            published: true,
            external_assignment_id: "ext-11",
            has_template: true,
            has_batches: true,
            has_confirmed_matches: false,
            has_grades: false,
            has_submissions: false,
            has_code_project: false,
          },
          {
            id: "12",
            name: "Build a parser",
            points_possible: "20.00",
            published: true,
            external_assignment_id: "ext-12",
            has_template: false,
            has_batches: false,
            has_confirmed_matches: false,
            has_grades: false,
            has_submissions: false,
            has_code_project: true,
          },
          {
            id: "13",
            name: "Quiz 1",
            points_possible: "10.00",
            published: false,
            external_assignment_id: "ext-13",
            has_template: false,
            has_batches: false,
            has_confirmed_matches: false,
            has_grades: false,
            has_submissions: false,
            has_code_project: false,
            has_quiz: true,
          },
          {
            id: "14",
            name: "Problem set 1",
            points_possible: "15.00",
            published: true,
            external_assignment_id: "ext-14",
            has_template: false,
            has_batches: false,
            has_confirmed_matches: false,
            has_grades: false,
            has_submissions: false,
            has_code_project: false,
          },
          {
            id: "15",
            name: "Lab report",
            points_possible: "30.00",
            published: true,
            external_assignment_id: "ext-15",
            has_template: false,
            has_batches: false,
            has_confirmed_matches: false,
            has_outline: true,
            has_grades: false,
            has_submissions: true,
            has_code_project: false,
            has_pdf_assignment: true,
          },
          {
            id: "16",
            name: "Capstone",
            points_possible: "40.00",
            published: true,
            external_assignment_id: "ext-16",
            has_template: false,
            has_batches: false,
            has_confirmed_matches: false,
            has_grades: true,
            grading_complete: true,
            has_submissions: true,
            has_code_project: true,
          },
        ],
      },
      "/api/v1/courses/c1/roster/": {
        count: 2,
        next: null,
        previous: null,
        results: [
          {
            id: "e1",
            student_name: "Ada Lovelace",
            provider_user_id: "42",
            sis_user_id: "00123",
            login_id: "ada",
            state: "active",
            needs_review: false,
            last_synced_at: "2026-01-01T00:00:00Z",
          },
          {
            id: "e2",
            student_name: "Grace Hopper",
            provider_user_id: "43",
            sis_user_id: null,
            login_id: null,
            state: "inactive",
            needs_review: true,
            last_synced_at: "2026-01-01T00:00:00Z",
          },
        ],
      },
      "/api/v1/courses/c1/code-projects/": [
        {
          id: 7,
          assignment_id: 12,
          assignment_name: "Build a parser",
          points_possible: "20.00",
          state: "draft",
          language: "python",
          open_at: null,
          due_at: null,
          attempt_limit: 3,
          revision: 0,
          active_version: null,
          combined_total: "20.00",
          points_match: true,
          group_submissions: false,
          group_max_size: null,
          allow_student_dependencies: true,
          submitted_count: 0,
          enrolled_count: 2,
        },
        {
          id: 8,
          assignment_id: 16,
          assignment_name: "Capstone",
          points_possible: "40.00",
          state: "published",
          language: "python",
          open_at: null,
          due_at: null,
          attempt_limit: 3,
          revision: 1,
          active_version: {
            id: 3,
            version: 1,
            published_at: "2026-01-02T00:00:00Z",
            published_by_email: "instructor@example.edu",
          },
          combined_total: "40.00",
          points_match: true,
          group_submissions: false,
          group_max_size: null,
          allow_student_dependencies: true,
          submitted_count: 2,
          enrolled_count: 2,
        },
      ],
      "/api/v1/courses/c1/pdf-assignments/": [
        {
          id: 4,
          assignment_id: 15,
          assignment_name: "Lab report",
          points_possible: "30.00",
          open_at: null,
          due_at: null,
          effective_open_at: null,
          effective_due_at: null,
          group_submissions: false,
          group_max_size: null,
          state: "published",
          revision: 0,
          published: true,
          submitted_count: 0,
          enrolled_count: 2,
        },
      ],
      "/api/v1/courses/c1/quizzes/": [
        {
          id: 9,
          assignment_id: 13,
          assignment_name: "Quiz 1",
          points_possible: "10.00",
          open_at: null,
          due_at: null,
          effective_open_at: null,
          effective_due_at: null,
          state: "draft",
          revision: 0,
          submitted_count: 0,
          enrolled_count: 2,
        },
      ],
      "/api/v1/courses/c1/registrations/": {
        count: 2,
        next: null,
        previous: null,
        results: [
          {
            id: "5",
            email: "pending@example.com",
            name: "Pending Student",
            status: "pending",
            auto_approved: false,
            enrollment: null,
            decided_by_email: null,
            decided_at: null,
            created_at: "2026-01-03T10:00:00Z",
          },
          {
            id: "6",
            email: "joined@example.com",
            name: "Joined Student",
            status: "approved",
            auto_approved: true,
            enrollment: "e1",
            decided_by_email: null,
            decided_at: "2026-01-03T11:00:00Z",
            created_at: "2026-01-03T10:30:00Z",
          },
        ],
      },
      "/api/v1/courses/c1/invite/": {
        active: true,
        approval_mode: "manual",
        created_at: "2026-01-01T00:00:00Z",
        token: "join-code-123",
        invite_path: "/join/join-code-123",
      },
    });
    renderApp("/courses/c1");

    expect(await screen.findByText("Synced students")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Course overview", level: 1 })).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.queryByRole("heading", { name: "Bio 101" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Overview" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(
      screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent),
    ).toEqual([
      "Course details",
      "LMS sync",
      "Coursework",
      "Course statistics",
      "Student join invite",
    ]);
    expect(screen.getByText("Synced students").parentElement).toHaveTextContent("2");
    expect(screen.getByText("Pending joins").parentElement).toHaveTextContent("1");
    expect(screen.getByText("Joined").parentElement).toHaveTextContent("1");
    expect(screen.getByText("Needs review").parentElement).toHaveTextContent("1");
    expect(screen.getByText("Missing IDs").parentElement).toHaveTextContent("1");
    expect(screen.getByRole("link", { name: "Review pending join requests" })).toHaveAttribute(
      "href",
      "/courses/c1/roster#student-join-requests",
    );
    expect(screen.getByRole("link", { name: "Review changed roster rows" })).toHaveAttribute(
      "href",
      "/courses/c1/roster?filter=needs-review",
    );
    expect(screen.getByRole("link", { name: "View learners missing IDs" })).toHaveAttribute(
      "href",
      "/courses/c1/roster?filter=missing-ids",
    );
    expect(screen.getByRole("link", { name: "View inactive learners" })).toHaveAttribute(
      "href",
      "/courses/c1/roster?filter=inactive",
    );

    const midtermNameCell = screen.getByRole("cell", { name: "Midterm Open Exam" });
    expect(midtermNameCell).toHaveClass("whitespace-nowrap");
    expect(screen.getByRole("cell", { name: "50.00 pts" })).toHaveClass(
      "whitespace-nowrap",
    );
    // The draft code project drives its assignment's chip, not the
    // Canvas published flag.
    expect(
      screen.getByRole("cell", { name: "Build a parser Draft Code project" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("columnheader", { name: "CornMark mapping" }),
    ).not.toBeInTheDocument();
    expect(screen.getByText("Exam")).toBeInTheDocument();
    expect(screen.getAllByText("Code project")).toHaveLength(2);
    expect(screen.getByText("Quiz")).toBeInTheDocument();
    expect(screen.getByText("Assignment")).toBeInTheDocument();
    expect(screen.getByText("Unmapped")).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "Quiz 1 Draft Quiz" })).toBeInTheDocument();
    expect(
      screen.getByRole("cell", { name: "Lab report Open Assignment" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("cell", { name: "Capstone Open Code project" }),
    ).toBeInTheDocument();

    expect(screen.getByRole("columnheader", { name: "Actions" })).toBeInTheDocument();
    const rowFor = (cell: HTMLElement) => {
      const row = cell.closest("tr");
      if (!row) throw new Error("Expected assignment row");
      return row;
    };

    const examRow = rowFor(midtermNameCell);
    expect(within(examRow).getByRole("link", { name: "Outline (current step)" })).toHaveAttribute(
      "href",
      "/courses/c1/exams/11/outline",
    );
    expect(within(examRow).getByRole("link", { name: "Template (completed)" })).toHaveAttribute(
      "href",
      "/courses/c1/exams/11/exam-template",
    );
    expect(within(examRow).getByRole("link", { name: "Batches (completed)" })).toHaveAttribute(
      "href",
      "/courses/c1/exams/11/scan-batches",
    );
    expect(within(examRow).getByRole("link", { name: "Matches (current step)" })).toHaveAttribute(
      "href",
      "/courses/c1/exams/11/verify-matches",
    );
    expect(within(examRow).queryByRole("link", { name: "Grading" })).not.toBeInTheDocument();
    expect(within(examRow).getByText("Grading")).toHaveAttribute("aria-disabled", "true");
    expect(within(examRow).getByText("Review")).toHaveAttribute("aria-disabled", "true");
    expect(within(examRow).getByText("Confirm at least one packet match")).toBeInTheDocument();

    const draftProjectRow = rowFor(
      screen.getByRole("cell", { name: "Build a parser Draft Code project" }),
    );
    expect(within(draftProjectRow).getByRole("link", { name: "Tests (current step)" })).toHaveAttribute(
      "href",
      "/courses/c1/code-projects/7/tests",
    );
    for (const step of ["Submissions", "Grading", "Review"]) {
      expect(within(draftProjectRow).queryByRole("link", { name: step })).not.toBeInTheDocument();
      expect(within(draftProjectRow).getByText(step)).toHaveAttribute("aria-disabled", "true");
    }
    expect(within(draftProjectRow).getByText("Publish the project")).toBeInTheDocument();

    const publishedProjectRow = rowFor(
      screen.getByRole("cell", { name: "Capstone Open Code project" }),
    );
    expect(
      within(publishedProjectRow).getByRole("link", { name: "Tests (completed)" }),
    ).toHaveAttribute("href", "/courses/c1/code-projects/8/tests");
    expect(
      within(publishedProjectRow).getByRole("link", { name: "Submissions (completed)" }),
    ).toHaveAttribute("href", "/courses/c1/code-projects/8/submissions");
    expect(
      within(publishedProjectRow).getByRole("link", { name: "Grading (completed)" }),
    ).toHaveAttribute("href", "/courses/c1/code-projects/8/grading");
    expect(
      within(publishedProjectRow).getByRole("link", { name: "Review (current step)" }),
    ).toHaveAttribute("href", "/courses/c1/code-projects/8/review");

    const quizRow = rowFor(screen.getByRole("cell", { name: "Quiz 1 Draft Quiz" }));
    expect(within(quizRow).getByRole("link", { name: "Outline (current step)" })).toHaveAttribute(
      "href",
      "/courses/c1/quizzes/9/outline",
    );
    for (const step of ["Submissions", "Grading", "Review"]) {
      expect(within(quizRow).queryByRole("link", { name: step })).not.toBeInTheDocument();
      expect(within(quizRow).getByText(step)).toHaveAttribute("aria-disabled", "true");
    }
    expect(within(quizRow).getByText("Publish the quiz")).toBeInTheDocument();

    const pdfRow = rowFor(
      screen.getByRole("cell", { name: "Lab report Open Assignment" }),
    );
    expect(within(pdfRow).getByRole("link", { name: "Outline (completed)" })).toHaveAttribute(
      "href",
      "/courses/c1/assignments/15/outline",
    );
    expect(within(pdfRow).getByRole("link", { name: "Submissions (completed)" })).toHaveAttribute(
      "href",
      "/courses/c1/assignments/15/submissions",
    );
    expect(within(pdfRow).getByRole("link", { name: "Grading (current step)" })).toHaveAttribute(
      "href",
      "/courses/c1/assignments/15/grading-matrix",
    );
    expect(within(pdfRow).queryByRole("link", { name: "Review" })).not.toBeInTheDocument();
    expect(within(pdfRow).getByText("Review")).toHaveAttribute("aria-disabled", "true");
    expect(within(pdfRow).getByText("Save at least one grade")).toBeInTheDocument();

    expect(screen.getByRole("link", { name: "Set up" })).toHaveAttribute(
      "href",
      "/courses/c1/coursework/14/setup",
    );

    expect(
      screen.getByRole("heading", { name: "Student join invite" }),
    ).toBeInTheDocument();
    expect(screen.getByText("join-code-123")).toBeInTheDocument();
    expect(
      screen.getByRole("link", {
        name: "Help: student join invites in Courses, roles, and joining",
      }),
    ).toHaveAttribute("href", "/help/courses-and-roles#joining-a-course-students");
    expect(
      screen.getByRole("link", { name: "Manage invite on Roster →" }),
    ).toHaveAttribute("href", "/courses/c1/roster");
  });

  it("shows a toast after copying the invite code or link", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    stubApi({
      "/api/v1/courses/c1/invite/": {
        active: true,
        approval_mode: "manual",
        created_at: "2026-01-01T00:00:00Z",
        token: "join-code-123",
        invite_path: "/join/join-code-123",
      },
    });
    renderApp("/courses/c1");

    await user.click(
      await screen.findByRole("button", { name: "Copy invite code" }),
    );
    await waitFor(() =>
      expect(
        screen.getAllByRole("status").some((el) =>
          el.textContent?.includes("Invite code copied to clipboard"),
        ),
      ).toBe(true),
    );
    expect(writeText).toHaveBeenCalledWith("join-code-123");

    await user.click(screen.getByRole("button", { name: "Copy link" }));
    await waitFor(() =>
      expect(
        screen.getAllByRole("status").some((el) =>
          el.textContent?.includes("Join link copied to clipboard"),
        ),
      ).toBe(true),
    );
    expect(writeText).toHaveBeenCalledWith(
      `${window.location.origin}/join/join-code-123`,
    );
  });

  it("shows join-request stats to TAs while keeping sync and invite controls hidden", async () => {
    const fetchMock = stubApi({
      "/api/v1/courses/c1/": { ...COURSE, role: "ta" },
      "/api/v1/courses/c1/assignments/": {
        count: 1,
        next: null,
        previous: null,
        results: [
          {
            id: "a1",
            name: "Midterm",
            points_possible: "50.00",
            published: true,
            external_assignment_id: "ext-1",
            has_template: true,
            has_batches: true,
            has_confirmed_matches: false,
            has_grades: false,
            has_code_project: false,
          },
        ],
      },
    });
    renderApp("/courses/c1");

    expect(await screen.findByText("Synced students")).toBeInTheDocument();
    expect(screen.getByText("Pending joins").parentElement).toHaveTextContent("0");
    expect(screen.getByText("Joined").parentElement).toHaveTextContent("0");
    expect(
      screen.queryByRole("button", { name: /sync assignments|sync roster/i }),
    ).not.toBeInTheDocument();
    expect(screen.getAllByText("Last synced: Never")).toHaveLength(2);
    const called = (fetchMock.mock.calls as unknown as [string][]).map(([u]) => u);
    expect(called.some((u) => u.includes("/registrations/"))).toBe(true);
    expect(called.some((u) => u.includes("/invite/"))).toBe(false);
    expect(screen.getByRole("link", { name: "Matches (current step)" })).toHaveAttribute(
      "href",
      "/courses/c1/exams/a1/verify-matches",
    );
    expect(
      screen.queryByRole("heading", { name: "Student join invite" }),
    ).not.toBeInTheDocument();
  });

  it("counts the same suppressed learner population shown by roster filters", async () => {
    stubApi({
      "/api/v1/courses/c1/roster/": {
        count: 2,
        next: null,
        previous: null,
        results: [
          {
            id: "e1",
            student_name: "Alex Doe",
            provider_user_id: "42",
            sis_user_id: "00123",
            login_id: "alex",
            state: "inactive",
            needs_review: true,
            last_synced_at: "2026-01-01T00:00:00Z",
          },
          {
            id: "e2",
            student_name: "Blair Doe",
            provider_user_id: "43",
            sis_user_id: "00456",
            login_id: "grace",
            state: "active",
            needs_review: false,
            last_synced_at: "2026-01-01T00:00:00Z",
          },
        ],
      },
      "/api/v1/courses/c1/roster/staff/": {
        count: 1,
        next: null,
        previous: null,
        results: [
          {
            id: "st1",
            name: "Alex Doe",
            provider_user_id: "42",
            sis_user_id: "00123",
            login_id: "alex",
            role: "instructor",
            state: "active",
            last_synced_at: "2026-01-02T00:00:00Z",
          },
        ],
      },
    });
    renderApp("/courses/c1");

    expect(await screen.findByText("Synced students")).toBeInTheDocument();
    // The provider now reports Alex as active staff, so the inactive learner
    // row is suppressed both here and on the linked roster view.
    expect(screen.getByText("Synced students").parentElement).toHaveTextContent("1");
    expect(screen.getByText("Active").parentElement).toHaveTextContent("1");
    expect(screen.getByText("Inactive").parentElement).toHaveTextContent("0");
    expect(screen.getByText("Needs review").parentElement).toHaveTextContent("0");
  });

  it("lets instructors start assignment and roster syncs from the overview", async () => {
    const user = userEvent.setup();
    const fetchMock = stubApi();
    renderApp("/courses/c1");

    const assignmentButton = await screen.findByRole("button", {
      name: "Sync coursework",
    });
    await user.click(assignmentButton);
    await waitFor(() =>
      expect(
        (fetchMock.mock.calls as unknown as [string, RequestInit?][]).some(
          ([url, init]) =>
            url === "/api/v1/courses/c1/jobs/" &&
            init?.method === "POST" &&
            String(init.body).includes("lms.course_metadata"),
        ),
      ).toBe(true),
    );

    const rosterButton = await screen.findByRole("button", { name: "Sync roster" });
    await user.click(rosterButton);
    await waitFor(() =>
      expect(
        (fetchMock.mock.calls as unknown as [string, RequestInit?][]).some(
          ([url, init]) =>
            url === "/api/v1/courses/c1/jobs/" &&
            init?.method === "POST" &&
            String(init.body).includes("lms.roster_sync"),
        ),
      ).toBe(true),
    );
  });

  it("shows assignment and roster sync job statuses independently", async () => {
    stubApi({
      "/api/v1/courses/c1/jobs/": {
        count: 2,
        next: null,
        previous: null,
        results: [
          {
            ...JOB,
            id: "j1",
            kind: "lms.course_metadata",
            status: "running",
            total_items: 4,
            completed_items: 2,
          },
          {
            ...JOB,
            id: "j2",
            kind: "lms.roster_sync",
            status: "failed",
            error: "provider unavailable",
            finished_at: "2026-01-02T00:00:00Z",
          },
        ],
      },
    });
    renderApp("/courses/c1");

    expect(
      await screen.findByText(
        (_content, el) =>
          el?.tagName === "P" &&
          (el.textContent ?? "").includes("Syncing…") &&
          (el.textContent ?? "").includes("2/4 items completed"),
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Syncing…" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Sync roster" })).toBeEnabled();
    expect(
      screen.getByText("Last roster sync failed: provider unavailable"),
    ).toBeInTheDocument();
  });

  it("shows assignment sync issues and stale metadata on the overview", async () => {
    stubApi({
      "/api/v1/courses/c1/": {
        ...COURSE,
        last_sync_at: "2020-01-01T00:00:00Z",
        last_sync_error: "partial provider failure",
        last_roster_sync_at: "2026-01-02T00:00:00Z",
        sync_stale: true,
      },
    });
    renderApp("/courses/c1");

    expect(await screen.findByText("Synced students")).toBeInTheDocument();
    expect(
      screen.getByText("Sync reported issues: partial provider failure"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Cached coursework metadata may be stale."),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/Last synced:/)).toHaveLength(2);
  });

  it("hides the overview sync section when the course has no LMS link", async () => {
    stubApi({
      "/api/v1/courses/c1/": { ...COURSE, has_lms: false },
    });
    renderApp("/courses/c1");

    expect(await screen.findByText("Synced students")).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "LMS sync" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Sync coursework" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Sync roster" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText("Not linked to an LMS")).not.toBeInTheDocument();
  });

  it("explains unlinked CornMark-native assignments once in persistent text", async () => {
    const unlinked = {
      points_possible: "10.00",
      published: true,
      external_assignment_id: null,
      has_template: false,
      has_batches: false,
      has_confirmed_matches: false,
      has_grades: false,
      has_code_project: false,
      lms_linked: false,
    };
    stubApi({
      "/api/v1/courses/c1/assignments/": {
        count: 2,
        next: null,
        previous: null,
        results: [
          { ...unlinked, id: "a1", name: "Native quiz" },
          { ...unlinked, id: "a2", name: "Second native quiz" },
        ],
      },
    });
    renderApp("/courses/c1");

    const stateBadge = (await screen.findAllByText("Open"))[0];
    // Each row keeps its compact badges, but the explanation is stated once
    // for the whole table rather than repeating in every row.
    expect(screen.getAllByText("Unmapped")).toHaveLength(2);
    expect(screen.getAllByText("Unlinked")).toHaveLength(2);
    const firstUnmapped = screen.getAllByText("Unmapped")[0];
    const firstUnlinked = screen.getAllByText("Unlinked")[0];
    expect(
      firstUnmapped.compareDocumentPosition(firstUnlinked) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    const notes = screen.getAllByText(
      "Coursework marked Unlinked was created in CornMark; link it through LTI before grade export or submission import.",
    );
    expect(notes).toHaveLength(1);
    expect(
      notes[0].compareDocumentPosition(stateBadge) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("lists pending Canvas sync prompts with per-change actions", async () => {
    stubApi({
      "/api/v1/courses/c1/code-project-sync-prompts/": [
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
      ],
    });
    renderApp("/courses/c1");

    expect(
      await screen.findByText("LMS changes to review"),
    ).toBeInTheDocument();
    expect(screen.getByText(/Due date changed in the LMS/)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Use LMS due date" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Keep current" }),
    ).toBeInTheDocument();
  });
});
