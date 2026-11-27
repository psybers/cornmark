import { render, screen, waitFor } from "@testing-library/react";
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
  last_sync_at: null,
  last_sync_error: "",
  last_roster_sync_at: "2026-01-01T00:00:00Z",
  sync_stale: false,
};

const ENROLLMENT = {
  id: "e1",
  student_name: "Ada Lovelace",
  provider_user_id: "42",
  sis_user_id: "00123",
  login_id: null,
  state: "active",
  needs_review: true,
  last_synced_at: "2026-01-01T00:00:00Z",
};

function stubApi(overrides: Record<string, unknown> = {}) {
  const routes: Record<string, unknown> = {
    "/api/v1/auth/me/": { detail: "unauthenticated", code: "unauthenticated", request_id: "t" },
    "/api/v1/courses/c1/": { ...COURSE },
    "/api/v1/courses/c1/jobs/": { count: 0, next: null, previous: null, results: [] },
    "/api/v1/courses/c1/roster/": {
      count: 1,
      next: null,
      previous: null,
      results: [ENROLLMENT],
    },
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
    const key = Object.keys(routes).find(
      (k) => url === k || url.startsWith(`${k}?`) || url.startsWith(`${k}/`),
    );
    const body = key
      ? routes[key]
      : { detail: "not found", code: "not_found", request_id: "t" };
    const isError =
      typeof body === "object" && body !== null && "code" in body && body.code === "unauthenticated";
    return Promise.resolve(jsonResponse(body, isError ? 401 : 200));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderApp(path: string) {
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
});

describe("RosterPage", () => {
  it("renders cached roster with IDs, state, review flag, and missing-ID warning", async () => {
    renderApp("/courses/c1/roster");
    expect(await screen.findByText("Ada Lovelace")).toBeInTheDocument();
    expect(screen.getByText("00123")).toBeInTheDocument(); // leading zeros preserved
    expect(screen.getByText("Changed — review")).toBeInTheDocument();
    expect(screen.getAllByText("missing").length).toBeGreaterThan(0); // login_id null
    expect(screen.getByText(/1 learner missing institutional identifiers/)).toBeInTheDocument();
    expect(screen.getByText(/Last synced/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Bio 101" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "← Courses" })).toHaveAttribute("href", "/");
    expect(screen.getByRole("link", { name: "Roster" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: "Exams" })).toHaveAttribute(
      "href",
      "/courses/c1/exams",
    );
    expect(screen.getByRole("link", { name: "Overview" })).toHaveAttribute(
      "href",
      "/courses/c1",
    );
    expect(screen.getByRole("link", { name: "Code projects" })).toHaveAttribute(
      "href",
      "/courses/c1/code-projects",
    );
  });

  it("fetches all roster pages, not just the first", async () => {
    const page1 = {
      count: 2,
      next: "http://localhost/api/v1/courses/c1/roster/?page=2",
      previous: null,
      results: [ENROLLMENT],
    };
    const page2 = {
      count: 2,
      next: null,
      previous: "http://localhost/api/v1/courses/c1/roster/",
      results: [{ ...ENROLLMENT, id: "e2", student_name: "Grace Hopper" }],
    };
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        const body = url.includes("page=2")
          ? page2
          : url.includes("/roster/")
            ? page1
            : url.includes("/jobs/")
              ? { count: 0, next: null, previous: null, results: [] }
              : { ...COURSE, role: "instructor" };
        return Promise.resolve(jsonResponse(body));
      }),
    );
    renderApp("/courses/c1/roster");
    expect(await screen.findByText("Ada Lovelace")).toBeInTheDocument();
    expect(screen.getByText("Grace Hopper")).toBeInTheDocument();
    expect(screen.getByText(/2 active/)).toBeInTheDocument();
  });

  it("shows empty state when roster is empty", async () => {
    stubApi({
      "/api/v1/courses/c1/roster/": { count: 0, next: null, previous: null, results: [] },
    });
    renderApp("/courses/c1/roster");
    expect(await screen.findByText("No roster yet")).toBeInTheDocument();
  });

  it("explicit sync posts lms.roster_sync and disables while active", async () => {
    const user = userEvent.setup();
    const fetchMock = stubApi();
    renderApp("/courses/c1/roster");
    const button = await screen.findByRole("button", { name: /sync roster/i });
    await user.click(button);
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

  it("does not offer sync to non-instructors", async () => {
    stubApi({ "/api/v1/courses/c1/": { ...COURSE, role: "ta" } });
    renderApp("/courses/c1/roster");
    await screen.findByText("Ada Lovelace");
    expect(screen.queryByRole("button", { name: /sync roster/i })).not.toBeInTheDocument();
  });

  it("shows the student join-request queue to instructors", async () => {
    stubApi({
      "/api/v1/courses/c1/registrations/": {
        count: 1,
        next: null,
        previous: null,
        results: [
          {
            id: "5",
            email: "student@example.com",
            name: "Claimed Student",
            status: "pending",
            auto_approved: false,
            enrollment: null,
            decided_by_email: null,
            decided_at: null,
            created_at: "2026-01-03T10:00:00Z",
          },
        ],
      },
    });
    renderApp("/courses/c1/roster");
    expect(await screen.findByText("Student join requests")).toBeInTheDocument();
    expect(await screen.findByText("Claimed Student")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Approve" }),
    ).toBeInTheDocument();
  });

  it("shows the current join code and link to instructors", async () => {
    stubApi({
      "/api/v1/courses/c1/invite/": {
        active: true,
        approval_mode: "manual",
        created_at: "2026-01-02T00:00:00Z",
        token: "invite-token-123",
        invite_path: "/join/invite-token-123",
      },
    });
    renderApp("/courses/c1/roster");
    expect(await screen.findByText("Current join code")).toBeInTheDocument();
    expect(screen.getByText("invite-token-123")).toBeInTheDocument();
    expect(
      screen.getByText(`${window.location.origin}/join/invite-token-123`),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Copy link" }),
    ).toBeInTheDocument();
  });

  it("prompts to rotate when the stored code cannot be decrypted", async () => {
    stubApi({
      "/api/v1/courses/c1/invite/": {
        active: true,
        approval_mode: "manual",
        created_at: "2026-01-02T00:00:00Z",
        token: null,
        invite_path: null,
      },
    });
    renderApp("/courses/c1/roster");
    expect(
      await screen.findByText(/current code can't be displayed/i),
    ).toBeInTheDocument();
  });

  it("hides the registration queue from TAs and never requests it", async () => {
    const fetchMock = stubApi({
      "/api/v1/courses/c1/": { ...COURSE, role: "ta" },
    });
    renderApp("/courses/c1/roster");
    await screen.findByText("Ada Lovelace");

    expect(screen.queryByText("Student join requests")).not.toBeInTheDocument();
    const called = (fetchMock.mock.calls as unknown as [string][]).map(([u]) => u);
    expect(called.some((u) => u.includes("/registrations/"))).toBe(false);
  });
});
