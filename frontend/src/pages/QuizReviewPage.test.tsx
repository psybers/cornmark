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

const QUIZ_RELEASED = {
  ...QUIZ,
  export: { ...QUIZ.export, released: true },
};

function stubFetch(
  role: string = "instructor",
  quiz: unknown = QUIZ,
  courseOverrides: Record<string, unknown> = {},
) {
  const fetchMock = vi.fn().mockImplementation((url: string) => {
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
      return Promise.resolve(jsonResponse(quiz));
    }
    if (url === "/api/v1/courses/1/quizzes/7/release/") {
      return Promise.resolve(
        jsonResponse({
          released: (quiz as typeof QUIZ).export.released,
          released_at: (quiz as typeof QUIZ).export.released ? "2026-11-20T10:00:00Z" : null,
          released_by: null,
        }),
      );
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
