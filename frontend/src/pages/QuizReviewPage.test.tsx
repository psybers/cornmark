import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { QuizReviewPage } from "./QuizReviewPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const COURSE = {
  id: "1",
  name: "Bio 101",
  role: "instructor",
  has_lms: true,
  lms_connection: null,
  lms_time_zone: null,
  last_sync_at: null,
  last_sync_error: "",
  last_roster_sync_at: null,
  sync_stale: false,
};

const QUIZ = {
  id: 7,
  assignment_id: 5,
  assignment_name: "Chapter 3 quiz",
  external_assignment_id: "ext-5",
  points_possible: "10.00",
  canvas_open_at: null,
  canvas_due_at: null,
  open_at: null,
  due_at: null,
  effective_open_at: null,
  effective_due_at: null,
  description: "",
  state: "published",
  revision: 4,
  export: {
    released: true,
    results_revision: 9,
    destination: {
      provider: "fake",
      base_url: "https://z.fake.invalid",
      external_course_id: "C1",
      external_assignment_id: "A1",
      name: "Chapter 3 quiz",
    },
  },
  can_delete: false,
};

const BATCH = {
  id: 3,
  quiz_id: 7,
  status: "partial",
  results_revision: 9,
  destination: { provider: "fake", name: "Chapter 3 quiz" },
  requested_by_email: "instructor@example.com",
  created_at: "2026-01-03T00:00:00Z",
  outcome_counts: { accepted: 4, failed: 1, uncertain: 1 },
  snapshot_counts: { exported: 6 },
};

const BATCH_DETAIL = {
  ...BATCH,
  job_status: "succeeded",
  release_id: 2,
  items: [
    {
      id: 11,
      attempt_id: 7,
      enrollment_id: 42,
      student_name: "Learner One",
      provider_user_id: "u1",
      intended_total: "8.00",
      status: "accepted",
      attempts: 1,
      error: "",
    },
    {
      id: 12,
      attempt_id: 8,
      enrollment_id: 43,
      student_name: "Learner Two",
      provider_user_id: "u2",
      intended_total: "6.00",
      status: "uncertain",
      attempts: 1,
      error: "timeout",
    },
  ],
};

function stubFetch(role: string = "instructor") {
  const requests: { url: string; method: string; body: unknown }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    requests.push({ url, method, body: init?.body });
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/courses/1/") {
      return Promise.resolve(jsonResponse({ ...COURSE, role }));
    }
    if (url === "/api/v1/courses/1/quizzes/7/") return Promise.resolve(jsonResponse(QUIZ));
    if (url === "/api/v1/courses/1/quizzes/7/release/" && method === "GET") {
      return Promise.resolve(
        jsonResponse({ released: true, released_at: "2026-01-02T00:00:00Z", released_by: "Prof X" }),
      );
    }
    if (url === "/api/v1/courses/1/quizzes/7/exports/" && method === "GET") {
      return Promise.resolve(jsonResponse([BATCH]));
    }
    if (url === "/api/v1/courses/1/quizzes/7/exports/3/" && method === "GET") {
      return Promise.resolve(jsonResponse(BATCH_DETAIL));
    }
    if (url === "/api/v1/courses/1/quizzes/7/exports/" && method === "POST") {
      return Promise.resolve(jsonResponse(BATCH, 202));
    }
    if (url === "/api/v1/courses/1/quizzes/7/exports/3/reconcile/" && method === "POST") {
      return Promise.resolve(jsonResponse(BATCH_DETAIL));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/courses/1/quizzes/7/review"]}>
      <Routes>
        <Route
          path="/courses/:courseId/quizzes/:quizId/review"
          element={<QuizReviewPage />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("QuizReviewPage", () => {
  it("shows release state, CSV link, and export batches", async () => {
    stubFetch();
    renderPage();

    expect(await screen.findByText(/Grades released/)).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Download responses CSV" }),
    ).toHaveAttribute("href", "/api/v1/courses/1/quizzes/7/responses.csv");
    expect(screen.getByText(/Partially exported/)).toBeInTheDocument();
    // Instructor sees the export action.
    expect(
      screen.getByRole("button", { name: "Export grades to Canvas" }),
    ).toBeEnabled();
  });

  it("expands a batch and reconciles uncertain items", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText(/Partially exported/);

    await userEvent.click(screen.getByRole("button", { name: /Export #3/ }));
    expect(await screen.findByText("Learner One")).toBeInTheDocument();
    expect(screen.getByText("timeout")).toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("button", { name: "Reconcile uncertain" }),
    );
    await waitFor(() => {
      expect(
        requests.some(
          (r) => r.url.endsWith("/exports/3/reconcile/") && r.method === "POST",
        ),
      ).toBe(true);
    });
  });

  it("hides instructor export actions from TAs", async () => {
    stubFetch("ta");
    renderPage();
    await screen.findByText(/Partially exported/);
    expect(
      screen.queryByRole("button", { name: "Export grades to Canvas" }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByText(/Only instructors can start, reconcile, or retry exports/),
    ).toBeInTheDocument();
    // TAs still see release state and can release per quiz permissions.
    expect(screen.getByText(/Grades released/)).toBeInTheDocument();
  });
});
