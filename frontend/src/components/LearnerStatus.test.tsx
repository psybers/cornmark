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

const APPROVED_REGISTRATION = {
  id: "7",
  email: "student@example.com",
  name: "Claimed Student",
  status: "approved",
  enrollment: {
    id: "3",
    course_id: "c1",
    course_name: "Biology 101",
    student_name: "Roster Student",
    state: "active",
  },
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
    expect(screen.getByText("Approved")).toBeInTheDocument();
    expect(screen.getByText("Biology 101")).toBeInTheDocument();
    expect(screen.getByText(/Roster Student/)).toBeInTheDocument();
  });

  it("falls back to the registration's enrollment when the list is empty", async () => {
    stubFetch(APPROVED_REGISTRATION, []);
    render(
      <MemoryRouter>
        <LearnerStatus />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Biology 101")).toBeInTheDocument();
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

  it("shows the awaiting-approval copy for a pending registration", async () => {
    stubFetch({ ...APPROVED_REGISTRATION, status: "pending", enrollment: null });
    render(
      <MemoryRouter>
        <LearnerStatus />
      </MemoryRouter>,
    );

    expect(
      await screen.findByText("Awaiting instructor approval"),
    ).toBeInTheDocument();
  });

  it("shows the revoked message for a revoked registration", async () => {
    stubFetch({ ...APPROVED_REGISTRATION, status: "revoked" });
    render(
      <MemoryRouter>
        <LearnerStatus />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Revoked")).toBeInTheDocument();
    expect(screen.getByText(/no longer have student access/i)).toBeInTheDocument();
  });
});
