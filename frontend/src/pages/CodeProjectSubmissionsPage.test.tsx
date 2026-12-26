import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CodeProjectSubmissionsPage } from "./CodeProjectSubmissionsPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const PROJECT = {
  id: 2,
  assignment_id: 5,
  assignment_name: "Build a parser",
  state: "published",
  language: "python",
  published: true,
  revision: 3,
  active_version: { id: 12, version: 3 },
  group_submissions: false,
};

function staffAttempt(overrides: Record<string, unknown>) {
  return {
    id: 7,
    attempt_number: 2,
    student_name: "Ada Learner",
    state: "completed",
    failure_kind: null,
    project_version: 3,
    submitted_at: "2026-11-20T10:00:00Z",
    finished_at: "2026-11-20T10:05:00Z",
    selected_for_grade: false,
    consumes_attempt: true,
    needs_regrade: false,
    automated_complete: true,
    manual_complete: true,
    grading_state: "graded",
    automated_total: "2.00",
    manual_total: "1.00",
    combined_total: "3.00",
    submitted_by_email: null,
    submitted_on_behalf: false,
    late_penalty_exempt: false,
    group: null,
    ...overrides,
  };
}

const ATTEMPTS = [
  staffAttempt({
    selected_for_grade: true,
    grading_state: "manual_incomplete",
    automated_total: "7.00",
    manual_complete: false,
    manual_total: null,
    combined_total: null,
    submitted_on_behalf: true,
  }),
];

function stubFetch(role = "instructor", attempts: unknown[] = ATTEMPTS) {
  const requests: { url: string; method: string; body?: string }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "test-csrf" }));
    }
    const method = init?.method ?? "GET";
    requests.push({ url, method, body: typeof init?.body === "string" ? init.body : undefined });
    if (url === "/api/v1/courses/1/") {
      return Promise.resolve(jsonResponse({ id: "1", name: "Bio 101", role }));
    }
    if (url === "/api/v1/courses/1/code-projects/2/") {
      return Promise.resolve(jsonResponse(PROJECT));
    }
    if (url === "/api/v1/courses/1/code-projects/2/attempts/") {
      return Promise.resolve(jsonResponse(attempts));
    }
    if (url === "/api/v1/courses/1/code-projects/2/enrollments/") {
      return Promise.resolve(jsonResponse([]));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/courses/1/code-projects/2/submissions"]}>
      <Routes>
        <Route
          path="/courses/:courseId/code-projects/:projectId/submissions"
          element={<CodeProjectSubmissionsPage />}
        />
        <Route
          path="/courses/:courseId/code-projects/:projectId/submissions/:attemptId"
          element={<div>attempt workspace</div>}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => vi.unstubAllGlobals());

describe("CodeProjectSubmissionsPage", () => {
  it("lists submission attempts without review or export controls", async () => {
    stubFetch();
    renderPage();
    expect(await screen.findByRole("heading", { name: "Submissions" })).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: project submissions and groups/ }),
    ).toHaveAttribute("href", "/help/code-project-submissions");
    const attemptLink = screen.getByRole("link", { name: "Attempt 2 for Ada Learner" });
    expect(attemptLink).toHaveAttribute("href", "/courses/1/code-projects/2/submissions/7");
    expect(screen.getByText("Ada Learner")).toBeInTheDocument();
    expect(screen.getByText("completed")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Approve results/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Export/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Regrade/ })).not.toBeInTheDocument();
  });

  it("shows triage details and filters/search the retained attempt history", async () => {
    const attempts = [
      staffAttempt({
        selected_for_grade: true,
        grading_state: "manual_incomplete",
        automated_total: "7.00",
        manual_complete: false,
        manual_total: null,
        combined_total: null,
        submitted_on_behalf: true,
      }),
      staffAttempt({
        id: 8,
        attempt_number: 1,
        student_name: "Ben Learner",
        consumes_attempt: false,
      }),
      staffAttempt({
        id: 9,
        attempt_number: 1,
        student_name: "Cid Learner",
        state: "failed",
        failure_kind: "infrastructure",
        grading_state: "not_gradable",
        automated_complete: null,
        manual_complete: null,
        automated_total: null,
        manual_total: null,
        combined_total: null,
      }),
      staffAttempt({
        id: 10,
        attempt_number: 3,
        student_name: "Dee Learner",
        grading_state: "manual_incomplete",
        manual_complete: false,
        manual_total: null,
        combined_total: null,
      }),
    ];
    stubFetch("instructor", attempts);
    renderPage();

    expect((await screen.findAllByText("Selected for grading")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Manual grading needed").length).toBeGreaterThan(0);
    expect(screen.getByText("Staff-submitted")).toBeInTheDocument();
    expect(screen.getByText("Staff-retried: does not consume an attempt")).toBeInTheDocument();
    expect(screen.getByText("7.00 pts")).toBeInTheDocument();
    expect(screen.getByText("3.00 pts")).toBeInTheDocument();
    expect(screen.getByText(/^Showing 4 of 4 attempts\./)).toBeInTheDocument();

    expect(screen.getByText("Manual component incomplete (not selected)")).toBeInTheDocument();

    await userEvent.click(screen.getByLabelText("Selected for grading only"));
    expect(screen.getByRole("link", { name: "Attempt 2 for Ada Learner" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Attempt 1 for Ben Learner" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Attempt 3 for Dee Learner" })).not.toBeInTheDocument();
    expect(screen.getByText(/^Showing 1 of 4 attempts\./)).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Selected for grading only"));

    await userEvent.selectOptions(screen.getByLabelText("Grading state"), "selected_manual_needed");
    expect(screen.getByRole("link", { name: "Attempt 2 for Ada Learner" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Attempt 3 for Dee Learner" })).not.toBeInTheDocument();
    expect(screen.getByText(/^Showing 1 of 4 attempts\./)).toBeInTheDocument();

    await userEvent.selectOptions(screen.getByLabelText("Grading state"), "all");
    await userEvent.selectOptions(screen.getByLabelText("Processing state"), "failed");
    expect(screen.getByRole("link", { name: "Attempt 1 for Cid Learner" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Attempt 2 for Ada Learner" })).not.toBeInTheDocument();

    await userEvent.selectOptions(screen.getByLabelText("Processing state"), "all");
    await userEvent.type(screen.getByLabelText("Search student or group"), "ben");
    expect(screen.getByRole("link", { name: "Attempt 1 for Ben Learner" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Attempt 2 for Ada Learner" })).not.toBeInTheDocument();
    expect(screen.getByText(/^Showing 1 of 4 attempts\./)).toBeInTheDocument();
  });

  it("paginates retained attempt history", async () => {
    const attempts = Array.from({ length: 51 }, (_, index) =>
      staffAttempt({
        id: 100 + index,
        attempt_number: index + 1,
        student_name: index === 50 ? "Zed Last" : `Student ${String(index + 1).padStart(2, "0")}`,
      }),
    );
    stubFetch("instructor", attempts);
    renderPage();

    await screen.findByText("Student 01");
    expect(screen.queryByText("Zed Last")).not.toBeInTheDocument();
    expect(screen.getByText(/Page 1 of 2/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Next/ }));
    expect(await screen.findByText("Zed Last")).toBeInTheDocument();
    expect(screen.getByText(/Page 2 of 2/)).toBeInTheDocument();
  });

  it("keeps submit-on-behalf available to staff and hidden from students", async () => {
    stubFetch("ta");
    const { unmount } = renderPage();
    expect(
      await screen.findByRole("button", { name: "Submit on behalf of a student" }),
    ).toBeInTheDocument();
    unmount();

    stubFetch("student");
    renderPage();
    await screen.findByRole("heading", { name: "Submissions" });
    expect(
      screen.queryByRole("button", { name: "Submit on behalf of a student" }),
    ).not.toBeInTheDocument();
  });

  it("opens the on-behalf submission dialog", async () => {
    stubFetch();
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Submit on behalf of a student" }),
    );
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText(/Upload source as this student's submission/)).toBeInTheDocument());
  });
});
