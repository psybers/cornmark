import { render, screen } from "@testing-library/react";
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
  lms_time_zone: "America/Denver",
  last_sync_at: null,
  last_sync_error: "",
  last_roster_sync_at: null,
  sync_stale: false,
  can_release_grades: true,
  can_export_grades: true,
};

const QUIZ = {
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
  revision: 4,
  export: {
    released: false,
    results_revision: 0,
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

const READINESS = {
  active_enrollments: 8,
  submitted_attempts: 5,
  in_progress_attempts: 2,
  no_attempts: 1,
  fully_graded_submitted_attempts: 3,
  incomplete_submitted_attempts: 2,
  ungraded_items: 4,
  open_regrade_requests: 2,
  provider_ineligible_exportable_totals: 1,
};

const QUIZ_RELEASED = {
  ...QUIZ,
  export: { ...QUIZ.export, released: true },
};

function stubFetch(
  role: string = "instructor",
  quiz: unknown = QUIZ,
  courseOverrides: Record<string, unknown> = {},
) {
  let released = (quiz as typeof QUIZ).export.released;
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/courses/1/") {
      return Promise.resolve(jsonResponse({
        ...COURSE,
        ...courseOverrides,
        role,
        can_export_grades: role === "instructor",
      }));
    }
    if (url === "/api/v1/courses/1/quizzes/7/") {
      return Promise.resolve(jsonResponse(
        released
          ? { ...(quiz as typeof QUIZ), export: { ...(quiz as typeof QUIZ).export, released: true, results_revision: 1 } }
          : quiz,
      ));
    }
    if (url === "/api/v1/courses/1/quizzes/7/release/") {
      if (init?.method === "POST") {
        released = true;
      }
      return Promise.resolve(
        jsonResponse({
          released,
          released_at: released ? "2026-11-20T10:00:00Z" : null,
          released_by: null,
        }),
      );
    }
    if (url === "/api/v1/courses/1/quizzes/7/review-readiness/") {
      return Promise.resolve(jsonResponse(READINESS));
    }
    if (url === "/api/v1/courses/1/quizzes/7/exports/") {
      return Promise.resolve(jsonResponse([]));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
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
  it("shows the release control and the LMS export panel", async () => {
    stubFetch();
    renderPage();

    expect(await screen.findByText("Learner grade release")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: quiz review, release, and export/ }),
    ).toHaveAttribute("href", "/help/quiz-grading#review-release-and-export");
    // QuizExportsPanel renders its own section + CSV link.
    expect(await screen.findByText("LMS export")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Download responses CSV" }),
    ).toHaveAttribute("href", "/api/v1/courses/1/quizzes/7/responses.csv");
  });

  it("renders release time in the course timezone", async () => {
    stubFetch("instructor", QUIZ_RELEASED);
    renderPage();

    expect(
      await screen.findByText(/on Nov 20, 2026, 3:00 AM/),
    ).toBeInTheDocument();
  });

  it("enables the LMS export action once grades are released", async () => {
    stubFetch("instructor", QUIZ_RELEASED);
    renderPage();

    expect(await screen.findByText("LMS export")).toBeInTheDocument();
    expect(
      await screen.findByRole("button", { name: "Export grades to LMS" }),
    ).toBeEnabled();
  });

  it("shows the export panel to TAs without instructor actions", async () => {
    stubFetch("ta");
    renderPage();

    expect(await screen.findByText("Learner grade release")).toBeInTheDocument();
    expect(await screen.findByText("LMS export")).toBeInTheDocument();
    // TA sees batches/CSV but not the start-export action (panel gates on isInstructor).
    expect(
      screen.queryByRole("button", { name: "Export grades to LMS" }),
    ).not.toBeInTheDocument();
  });


  it("shows readiness counts with links to filtered grading and submission surfaces", async () => {
    stubFetch();
    renderPage();

    expect(await screen.findByText("Release and export readiness")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "8 active roster learners" })).toHaveAttribute(
      "href",
      "/courses/1/quizzes/7/submissions",
    );
    expect(screen.getByRole("link", { name: /Submitted attempts/ })).toHaveAttribute(
      "href",
      "/courses/1/quizzes/7/grading?state=submitted",
    );
    expect(screen.getByRole("link", { name: /Fully graded/ })).toHaveAttribute(
      "href",
      "/courses/1/quizzes/7/grading?state=submitted&result_status=complete",
    );
    expect(screen.getByRole("link", { name: /Needs manual grading/ })).toHaveAttribute(
      "href",
      "/courses/1/quizzes/7/grading?state=submitted&result_status=ungraded",
    );
    expect(screen.getByRole("link", { name: /In progress/ })).toHaveAttribute(
      "href",
      "/courses/1/quizzes/7/submissions?state=in_progress",
    );
    expect(screen.getByRole("link", { name: /No attempt/ })).toHaveAttribute(
      "href",
      "/courses/1/quizzes/7/submissions?state=no_attempt",
    );
    expect(screen.getByRole("link", { name: /Open regrade requests/ })).toHaveAttribute(
      "href",
      "#quiz-regrade-heading",
    );
    expect(screen.getByText(/1 otherwise complete total/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Review active roster rows" })).toHaveAttribute(
      "href",
      "/courses/1/roster?role=student&state=active",
    );
  });

  it("includes release consequences in the permanent release confirmation", async () => {
    stubFetch();
    renderPage();

    await userEvent.click(
      await screen.findByRole("button", { name: "Release grades to learners" }),
    );
    const confirmation = screen.getByRole("group", {
      name: "Release grades to learners confirmation",
    });
    expect(confirmation).toHaveTextContent("Submitted attempts: 5");
    expect(confirmation).toHaveTextContent("fully graded submitted attempts: 3");
    expect(confirmation).toHaveTextContent("In-progress attempts: 2");
    expect(confirmation).toHaveTextContent("Active roster learners with no attempt: 1");
    expect(confirmation).toHaveTextContent("Ungraded question items: 4");
  });

  it("reloads quiz and readiness state after release so export becomes available", async () => {
    stubFetch();
    renderPage();

    await userEvent.click(
      await screen.findByRole("button", { name: "Release grades to learners" }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Yes, release grades" }));

    expect(await screen.findByText(/on Nov 20, 2026, 3:00 AM/)).toBeInTheDocument();
    expect(
      await screen.findByRole("button", { name: "Export grades to LMS" }),
    ).toBeEnabled();
  });

  it("includes export scope and exclusion counts in the export confirmation", async () => {
    stubFetch("instructor", QUIZ_RELEASED);
    renderPage();

    await userEvent.click(
      await screen.findByRole("button", { name: "Export grades to LMS" }),
    );
    const confirmation = screen.getByRole("group", {
      name: "Export grades to LMS confirmation",
    });
    expect(confirmation).toHaveTextContent("Complete submitted totals in export scope: 3");
    expect(confirmation).toHaveTextContent("Incomplete submitted attempts: 2");
    expect(confirmation).toHaveTextContent("In-progress attempts omitted rather than zero-filled: 2");
    expect(confirmation).toHaveTextContent("Active roster learners with no attempt omitted rather than zero-filled: 1");
    expect(confirmation).toHaveTextContent("course's provider: 1");
  });

  it("hides LMS export UI in a disconnected course while keeping release and the responses CSV", async () => {
    stubFetch("instructor", QUIZ, { has_lms: false, lms_connection: null, lms_time_zone: null });
    renderPage();

    expect(await screen.findByText("Learner grade release")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "CSV export" })).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Download responses CSV" }),
    ).toHaveAttribute("href", "/api/v1/courses/1/quizzes/7/responses.csv");
    expect(screen.queryByText("LMS export")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Export grades to LMS" }),
    ).not.toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(/LMS/);

    await userEvent.click(screen.getByRole("button", { name: "Release grades to learners" }));
    const confirmation = screen.getByRole("group", {
      name: "Release grades to learners confirmation",
    });
    expect(confirmation).not.toHaveTextContent(/LMS/);
  });
});
