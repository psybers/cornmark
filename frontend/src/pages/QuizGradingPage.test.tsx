import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { QuizGradingPage } from "./QuizGradingPage";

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
  lms_open_at: null,
  lms_due_at: null,
  open_at: null,
  due_at: null,
  effective_open_at: null,
  effective_due_at: null,
  description: "",
  state: "published",
  revision: 4,
  export: { released: false, results_revision: 0, destination: null },
  can_delete: false,
};

const QUESTIONS = {
  revision: 4,
  questions: [
    {
      id: 11,
      parent_id: null,
      position: 0,
      depth: 0,
      title: "Define osmosis",
      body: "",
      kind: "leaf",
      question_type: "short_answer",
      selection_mode: null,
      points: "5.00",
      expected: null,
      options: [],
      match_items: [],
    },
    {
      id: 12,
      parent_id: null,
      position: 1,
      depth: 0,
      title: "Essay",
      body: "",
      kind: "leaf",
      question_type: "essay",
      selection_mode: null,
      points: "5.00",
      expected: null,
      options: [],
      match_items: [],
    },
  ],
};

const ATTEMPTS = {
  attempts: [
    {
      id: 7,
      state: "submitted",
      submitted_at: "2026-01-02T12:00:00Z",
      created_at: "2026-01-01T00:00:00Z",
      enrollment_id: 42,
      student_name: "Learner One",
      student_name_is_person: true,
      anon_id: "AB12CD345",
      responses: [],
      grades: {
        "11": {
          state: "graded",
          points: "5.00",
          max_points: "5.00",
          source: "auto",
          comment: "",
          revision: 1,
        },
      },
      grade_totals: { earned: "5.00", possible: "10.00", ungraded: 1, complete: false },
    },
    {
      id: 8,
      state: "in_progress",
      submitted_at: null,
      created_at: "2026-01-01T00:00:00Z",
      enrollment_id: 43,
      student_name: "Learner Two",
      student_name_is_person: true,
      anon_id: "ZZ99YY888",
      responses: [],
      grades: {},
      grade_totals: { earned: "0.00", possible: "10.00", ungraded: 2, complete: false },
    },
  ],
};

function stubFetch(attempts: unknown = ATTEMPTS) {
  const fetchMock = vi.fn().mockImplementation((url: string) => {
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/courses/1/") return Promise.resolve(jsonResponse(COURSE));
    if (url === "/api/v1/courses/1/quizzes/7/") return Promise.resolve(jsonResponse(QUIZ));
    if (url === "/api/v1/courses/1/quizzes/7/attempts/") {
      return Promise.resolve(jsonResponse(attempts));
    }
    if (url === "/api/v1/courses/1/quizzes/7/questions/") {
      return Promise.resolve(jsonResponse(QUESTIONS));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderPage(path = "/courses/1/quizzes/7/grading") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route
          path="/courses/:courseId/quizzes/:quizId/grading"
          element={<QuizGradingPage />}
        />
        <Route
          path="/courses/:courseId/quizzes/:quizId/grading/:questionId"
          element={<div>question grading</div>}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("QuizGradingPage", () => {
  it("renders the attempts × questions matrix with grade cells", async () => {
    stubFetch();
    renderPage();

    expect(await screen.findByText("Learner One")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: grading quizzes/ }),
    ).toHaveAttribute("href", "/help/quiz-grading");
    expect(screen.getByText("Learner Two")).toBeInTheDocument();
    // Question columns link into per-question grading.
    const qLink = screen.getByRole("link", { name: "Define osmosis" });
    expect(qLink).toHaveAttribute("href", "/courses/1/quizzes/7/grading/11");
    // Auto-graded cell shows source + points; ungraded shows red state.
    expect(screen.getByText("Auto: 5.00 / 5.00 pts")).toBeInTheDocument();
    expect(screen.getAllByText("Ungraded").length).toBeGreaterThan(0);
    // Student names link to the submissions page.
    expect(screen.getByRole("link", { name: "Learner One" })).toHaveAttribute(
      "href",
      "/courses/1/quizzes/7/submissions",
    );
    expect(screen.queryByText("Page 1 of 1 (2 submissions)")).not.toBeInTheDocument();
  });

  it("filters attempts by state", async () => {
    stubFetch();
    renderPage();
    await screen.findByText("Learner One");

    await userEvent.selectOptions(screen.getByLabelText("Submission state"), "submitted");
    expect(screen.getByText("Learner One")).toBeInTheDocument();
    expect(screen.queryByText("Learner Two")).not.toBeInTheDocument();
  });

  it("filters attempts by grading state", async () => {
    stubFetch();
    renderPage();
    await screen.findByText("Learner One");

    await userEvent.selectOptions(screen.getByLabelText("Grading state"), "graded");
    expect(screen.getByText("Learner One")).toBeInTheDocument();
    expect(screen.queryByText("Learner Two")).not.toBeInTheDocument();
  });

  it("applies an exact enrollment filter from a grading-row link", async () => {
    stubFetch();
    renderPage("/courses/1/quizzes/7/grading?enrollment=43");
    expect(await screen.findByText("Learner Two")).toBeInTheDocument();
    expect(screen.queryByText("Learner One")).not.toBeInTheDocument();
    expect(screen.getByText(/Exact student link applied/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Clear exact student filter" }));
    expect(await screen.findByText("Learner One")).toBeInTheDocument();
  });

  it("searches and sorts attempts by visible student name", async () => {
    stubFetch();
    renderPage();
    await screen.findByText("Learner One");

    await userEvent.type(screen.getByLabelText("Search student"), "two");
    expect(screen.queryByText("Learner One")).not.toBeInTheDocument();
    expect(screen.getByText("Learner Two")).toBeInTheDocument();
    expect(screen.getByText("Showing 1 of 2 attempts.")).toBeInTheDocument();

    await userEvent.clear(screen.getByLabelText("Search student"));
    await userEvent.type(screen.getByLabelText("Search student"), "all");
    expect(screen.getByLabelText("Search student")).toHaveValue("all");
    await userEvent.clear(screen.getByLabelText("Search student"));
    await userEvent.type(screen.getByLabelText("Search student"), "1");
    expect(screen.getByLabelText("Search student")).toHaveValue("1");

    await userEvent.clear(screen.getByLabelText("Search student"));
    await userEvent.click(
      screen.getByRole("button", {
        name: "Student, sorted by first last, A–Z. Activate to sort Z–A",
      }),
    );
    const rows = screen.getAllByRole("row");
    expect(rows[1]).toHaveTextContent("Learner Two");
    expect(rows[2]).toHaveTextContent("Learner One");
  });

  it("sorts attempts by first-last or last-first name order", async () => {
    const customAttempts = {
      attempts: ATTEMPTS.attempts.map((attempt, index) => ({
        ...attempt,
        student_name: index === 0 ? "Alex Zulu" : "Zulu Alpha",
      })),
    };
    stubFetch(customAttempts);
    renderPage();
    await screen.findByText("Alex Zulu");

    const rowOrder = () => screen.getAllByRole("row").map((row) => row.textContent ?? "");
    const alexIndex = () => rowOrder().findIndex((text) => text.includes("Alex Zulu"));
    const zuluIndex = () => rowOrder().findIndex((text) => text.includes("Zulu Alpha"));
    expect(screen.queryByLabelText("Sort students")).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", {
        name: "Name format: first last. Activate to use last, first",
      }),
    ).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /Student/ })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );
    expect(alexIndex()).toBeLessThan(zuluIndex());

    await userEvent.click(
      screen.getByRole("button", {
        name: "Name format: first last. Activate to use last, first",
      }),
    );
    const formattedAlexIndex = () =>
      rowOrder().findIndex((text) => text.includes("Zulu, Alex"));
    const formattedZuluIndex = () =>
      rowOrder().findIndex((text) => text.includes("Alpha, Zulu"));
    expect(formattedZuluIndex()).toBeLessThan(formattedAlexIndex());
    expect(screen.queryByText("Alex Zulu")).not.toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("button", {
        name: "Student, sorted by last, first, A–Z. Activate to sort Z–A",
      }),
    );
    expect(formattedAlexIndex()).toBeLessThan(formattedZuluIndex());
    expect(screen.getByRole("columnheader", { name: /Student/ })).toHaveAttribute(
      "aria-sort",
      "descending",
    );

    await userEvent.type(screen.getByLabelText("Search student"), "Zulu, Alex");
    expect(screen.getByText("Zulu, Alex")).toBeInTheDocument();
    expect(screen.queryByText("Alpha, Zulu")).not.toBeInTheDocument();
  });

  it("shows the empty state when there are no leaf questions", async () => {
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "t" }));
      if (url === "/api/v1/courses/1/") return Promise.resolve(jsonResponse(COURSE));
      if (url === "/api/v1/courses/1/quizzes/7/") return Promise.resolve(jsonResponse(QUIZ));
      if (url === "/api/v1/courses/1/quizzes/7/attempts/") {
        return Promise.resolve(jsonResponse({ attempts: [] }));
      }
      if (url === "/api/v1/courses/1/quizzes/7/questions/") {
        return Promise.resolve(jsonResponse({ revision: 4, questions: [] }));
      }
      return Promise.resolve(jsonResponse({ code: "nf" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);
    renderPage();
    expect(await screen.findByText("No questions yet")).toBeInTheDocument();
  });
});
