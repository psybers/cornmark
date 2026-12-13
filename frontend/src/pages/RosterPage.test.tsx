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

/**
 * Stub variant for the roster-review endpoint: the POST clears the flag
 * server-side, so subsequent roster GETs return `needs_review: false`.
 * Returns the captured POST bodies for assertions.
 */
function stubApiWithReview(role: string = "instructor", postFails = false) {
  const posts: { url: string; body: Record<string, unknown> }[] = [];
  let flagged = true;
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    let body: unknown = { detail: "not found", code: "not_found", request_id: "t" };
    if (url === "/api/v1/auth/me/") {
      body = { detail: "unauthenticated", code: "unauthenticated", request_id: "t" };
    } else if (url === "/api/v1/auth/csrf/") {
      body = { csrf_token: "test-csrf" };
    } else if (url === "/api/v1/courses/c1/roster/review/" && method === "POST") {
      posts.push({
        url,
        body: JSON.parse(String(init?.body)) as Record<string, unknown>,
      });
      if (postFails) {
        body = { detail: "boom", code: "validation_error", request_id: "t" };
      } else {
        flagged = false;
        body = { cleared: 1 };
      }
    } else if (url.startsWith("/api/v1/courses/c1/roster/staff/")) {
      body = paginated([]);
    } else if (url.startsWith("/api/v1/courses/c1/roster/")) {
      body = paginated([{ ...ENROLLMENT, id: "7", needs_review: flagged }]);
    } else if (url.startsWith("/api/v1/courses/c1/members/")) {
      body = paginated([MEMBER]);
    } else if (url.startsWith("/api/v1/courses/c1/jobs/")) {
      body = { count: 0, next: null, previous: null, results: [] };
    } else if (url.startsWith("/api/v1/courses/c1/registrations/")) {
      body = { count: 0, next: null, previous: null, results: [] };
    } else if (url === "/api/v1/courses/c1/") {
      body = { ...COURSE, role };
    }
    const status =
      typeof body === "object" &&
      body !== null &&
      "code" in body &&
      (body as { code?: string }).code === "unauthenticated"
        ? 401
        : postFails && url === "/api/v1/courses/c1/roster/review/"
          ? 400
          : 200;
    return Promise.resolve(jsonResponse(body, status));
  });
  vi.stubGlobal("fetch", fetchMock);
  return { fetchMock, posts };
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
    expect(screen.getByRole("heading", { name: "Course roster", level: 1 })).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.queryByRole("heading", { name: "Bio 101" })).not.toBeInTheDocument();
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

  it("refreshes the roster after a join request is approved", async () => {
    const fetchMock = stubApi({
      "/api/v1/courses/c1/roster/": paginated([{ ...ENROLLMENT, id: "11" }]),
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
    const user = userEvent.setup();
    renderApp("/courses/c1/roster");
    await screen.findByText("Claimed Student");

    const rosterGets = () =>
      (fetchMock.mock.calls as unknown as [string, RequestInit?][]).filter(
        ([u, init]) =>
          (init?.method ?? "GET").toUpperCase() === "GET" &&
          (u === "/api/v1/courses/c1/roster/" ||
            u.startsWith("/api/v1/courses/c1/roster/?")),
      ).length;
    const before = rosterGets();
    expect(before).toBeGreaterThan(0);

    await user.selectOptions(
      screen.getByRole("combobox", {
        name: "Roster enrollment for Claimed Student",
      }),
      "11",
    );
    await user.click(screen.getByRole("button", { name: "Approve" }));

    await waitFor(() => expect(rosterGets()).toBeGreaterThan(before));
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
      screen.getByRole("button", { name: "Copy invite code" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Copy link" }),
    ).toBeInTheDocument();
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
        created_at: "2026-01-02T00:00:00Z",
        token: "invite-token-123",
        invite_path: "/join/invite-token-123",
      },
    });
    renderApp("/courses/c1/roster");

    await user.click(
      await screen.findByRole("button", { name: "Copy invite code" }),
    );
    expect(
      await screen.findByText("Invite code copied to clipboard"),
    ).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith("invite-token-123");

    await user.click(screen.getByRole("button", { name: "Copy link" }));
    await waitFor(() =>
      expect(
        screen.getByText("Join link copied to clipboard"),
      ).toBeInTheDocument(),
    );
    expect(writeText).toHaveBeenCalledWith(
      `${window.location.origin}/join/invite-token-123`,
    );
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

  it("shows the student join queue to TAs but keeps invite management hidden", async () => {
    const fetchMock = stubApi({
      "/api/v1/courses/c1/": { ...COURSE, role: "ta" },
    });
    renderApp("/courses/c1/roster");
    expect(await screen.findByText("Student join requests")).toBeInTheDocument();

    const called = (fetchMock.mock.calls as unknown as [string][]).map(([u]) => u);
    expect(called.some((u) => u.includes("/registrations/"))).toBe(true);
    expect(called.some((u) => u.includes("/invite/"))).toBe(false);
    expect(screen.queryByText("Student join invite")).not.toBeInTheDocument();
  });

  it("lets an instructor clear a single review flag", async () => {
    const { posts } = stubApiWithReview();
    const user = userEvent.setup();
    renderApp("/courses/c1/roster");
    expect(await screen.findByText("Changed — review")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Mark reviewed" }));

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].url).toBe("/api/v1/courses/c1/roster/review/");
    expect(posts[0].body).toEqual({ enrollment_ids: [7], all_flagged: false });
    // The roster reloads and the badge/count clear.
    await waitFor(() =>
      expect(screen.queryByText("Changed — review")).not.toBeInTheDocument(),
    );
    expect(
      screen.queryByRole("button", { name: "Mark all reviewed" }),
    ).not.toBeInTheDocument();
  });

  it("lets an instructor mark every flagged row reviewed", async () => {
    const { posts } = stubApiWithReview();
    const user = userEvent.setup();
    renderApp("/courses/c1/roster");
    expect(await screen.findByText("Changed — review")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Mark all reviewed" }));

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body).toEqual({ all_flagged: true });
    await waitFor(() =>
      expect(screen.queryByText("Changed — review")).not.toBeInTheDocument(),
    );
  });

  it("shows the badge but no clear actions to TAs", async () => {
    stubApiWithReview("ta");
    renderApp("/courses/c1/roster");
    expect(await screen.findByText("Changed — review")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Mark reviewed" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Mark all reviewed" }),
    ).not.toBeInTheDocument();
  });

  it("keeps the flag and shows an error when clearing fails", async () => {
    const { posts } = stubApiWithReview("instructor", true);
    const user = userEvent.setup();
    renderApp("/courses/c1/roster");
    expect(await screen.findByText("Changed — review")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Mark all reviewed" }));

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(await screen.findByRole("alert")).toHaveTextContent("boom");
    expect(screen.getByText("Changed — review")).toBeInTheDocument();
  });
});
