import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { StudentRegistrationQueue } from "./StudentRegistrationQueue";
import type { RosterEnrollment } from "../api/client";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const ENROLLMENTS: RosterEnrollment[] = [
  {
    id: "11",
    student_name: "Ada Lovelace",
    provider_user_id: "42",
    sis_user_id: "S00001",
    login_id: "student@example.com",
    manually_added: false,
    section: "",
    state: "active",
    needs_review: false,
    review_changes: [],
    last_synced_at: "2026-01-01T00:00:00Z",
  },
  {
    id: "13",
    student_name: "Ada Lovelace",
    provider_user_id: "44",
    sis_user_id: "00999",
    login_id: "ada-second@example.com",
    manually_added: true,
    section: "Section A",
    state: "active",
    needs_review: false,
    review_changes: [],
    last_synced_at: "2026-01-01T00:00:00Z",
  },
  {
    id: "12",
    student_name: "Grace Hopper",
    provider_user_id: "43",
    sis_user_id: "00456",
    login_id: "grace",
    manually_added: false,
    section: "",
    state: "inactive",
    needs_review: false,
    review_changes: [],
    last_synced_at: "2026-01-01T00:00:00Z",
  },
];

const PENDING = {
  id: "5",
  email: "student@example.com",
  name: "Claimed Student",
  student_id: "S00001",
  status: "pending",
  auto_approved: false,
  enrollment: null,
  decided_by_email: null,
  decided_at: null,
  created_at: "2026-01-03T10:00:00Z",
};

const APPROVED = {
  id: "6",
  email: "approved@example.com",
  name: "Approved Student",
  student_id: "S00002",
  status: "approved",
  auto_approved: false,
  enrollment: {
    id: "11",
    student_name: "Ada Lovelace",
    state: "active",
  },
  decided_by_email: "instructor@example.com",
  decided_at: "2026-01-04T10:00:00Z",
  created_at: "2026-01-02T10:00:00Z",
};

const REVOKED = {
  ...APPROVED,
  id: "7",
  email: "revoked@example.com",
  name: "Revoked Student",
  status: "revoked",
};

interface StubOptions {
  registrations?: unknown[];
  listStatus?: number;
  actionStatus?: number;
}

function stubFetch(options: StubOptions = {}) {
  const registrations = options.registrations ?? [PENDING];
  const posts: { url: string; body: unknown }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/courses/c1/registrations/" && (!init?.method || init.method === "GET")) {
      if (options.listStatus && options.listStatus !== 200) {
        return Promise.resolve(
          jsonResponse(
            { code: "forbidden", detail: "denied", request_id: "" },
            options.listStatus,
          ),
        );
      }
      return Promise.resolve(
        jsonResponse({
          count: registrations.length,
          next: null,
          previous: null,
          results: registrations,
        }),
      );
    }
    const action = url.match(
      /\/api\/v1\/courses\/c1\/registrations\/\d+\/(approve|reject|revoke)\//,
    );
    if (action && init?.method === "POST") {
      posts.push({
        url,
        body: init.body ? JSON.parse(String(init.body)) : null,
      });
      if (options.actionStatus && options.actionStatus !== 200) {
        return Promise.resolve(
          jsonResponse(
            {
              code: "conflict",
              detail: "This registration is no longer pending.",
              request_id: "r1",
            },
            options.actionStatus,
          ),
        );
      }
      return Promise.resolve(jsonResponse(registrations[0] ?? PENDING));
    }
    return Promise.resolve(
      jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return { fetchMock, posts };
}

function renderQueue(
  hasLms = true,
  onChanged?: () => void,
  enrollments: RosterEnrollment[] = ENROLLMENTS,
) {
  return render(
    <StudentRegistrationQueue
      courseId="c1"
      enrollments={enrollments}
      hasLms={hasLms}
      onChanged={onChanged}
    />,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("StudentRegistrationQueue", () => {
  it("lists pending join requests with claimed name, email, and submitted time", async () => {
    stubFetch();
    renderQueue();

    expect(await screen.findByText("Claimed Student")).toBeInTheDocument();
    expect(screen.getByText("student@example.com")).toBeInTheDocument();
    expect(screen.getByText("S00001")).toBeInTheDocument();
    expect(screen.getByText("1 pending · 0 decided for this course")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Approve" }),
    ).toBeDisabled();
  });

  it("shows searchable roster identifiers and persistent claim comparison evidence", async () => {
    const user = userEvent.setup();
    stubFetch();
    renderQueue();

    expect(
      await screen.findByRole("option", {
        name: /Ada Lovelace · login ID student@example\.com · SIS ID S00001 · provider ID 42 · section not recorded · provider · active · evidence: email exact in login ID, student ID exact in SIS ID/,
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("option", {
        name: /Ada Lovelace · login ID ada-second@example\.com · SIS ID 00999 · provider ID 44 · section Section A · manual · active/,
      }),
    ).toBeInTheDocument();

    const search = screen.getByRole("searchbox", {
      name: "Search roster candidates for Claimed Student (student@example.com)",
    });
    await user.type(search, "s00001");
    expect(
      screen.getByText("1 of 2 active candidates match the search."),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("option", { name: /ada-second@example\.com/ }),
    ).not.toBeInTheDocument();

    await user.selectOptions(
      screen.getByRole("combobox", { name: "Roster enrollment for Claimed Student (student@example.com)" }),
      "11",
    );
    expect(
      screen.getByText(/claim student@example\.com; roster login ID student@example\.com; roster SIS ID S00001 — exact match in login ID/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/claim S00001; roster login ID student@example\.com; roster SIS ID S00001 — exact match in SIS ID/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Match evidence is informational only; it does not infer or confirm identity/),
    ).toBeInTheDocument();
    const comparison = screen.getByRole("group", {
      name: "Selected roster comparison for Claimed Student (student@example.com)",
    });
    expect(
      within(comparison).getByText(/provider ID 42 · section not recorded · provider · active/),
    ).toBeInTheDocument();

    await user.clear(search);
    await user.type(search, "no matching roster row");
    expect(
      screen.getByText(
        "0 of 2 active candidates match the search; the current selection remains available.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("combobox", {
        name: "Roster enrollment for Claimed Student (student@example.com)",
      }),
    ).toHaveValue("11");
    expect(
      screen.getByRole("group", {
        name: "Selected roster comparison for Claimed Student (student@example.com)",
      }),
    ).toBeInTheDocument();

    await user.clear(search);
    await user.selectOptions(
      screen.getByRole("combobox", { name: "Roster enrollment for Claimed Student (student@example.com)" }),
      "13",
    );
    expect(
      screen.getByText(/claim student@example\.com; roster login ID ada-second@example\.com; roster SIS ID 00999 — different values/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/claim S00001; roster login ID ada-second@example\.com; roster SIS ID 00999 — different values/),
    ).toBeInTheDocument();
  });

  it("shows ADR 0110 cross-field identifier evidence without auto-selecting it", async () => {
    const user = userEvent.setup();
    stubFetch();
    renderQueue(true, undefined, [
      {
        ...ENROLLMENTS[0],
        login_id: "S00001",
        sis_user_id: "institutional-id",
      },
    ]);

    expect(
      await screen.findByRole("option", {
        name: /evidence: student ID exact in login ID/,
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("combobox", { name: "Roster enrollment for Claimed Student (student@example.com)" }),
    ).toHaveValue("");
    expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled();

    await user.selectOptions(
      screen.getByRole("combobox", { name: "Roster enrollment for Claimed Student (student@example.com)" }),
      "11",
    );
    expect(
      screen.getByText(/claim S00001; roster login ID S00001; roster SIS ID institutional-id — exact match in login ID/),
    ).toBeInTheDocument();
  });

  it("shows partial identifier evidence but ignores substrings shorter than three characters", async () => {
    const user = userEvent.setup();
    stubFetch();
    renderQueue(true, undefined, [
      {
        ...ENROLLMENTS[0],
        login_id: "prefix-student@example.com",
        sis_user_id: "S0",
      },
    ]);

    expect(
      await screen.findByRole("option", {
        name: /evidence: email partial in login ID/,
      }),
    ).toBeInTheDocument();
    await user.selectOptions(
      screen.getByRole("combobox", {
        name: "Roster enrollment for Claimed Student (student@example.com)",
      }),
      "11",
    );
    expect(
      screen.getByText(/claim student@example\.com; roster login ID prefix-student@example\.com; roster SIS ID S0 — partial match in login ID/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/claim S00001; roster login ID prefix-student@example\.com; roster SIS ID S0 — different values/),
    ).toBeInTheDocument();
  });

  it("marks comparison fields missing when either side has no value", async () => {
    const user = userEvent.setup();
    stubFetch();
    renderQueue(true, undefined, [
      {
        ...ENROLLMENTS[0],
        sis_user_id: "",
        login_id: "",
      },
    ]);

    await user.selectOptions(
      await screen.findByRole("combobox", { name: "Roster enrollment for Claimed Student (student@example.com)" }),
      "11",
    );
    expect(
      screen.getByText(/claim student@example\.com; roster login ID not recorded; roster SIS ID not recorded — missing value — cannot compare/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/claim S00001; roster login ID not recorded; roster SIS ID not recorded — missing value — cannot compare/),
    ).toBeInTheDocument();
  });

  it("keeps approve disabled until an enrollment is explicitly selected", async () => {
    const user = userEvent.setup();
    const { posts } = stubFetch();
    renderQueue();

    const approve = await screen.findByRole("button", { name: "Approve" });
    expect(approve).toBeDisabled();

    // Inactive enrollments are not selectable link targets.
    const select = screen.getByRole("combobox", {
      name: "Roster enrollment for Claimed Student (student@example.com)",
    });
    expect(
      screen.queryByRole("option", { name: /Grace Hopper/ }),
    ).not.toBeInTheDocument();

    await user.selectOptions(select, "11");
    expect(approve).toBeEnabled();
    await user.click(approve);

    await waitFor(() =>
      expect(
        posts.some((p) => p.url.endsWith("/registrations/5/approve/")),
      ).toBe(true),
    );
  });

  it("posts the chosen enrollment_id on approve", async () => {
    const user = userEvent.setup();
    const { posts } = stubFetch();
    renderQueue();

    await user.selectOptions(
      await screen.findByRole("combobox", {
        name: "Roster enrollment for Claimed Student (student@example.com)",
      }),
      "11",
    );
    await user.click(screen.getByRole("button", { name: "Approve" }));

    await waitFor(() =>
      expect(
        posts.some(
          (p) =>
            p.url.endsWith("/registrations/5/approve/") &&
            (p.body as { enrollment_id?: number }).enrollment_id === 11,
        ),
      ).toBe(true),
    );
  });

  it("requires a second click to reject a pending join request", async () => {
    const user = userEvent.setup();
    const { posts } = stubFetch();
    renderQueue();

    await user.click(await screen.findByRole("button", { name: "Reject" }));
    expect(posts).toHaveLength(0);
    expect(screen.getByText("Reject this join request?")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Confirm reject" }));
    await waitFor(() =>
      expect(posts.some((p) => p.url.endsWith("/registrations/5/reject/"))).toBe(
        true,
      ),
    );
  });

  it("shows decided join requests and revokes an approved link after confirmation", async () => {
    const user = userEvent.setup();
    const { posts } = stubFetch({ registrations: [APPROVED, REVOKED] });
    renderQueue();

    expect(await screen.findByText("Approved Student")).toBeInTheDocument();
    expect(screen.getByText("Revoked Student")).toBeInTheDocument();
    // Approved and revoked rows both show their linked enrollment.
    expect(screen.getAllByText("Ada Lovelace")).toHaveLength(2);

    // Approved rows offer revoke behind an inline confirmation; revoked rows do not.
    const revokeButtons = screen.getAllByRole("button", { name: "Revoke" });
    expect(revokeButtons).toHaveLength(1);
    await user.click(revokeButtons[0]);
    expect(posts).toHaveLength(0);

    await user.click(screen.getByRole("button", { name: "Confirm revoke" }));
    await waitFor(() =>
      expect(posts.some((p) => p.url.endsWith("/registrations/6/revoke/"))).toBe(
        true,
      ),
    );
  });

  it("sorts decided join requests from most to least recent decided time", async () => {
    const older = {
      ...APPROVED,
      id: "8",
      email: "older@example.com",
      name: "Older Decided",
      decided_at: "2026-01-01T10:00:00Z",
    };
    const newer = {
      ...APPROVED,
      id: "9",
      email: "newer@example.com",
      name: "Newer Decided",
      decided_at: "2026-01-05T10:00:00Z",
    };
    stubFetch({ registrations: [older, newer] });
    renderQueue();

    expect(await screen.findByText("Newer Decided")).toBeInTheDocument();
    const rows = screen.getAllByRole("row").map((r) => r.textContent ?? "");
    const newerIndex = rows.findIndex((t) => t.includes("Newer Decided"));
    const olderIndex = rows.findIndex((t) => t.includes("Older Decided"));
    expect(newerIndex).toBeGreaterThanOrEqual(0);
    expect(olderIndex).toBeGreaterThan(newerIndex);
  });

  it("surfaces action conflicts inline and reloads", async () => {
    const user = userEvent.setup();
    stubFetch({ actionStatus: 409 });
    renderQueue();

    await user.selectOptions(
      await screen.findByRole("combobox", {
        name: "Roster enrollment for Claimed Student (student@example.com)",
      }),
      "11",
    );
    await user.click(screen.getByRole("button", { name: "Approve" }));

    expect(
      await screen.findByText("This registration is no longer pending."),
    ).toBeInTheDocument();
  });

  it("shows an error state when the list fails to load", async () => {
    stubFetch({ listStatus: 403 });
    renderQueue();

    expect(await screen.findByText("denied")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("notifies the parent via onChanged after a successful action", async () => {
    const user = userEvent.setup();
    const onChanged = vi.fn();
    stubFetch();
    renderQueue(true, onChanged);

    await user.selectOptions(
      await screen.findByRole("combobox", {
        name: "Roster enrollment for Claimed Student (student@example.com)",
      }),
      "11",
    );
    await user.click(screen.getByRole("button", { name: "Approve" }));

    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1));
  });

  it("shows an empty state when there are no join requests", async () => {
    stubFetch({ registrations: [] });
    renderQueue();

    expect(await screen.findByText("No join requests")).toBeInTheDocument();
  });

  it("approves without an enrollment pick on disconnected courses with no active rows", async () => {
    const user = userEvent.setup();
    const { posts } = stubFetch();
    renderQueue(false, undefined, []);

    expect(
      await screen.findByText(/approval adds the learner directly/),
    ).toBeInTheDocument();
    const approve = screen.getByRole("button", { name: "Approve" });
    expect(approve).toBeEnabled();
    await user.click(approve);

    await waitFor(() =>
      expect(
        posts.some(
          (p) =>
            p.url.endsWith("/registrations/5/approve/") &&
            (p.body as { enrollment_id?: number }).enrollment_id === undefined,
        ),
      ).toBe(true),
    );
  });

  it("lets disconnected courses explicitly link an existing active roster row", async () => {
    const user = userEvent.setup();
    const { posts } = stubFetch();
    const manualEnrollment: RosterEnrollment = {
      ...ENROLLMENTS[0],
      manually_added: true,
    };
    renderQueue(false, undefined, [manualEnrollment]);

    expect(
      await screen.findByText(/otherwise approval creates a new native row/),
    ).toBeInTheDocument();
    const approve = screen.getByRole("button", { name: "Approve" });
    expect(approve).toBeEnabled();

    await user.selectOptions(
      screen.getByRole("combobox", {
        name: "Roster enrollment for Claimed Student (student@example.com)",
      }),
      "11",
    );
    await user.click(approve);

    await waitFor(() =>
      expect(
        posts.some(
          (p) =>
            p.url.endsWith("/registrations/5/approve/") &&
            (p.body as { enrollment_id?: number }).enrollment_id === 11,
        ),
      ).toBe(true),
    );
  });
});
