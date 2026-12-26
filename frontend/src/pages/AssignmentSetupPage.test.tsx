import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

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
  lms_connection: null,
  last_sync_at: null,
  last_sync_error: "",
  sync_stale: false,
};

const ASSIGNMENT = {
  id: "13",
  name: "Quiz 1",
  points_possible: "10.00",
  published: true,
  external_assignment_id: "ext-13",
  lms_linked: true,
  unlock_at: null,
  due_at: null,
  has_template: false,
  has_batches: false,
  has_confirmed_matches: false,
  has_outline: false,
  has_grades: false,
  has_code_project: false,
  has_pdf_assignment: false,
  has_quiz: false,
};

function stubApi(overrides: Record<string, unknown> = {}) {
  const calls: { url: string; method: string; body: unknown }[] = [];
  const routes: Record<string, unknown> = {
    "/api/v1/auth/me/": {
      id: 1,
      email: "instructor@example.edu",
      first_name: "Ada",
      last_name: "Instructor",
    },
    "/api/v1/courses/": { count: 1, next: null, previous: null, results: [COURSE] },
    "/api/v1/courses/c1/": { ...COURSE },
    "/api/v1/courses/c1/assignments/": {
      count: 1,
      next: null,
      previous: null,
      results: [ASSIGNMENT],
    },
    "/api/v1/courses/c1/assignments/13/": ASSIGNMENT,
    "/api/v1/courses/c1/assignments/13/grading-setup-edit-policy/": {
      grading_setup_edit_policy: null,
      course_grading_setup_edit_policy: "instructors_only",
      effective_grading_setup_edit_policy: "instructors_only",
      can_edit_grading_setup: true,
    },
    "/api/v1/courses/c1/assignments/13/regrade-window/": {
      regrade_request_window_days: null,
      regrade_request_window_unlimited: false,
      course_regrade_request_window_days: 14,
      course_regrade_request_window_unlimited: false,
      effective_kind: "limited",
      effective_days: 14,
      points_possible: "10.00",
      lms_linked: true,
    },
    ...overrides,
  };
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({
      url,
      method: init?.method ?? "GET",
      body: typeof init?.body === "string" ? JSON.parse(init.body) : undefined,
    });
    const key = Object.keys(routes)
      .sort((a, b) => b.length - a.length)
      .find((k) => url === k || url.startsWith(`${k}?`) || url.startsWith(`${k}/`));
    const body = key
      ? routes[key]
      : { detail: "not found", code: "not_found", request_id: "t" };
    return Promise.resolve(jsonResponse(body));
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

function renderApp(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("AssignmentSetupPage", () => {
  it("offers exam, assignment, and code project setup for the assignment", async () => {
    stubApi();
    renderApp("/courses/c1/assignments/13/setup");

    expect(
      await screen.findByRole("heading", { name: /Set up Quiz 1/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: choosing an assessment type/ }),
    ).toHaveAttribute("href", "/help/welcome#what-it-does");
    expect(screen.getByRole("link", { name: "Set up exam" })).toHaveAttribute(
      "href",
      "/courses/c1/exams/13/exam-template",
    );
    expect(
      screen.getByRole("link", { name: "Set up assignment" }),
    ).toHaveAttribute(
      "href",
      "/courses/c1/assignments?new=1&assignment=13",
    );
    expect(screen.getByRole("link", { name: "Set up project" })).toHaveAttribute(
      "href",
      "/courses/c1/code-projects?new=1&assignment=13",
    );
  });

  it("keeps only the current quiz workflow prominent after mapping", async () => {
    const mapped = { ...ASSIGNMENT, has_quiz: true };
    stubApi({
      "/api/v1/courses/c1/assignments/": {
        count: 1,
        next: null,
        previous: null,
        results: [mapped],
      },
      "/api/v1/courses/c1/assignments/13/": mapped,
      "/api/v1/courses/c1/quizzes/": [
        { id: 41, assignment_id: 13, assignment_name: "Quiz 1" },
      ],
    });
    renderApp("/courses/c1/assignments/13/setup");

    expect(
      await screen.findByText(
        "Current workflow: Quiz. Use the quiz card to review it; the other setup choices are unavailable.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("Current workflow")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Review quiz" })).toHaveAttribute(
      "href",
      "/courses/c1/quizzes/41",
    );
    expect(screen.queryByRole("link", { name: "Set up exam" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Set up assignment" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Set up quiz" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Set up project" })).not.toBeInTheDocument();
    expect(
      screen.getAllByText(/Unavailable — this assignment is already set up as a quiz/),
    ).toHaveLength(3);
  });

  it("offers a safe exam review path and disables other workflow choices", async () => {
    const mapped = { ...ASSIGNMENT, has_template: true };
    stubApi({
      "/api/v1/courses/c1/assignments/": {
        count: 1,
        next: null,
        previous: null,
        results: [mapped],
      },
      "/api/v1/courses/c1/assignments/13/": mapped,
    });
    renderApp("/courses/c1/assignments/13/setup");

    expect(
      await screen.findByText(
        "Current workflow: Exam. Use the exam card to review it; the other setup choices are unavailable.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Review exam setup" })).toHaveAttribute(
      "href",
      "/courses/c1/exams/13/exam-template",
    );
    expect(screen.queryByRole("link", { name: "Set up assignment" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Set up quiz" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Set up project" })).not.toBeInTheDocument();
  });

  it("links a mapped direct-upload assignment to its existing workflow", async () => {
    const mapped = { ...ASSIGNMENT, has_pdf_assignment: true };
    stubApi({
      "/api/v1/courses/c1/assignments/": {
        count: 1,
        next: null,
        previous: null,
        results: [mapped],
      },
      "/api/v1/courses/c1/assignments/13/": mapped,
    });
    renderApp("/courses/c1/assignments/13/setup");

    expect(
      await screen.findByText(
        "Current workflow: Assignment. Use the assignment card to review it; the other setup choices are unavailable.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Review assignment" })).toHaveAttribute(
      "href",
      "/courses/c1/assignments/13",
    );
    expect(screen.queryByRole("link", { name: "Set up assignment" })).not.toBeInTheDocument();
  });

  it("resolves a mapped code project review link without reopening creation", async () => {
    const mapped = { ...ASSIGNMENT, has_code_project: true };
    stubApi({
      "/api/v1/courses/c1/assignments/": {
        count: 1,
        next: null,
        previous: null,
        results: [mapped],
      },
      "/api/v1/courses/c1/assignments/13/": mapped,
      "/api/v1/courses/c1/code-projects/": [
        { id: 51, assignment_id: 13, assignment_name: "Quiz 1" },
      ],
    });
    renderApp("/courses/c1/assignments/13/setup");

    expect(
      await screen.findByText(
        "Current workflow: Code project. Use the project card to review it; the other setup choices are unavailable.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Review project" })).toHaveAttribute(
      "href",
      "/courses/c1/code-projects/51",
    );
    expect(screen.queryByRole("link", { name: "Set up project" })).not.toBeInTheDocument();
  });

  it("shows the regrade window and saves an override", async () => {
    const calls = stubApi();
    renderApp("/courses/c1/assignments/13/setup");

    expect(
      await screen.findByRole("heading", { name: "Assignment settings" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Effective now: 14 days after grade release/),
    ).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Regrade request window"), {
      target: { value: "days" },
    });
    fireEvent.change(screen.getByLabelText("Days after grade release"), {
      target: { value: "7" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));

    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.method === "PATCH" &&
            c.url === "/api/v1/courses/c1/assignments/13/regrade-window/" &&
            (c.body as Record<string, unknown>).regrade_request_window_days === 7,
        ),
      ).toBe(true);
    });
  });

  it("offers exam setup to TAs", async () => {
    stubApi({ "/api/v1/courses/c1/": { ...COURSE, role: "ta" } });
    renderApp("/courses/c1/assignments/13/setup");

    expect(
      await screen.findByRole("link", { name: "Set up exam" }),
    ).toHaveAttribute("href", "/courses/c1/exams/13/exam-template");
    expect(screen.getByRole("link", { name: "Set up assignment" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Set up project" })).toBeInTheDocument();
  });

  it("renders the exam settings variant without setup cards", async () => {
    stubApi();
    renderApp("/courses/c1/exams/13/settings");

    expect(
      await screen.findByRole("heading", { name: /^Settings/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: exam settings/ }),
    ).toHaveAttribute("href", "/help/exam-grading-workflow#settings");
    expect(
      screen.getByRole("heading", { name: "Assignment settings" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save settings" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Set up exam" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Set up assignment" })).not.toBeInTheDocument();
  });

  it("lets TAs edit the regrade window on exam settings", async () => {
    const calls = stubApi({ "/api/v1/courses/c1/": { ...COURSE, role: "ta" } });
    renderApp("/courses/c1/exams/13/settings");

    expect(
      await screen.findByRole("heading", { name: "Assignment settings" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Effective now: 14 days after grade release/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Regrade request window"), {
      target: { value: "days" },
    });
    fireEvent.change(screen.getByLabelText("Days after grade release"), {
      target: { value: "7" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));

    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.method === "PATCH" &&
            c.url === "/api/v1/courses/c1/assignments/13/regrade-window/" &&
            (c.body as Record<string, unknown>).regrade_request_window_days === 7,
        ),
      ).toBe(true);
    });
  });

  it("edits max points for an unlinked assignment", async () => {
    const unlinked = { ...ASSIGNMENT, lms_linked: false };
    const calls = stubApi({
      "/api/v1/courses/c1/assignments/": {
        count: 1,
        next: null,
        previous: null,
        results: [unlinked],
      },
      "/api/v1/courses/c1/assignments/13/": unlinked,
      "/api/v1/courses/c1/assignments/13/regrade-window/": {
        regrade_request_window_days: null,
        regrade_request_window_unlimited: false,
        course_regrade_request_window_days: 14,
        course_regrade_request_window_unlimited: false,
        effective_kind: "limited",
        effective_days: 14,
        points_possible: "10.00",
        lms_linked: false,
      },
    });
    renderApp("/courses/c1/exams/13/settings");

    const input = await screen.findByLabelText("Max points");
    expect(input).not.toHaveAttribute("readonly");
    fireEvent.change(input, { target: { value: "12.50" } });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));

    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.method === "PATCH" &&
            c.url === "/api/v1/courses/c1/assignments/13/regrade-window/" &&
            (c.body as Record<string, unknown>).points_possible === "12.50",
        ),
      ).toBe(true);
    });
  });

  it("keeps max points read-only and out of the payload for a linked assignment", async () => {
    const calls = stubApi();
    renderApp("/courses/c1/exams/13/settings");

    const input = await screen.findByLabelText("LMS max points");
    expect(input).toHaveAttribute("readonly");
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));

    await waitFor(() => {
      const patch = calls.find(
        (c) =>
          c.method === "PATCH" &&
          c.url === "/api/v1/courses/c1/assignments/13/regrade-window/",
      );
      expect(patch).toBeTruthy();
      expect(patch?.body as Record<string, unknown>).not.toHaveProperty("points_possible");
    });
  });

  it("deletes a deletable exam from settings after confirmation", async () => {
    const calls = stubApi({
      "/api/v1/courses/c1/assignments/13/exam-template/": {
        id: 40,
        assignment_id: 13,
        can_delete: true,
      },
    });
    renderApp("/courses/c1/exams/13/settings");

    fireEvent.click(await screen.findByRole("button", { name: "Delete exam" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm delete" }));

    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.method === "DELETE" &&
            c.url === "/api/v1/courses/c1/assignments/13/exam-template/",
        ),
      ).toBe(true);
    });
  });

  it("shows an empty state when the assignment is not synced", async () => {
    stubApi({
      "/api/v1/courses/c1/assignments/": {
        count: 0,
        next: null,
        previous: null,
        results: [],
      },
    });
    renderApp("/courses/c1/assignments/99/setup");

    expect(await screen.findByText("Assignment not found")).toBeInTheDocument();
  });
});
