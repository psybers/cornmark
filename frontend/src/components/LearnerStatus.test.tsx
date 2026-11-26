import { act, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LearnerStatus } from "./LearnerStatus";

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

const LEARNER_ENROLLMENT = {
  id: "3",
  course_id: "c1",
  course_name: "Biology 101",
  student_name: "Roster Student",
  state: "active",
};

function stubFetch(registration: unknown, enrollments?: unknown) {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation((url: string) => {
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
      if (url === "/api/v1/learner/enrollments/") {
        return Promise.resolve(
          jsonResponse({
            count: 1,
            next: null,
            previous: null,
            results: enrollments ?? [LEARNER_ENROLLMENT],
          }),
        );
      }
      return Promise.resolve(
        jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404),
      );
    }),
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("LearnerStatus", () => {
  it("shows the approved status and linked course for a learner", async () => {
    stubFetch(APPROVED_REGISTRATION);
    render(
      <MemoryRouter>
        <LearnerStatus />
      </MemoryRouter>,
    );

    expect(
      await screen.findByRole("heading", { name: "Code project registration" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Approved").length).toBeGreaterThan(0);
    expect(screen.getByText("Biology 101")).toBeInTheDocument();
    expect(screen.getByText("Code projects")).toBeInTheDocument();
  });

  it("falls back to the enrollment list when course links are empty", async () => {
    stubFetch({ ...APPROVED_REGISTRATION, course_links: [] });
    render(
      <MemoryRouter>
        <LearnerStatus />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Biology 101")).toBeInTheDocument();
    expect(screen.getByText(/Roster Student/)).toBeInTheDocument();
  });

  it("shows per-course pending join requests", async () => {
    stubFetch({
      ...APPROVED_REGISTRATION,
      status: "pending",
      course_links: [
        { ...APPROVED_LINK, status: "pending", enrollment_id: null, student_name: null, enrollment_state: null },
      ],
    });
    render(
      <MemoryRouter>
        <LearnerStatus />
      </MemoryRouter>,
    );

    expect(
      await screen.findByText("Awaiting instructor approval"),
    ).toBeInTheDocument();
    expect(screen.getByText("Biology 101")).toBeInTheDocument();
    expect(screen.getByText("Awaiting approval")).toBeInTheDocument();
  });

  it("renders nothing for staff/unregistered users (404)", async () => {
    const fetchMock = vi.fn().mockImplementation((url: string) =>
      Promise.resolve(
        url === "/api/v1/learner/registration/"
          ? jsonResponse(
              { code: "not_found", detail: "nf", request_id: "" },
              404,
            )
          : jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404),
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const { container } = render(
      <MemoryRouter>
        <LearnerStatus />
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

  it("shows the revoked message for a revoked registration", async () => {
    stubFetch({ ...APPROVED_REGISTRATION, status: "revoked", course_links: [] });
    render(
      <MemoryRouter>
        <LearnerStatus />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Revoked")).toBeInTheDocument();
    expect(screen.getByText(/no longer have student access/i)).toBeInTheDocument();
  });
});
