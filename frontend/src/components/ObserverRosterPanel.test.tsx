import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ObserverRosterPanel } from "./ObserverRosterPanel";
import type { CourseObserverGrant, RosterEnrollment } from "../api/client";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const STUDENTS: RosterEnrollment[] = [
  {
    id: "51",
    student_name: "Alex Doe",
    provider_user_id: "s1",
    sis_user_id: "",
    login_id: "",
    manually_added: false,
    section: "",
    state: "active",
    needs_review: false,
    review_changes: [],
    last_synced_at: null,
  },
  {
    id: "52",
    student_name: "Blake Doe",
    provider_user_id: "s2",
    sis_user_id: "",
    login_id: "",
    manually_added: false,
    section: "",
    state: "active",
    needs_review: false,
    review_changes: [],
    last_synced_at: null,
  },
];

afterEach(() => vi.unstubAllGlobals());

describe("ObserverRosterPanel", () => {
  it("submits instructor-selected observer targets", async () => {
    const posts: Record<string, unknown>[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "csrf" }));
        if (url === "/api/v1/courses/1/roster/observers/" && init?.method === "POST") {
          posts.push(JSON.parse(String(init.body)) as Record<string, unknown>);
          return Promise.resolve(
            jsonResponse(
              {
                grant: {
                  id: "9",
                  user_name: "Sam Observer",
                  user_email: "observer@example.com",
                  source: "manual",
                  state: "active",
                  provider_user_id: "",
                  provider_name: "",
                  targets: [{ enrollment_id: 52, student_name: "Blake Doe" }],
                  last_synced_at: null,
                  created_at: "2026-01-01T00:00:00Z",
                  updated_at: "2026-01-01T00:00:00Z",
                },
                account_created: true,
                password_reset_queued: true,
              },
              201,
            ),
          );
        }
        return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
      }),
    );
    const onChanged = vi.fn();
    const onMessage = vi.fn();
    render(
      <MemoryRouter>
        <ObserverRosterPanel
          courseId="1"
          grants={[]}
          activeStudents={STUDENTS}
          onChanged={onChanged}
          onMessage={onMessage}
        />
      </MemoryRouter>,
    );

    expect(
      screen.getByRole("link", { name: "Help: managing observer access in Courses, roles, and joining" }),
    ).toHaveAttribute("href", "/help/courses-and-roles#observers");

    await userEvent.click(screen.getByRole("button", { name: "Add observer" }));
    await userEvent.type(screen.getByLabelText("Observer name"), "Sam Observer");
    await userEvent.type(screen.getByLabelText("Observer email"), "observer@example.com");
    await userEvent.click(screen.getByRole("checkbox", { name: "Blake Doe" }));
    await userEvent.click(screen.getByRole("button", { name: /^Add observer$/ }));

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toEqual({
      name: "Sam Observer",
      email: "observer@example.com",
      enrollment_ids: [52],
    });
    expect(onChanged).toHaveBeenCalled();
    expect(onMessage).toHaveBeenCalledWith(
      "Observer added. A password-reset email was queued for the new account.",
    );
  });
});


function providerGrant(overrides: Partial<CourseObserverGrant> = {}): CourseObserverGrant {
  return {
    id: "12",
    user_name: "Sam Observer",
    user_email: "observer@example.com",
    source: "provider",
    state: "active",
    provider_user_id: "po1",
    provider_name: "Sam Observer",
    targets: [],
    last_synced_at: "2026-01-01T00:00:00Z",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

describe("LMS observer target editing", () => {
  it("lets an instructor assign students to a provider observer", async () => {
    const patches: Record<string, unknown>[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "csrf" }));
        if (url === "/api/v1/courses/1/roster/observers/12/" && init?.method === "PATCH") {
          patches.push(JSON.parse(String(init.body)) as Record<string, unknown>);
          return Promise.resolve(jsonResponse(providerGrant({
            targets: [{ enrollment_id: 52, student_name: "Blake Doe" }],
          })));
        }
        return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
      }),
    );
    const onChanged = vi.fn();
    const onMessage = vi.fn();
    render(
      <MemoryRouter>
        <ObserverRosterPanel
          courseId="1"
          grants={[providerGrant()]}
          activeStudents={STUDENTS}
          onChanged={onChanged}
          onMessage={onMessage}
        />
      </MemoryRouter>,
    );

    expect(screen.getByText("No active students selected")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Revoke" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Edit students" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Blake Doe" }));
    await userEvent.click(screen.getByRole("button", { name: "Save students" }));

    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toEqual({ enrollment_ids: [52] });
    expect(onChanged).toHaveBeenCalled();
    expect(onMessage).toHaveBeenCalledWith("Observer student selection updated.");
  });

  it("allows clearing the selection back to no observed students", async () => {
    const patches: Record<string, unknown>[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "csrf" }));
        if (url === "/api/v1/courses/1/roster/observers/12/" && init?.method === "PATCH") {
          patches.push(JSON.parse(String(init.body)) as Record<string, unknown>);
          return Promise.resolve(jsonResponse(providerGrant()));
        }
        return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
      }),
    );
    render(
      <MemoryRouter>
        <ObserverRosterPanel
          courseId="1"
          grants={[providerGrant({
            targets: [{ enrollment_id: 51, student_name: "Alex Doe" }],
          })]}
          activeStudents={STUDENTS}
          onChanged={vi.fn()}
          onMessage={vi.fn()}
        />
      </MemoryRouter>,
    );

    await userEvent.click(screen.getByRole("button", { name: "Edit students" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Alex Doe" }));
    expect(screen.getByRole("button", { name: "Save students" })).toBeEnabled();
    await userEvent.click(screen.getByRole("button", { name: "Save students" }));

    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toEqual({ enrollment_ids: [] });
  });

  it("does not offer local editing for an inactive provider observer", () => {
    render(
      <MemoryRouter>
        <ObserverRosterPanel
          courseId="1"
          grants={[providerGrant({ state: "inactive" })]}
          activeStudents={STUDENTS}
          onChanged={vi.fn()}
          onMessage={vi.fn()}
        />
      </MemoryRouter>,
    );

    expect(screen.queryByRole("button", { name: "Edit students" })).not.toBeInTheDocument();
  });
});
