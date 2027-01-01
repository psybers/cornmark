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
  last_sync_at: null,
  last_sync_error: "",
  last_roster_sync_at: "2026-01-01T00:00:00Z",
  sync_stale: false,
  can_update_roster: true,
};

const ENROLLMENT = {
  id: "e1",
  student_name: "Ada Lovelace",
  provider_user_id: "42",
  sis_user_id: "00123",
  login_id: null,
  section: "Section B",
  state: "active",
  needs_review: true,
  review_changes: [
    { field: "section", previous: "Section A", current: "Section B" },
    { field: "sis_user_id", previous: null, current: "00123" },
  ],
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
    "/api/v1/courses/c1/roster/observers/": [],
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
    if (body instanceof Promise) return body as Promise<Response>;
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
    } else if (url.startsWith("/api/v1/courses/c1/roster/observers/")) {
      body = [];
    } else if (url.startsWith("/api/v1/courses/c1/roster/staff/")) {
      body = paginated([]);
    } else if (url.startsWith("/api/v1/courses/c1/roster/")) {
      body = paginated([
        {
          ...ENROLLMENT,
          id: "7",
          needs_review: flagged,
          review_changes: flagged ? ENROLLMENT.review_changes : [],
        },
      ]);
    } else if (url.startsWith("/api/v1/courses/c1/members/")) {
      body = paginated([MEMBER]);
    } else if (url.startsWith("/api/v1/courses/c1/jobs/")) {
      body = { count: 0, next: null, previous: null, results: [] };
    } else if (url.startsWith("/api/v1/courses/c1/registrations/")) {
      body = { count: 0, next: null, previous: null, results: [] };
    } else if (url === "/api/v1/courses/c1/") {
      body = {
        ...COURSE,
        role,
        can_update_roster: role === "instructor",
      };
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

/**
 * Stub the roster endpoints while capturing manual-add submissions. Successful
 * additions update the stubbed collections so the page's post-submit reload
 * observes the new row, matching production behavior.
 */
function stubApiWithManualAdd(options: {
  postStatus?: number;
  postBody?: unknown;
  role?: string;
} = {}) {
  const posts: { url: string; body: Record<string, unknown> }[] = [];
  const rosterRows: Record<string, unknown>[] = [ENROLLMENT];
  const members: Record<string, unknown>[] = [MEMBER];
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    let body: unknown = { detail: "not found", code: "not_found", request_id: "t" };
    let status = 200;
    if (url === "/api/v1/auth/me/") {
      body = { detail: "unauthenticated", code: "unauthenticated", request_id: "t" };
      status = 401;
    } else if (url === "/api/v1/auth/csrf/") {
      body = { csrf_token: "test-csrf" };
    } else if (url === "/api/v1/courses/c1/roster/manual/" && method === "POST") {
      const payload = JSON.parse(String(init?.body)) as Record<string, unknown>;
      posts.push({ url, body: payload });
      if (options.postBody !== undefined || options.postStatus) {
        body = options.postBody ?? { detail: "Invalid", code: "validation_error", request_id: "t" };
        status = options.postStatus ?? 400;
      } else if (payload.role === "student") {
        const enrollment = {
          id: "99",
          student_name: payload.name,
          provider_user_id: "manual-test-id",
          sis_user_id: payload.sis_user_id || null,
          login_id: payload.email,
          manually_added: true,
          section: "",
          state: "active",
          needs_review: false,
          review_changes: [],
          last_synced_at: null,
        };
        rosterRows.push(enrollment);
        body = {
          role: "student",
          enrollment,
          member: null,
          account_created: false,
          password_reset_queued: false,
        };
        status = 201;
      } else {
        const [firstName, ...lastParts] = String(payload.name).split(" ");
        const member = {
          id: "member-manual",
          user: {
            id: "user-manual",
            email: payload.email,
            first_name: firstName,
            last_name: lastParts.join(" "),
          },
          role: payload.role,
          sis_user_id: payload.sis_user_id || null,
          manually_added: true,
          created_at: "2026-01-05T00:00:00Z",
        };
        members.push(member);
        body = {
          role: payload.role,
          enrollment: null,
          member,
          account_created: true,
          password_reset_queued: true,
        };
        status = 201;
      }
    } else if (url.startsWith("/api/v1/courses/c1/roster/observers/")) {
      body = [];
    } else if (url.startsWith("/api/v1/courses/c1/roster/staff/")) {
      body = paginated([]);
    } else if (url.startsWith("/api/v1/courses/c1/roster/")) {
      body = paginated(rosterRows);
    } else if (url.startsWith("/api/v1/courses/c1/members/")) {
      body = paginated(members);
    } else if (url.startsWith("/api/v1/courses/c1/jobs/")) {
      body = paginated([]);
    } else if (url.startsWith("/api/v1/courses/c1/registrations/")) {
      body = paginated([]);
    } else if (url === "/api/v1/courses/c1/") {
      const role = options.role ?? "instructor";
      body = { ...COURSE, role, can_update_roster: role === "instructor" };
    }
    return Promise.resolve(jsonResponse(body, status));
  });
  vi.stubGlobal("fetch", fetchMock);
  return { fetchMock, posts };
}

/**
 * Stub roster-management detail endpoints while capturing mutation methods,
 * URLs, and JSON bodies. Collections are mutable so reloads observe edits.
 */
function stubApiWithRosterManagement(options: {
  enrollment?: Record<string, unknown>;
  staff?: Record<string, unknown>[];
  members?: Record<string, unknown>[];
} = {}) {
  const mutations: { method: string; url: string; body: Record<string, unknown> | null }[] = [];
  const enrollment = {
    ...ENROLLMENT,
    manually_added: true,
    login_id: "ada@example.com",
    provider_user_id: "manual-test-id",
    ...options.enrollment,
  };
  const rosterRows = [enrollment];
  const staffRows = options.staff ?? [];
  const members = options.members ?? [];
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    let body: unknown = { detail: "not found", code: "not_found", request_id: "t" };
    let status = 200;
    const capture = () => {
      mutations.push({
        method,
        url,
        body: init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null,
      });
    };
    if (url === "/api/v1/auth/me/") {
      body = { detail: "unauthenticated", code: "unauthenticated", request_id: "t" };
      status = 401;
    } else if (url === "/api/v1/auth/csrf/") {
      body = { csrf_token: "test-csrf" };
    } else if (url === `/api/v1/courses/c1/roster/enrollments/${enrollment.id}/`) {
      capture();
      if (method === "PATCH") {
        Object.assign(enrollment, {
          student_name: mutations.at(-1)?.body?.name,
          login_id: mutations.at(-1)?.body?.email,
          sis_user_id: mutations.at(-1)?.body?.sis_user_id || null,
        });
        body = enrollment;
      } else if (method === "DELETE") {
        enrollment.state = "inactive";
        body = { deleted: false, deactivated: true, enrollment };
      }
    } else if (
      staffRows.some((row) => url === `/api/v1/courses/c1/roster/staff/${row.id}/`)
    ) {
      capture();
      const row = staffRows.find((candidate) => url.endsWith(`/${candidate.id}/`));
      if (method === "PATCH" && row) {
        row.role = String(mutations.at(-1)?.body?.role);
        body = row;
      } else if (method === "DELETE" && row) {
        staffRows.splice(staffRows.indexOf(row), 1);
        return Promise.resolve(new Response(null, { status: 204 }));
      }
    } else if (members.some((row) => url === `/api/v1/courses/c1/members/${row.id}/`)) {
      capture();
      const row = members.find((candidate) => url.endsWith(`/${candidate.id}/`));
      if (method === "PATCH" && row) {
        Object.assign(row, mutations.at(-1)?.body);
        body = row;
      } else if (method === "DELETE" && row) {
        members.splice(members.indexOf(row), 1);
        const memberEmail = String((row.user as { email?: unknown }).email).toLowerCase();
        const linkedStaff = staffRows.find(
          (staffRow) => String(staffRow.login_id ?? "").toLowerCase() === memberEmail,
        );
        if (linkedStaff) staffRows.splice(staffRows.indexOf(linkedStaff), 1);
        return Promise.resolve(new Response(null, { status: 204 }));
      }
    } else if (url.startsWith("/api/v1/courses/c1/roster/observers/")) {
      body = [];
    } else if (url.startsWith("/api/v1/courses/c1/roster/staff/")) {
      body = paginated(staffRows);
    } else if (url.startsWith("/api/v1/courses/c1/roster/")) {
      body = paginated(rosterRows);
    } else if (url.startsWith("/api/v1/courses/c1/members/")) {
      body = paginated(members);
    } else if (url.startsWith("/api/v1/courses/c1/jobs/")) {
      body = paginated([]);
    } else if (url.startsWith("/api/v1/courses/c1/registrations/")) {
      body = paginated([]);
    } else if (url === "/api/v1/courses/c1/") {
      body = { ...COURSE };
    }
    return Promise.resolve(jsonResponse(body, status));
  });
  vi.stubGlobal("fetch", fetchMock);
  return { fetchMock, mutations };
}

beforeEach(() => {
  stubApi();
});

const originalScrollIntoView = HTMLElement.prototype.scrollIntoView;

afterEach(() => {
  HTMLElement.prototype.scrollIntoView = originalScrollIntoView;
  vi.unstubAllGlobals();
});

describe("RosterPage", () => {
  it("renders cached roster with IDs, state, review flag, and missing-ID warning", async () => {
    renderApp("/courses/c1/roster");
    expect(await screen.findByText("Ada Lovelace")).toBeInTheDocument();
    expect(screen.getAllByText("00123").length).toBeGreaterThan(0); // leading zeros preserved
    expect(screen.getByText("Changed — review")).toBeInTheDocument();
    expect(screen.getByText("Section B")).toBeInTheDocument();
    expect(screen.getAllByText(/SIS ID: missing → 00123/).length).toBeGreaterThan(0);
    expect(screen.getByText("All 2 recorded changes")).toBeInTheDocument();
    expect(screen.getByText(/Section: Section A → Section B/)).toBeInTheDocument();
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

  it("applies the shareable missing-IDs roster filter", async () => {
    stubApi({
      "/api/v1/courses/c1/roster/": paginated([
        { ...ENROLLMENT, id: "e-missing", student_name: "Alex Doe", login_id: null },
        {
          ...ENROLLMENT,
          id: "e-complete",
          student_name: "Blair Doe",
          login_id: "blair@example.com",
          needs_review: false,
          review_changes: [],
        },
      ]),
    });
    renderApp("/courses/c1/roster?filter=missing-ids");

    expect(await screen.findByText("Alex Doe")).toBeInTheDocument();
    expect(screen.queryByText("Blair Doe")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Role")).toHaveValue("student");
    expect(screen.getByLabelText("State")).toHaveValue("missing_ids");
    expect(
      screen.getByRole("link", { name: "Missing IDs (1)" }),
    ).toHaveAttribute("href", "/courses/c1/roster?filter=missing-ids");
    expect(screen.getByRole("link", { name: "All learners (2)" })).toHaveAttribute(
      "href",
      "/courses/c1/roster?filter=all",
    );
    expect(screen.getByRole("link", { name: "Show rows missing IDs" })).toHaveAttribute(
      "href",
      "/courses/c1/roster?filter=missing-ids",
    );

    await userEvent.click(screen.getByRole("link", { name: "All learners (2)" }));
    expect(await screen.findByText("Blair Doe")).toBeInTheDocument();
    expect(screen.getByText("Alex Doe")).toBeInTheDocument();
    expect(screen.getByLabelText("Role")).toHaveValue("student");
    expect(screen.getByLabelText("State")).toHaveValue("all");
  });

  it("ignores an invalid roster filter preset", async () => {
    stubApi({ "/api/v1/courses/c1/roster/staff/": paginated([STAFF]) });
    renderApp("/courses/c1/roster?filter=bogus");

    expect(await screen.findByText("Ada Lovelace")).toBeInTheDocument();
    expect(screen.getByText("Prof Canvas")).toBeInTheDocument();
    expect(screen.getByLabelText("Role")).toHaveValue("all");
    expect(screen.getByLabelText("State")).toHaveValue("all");
    expect(screen.getByRole("link", { name: "All learners (1)" })).not.toHaveAttribute(
      "aria-current",
    );
  });

  it("searches and filters roster rows", async () => {
    const inactive = {
      ...ENROLLMENT,
      id: "e2",
      student_name: "Bob Example",
      state: "inactive",
      needs_review: false,
      review_changes: [],
    };
    stubApi({
      "/api/v1/courses/c1/roster/": paginated([ENROLLMENT, inactive]),
      "/api/v1/courses/c1/roster/staff/": paginated([STAFF]),
    });
    renderApp("/courses/c1/roster");

    await screen.findByText("Ada Lovelace");
    await userEvent.type(screen.getByLabelText("Search roster"), "ada");
    expect(screen.getByText("Ada Lovelace")).toBeInTheDocument();
    expect(screen.queryByText("Bob Example")).not.toBeInTheDocument();
    expect(screen.queryByText("Prof Canvas")).not.toBeInTheDocument();

    await userEvent.clear(screen.getByLabelText("Search roster"));
    await userEvent.selectOptions(screen.getByLabelText("Role"), "student");
    expect(screen.queryByText("Prof Canvas")).not.toBeInTheDocument();
    expect(screen.getByText("Ada Lovelace")).toBeInTheDocument();

    await userEvent.selectOptions(screen.getByLabelText("State"), "needs_review");
    expect(screen.getByText("Ada Lovelace")).toBeInTheDocument();
    expect(screen.queryByText("Bob Example")).not.toBeInTheDocument();
    expect(screen.getByText(/Showing 1 of 2 learners/)).toBeInTheDocument();
  });

  it("sorts roster rows by name format and header direction", async () => {
    const alex = {
      ...ENROLLMENT,
      id: "e1",
      student_name: "Alex Zulu",
      needs_review: false,
      review_changes: [],
    };
    const zulu = {
      ...ENROLLMENT,
      id: "e2",
      student_name: "Zulu Alpha",
      needs_review: false,
      review_changes: [],
    };
    stubApi({ "/api/v1/courses/c1/roster/": paginated([zulu, alex]) });
    renderApp("/courses/c1/roster");

    expect(
      await screen.findByRole("button", {
        name: "Name, sorted by first last, A–Z. Activate to sort Z–A",
      }),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText("Sort")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Sort names by")).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", {
        name: "Name format: first last. Activate to use last, first",
      }),
    ).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /Name/ })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );

    const rowOrder = () =>
      within(screen.getByRole("table"))
        .getAllByRole("row")
        .slice(1)
        .map((row) => row.textContent ?? "");
    const alexIndex = () => rowOrder().findIndex((text) => text.includes("Alex Zulu"));
    const zuluIndex = () => rowOrder().findIndex((text) => text.includes("Zulu Alpha"));
    expect(alexIndex()).toBeLessThan(zuluIndex());

    await userEvent.click(
      screen.getByRole("button", {
        name: "Name format: first last. Activate to use last, first",
      }),
    );
    expect(
      screen.getByRole("button", {
        name: "Name, sorted by last, first, A–Z. Activate to sort Z–A",
      }),
    ).toBeInTheDocument();
    const formattedAlexIndex = () =>
      rowOrder().findIndex((text) => text.includes("Zulu, Alex"));
    const formattedZuluIndex = () =>
      rowOrder().findIndex((text) => text.includes("Alpha, Zulu"));
    expect(formattedZuluIndex()).toBeLessThan(formattedAlexIndex());
    expect(screen.queryByText("Alex Zulu")).not.toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("button", {
        name: "Name, sorted by last, first, A–Z. Activate to sort Z–A",
      }),
    );
    expect(
      screen.getByRole("button", {
        name: "Name, sorted by last, first, Z–A. Activate to sort A–Z",
      }),
    ).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /Name/ })).toHaveAttribute(
      "aria-sort",
      "descending",
    );
    expect(formattedAlexIndex()).toBeLessThan(formattedZuluIndex());

    await userEvent.type(screen.getByLabelText("Search roster"), "Zulu, Alex");
    expect(screen.getByText("Zulu, Alex")).toBeInTheDocument();
    expect(screen.queryByText("Alpha, Zulu")).not.toBeInTheDocument();
  });

  it("paginates learner roster rows", async () => {
    const many = Array.from({ length: 51 }, (_, index) => ({
      ...ENROLLMENT,
      id: `e${index + 1}`,
      student_name: index === 50 ? "Zed Last" : `Student ${String(index + 1).padStart(2, "0")}`,
      needs_review: false,
      review_changes: [],
    }));
    stubApi({ "/api/v1/courses/c1/roster/": paginated(many) });
    renderApp("/courses/c1/roster");

    await screen.findByText("Student 01");
    expect(screen.queryByText("Zed Last")).not.toBeInTheDocument();
    expect(screen.getByText(/Page 1 of 2/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Next/ }));
    expect(await screen.findByText("Zed Last")).toBeInTheDocument();
    expect(screen.getByText(/Page 2 of 2/)).toBeInTheDocument();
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
        const body = url.includes("/roster/observers/")
          ? []
          : url.includes("page=2")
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

  it("focuses the join-request target after asynchronous loading finishes", async () => {
    let resolveRegistrations!: (response: Response) => void;
    const registrationsPromise = new Promise<Response>((resolve) => {
      resolveRegistrations = resolve;
    });
    stubApi({
      "/api/v1/courses/c1/registrations/": registrationsPromise,
    });
    const scrollIntoView = vi.fn();
    HTMLElement.prototype.scrollIntoView = scrollIntoView;

    renderApp("/courses/c1/roster#student-join-requests");
    expect(await screen.findByText("Loading join requests…")).toBeInTheDocument();
    expect(scrollIntoView).not.toHaveBeenCalled();

    resolveRegistrations(jsonResponse(paginated([])));
    const heading = await screen.findByText("Student join requests");
    await waitFor(() => expect(scrollIntoView).toHaveBeenCalledTimes(1));
    const target = heading.closest("section");
    expect(target).not.toBeNull();
    expect(target).toHaveFocus();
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
        name: "Roster enrollment for Claimed Student (student@example.com)",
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
    expect(
      screen.getByRole("link", {
        name: "Help: student join invites in Courses, roles, and joining",
      }),
    ).toHaveAttribute("href", "/help/courses-and-roles#joining-a-course-students");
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
    // The default all-staff roster policy lets TAs add learner rows, but the
    // dialog still withholds course-staff roles because those create course access.
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Add person" }));
    const dialog = screen.getByRole("dialog", { name: "Add person to roster" });
    const roleSelect = within(dialog).getByLabelText(/^Role/);
    expect(within(roleSelect).queryByRole("option", { name: "Student" })).not.toBeNull();
    expect(within(roleSelect).queryByRole("option", { name: "Teaching assistant" })).toBeNull();
    expect(within(roleSelect).queryByRole("option", { name: "Instructor" })).toBeNull();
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

  it("lets an instructor manually add a marked student roster row", async () => {
    const { posts } = stubApiWithManualAdd();
    const user = userEvent.setup();
    renderApp("/courses/c1/roster");

    await user.click(await screen.findByRole("button", { name: "Add person" }));
    const dialog = screen.getByRole("dialog", { name: "Add person to roster" });
    expect(within(dialog).getByLabelText(/^Name/)).toBeInTheDocument();
    expect(within(dialog).getByLabelText(/^Role/)).toHaveValue("student");

    await user.type(within(dialog).getByLabelText(/^Name/), "Alex Doe");
    await user.type(
      within(dialog).getByLabelText(/Email \(login ID\)/),
      "Alex@Example.com",
    );
    await user.type(within(dialog).getByLabelText(/SIS ID/), "00000001");
    await user.click(within(dialog).getByRole("button", { name: "Add person" }));

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body).toEqual({
      name: "Alex Doe",
      role: "student",
      email: "Alex@Example.com",
      sis_user_id: "00000001",
    });
    expect(
      await screen.findByText(
        "Manual student roster row added. No login account was created.",
      ),
    ).toBeInTheDocument();
    expect(await screen.findByText("Alex Doe")).toBeInTheDocument();
    expect(screen.getAllByText("Manual").length).toBeGreaterThan(0);
    expect(screen.queryByText("manual-test-id")).not.toBeInTheDocument();
  });

  it("adds staff through the manual dialog and reports reset delivery", async () => {
    const { posts } = stubApiWithManualAdd();
    const user = userEvent.setup();
    renderApp("/courses/c1/roster");

    await user.click(await screen.findByRole("button", { name: "Add person" }));
    const dialog = screen.getByRole("dialog", { name: "Add person to roster" });
    await user.type(within(dialog).getByLabelText(/^Name/), "Sam Teacher");
    await user.selectOptions(within(dialog).getByLabelText(/^Role/), "ta");
    await user.type(
      within(dialog).getByLabelText(/Email \(login ID\)/),
      "sam@example.com",
    );
    expect(
      within(dialog).getByText(/emails a reset link; existing accounts keep/),
    ).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Add person" }));

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body.role).toBe("ta");
    expect(
      await screen.findByText(
        "Teaching assistant added. A password-reset email was queued for the new account.",
      ),
    ).toBeInTheDocument();
    expect(await screen.findByText("Sam Teacher")).toBeInTheDocument();
  });

  it("maps manual-add API validation errors to the matching controls", async () => {
    stubApiWithManualAdd({
      postStatus: 400,
      postBody: {
        code: "validation_error",
        detail: "Validation failed.",
        request_id: "t",
        field_errors: { email: ["A roster row already uses this login ID."] },
      },
    });
    const user = userEvent.setup();
    renderApp("/courses/c1/roster");

    await user.click(await screen.findByRole("button", { name: "Add person" }));
    const dialog = screen.getByRole("dialog", { name: "Add person to roster" });
    await user.type(within(dialog).getByLabelText(/^Name/), "Alex Doe");
    await user.type(
      within(dialog).getByLabelText(/Email \(login ID\)/),
      "ada@example.com",
    );
    await user.click(within(dialog).getByRole("button", { name: "Add person" }));

    const emailInput = await within(dialog).findByLabelText(/Email \(login ID\)/);
    expect(emailInput).toHaveAttribute("aria-invalid", "true");
    expect(
      await within(dialog).findByText("A roster row already uses this login ID."),
    ).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "Add person to roster" })).toBeInTheDocument();
  });

  it("edits a manual student roster row", async () => {
    const { mutations } = stubApiWithRosterManagement();
    const user = userEvent.setup();
    renderApp("/courses/c1/roster");

    const row = (await screen.findByText("Ada Lovelace")).closest("tr");
    expect(row).not.toBeNull();
    await user.click(within(row as HTMLElement).getByRole("button", { name: "Edit" }));
    const dialog = screen.getByRole("dialog", { name: "Edit manual student" });
    const nameInput = within(dialog).getByLabelText(/^Name/);
    await user.clear(nameInput);
    await user.type(nameInput, "Corrected Person");
    const emailInput = within(dialog).getByLabelText(/Email \(login ID\)/);
    await user.clear(emailInput);
    await user.type(emailInput, "corrected@example.com");
    const sisInput = within(dialog).getByLabelText(/SIS ID/);
    await user.clear(sisInput);
    await user.type(sisInput, "00000002");
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(mutations).toHaveLength(1));
    expect(mutations[0]).toMatchObject({
      method: "PATCH",
      url: "/api/v1/courses/c1/roster/enrollments/e1/",
      body: {
        name: "Corrected Person",
        email: "corrected@example.com",
        sis_user_id: "00000002",
      },
    });
    expect(await screen.findByText("Manual student roster row updated.")).toBeInTheDocument();
    expect(await screen.findByText("Corrected Person")).toBeInTheDocument();
  });

  it("locks provider student editing but confirms delete-and-deactivate", async () => {
    const { mutations } = stubApiWithRosterManagement({
      enrollment: { manually_added: false, provider_user_id: "42" },
    });
    const user = userEvent.setup();
    renderApp("/courses/c1/roster");

    const row = (await screen.findByText("Ada Lovelace")).closest("tr");
    expect(row).not.toBeNull();
    expect(within(row as HTMLElement).queryByRole("button", { name: "Edit" })).toBeNull();
    await user.click(within(row as HTMLElement).getByRole("button", { name: "Delete" }));
    const dialog = screen.getByRole("dialog", { name: "Remove Ada Lovelace?" });
    expect(within(dialog).getByText(/marks the row inactive/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Remove person" }));

    await waitFor(() => expect(mutations).toHaveLength(1));
    expect(mutations[0]).toMatchObject({
      method: "DELETE",
      url: "/api/v1/courses/c1/roster/enrollments/e1/",
      body: null,
    });
    expect(
      await screen.findByText(
        "Ada Lovelace was marked inactive because grading or workflow history references this roster row.",
      ),
    ).toBeInTheDocument();
  });

  it("edits a member staff role and manual course SIS ID", async () => {
    const { mutations } = stubApiWithRosterManagement({
      members: [
        {
          ...MEMBER,
          user: { id: "u1", email: "owner@example.com", first_name: "Ivy", last_name: "Instructor" },
          manually_added: true,
          sis_user_id: "00000003",
        },
      ],
    });
    const user = userEvent.setup();
    renderApp("/courses/c1/roster");

    const row = (await screen.findByText("Ivy Instructor")).closest("tr");
    expect(row).not.toBeNull();
    await user.click(within(row as HTMLElement).getByRole("button", { name: "Edit" }));
    const dialog = screen.getByRole("dialog", { name: "Edit staff role" });
    await user.selectOptions(within(dialog).getByLabelText(/^Role/), "ta");
    const sisInput = within(dialog).getByLabelText(/SIS ID/);
    await user.clear(sisInput);
    await user.type(sisInput, "00000004");
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(mutations).toHaveLength(1));
    expect(mutations[0]).toMatchObject({
      method: "PATCH",
      url: "/api/v1/courses/c1/members/m1/",
      body: { role: "ta", sis_user_id: "00000004" },
    });
    expect(await screen.findByText("Staff roster row updated.")).toBeInTheDocument();
  });

  it("deletes a merged staff person through one atomic member removal", async () => {
    const { mutations } = stubApiWithRosterManagement({
      staff: [{ ...STAFF, login_id: "owner@example.com" }],
      members: [MEMBER],
    });
    const user = userEvent.setup();
    renderApp("/courses/c1/roster");

    const row = (await screen.findByText("Prof Canvas")).closest("tr");
    expect(row).not.toBeNull();
    await user.click(within(row as HTMLElement).getByRole("button", { name: "Delete" }));
    const dialog = screen.getByRole("dialog", { name: "Remove Prof Canvas?" });
    await user.click(within(dialog).getByRole("button", { name: "Remove person" }));

    await waitFor(() => expect(mutations).toHaveLength(1));
    expect(mutations[0]).toMatchObject({
      method: "DELETE",
      url: "/api/v1/courses/c1/members/m1/",
      body: null,
    });
    expect(mutations[0].url).not.toContain("/roster/staff/");
    expect(
      await screen.findByText(
        "Prof Canvas was removed from the course roster. LMS sync may re-import provider rows.",
      ),
    ).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText("Prof Canvas")).not.toBeInTheDocument());
  });


  it("edits and deletes an unlinked provider staff cache row", async () => {
    const { mutations } = stubApiWithRosterManagement({ staff: [STAFF], members: [] });
    const user = userEvent.setup();
    renderApp("/courses/c1/roster");

    const row = (await screen.findByText("Prof Canvas")).closest("tr");
    expect(row).not.toBeNull();
    await user.click(within(row as HTMLElement).getByRole("button", { name: "Edit" }));
    const dialog = screen.getByRole("dialog", { name: "Edit staff role" });
    expect(within(dialog).getByText(/does not grant course access/)).toBeInTheDocument();
    await user.selectOptions(within(dialog).getByLabelText(/^Role/), "ta");
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(mutations).toHaveLength(1));
    expect(mutations[0]).toMatchObject({
      method: "PATCH",
      url: "/api/v1/courses/c1/roster/staff/st1/",
      body: { role: "ta" },
    });
    expect(await screen.findByText("Staff roster row updated.")).toBeInTheDocument();

    const updatedRow = (await screen.findByText("Prof Canvas")).closest("tr");
    expect(updatedRow).not.toBeNull();
    await user.click(within(updatedRow as HTMLElement).getByRole("button", { name: "Delete" }));
    const deleteDialog = screen.getByRole("dialog", { name: "Remove Prof Canvas?" });
    await user.click(within(deleteDialog).getByRole("button", { name: "Remove person" }));
    await waitFor(() => expect(mutations).toHaveLength(2));
    expect(mutations[1]).toMatchObject({
      method: "DELETE",
      url: "/api/v1/courses/c1/roster/staff/st1/",
      body: null,
    });
    expect(
      await screen.findByText(
        "Prof Canvas was removed from the course roster. LMS sync may re-import provider rows.",
      ),
    ).toBeInTheDocument();
  });
});
