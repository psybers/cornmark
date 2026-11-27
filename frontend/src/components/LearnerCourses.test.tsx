import { act, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LearnerCourses } from "./LearnerCourses";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const APPROVED_LINK = {
  id: "9",
  course_id: "c1",
  course_name: "Biology 101",
  status: "approved",
  auto_approved: false,
  enrollment_id: "3",
  student_name: "Roster Student",
  enrollment_state: "active",
  decided_at: "2026-01-02T00:00:00Z",
  created_at: "2026-01-01T00:00:00Z",
};

const PENDING_LINK = {
  ...APPROVED_LINK,
  id: "10",
  course_id: "c2",
  course_name: "Chemistry 201",
  status: "pending",
  enrollment_id: null,
  student_name: null,
  enrollment_state: null,
  decided_at: null,
};

const APPROVED_REGISTRATION = {
  id: "7",
  email: "student@example.com",
  name: "Claimed Student",
  status: "approved",
  course_links: [APPROVED_LINK],
  decided_by_email: "instructor@example.com",
  decided_at: "2026-01-02T00:00:00Z",
  created_at: "2026-01-01T00:00:00Z",
};

function stubFetch(registration: unknown) {
  return vi.fn().mockImplementation((url: string) => {
    if (url === "/api/v1/learner/registration/") {
      return Promise.resolve(
        typeof registration === "number"
          ? jsonResponse(
              { code: "not_found", detail: "nf", request_id: "" },
              registration,
            )
          : jsonResponse(registration),
      );
    }
    return Promise.resolve(
      jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404),
    );
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("LearnerCourses", () => {
  it("lists approved and pending course links with status badges", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch({
        ...APPROVED_REGISTRATION,
        course_links: [APPROVED_LINK, PENDING_LINK],
      }),
    );
    render(
      <MemoryRouter>
        <LearnerCourses />
      </MemoryRouter>,
    );

    expect(
      await screen.findByRole("heading", { name: "Your courses" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Biology 101")).toBeInTheDocument();
    expect(screen.getByText("Approved")).toBeInTheDocument();
    expect(screen.getByText("Chemistry 201")).toBeInTheDocument();
    expect(screen.getByText("Pending")).toBeInTheDocument();
    // Only the approved, active link is navigable.
    expect(
      screen.getByRole("link", { name: "Biology 101" }),
    ).toHaveAttribute("href", "/learner/courses/c1/code-projects");
    expect(
      screen.queryByRole("link", { name: "Chemistry 201" }),
    ).not.toBeInTheDocument();
  });

  it("shows the roster name and inactive note on approved links", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch({
        ...APPROVED_REGISTRATION,
        course_links: [
          { ...APPROVED_LINK, enrollment_state: "inactive" },
        ],
      }),
    );
    render(
      <MemoryRouter>
        <LearnerCourses />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Roster Student")).toBeInTheDocument();
    expect(screen.getByText("(roster inactive)")).toBeInTheDocument();
    // Inactive roster links are not navigable.
    expect(
      screen.queryByRole("link", { name: "Biology 101" }),
    ).not.toBeInTheDocument();
  });

  it("badges rejected and revoked links without making them navigable", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch({
        ...APPROVED_REGISTRATION,
        course_links: [
          { ...APPROVED_LINK, status: "rejected", enrollment_state: null },
          { ...PENDING_LINK, id: "11", status: "revoked" },
        ],
      }),
    );
    render(
      <MemoryRouter>
        <LearnerCourses />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Rejected")).toBeInTheDocument();
    expect(screen.getByText("Revoked")).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Biology 101" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Chemistry 201" }),
    ).not.toBeInTheDocument();
  });

  it("keeps the invite-code prompt below the list", async () => {
    vi.stubGlobal("fetch", stubFetch(APPROVED_REGISTRATION));
    render(
      <MemoryRouter>
        <LearnerCourses />
      </MemoryRouter>,
    );

    const prompt = await screen.findByText(/Joining another course\?/);
    expect(
      screen.getByRole("link", { name: "Enter its invite code" }),
    ).toHaveAttribute("href", "/join");
    expect(prompt).toHaveTextContent("Joining another course?");
  });

  it("shows an empty state when the learner has no course links", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch({ ...APPROVED_REGISTRATION, course_links: [] }),
    );
    render(
      <MemoryRouter>
        <LearnerCourses />
      </MemoryRouter>,
    );

    expect(await screen.findByText("No courses yet")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Enter its invite code" }),
    ).toBeInTheDocument();
  });

  it("renders nothing for staff/unregistered users (404)", async () => {
    const fetchMock = stubFetch(404);
    vi.stubGlobal("fetch", fetchMock);
    const { container } = render(
      <MemoryRouter>
        <LearnerCourses />
      </MemoryRouter>,
    );

    await waitFor(() =>
      expect(
        (fetchMock.mock.calls as unknown as [string][]).some(
          ([url]) => url === "/api/v1/learner/registration/",
        ),
      ).toBe(true),
    );
    await act(async () => {
      await Promise.resolve();
    });
    expect(container).toBeEmptyDOMElement();
  });

  it("shows an error state with retry on transient failure", async () => {
    vi.stubGlobal("fetch", stubFetch(500));
    render(
      <MemoryRouter>
        <LearnerCourses />
      </MemoryRouter>,
    );

    expect(
      await screen.findByText("Could not load your courses"),
    ).toBeInTheDocument();
  });
});
