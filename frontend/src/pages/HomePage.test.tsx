import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { HomePage } from "./HomePage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const ME = {
  id: "1",
  email: "user@example.com",
  first_name: "Sam",
  last_name: "User",
  is_superuser: false,
  is_learner: false,
};

const LEARNER_REGISTRATION = {
  id: "7",
  email: "user@example.com",
  name: "Claimed Student",
  status: "approved",
  course_links: [
    {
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
    },
  ],
  decided_by_email: "instructor@example.com",
  decided_at: "2026-01-02T00:00:00Z",
  created_at: "2026-01-01T00:00:00Z",
};

const EMPTY_PAGE = { count: 0, next: null, previous: null, results: [] };

function learnerCourseworkRoutes(courseId = "c1"): Record<string, unknown> {
  const base = `/api/v1/learner/courses/${courseId}`;
  return {
    [`${base}/code-projects/`]: [],
    [`${base}/exams/`]: [],
    [`${base}/pdf-assignments/`]: [],
    [`${base}/quizzes/`]: { quizzes: [] },
  };
}

function stubApi(routes: Record<string, unknown>) {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation((url: string) => {
      if (url in routes) {
        const body = routes[url];
        if (typeof body === "number") {
          return Promise.resolve(
            jsonResponse(
              { code: "error", detail: "err", request_id: "" },
              body,
            ),
          );
        }
        return Promise.resolve(jsonResponse(body));
      }
      return Promise.resolve(
        jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404),
      );
    }),
  );
}

function baseRoutes(me: unknown): Record<string, unknown> {
  return {
    "/api/v1/auth/me/": me,
    "/api/v1/courses/": EMPTY_PAGE,
    "/api/v1/lms/connections/": EMPTY_PAGE,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("HomePage signed-out landing", () => {
  it("shows the screenshot showcase to anonymous visitors", async () => {
    stubApi(baseRoutes(401));
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const showcase = await screen.findByRole("region", {
      name: "See CornMark in action",
    });
    const images = within(showcase).getAllByRole("img");
    // Every bundled showcase shot renders; optional captures that were
    // skipped on a given dataset are filtered out instead.
    expect(images.length).toBeGreaterThan(0);
    for (const img of images) {
      expect(img).toHaveAttribute("src");
      expect(img.getAttribute("src")).not.toBe("");
    }
    expect(screen.getAllByText(/Haskell/).length).toBeGreaterThan(0);
    expect(
      screen.getByRole("link", { name: "Register as a student" }),
    ).toHaveAttribute("href", "/register");
  });
});

describe("HomePage signed-in routing", () => {
  it("shows the learner course list instead of the LMS course page", async () => {
    stubApi({
      ...baseRoutes({ ...ME, is_learner: true }),
      "/api/v1/learner/registration/": LEARNER_REGISTRATION,
      ...learnerCourseworkRoutes("c1"),
    });
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    expect(
      await screen.findByRole("heading", { name: "Your courses" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Biology 101")).toBeInTheDocument();
    // The staff LMS empty state must not appear for learners.
    expect(screen.queryByText("Connect an LMS account")).not.toBeInTheDocument();
    // Learner-first framing: no staff grading copy above the course list.
    expect(
      screen.getByRole("heading", { name: /Welcome back/ }),
    ).toBeInTheDocument();
    expect(
      screen.queryByText(/Grade PDF exam submissions/),
    ).not.toBeInTheDocument();
  });

  it("shows the staff course list for non-learner users", async () => {
    stubApi(baseRoutes(ME));
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    expect(
      await screen.findByRole("heading", { name: "Courses" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Your courses" }),
    ).not.toBeInTheDocument();
  });

  it("still offers the learner list when the session probe fails transiently", async () => {
    stubApi({
      ...baseRoutes(500),
      "/api/v1/learner/registration/": LEARNER_REGISTRATION,
      ...learnerCourseworkRoutes("c1"),
    });
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    // Unknown role: both surfaces render; the learner list self-resolves
    // and the staff page shows its own state underneath.
    expect(
      await screen.findByRole("heading", { name: "Your courses" }),
    ).toBeInTheDocument();
    expect(
      await screen.findByRole("heading", { name: "Courses" }),
    ).toBeInTheDocument();
  });
});
