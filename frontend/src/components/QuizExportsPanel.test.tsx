import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Quiz } from "../api/client";
import { QuizExportsPanel } from "./QuizExportsPanel";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function makeQuiz(overrides: Partial<Quiz> = {}): Quiz {
  return {
    id: 7,
    assignment_id: 5,
    assignment_name: "Chapter 3 quiz",
    external_assignment_id: "ext-5",
    points_possible: "10.00",
    lms_open_at: null,
    lms_due_at: null,
    open_at: null,
    due_at: null,
    effective_open_at: null,
    effective_due_at: null,
    description: "",
    state: "published",
    revision: 3,
    export: {
      released: true,
      results_revision: 4,
      destination: {
        provider: "fake",
        base_url: "https://lms.example",
        external_course_id: "course-1",
        external_assignment_id: "ext-5",
        name: "Quiz 1",
      },
    },
    can_delete: false,
    ...overrides,
  } as Quiz;
}

const BATCH = {
  id: 11,
  quiz_id: 7,
  status: "succeeded",
  results_revision: 4,
  destination: { name: "Quiz 1" },
  requested_by_email: "instructor@example.com",
  created_at: "2026-02-01T12:00:00Z",
  outcome_counts: { accepted: 1 },
  snapshot_counts: { exported: 1 },
};

const BATCH_DETAIL = {
  ...BATCH,
  job_status: "succeeded",
  release_id: 3,
  items: [
    {
      id: 1,
      attempt_id: 9,
      enrollment_id: 4,
      student_name: "Learner One",
      provider_user_id: "s1",
      intended_total: "10.00",
      status: "accepted",
      attempts: 1,
      error: null,
    },
  ],
};

function stubFetch(handlers: Record<string, unknown> = {}) {
  const requests: { url: string; method: string }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    requests.push({ url, method });
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (handlers[url]) {
      const h = handlers[url] as { status?: number; body: unknown };
      return Promise.resolve(jsonResponse(h.body, h.status ?? 200));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("QuizExportsPanel", () => {
  it("shows destination, CSV link, and export button when released", async () => {
    stubFetch({
      "/api/v1/courses/1/quizzes/7/exports/": { body: [] },
    });
    render(<MemoryRouter><QuizExportsPanel courseId="1" quiz={makeQuiz()} canExport /></MemoryRouter>);
    expect(await screen.findByText(/Writes released totals to Quiz 1/)).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Download responses CSV" }),
    ).toHaveAttribute("href", "/api/v1/courses/1/quizzes/7/responses.csv");
    expect(
      screen.getByRole("button", { name: "Export grades to LMS" }),
    ).toBeInTheDocument();
    expect(await screen.findByText("No export batches yet.")).toBeInTheDocument();
  });

  it("disables export and explains why before release and without a destination", async () => {
    stubFetch({
      "/api/v1/courses/1/quizzes/7/exports/": { body: [] },
    });
    const quiz = makeQuiz({
      export: { released: false, results_revision: 0, destination: null },
    });
    render(<MemoryRouter><QuizExportsPanel courseId="1" quiz={quiz} canExport /></MemoryRouter>);
    expect(
      await screen.findByText(/linked gradebook item/),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Link this quiz to an LMS gradebook item before exporting."),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Export grades to LMS" }),
    ).toBeDisabled();
  });

  it("starts an export and lists batches for instructors", async () => {
    const requests = stubFetch({
      "/api/v1/courses/1/quizzes/7/exports/": { body: [BATCH] },
    });
    render(<MemoryRouter><QuizExportsPanel courseId="1" quiz={makeQuiz()} canExport /></MemoryRouter>);
    const button = await screen.findByRole("button", {
      name: "Export grades to LMS",
    });
    // Second call (after POST) returns the same list.
    await userEvent.click(button);
    await userEvent.click(screen.getByRole("button", { name: "Yes, export grades" }));
    await waitFor(() => {
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/quizzes/7/exports/" && r.method === "POST",
        ),
      ).toBe(true);
    });
    expect(await screen.findByText(/Batch #11/)).toBeInTheDocument();
    expect(screen.getByText(/accepted: 1/)).toBeInTheDocument();
  });

  it("expands a batch and shows per-learner items", async () => {
    stubFetch({
      "/api/v1/courses/1/quizzes/7/exports/": { body: [BATCH] },
      "/api/v1/courses/1/quizzes/7/exports/11/": { body: BATCH_DETAIL },
    });
    render(<MemoryRouter><QuizExportsPanel courseId="1" quiz={makeQuiz()} canExport /></MemoryRouter>);
    await userEvent.click(await screen.findByText(/Batch #11/));
    expect(await screen.findByText("Learner One")).toBeInTheDocument();
    expect(screen.getByText("10.00 pts")).toBeInTheDocument();
    expect(screen.getByText("accepted")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Learner One" })).toHaveAttribute(
      "href",
      "/courses/1/quizzes/7/grading?enrollment=4",
    );
    await userEvent.click(screen.getByRole("checkbox", { name: "Show only items needing action" }));
    expect(screen.getByText("No failed, uncertain, or changed items in this export.")).toBeInTheDocument();
  });

  it("filters export outcomes to failed, uncertain, or changed items", async () => {
    const detail = {
      ...BATCH_DETAIL,
      items: [
        BATCH_DETAIL.items[0],
        {
          ...BATCH_DETAIL.items[0],
          id: 2,
          student_name: "Learner Two",
          provider_user_id: "s2",
          status: "failed",
        },
        {
          ...BATCH_DETAIL.items[0],
          id: 3,
          student_name: "Learner Three",
          provider_user_id: "s3",
          needs_reexport: true,
        },
      ],
    };
    stubFetch({
      "/api/v1/courses/1/quizzes/7/exports/": { body: [BATCH] },
      "/api/v1/courses/1/quizzes/7/exports/11/": { body: detail },
    });
    render(<MemoryRouter><QuizExportsPanel courseId="1" quiz={makeQuiz()} canExport /></MemoryRouter>);
    await userEvent.click(await screen.findByText(/Batch #11/));
    expect(await screen.findByText("Learner One")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("checkbox", { name: "Show only items needing action" }));
    expect(screen.queryByText("Learner One")).not.toBeInTheDocument();
    expect(screen.getByText("Learner Two")).toBeInTheDocument();
    expect(screen.getByText("Learner Three")).toBeInTheDocument();
    expect(screen.getByText(/Showing 2 of 3 items; 2 need action/)).toBeInTheDocument();
  });

  it("flags accepted items whose grade changed after export", async () => {
    const batch = { ...BATCH, needs_reexport_count: 1 };
    const detail = {
      ...BATCH_DETAIL,
      needs_reexport_count: 1,
      items: [{ ...BATCH_DETAIL.items[0], needs_reexport: true }],
    };
    stubFetch({
      "/api/v1/courses/1/quizzes/7/exports/": { body: [batch] },
      "/api/v1/courses/1/quizzes/7/exports/11/": { body: detail },
    });
    render(<MemoryRouter><QuizExportsPanel courseId="1" quiz={makeQuiz()} canExport /></MemoryRouter>);
    expect(await screen.findByText(/1 need re-export/)).toBeInTheDocument();
    await userEvent.click(screen.getByText(/Batch #11/));
    expect(await screen.findByText("stale")).toBeInTheDocument();
    expect(screen.getByText("Grade changed after acceptance.")).toBeInTheDocument();
  });

  it("shows reconcile/retry actions to instructors on uncertain/failed items", async () => {
    const detail = {
      ...BATCH_DETAIL,
      status: "partial",
      items: [
        { ...BATCH_DETAIL.items[0], status: "uncertain" },
        {
          ...BATCH_DETAIL.items[0],
          id: 2,
          student_name: "Learner Two",
          provider_user_id: "s2",
          status: "failed",
        },
      ],
    };
    stubFetch({
      "/api/v1/courses/1/quizzes/7/exports/": { body: [BATCH] },
      "/api/v1/courses/1/quizzes/7/exports/11/": { body: detail },
      "/api/v1/courses/1/quizzes/7/exports/11/reconcile/": { body: detail },
      "/api/v1/courses/1/quizzes/7/exports/11/retry/": { body: BATCH },
    });
    render(<MemoryRouter><QuizExportsPanel courseId="1" quiz={makeQuiz()} canExport /></MemoryRouter>);
    await userEvent.click(await screen.findByText(/Batch #11/));
    expect(
      await screen.findByRole("button", { name: "Reconcile uncertain" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Retry failed items" }),
    ).toBeInTheDocument();
  });

  it("hides reconcile/retry for in-flight and terminal item statuses", async () => {
    // Backend rules: reconcile only touches UNCERTAIN, retry only FAILED.
    // PENDING/SENT are in flight and NOT_SENT is terminal — none offer actions.
    const detail = {
      ...BATCH_DETAIL,
      status: "running",
      items: [
        { ...BATCH_DETAIL.items[0], status: "pending" },
        {
          ...BATCH_DETAIL.items[0],
          id: 2,
          student_name: "Learner Two",
          provider_user_id: "s2",
          status: "not_sent",
        },
      ],
    };
    stubFetch({
      "/api/v1/courses/1/quizzes/7/exports/": { body: [BATCH] },
      "/api/v1/courses/1/quizzes/7/exports/11/": { body: detail },
    });
    render(<MemoryRouter><QuizExportsPanel courseId="1" quiz={makeQuiz()} canExport /></MemoryRouter>);
    await userEvent.click(await screen.findByText(/Batch #11/));
    expect(await screen.findByText("Learner One")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Reconcile uncertain" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Retry failed items" }),
    ).not.toBeInTheDocument();
  });

  it("hides instructor actions from TAs but keeps read access", async () => {
    const detail = {
      ...BATCH_DETAIL,
      items: [{ ...BATCH_DETAIL.items[0], status: "uncertain" }],
    };
    stubFetch({
      "/api/v1/courses/1/quizzes/7/exports/": { body: [BATCH] },
      "/api/v1/courses/1/quizzes/7/exports/11/": { body: detail },
    });
    render(<MemoryRouter><QuizExportsPanel courseId="1" quiz={makeQuiz()} canExport={false} /></MemoryRouter>);
    expect(
      screen.queryByRole("button", { name: "Export grades to LMS" }),
    ).not.toBeInTheDocument();
    await userEvent.click(await screen.findByText(/Batch #11/));
    expect(await screen.findByText("Learner One")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Reconcile uncertain" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Retry failed items" }),
    ).not.toBeInTheDocument();
  });


  it("shows only the responses CSV for a disconnected course", async () => {
    const requests = stubFetch();
    render(
      <QuizExportsPanel
        courseId="1"
        quiz={makeQuiz()}
        canExport
        courseLmsLinked={false}
      />,
    );

    expect(screen.getByRole("heading", { name: "CSV export" })).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Download responses CSV" }),
    ).toHaveAttribute("href", "/api/v1/courses/1/quizzes/7/responses.csv");
    expect(screen.queryByText("LMS export")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Export grades to LMS" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText(/export batch/i)).not.toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(/LMS/);
    expect(requests).toEqual([]);
  });
});
