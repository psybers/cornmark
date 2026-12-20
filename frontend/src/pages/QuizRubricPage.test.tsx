import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { QuizRubricPage } from "./QuizRubricPage";

vi.mock("../components/QuizQuestionEditor", () => ({
  QuizQuestionEditor: () => <div data-testid="question-editor" />,
}));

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
};

const QUIZ = {
  id: 7,
  assignment_id: 5,
  assignment_name: "Chapter 3 quiz",
  external_assignment_id: "ext-5",
  points_possible: "20.00",
  lms_open_at: null,
  lms_due_at: "2026-03-01T06:59:00Z",
  open_at: null,
  due_at: null,
  effective_open_at: null,
  effective_due_at: "2026-03-01T06:59:00Z",
  description: "Answer all questions.",
  state: "draft",
  revision: 2,
  export: { released: false, results_revision: 0, destination: null },
  can_delete: true,
};

function stubFetch(courseRole = "instructor") {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation((url: string) => {
      if (url === "/api/v1/courses/1/" && courseRole) {
        return Promise.resolve(jsonResponse({ ...COURSE, role: courseRole }));
      }
      if (url === "/api/v1/courses/1/quizzes/7/") {
        return Promise.resolve(jsonResponse(QUIZ));
      }
      return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
    }),
  );
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/courses/1/quizzes/7/outline"]}>
      <Routes>
        <Route
          path="/courses/:courseId/quizzes/:quizId/outline"
          element={<QuizRubricPage />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("QuizRubricPage", () => {
  it("shows the student preview button for staff", async () => {
    stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Outline" });
    expect(
      screen.getByRole("link", { name: /Help: authoring quiz questions/ }),
    ).toHaveAttribute("href", "/help/quizzes-staff#questions-the-outline-page");
    expect(screen.getByRole("link", { name: /Preview as student/ })).toHaveAttribute(
      "href",
      "/courses/1/quizzes/7/preview",
    );
  });

  it("hides the student preview button for learners", async () => {
    stubFetch("learner");
    renderPage();
    await screen.findByRole("heading", { name: "Outline" });
    expect(
      screen.queryByRole("link", { name: /Preview as student/ }),
    ).not.toBeInTheDocument();
  });
});
