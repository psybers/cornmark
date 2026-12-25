import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router";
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

const SECOND_APPROVED_LINK = {
  ...APPROVED_LINK,
  id: "11",
  course_id: "c2",
  course_name: "Chemistry 201",
  enrollment_id: "4",
  student_name: "Second Student",
};

const INACTIVE_APPROVED_LINK = {
  ...APPROVED_LINK,
  id: "12",
  course_id: "c3",
  course_name: "Inactive Course",
  enrollment_state: "inactive",
};

const PENDING_LINK = {
  ...APPROVED_LINK,
  id: "10",
  course_id: "c4",
  course_name: "Pending Course",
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

const BIOLOGY_EXAM = {
  id: 11,
  name: "Biology midterm",
  points_possible: "100.00",
  due_at: "2099-06-01T23:59:00Z",
  time_zone: "America/Chicago",
  grade_released: false,
};

const CHEMISTRY_EXAM = {
  ...BIOLOGY_EXAM,
  id: 12,
  name: "Chemistry final",
};

type CourseworkStub = {
  projects?: unknown;
  exams?: unknown;
  pdfs?: unknown;
  quizzes?: unknown;
};

function stubFetch(
  registration: unknown,
  coursework: Record<string, CourseworkStub> = {},
) {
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
    const match = url.match(
      /^\/api\/v1\/learner\/courses\/([^/]+)\/(code-projects|exams|assignments|quizzes)\/$/,
    );
    if (match) {
      const [, courseId, kind] = match;
      const stub = coursework[courseId]?.[kind as keyof CourseworkStub];
      const body =
        stub ??
        (kind === "quizzes" ? { quizzes: [] } : []);
      return Promise.resolve(jsonResponse(body));
    }
    return Promise.resolve(
      jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404),
    );
  });
}

function LocationProbe() {
  const location = useLocation();
  return (
    <output data-testid="location">
      {`${location.pathname}${location.search}`}
    </output>
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("LearnerCourses", () => {
  it("shows approved and pending courses as tabs", async () => {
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
    const biologyTab = screen.getByRole("tab", { name: "Biology 101" });
    expect(biologyTab).toHaveAttribute("aria-selected", "true");
    const pendingTab = screen.getByRole("tab", { name: "Pending Course" });
    expect(pendingTab).toHaveAttribute("aria-selected", "false");
    expect(screen.queryByText("Other course links")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Biology 101" }),
    ).not.toBeInTheDocument();
  });

  it("shows the pending panel for a pending tab and confirms cancellation", async () => {
    const pendingRegistration = {
      ...APPROVED_REGISTRATION,
      course_links: [APPROVED_LINK, PENDING_LINK],
    };
    const cancelledLink = { ...PENDING_LINK, status: "cancelled" };
    let cancelled = false;
    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "test-token" }));
      }
      if (url === "/api/v1/learner/registration/") {
        return Promise.resolve(
          jsonResponse({
            ...pendingRegistration,
            course_links: cancelled
              ? [APPROVED_LINK, cancelledLink]
              : pendingRegistration.course_links,
          }),
        );
      }
      if (
        url === "/api/v1/learner/join-requests/10/cancel/" &&
        init?.method === "POST"
      ) {
        cancelled = true;
        return Promise.resolve(jsonResponse(cancelledLink));
      }
      const match = url.match(
        /^\/api\/v1\/learner\/courses\/([^/]+)\/(code-projects|exams|assignments|quizzes)\/$/,
      );
      if (match) {
        const [, , kind] = match;
        return Promise.resolve(
          jsonResponse(kind === "quizzes" ? { quizzes: [] } : []),
        );
      }
      return Promise.resolve(
        jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404),
      );
    });
    vi.stubGlobal("fetch", fetchMock);
    render(
      <MemoryRouter>
        <LearnerCourses />
      </MemoryRouter>,
    );

    await userEvent.click(
      await screen.findByRole("tab", { name: "Pending Course" }),
    );

    expect(
      await screen.findByRole("heading", { name: "Join request pending" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/awaiting course-staff approval/),
    ).toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("button", { name: "Cancel request" }),
    );
    expect(
      screen.getByText(/Cancel this join request\?/),
    ).toBeInTheDocument();
    // Focus moves into the confirmation when it opens (LA-07).
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Yes, cancel request" }),
    );

    await userEvent.click(
      screen.getByRole("button", { name: "Yes, cancel request" }),
    );

    // After cancellation the request leaves the tabs and appears as a
    // cancelled status card.
    await waitFor(() =>
      expect(
        screen.queryByRole("tab", { name: "Pending Course" }),
      ).not.toBeInTheDocument(),
    );
    expect(await screen.findByText("Cancelled")).toBeInTheDocument();
    expect(
      screen.getByText(/To request access again, use a current course invite code/i),
    ).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Biology 101" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("shows an inline error and keeps the confirm open when cancel fails", async () => {
    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "test-token" }));
      }
      if (url === "/api/v1/learner/registration/") {
        return Promise.resolve(
          jsonResponse({
            ...APPROVED_REGISTRATION,
            course_links: [APPROVED_LINK, PENDING_LINK],
          }),
        );
      }
      if (
        url === "/api/v1/learner/join-requests/10/cancel/" &&
        init?.method === "POST"
      ) {
        return Promise.resolve(
          jsonResponse(
            {
              code: "conflict",
              detail: "This join request is no longer pending.",
              request_id: "",
            },
            409,
          ),
        );
      }
      return Promise.resolve(
        jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404),
      );
    });
    vi.stubGlobal("fetch", fetchMock);
    render(
      <MemoryRouter>
        <LearnerCourses />
      </MemoryRouter>,
    );

    await userEvent.click(
      await screen.findByRole("tab", { name: "Pending Course" }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Cancel request" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Yes, cancel request" }),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This join request is no longer pending.",
    );
    // The confirm stays open on failure so focus never drops to the body
    // and the learner can retry or back out with Keep request.
    const retry = screen.getByRole("button", { name: "Yes, cancel request" });
    expect(retry).toBeInTheDocument();
    expect(retry).toHaveFocus();
    expect(
      screen.getByRole("button", { name: "Keep request" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("tab", { name: "Pending Course" }),
    ).toHaveAttribute("aria-selected", "true");
  });

  it("keeps the pending request when cancellation is declined", async () => {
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

    await userEvent.click(
      await screen.findByRole("tab", { name: "Pending Course" }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Cancel request" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Keep request" }),
    );

    expect(
      screen.getByRole("tab", { name: "Pending Course" }),
    ).toHaveAttribute("aria-selected", "true");
    expect(
      screen.getByRole("heading", { name: "Join request pending" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Cancel request" }),
    ).toBeInTheDocument();
  });

  it("loads coursework for the selected course and switches tabs", async () => {
    const fetchMock = stubFetch(
      {
        ...APPROVED_REGISTRATION,
        course_links: [APPROVED_LINK, SECOND_APPROVED_LINK],
      },
      {
        c1: { exams: [BIOLOGY_EXAM] },
        c2: { exams: [CHEMISTRY_EXAM] },
      },
    );
    vi.stubGlobal("fetch", fetchMock);
    render(
      <MemoryRouter>
        <LearnerCourses />
      </MemoryRouter>,
    );

    expect(
      await screen.findByRole("heading", { name: "Biology midterm" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Chemistry final" }),
    ).not.toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("tab", { name: "Chemistry 201" }),
    );

    expect(
      await screen.findByRole("heading", { name: "Chemistry final" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Biology midterm" }),
    ).not.toBeInTheDocument();
    expect(
      (fetchMock.mock.calls as unknown as [string][]).filter(
        ([url]) => url === "/api/v1/learner/courses/c2/exams/",
      ),
    ).toHaveLength(1);
  });

  it("selects the course tab from the course query param", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch(
        {
          ...APPROVED_REGISTRATION,
          course_links: [APPROVED_LINK, SECOND_APPROVED_LINK],
        },
        {
          c1: { exams: [BIOLOGY_EXAM] },
          c2: { exams: [CHEMISTRY_EXAM] },
        },
      ),
    );
    render(
      <MemoryRouter initialEntries={["/?course=c2"]}>
        <LearnerCourses />
        <LocationProbe />
      </MemoryRouter>,
    );

    expect(
      await screen.findByRole("heading", { name: "Chemistry final" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Chemistry 201" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByRole("tab", { name: "Biology 101" })).toHaveAttribute(
      "aria-selected",
      "false",
    );
    expect(screen.getByTestId("location")).toHaveTextContent("/?course=c2");
  });

  it("updates the course query param when switching tabs", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch({
        ...APPROVED_REGISTRATION,
        course_links: [APPROVED_LINK, SECOND_APPROVED_LINK],
      }),
    );
    render(
      <MemoryRouter initialEntries={["/?course=c1"]}>
        <LearnerCourses />
        <LocationProbe />
      </MemoryRouter>,
    );

    await userEvent.click(
      await screen.findByRole("tab", { name: "Chemistry 201" }),
    );

    expect(screen.getByTestId("location")).toHaveTextContent("/?course=c2");
    expect(screen.getByRole("tab", { name: "Chemistry 201" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("selects a pending course tab from the course query param", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch({
        ...APPROVED_REGISTRATION,
        course_links: [APPROVED_LINK, PENDING_LINK],
      }),
    );
    render(
      <MemoryRouter initialEntries={["/?course=c4"]}>
        <LearnerCourses />
      </MemoryRouter>,
    );

    expect(
      await screen.findByRole("heading", { name: "Join request pending" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Pending Course" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("falls back to the first course tab for an unknown course param", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch({
        ...APPROVED_REGISTRATION,
        course_links: [APPROVED_LINK, PENDING_LINK],
      }),
    );
    render(
      <MemoryRouter initialEntries={["/?course=c9"]}>
        <LearnerCourses />
      </MemoryRouter>,
    );

    expect(
      await screen.findByRole("tab", { name: "Biology 101" }),
    ).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: "Pending Course" })).toHaveAttribute(
      "aria-selected",
      "false",
    );
  });

  it("supports arrow-key course tab navigation", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch({
        ...APPROVED_REGISTRATION,
        course_links: [APPROVED_LINK, SECOND_APPROVED_LINK],
      }),
    );
    render(
      <MemoryRouter>
        <LearnerCourses />
      </MemoryRouter>,
    );

    const biologyTab = await screen.findByRole("tab", {
      name: "Biology 101",
    });
    biologyTab.focus();
    await userEvent.keyboard("{ArrowRight}");

    const chemistryTab = screen.getByRole("tab", { name: "Chemistry 201" });
    expect(chemistryTab).toHaveAttribute("aria-selected", "true");
    expect(chemistryTab).toHaveFocus();
  });

  it("keeps approved inactive-roster links out of the tabs", async () => {
    vi.stubGlobal(
      "fetch",
      stubFetch({
        ...APPROVED_REGISTRATION,
        course_links: [INACTIVE_APPROVED_LINK],
      }),
    );
    render(
      <MemoryRouter>
        <LearnerCourses />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Inactive Course")).toBeInTheDocument();
    expect(screen.getByText("Course links")).toBeInTheDocument();
    expect(screen.getByText("Approved")).toBeInTheDocument();
    expect(
      screen.getByText(/contact the course instructor or TA to restore access/i),
    ).toBeInTheDocument();
    expect(screen.queryByRole("tab")).not.toBeInTheDocument();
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
    expect(screen.queryByRole("tab")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Biology 101" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Pending Course" }),
    ).not.toBeInTheDocument();
    const inviteLinks = screen.getAllByRole("link", { name: "Enter an invite code" });
    expect(inviteLinks).toHaveLength(2);
    expect(inviteLinks.every((link) => link.getAttribute("href") === "/join")).toBe(
      true,
    );
  });

  it("shows only the latest request when a course was rejected then re-approved", async () => {
    const rejectedLink = {
      ...APPROVED_LINK,
      id: "8",
      status: "rejected",
      enrollment_id: null,
      student_name: null,
      enrollment_state: null,
      decided_at: "2026-01-01T12:00:00Z",
      created_at: "2026-01-01T00:00:00Z",
    };
    const reapprovedLink = {
      ...APPROVED_LINK,
      id: "13",
      created_at: "2026-01-03T00:00:00Z",
      decided_at: "2026-01-04T00:00:00Z",
    };
    vi.stubGlobal(
      "fetch",
      stubFetch({
        ...APPROVED_REGISTRATION,
        course_links: [rejectedLink, reapprovedLink],
      }),
    );
    render(
      <MemoryRouter>
        <LearnerCourses />
      </MemoryRouter>,
    );

    // The approved request owns the tab; the superseded rejection must
    // not resurface as a duplicate card under "Other course links".
    expect(
      await screen.findByRole("tab", { name: "Biology 101" }),
    ).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByText("Other course links")).not.toBeInTheDocument();
    expect(screen.queryByText("Rejected")).not.toBeInTheDocument();
    expect(screen.getAllByText("Biology 101")).toHaveLength(1);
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
    // A11Y-08: inline links are underlined by default, not only on hover.
    expect(screen.getByRole("link", { name: "Enter its invite code" })).toHaveClass("underline");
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
