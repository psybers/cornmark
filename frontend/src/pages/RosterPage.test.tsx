import { render, screen } from "@testing-library/react";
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
  section: "Section A",
  state: "active",
  needs_review: true,
  last_synced_at: "2026-01-01T00:00:00Z",
};

const MEMBER = {
  id: "m1",
  user: { id: "u1", email: "owner@example.com", first_name: "", last_name: "" },
  role: "instructor",
  created_at: "2026-01-01T00:00:00Z",
};

const STAFF = {
  id: "st1",
  name: "Prof Canvas",
  provider_user_id: "9001",
  sis_user_id: null,
  login_id: "prof@example.com",
  role: "instructor",
  state: "active",
  last_synced_at: "2026-01-01T00:00:00Z",
};

function paginated(results: unknown[]) {
  return { count: results.length, next: null, previous: null, results };
}

function stubApi(overrides: Record<string, unknown> = {}) {
  const routes: Record<string, unknown> = {
    "/api/v1/auth/me/": { detail: "unauthenticated", code: "unauthenticated", request_id: "t" },
    "/api/v1/courses/c1/": { ...COURSE },
    "/api/v1/courses/c1/jobs/": { count: 0, next: null, previous: null, results: [] },
    "/api/v1/courses/c1/roster/": paginated([ENROLLMENT]),
    "/api/v1/courses/c1/roster/staff/": paginated([]),
    "/api/v1/courses/c1/members/": paginated([MEMBER]),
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
    expect(screen.getByText("Section A")).toBeInTheDocument();
    expect(screen.getAllByText("missing").length).toBeGreaterThan(0); // login_id null
    expect(screen.getByText(/1 learner missing institutional identifiers/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Bio 101" })).toBeInTheDocument();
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
          : url.includes("/roster/staff/")
            ? paginated([])
            : url.includes("/members/")
              ? paginated([MEMBER])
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

  it("shows empty state when roster, staff, and members are all empty", async () => {
    stubApi({
      "/api/v1/courses/c1/roster/": paginated([]),
      "/api/v1/courses/c1/roster/staff/": paginated([]),
      "/api/v1/courses/c1/members/": paginated([]),
    });
    renderApp("/courses/c1/roster");
    expect(await screen.findByText("No roster yet")).toBeInTheDocument();
  });

  it("lists provider staff and members with a role column", async () => {
    stubApi({
      "/api/v1/courses/c1/roster/staff/": paginated([STAFF]),
      "/api/v1/courses/c1/members/": paginated([
        MEMBER,
        {
          id: "m2",
          user: {
            id: "u2",
            email: "ta@example.com",
            first_name: "Tara",
            last_name: "Assistant",
          },
          role: "ta",
          created_at: "2026-01-01T00:00:00Z",
        },
      ]),
    });
    renderApp("/courses/c1/roster");
    expect(await screen.findByText("Prof Canvas")).toBeInTheDocument();
    // Provider staff row shows provider IDs and its provider role.
    expect(screen.getByText("9001")).toBeInTheDocument();
    // CornMark members appear too: the TA by name, the instructor by email.
    expect(await screen.findByText("Tara Assistant")).toBeInTheDocument();
    expect(screen.getAllByText("ta@example.com").length).toBeGreaterThan(0);
    expect(screen.getAllByText("owner@example.com").length).toBeGreaterThan(0);
    // Role badges for staff and the student row.
    expect(screen.getAllByText("Instructor").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Teaching assistant").length).toBeGreaterThan(0);
    expect(screen.getByText("Student")).toBeInTheDocument();
  });

  it("merges a provider staff row with the matching CornMark member", async () => {
    stubApi({
      "/api/v1/courses/c1/roster/staff/": paginated([
        { ...STAFF, login_id: "owner@example.com", role: "ta" },
      ]),
    });
    renderApp("/courses/c1/roster");
    // One row for the person: provider name/IDs/state, member (instructor)
    // role wins over the provider-reported "ta".
    expect(await screen.findByText("Prof Canvas")).toBeInTheDocument();
    const row = screen.getByText("Prof Canvas").closest("tr");
    expect(row).not.toBeNull();
    expect(row).toHaveTextContent("Instructor");
    expect(row).not.toHaveTextContent("Teaching assistant");
    expect(row).toHaveTextContent("9001");
    expect(row).toHaveTextContent("owner@example.com");
  });

  it("prefers the member profile name on a merged staff row", async () => {
    stubApi({
      "/api/v1/courses/c1/roster/staff/": paginated([
        // Provider reports the login as the name (e.g. Canvas display
        // name is the email); the member profile name should win.
        { ...STAFF, name: "owner@example.com", login_id: "owner@example.com" },
      ]),
      "/api/v1/courses/c1/members/": paginated([
        {
          ...MEMBER,
          user: {
            id: "u1",
            email: "owner@example.com",
            first_name: "Ivy",
            last_name: "Instructor",
          },
        },
      ]),
    });
    renderApp("/courses/c1/roster");
    const row = (await screen.findByText("Ivy Instructor")).closest("tr");
    expect(row).not.toBeNull();
    expect(row).toHaveTextContent("owner@example.com");
    expect(row).toHaveTextContent("9001");
    expect(screen.queryByText("Prof Canvas")).not.toBeInTheDocument();
  });

  it("shows a provider role transition once, under the current role", async () => {
    stubApi({
      "/api/v1/courses/c1/roster/staff/": paginated([
        // Former TA now enrolled as a student: staff row reconciled
        // inactive, enrollment active — only the student row shows.
        { ...STAFF, id: "st2", provider_user_id: "42", name: "Ada Lovelace", state: "inactive", role: "ta" },
      ]),
    });
    renderApp("/courses/c1/roster");
    expect(await screen.findByText("Ada Lovelace")).toBeInTheDocument();
    // The inactive staff row for the same provider id is suppressed.
    expect(screen.queryByText("Prof Canvas")).not.toBeInTheDocument();
    expect(screen.getAllByText("Ada Lovelace")).toHaveLength(1);
  });

  it("suppresses the learner row when the provider now reports staff", async () => {
    stubApi({
      "/api/v1/courses/c1/roster/": paginated([
        { ...ENROLLMENT, state: "inactive" },
      ]),
      "/api/v1/courses/c1/roster/staff/": paginated([
        { ...STAFF, provider_user_id: "42", name: "Ada Lovelace" },
      ]),
    });
    renderApp("/courses/c1/roster");
    // Active staff row wins; the inactive enrollment for the same
    // provider id does not render a second row.
    expect(await screen.findByText("Ada Lovelace")).toBeInTheDocument();
    expect(screen.getAllByText("Ada Lovelace")).toHaveLength(1);
    expect(screen.getAllByText("Instructor").length).toBeGreaterThan(0);
  });

  it("keeps roster sync controls off the roster page", async () => {
    const fetchMock = stubApi();
    renderApp("/courses/c1/roster");
    await screen.findByText("Ada Lovelace");
    expect(
      screen.queryByRole("button", { name: /sync roster/i }),
    ).not.toBeInTheDocument();
    const called = (fetchMock.mock.calls as unknown as [string][]).map(([u]) => u);
    expect(called.some((u) => u.includes("/jobs/"))).toBe(false);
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
