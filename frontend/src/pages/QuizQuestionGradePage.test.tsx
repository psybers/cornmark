import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { QuizQuestionGradePage } from "./QuizQuestionGradePage";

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

const QUESTION = {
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
};

const QUESTIONS = {
  revision: 4,
  questions: [
    QUESTION,
    {
      ...QUESTION,
      id: 12,
      position: 1,
      title: "Explain diffusion",
    },
    {
      ...QUESTION,
      id: 13,
      position: 2,
      kind: "group",
      question_type: null,
      title: "Section B",
    },
    {
      ...QUESTION,
      id: 14,
      parent_id: 13,
      position: 0,
      depth: 1,
      title: "Label the cell",
    },
  ],
};

const GROUPS = {
  question: QUESTION,
  correct_answer: {
    question_type: "short_answer",
    accepted: ["water"],
    strip_spaces: false,
    lowercase: false,
    regex_enabled: false,
  },
  groups: [
    {
      key: '{"text":"water"}',
      label: '{"text":"water"}',
      answer_feedback: {
        question_type: "short_answer",
        status: "correct",
        answered: true,
        details: {
          accepted: ["water"],
          regex_enabled: false,
          strip_spaces: false,
          lowercase: false,
        },
      },
      members: [
        {
          attempt_id: 7,
          enrollment_id: 42,
          student_name: "Learner One",
          anon_id: "AB12CD345",
          attempt_state: "submitted",
          submitted_at: "2026-01-02T12:00:00Z",
          response: {
            question_id: 11,
            revision: 1,
            payload: { text: "water" },
            file: null,
          },
          grade: {
            state: "graded",
            points: "5.00",
            max_points: "5.00",
            source: "auto",
            comment: "",
            revision: 2,
          },
        },
        {
          attempt_id: 8,
          enrollment_id: 43,
          student_name: "Learner Two",
          anon_id: "ZZ99YY888",
          attempt_state: "submitted",
          submitted_at: "2026-01-02T12:00:00Z",
          response: {
            question_id: 11,
            revision: 1,
            payload: { text: "water" },
            file: null,
          },
          grade: {
            state: "graded",
            points: "0.00",
            max_points: "5.00",
            source: "auto",
            comment: "",
            revision: 1,
          },
        },
      ],
    },
    {
      key: null,
      label: "No answer",
      answer_feedback: {
        question_type: "short_answer",
        status: "unanswered",
        answered: false,
        details: {
          accepted: ["water"],
          regex_enabled: false,
          strip_spaces: false,
          lowercase: false,
        },
      },
      members: [
        {
          attempt_id: 9,
          enrollment_id: 44,
          student_name: "Learner Three",
          anon_id: "",
          attempt_state: "in_progress",
          submitted_at: null,
          response: { question_id: 11, revision: 0, payload: {}, file: null },
          grade: null,
        },
      ],
    },
  ],
};

const REGRADE_DETAIL = {
  id: 11,
  status: "pending",
  reason: "I answered 42 but got zero credit.",
  resolution_note: "",
  student_label: "Learner One",
  question: { id: 11, title: "Define osmosis", question_type: "short_answer" },
  attempt: { id: 7, state: "submitted", submitted_at: "2026-01-02T12:00:00Z" },
  previous_request_id: null,
  resolved_by_email: null,
  resolved_at: null,
  created_at: "2026-01-03T12:00:00Z",
  updated_at: "2026-01-03T12:00:00Z",
  target: {
    attempt_id: 7,
    attempt_state: "submitted",
    grade: {
      id: 77,
      state: "graded",
      points: "0.00",
      max_points: "5.00",
      source: "manual",
      comment: "See rubric.",
      revision: 2,
      last_grader_email: "ta@example.com",
    },
  },
  events: [],
};

function stubFetch(
  regradeDetail: unknown = REGRADE_DETAIL,
  questions: typeof QUESTIONS = QUESTIONS,
  groupsDoc: Record<string, unknown> = GROUPS,
  gradeSaveResponder?: () => Promise<Response>,
) {
  const requests: { url: string; method: string; body: unknown }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const parsed =
      init?.body && typeof init.body === "string" ? JSON.parse(init.body) : undefined;
    requests.push({ url, method, body: parsed });
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/courses/1/") return Promise.resolve(jsonResponse(COURSE));
    if (url === "/api/v1/courses/1/quizzes/7/") return Promise.resolve(jsonResponse(QUIZ));
    if (url === "/api/v1/courses/1/quizzes/7/regrade-requests/11/resolve/" && method === "POST") {
      const outcome =
        typeof parsed?.outcome === "string" ? parsed.outcome : "upheld";
      return Promise.resolve(
        jsonResponse({
          ...REGRADE_DETAIL,
          status: outcome,
          resolution_note: typeof parsed?.note === "string" ? parsed.note : "",
          resolved_by_email: "grader@example.com",
          resolved_at: "2026-01-04T00:00:00Z",
          updated_at: "2026-01-04T00:00:00Z",
          target: {
            ...REGRADE_DETAIL.target,
            grade:
              outcome === "adjusted"
                ? {
                    ...(REGRADE_DETAIL.target.grade as object),
                    points: "4.00",
                    revision: 3,
                  }
                : REGRADE_DETAIL.target.grade,
          },
        }),
      );
    }
    if (url === "/api/v1/courses/1/quizzes/7/regrade-requests/11/") {
      return Promise.resolve(jsonResponse(regradeDetail));
    }
    if (url === "/api/v1/courses/1/quizzes/7/questions/") {
      return Promise.resolve(jsonResponse(questions));
    }
    const groupsMatch = url.match(
      /\/quizzes\/7\/questions\/(\d+)\/grading-groups\//,
    );
    if (groupsMatch && method === "GET") {
      const node = questions.questions.find(
        (q) => q.id === Number(groupsMatch[1]),
      );
      return Promise.resolve(
        jsonResponse({ ...groupsDoc, question: node ?? QUESTION }),
      );
    }
    const gradeMatch = url.match(
      /\/quizzes\/7\/attempts\/(\d+)\/grades\/(\d+)\/$/,
    );
    if (gradeMatch && method === "PUT") {
      if (gradeSaveResponder) return gradeSaveResponder();
      return Promise.resolve(
        jsonResponse({
          state: "graded",
          points: typeof parsed?.points === "string" ? parsed.points : null,
          max_points: "5.00",
          source: "manual",
          comment: typeof parsed?.comment === "string" ? parsed.comment : "",
          revision: 1,
        }),
      );
    }
    if (
      url === "/api/v1/courses/1/quizzes/7/questions/11/grades/apply/" &&
      method === "POST"
    ) {
      const body = parsed as { targets: { attempt_id: number }[] };
      return Promise.resolve(
        jsonResponse({
          results: body.targets.map((t) => ({
            attempt_id: t.attempt_id,
            status: "saved",
            grade: null,
          })),
        }),
      );
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderPage(path = "/courses/1/quizzes/7/grading/11") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route
          path="/courses/:courseId/quizzes/:quizId/grading/:questionId"
          element={<QuizQuestionGradePage />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

async function flushEffects() {
  await act(async () => {});
}


describe("QuizQuestionGradePage", () => {
  it("renders same-answer groups with members and shared answer", async () => {
    stubFetch();
    renderPage();

    expect(await screen.findByText("Define osmosis")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: grading quiz answer groups/ }),
    ).toHaveAttribute("href", "/help/quiz-grading#answer-groups");
    expect(screen.getByText(/2 students gave this answer/)).toBeInTheDocument();
    expect(screen.getByText("water")).toBeInTheDocument();
    // Right/wrong markup: status badge on the shared answer.
    expect(screen.getByText("Correct")).toBeInTheDocument();
    expect(screen.getByText("Correct answer")).toBeInTheDocument();
    expect(
      screen.getByText("Accepted answers: water"),
    ).toBeInTheDocument();
    expect(screen.getByText("Learner One")).toBeInTheDocument();
    expect(screen.getByText("Learner Two")).toBeInTheDocument();
    // Unanswered bucket renders separately.
    expect(screen.getByText(/1 student — No answer/)).toBeInTheDocument();
    // Per-member grade summaries.
    expect(screen.getAllByText("Auto: 5.00 / 5.00 pts").length).toBeGreaterThan(0);
  });

  it("links to the previous and next leaf questions in order", async () => {
    stubFetch();
    renderPage();

    expect(await screen.findByText("Define osmosis")).toBeInTheDocument();
    expect(
      screen.getByRole("navigation", { name: "Question navigation" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Question 1 of 3")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Explain diffusion →" }),
    ).toHaveAttribute("href", "/courses/1/quizzes/7/grading/12");
    expect(
      screen.queryByRole("link", { name: /←/ }),
    ).not.toBeInTheDocument();
  });

  it("shows both neighbors and preserves query params on a middle question", async () => {
    stubFetch();
    renderPage("/courses/1/quizzes/7/grading/12?attempt=7&regrade_request=11");

    expect(
      await screen.findByRole("link", { name: "← Define osmosis" }),
    ).toHaveAttribute(
      "href",
      "/courses/1/quizzes/7/grading/11?attempt=7&regrade_request=11",
    );
    expect(
      screen.getByRole("link", { name: "Label the cell →" }),
    ).toHaveAttribute(
      "href",
      "/courses/1/quizzes/7/grading/14?attempt=7&regrade_request=11",
    );
    expect(screen.getByText("Question 2 of 3")).toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Question navigation" });
    // Native DOM order is the keyboard focus order: question context first,
    // then the student action, next context, and help. The narrow layout
    // wraps these same nodes rather than reordering or hiding them.
    expect(
      Array.from(nav.querySelectorAll("a, button")).map((el) => el.textContent),
    ).toEqual([
      "← Define osmosis",
      "Next ungraded",
      "Label the cell →",
      "Shortcuts (?)",
    ]);
  });

  it("shows only the previous link on the last leaf question", async () => {
    stubFetch();
    renderPage("/courses/1/quizzes/7/grading/14");

    expect(
      await screen.findByRole("link", { name: "← Explain diffusion" }),
    ).toHaveAttribute("href", "/courses/1/quizzes/7/grading/12");
    expect(screen.getByText("Question 3 of 3")).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: /→/ }),
    ).not.toBeInTheDocument();
  });

  it("keeps progress and shortcut help visible for a single-question quiz", async () => {
    stubFetch(REGRADE_DETAIL, {
      ...QUESTIONS,
      questions: [QUESTIONS.questions[0]],
    });
    renderPage();

    expect(await screen.findByText("Define osmosis")).toBeInTheDocument();
    expect(
      screen.getByRole("navigation", { name: "Question navigation" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Question 1 of 1")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Shortcuts (?)" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /→/ })).not.toBeInTheDocument();
  });

  it("opens shortcut help and navigates students and questions with shortcuts", async () => {
    stubFetch();
    renderPage();

    expect(await screen.findByRole("heading", { name: "Define osmosis" })).toBeInTheDocument();
    await flushEffects();
    fireEvent.keyDown(window, { key: "?" });
    const dialog = await screen.findByRole("dialog", { name: "Keyboard shortcuts" });
    expect(dialog).toHaveTextContent("Previous / next student");
    expect(dialog).toHaveTextContent("Previous / next question");
    expect(dialog).toHaveTextContent("Save and edit the next ungraded student");
    await userEvent.click(screen.getByRole("button", { name: "Close keyboard shortcuts" }));

    fireEvent.keyDown(window, { key: "." });
    expect(await screen.findByRole("heading", { name: "Explain diffusion" })).toBeInTheDocument();
    await flushEffects();
    fireEvent.keyDown(window, { key: "," });
    expect(await screen.findByRole("heading", { name: "Define osmosis" })).toBeInTheDocument();
  });

  it("steps through students without wrapping at the boundaries", async () => {
    stubFetch();
    renderPage();

    expect(await screen.findByRole("heading", { name: "Define osmosis" })).toBeInTheDocument();
    await flushEffects();
    const expandedEditorIn = (name: string) => {
      const row = screen.getByText(name).closest("li");
      expect(row).not.toBeNull();
      return within(row as HTMLElement).getByRole("button", { name: "Hide grade editor" });
    };

    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(expandedEditorIn("Learner One")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(expandedEditorIn("Learner One")).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(expandedEditorIn("Learner Two")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(expandedEditorIn("Learner Three")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(expandedEditorIn("Learner Three")).toBeInTheDocument();
  });

  it("confirms before collapsing a dirty grade editor", async () => {
    stubFetch();
    renderPage();

    expect(await screen.findByRole("heading", { name: "Define osmosis" })).toBeInTheDocument();
    const editButtons = await screen.findAllByRole("button", { name: "Edit grade" });
    await userEvent.click(editButtons[2]);
    const points = await screen.findByLabelText("Points for question 11");
    await userEvent.type(points, "4");
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);

    await userEvent.click(screen.getByRole("button", { name: "Hide grade editor" }));
    expect(confirmSpy).toHaveBeenCalledWith("Discard unsaved grade edits?");
    expect(screen.getByLabelText("Points for question 11")).toBeInTheDocument();

    confirmSpy.mockReturnValue(true);
    await userEvent.click(screen.getByRole("button", { name: "Hide grade editor" }));
    expect(screen.queryByLabelText("Points for question 11")).not.toBeInTheDocument();
    confirmSpy.mockRestore();
  });

  it("confirms before leaving a question with unsaved grade edits", async () => {
    stubFetch();
    renderPage();

    expect(await screen.findByRole("heading", { name: "Define osmosis" })).toBeInTheDocument();
    const editButtons = await screen.findAllByRole("button", { name: "Edit grade" });
    await userEvent.click(editButtons[2]);
    const points = await screen.findByLabelText("Points for question 11");
    await userEvent.type(points, "4");
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);

    fireEvent.keyDown(window, { key: "." });
    expect(confirmSpy).toHaveBeenCalledWith("Discard unsaved grade edits?");
    expect(screen.getByRole("heading", { name: "Define osmosis" })).toBeInTheDocument();

    confirmSpy.mockReturnValue(true);
    fireEvent.keyDown(window, { key: "." });
    expect(await screen.findByRole("heading", { name: "Explain diffusion" })).toBeInTheDocument();
    confirmSpy.mockRestore();
  });

  it("opens the next ungraded student with z", async () => {
    stubFetch();
    renderPage();

    expect(await screen.findByRole("heading", { name: "Define osmosis" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Points for question 11")).not.toBeInTheDocument();
    await flushEffects();
    fireEvent.keyDown(window, { key: "z" });

    expect(await screen.findByLabelText("Points for question 11")).toBeInTheDocument();
    const learnerThree = screen.getByText("Learner Three").closest("li");
    expect(learnerThree).not.toBeNull();
    expect(within(learnerThree as HTMLElement).getByRole("button", { name: "Hide grade editor" })).toBeInTheDocument();
  });

  it("saves an open grade editor with Ctrl+S", async () => {
    const requests = stubFetch();
    renderPage();

    expect(await screen.findByRole("heading", { name: "Define osmosis" })).toBeInTheDocument();
    await flushEffects();
    fireEvent.keyDown(window, { key: "z" });
    const points = await screen.findByLabelText("Points for question 11");
    await userEvent.type(points, "4");
    fireEvent.keyDown(window, { key: "s", ctrlKey: true });

    await waitFor(() => {
      expect(
        requests.some(
          (r) => r.method === "PUT" && r.url.includes("/attempts/9/grades/11/"),
        ),
      ).toBe(true);
    });
  });

  it("saves and opens the next ungraded student with Ctrl+Enter", async () => {
    const groupsWithTwoUngraded = {
      ...GROUPS,
      groups: [
        {
          ...GROUPS.groups[0],
          members: [
            GROUPS.groups[0].members[0],
            { ...GROUPS.groups[0].members[1], grade: null },
          ],
        },
        GROUPS.groups[1],
      ],
    };
    const requests = stubFetch(REGRADE_DETAIL, QUESTIONS, groupsWithTwoUngraded);
    renderPage();

    expect(await screen.findByRole("heading", { name: "Define osmosis" })).toBeInTheDocument();
    const editButtons = await screen.findAllByRole("button", { name: "Edit grade" });
    await userEvent.click(editButtons[1]);
    const points = await screen.findByLabelText("Points for question 11");
    await userEvent.type(points, "4");
    const confirmSpy = vi.spyOn(window, "confirm");
    fireEvent.keyDown(window, { key: "Enter", ctrlKey: true });

    await waitFor(() => {
      expect(
        requests.some(
          (r) => r.method === "PUT" && r.url.includes("/attempts/8/grades/11/"),
        ),
      ).toBe(true);
    });
    await waitFor(() => {
      const learnerThree = screen.getByText("Learner Three").closest("li");
      expect(learnerThree).not.toBeNull();
      expect(
        within(learnerThree as HTMLElement).getByRole("button", { name: "Hide grade editor" }),
      ).toBeInTheDocument();
    });
    expect(confirmSpy).not.toHaveBeenCalled();
    confirmSpy.mockRestore();
  });

  it("does not advance past edits made while save-and-next is in flight", async () => {
    const groupsWithTwoUngraded = {
      ...GROUPS,
      groups: [
        {
          ...GROUPS.groups[0],
          members: [
            GROUPS.groups[0].members[0],
            { ...GROUPS.groups[0].members[1], grade: null },
          ],
        },
        GROUPS.groups[1],
      ],
    };
    let resolveSave!: (response: Response) => void;
    const saveResponse = new Promise<Response>((resolve) => {
      resolveSave = resolve;
    });
    stubFetch(REGRADE_DETAIL, QUESTIONS, groupsWithTwoUngraded, () => saveResponse);
    renderPage();

    expect(await screen.findByRole("heading", { name: "Define osmosis" })).toBeInTheDocument();
    const editButtons = await screen.findAllByRole("button", { name: "Edit grade" });
    await userEvent.click(editButtons[1]);
    const points = await screen.findByLabelText("Points for question 11");
    await userEvent.type(points, "4");
    fireEvent.keyDown(window, { key: "Enter", ctrlKey: true });
    await waitFor(() => expect(screen.getByRole("button", { name: "Saving…" })).toBeDisabled());

    await userEvent.type(points, "5");
    // Simulate the post-save reload observing the acknowledged revision.
    // Newer in-flight input must still survive that refresh.
    (groupsWithTwoUngraded.groups[0].members[1] as { grade: unknown }).grade = {
      state: "graded",
      points: "4",
      max_points: "5.00",
      source: "manual",
      comment: "",
      revision: 2,
    };
    resolveSave(
      jsonResponse({
        state: "graded",
        points: "4",
        max_points: "5.00",
        source: "manual",
        comment: "",
        revision: 2,
      }),
    );

    expect(await screen.findByText("Grade saved.")).toBeInTheDocument();
    const learnerTwo = screen.getByText("Learner Two").closest("li");
    const learnerThree = screen.getByText("Learner Three").closest("li");
    expect(learnerTwo).not.toBeNull();
    expect(learnerThree).not.toBeNull();
    expect(
      within(learnerTwo as HTMLElement).getByRole("button", { name: "Hide grade editor" }),
    ).toBeInTheDocument();
    expect(
      within(learnerThree as HTMLElement).queryByRole("button", { name: "Hide grade editor" }),
    ).not.toBeInTheDocument();
    expect(screen.getByLabelText("Points for question 11")).toHaveValue("45");
  });

  it("does not render a correct-answer panel for manual-only questions", async () => {
    stubFetch(REGRADE_DETAIL, QUESTIONS, { ...GROUPS, correct_answer: null });
    renderPage();

    expect(await screen.findByText("Define osmosis")).toBeInTheDocument();
    expect(screen.queryByText("Correct answer")).not.toBeInTheDocument();
  });

  it("shows the linked regrade request and focuses the disputed attempt", async () => {
    stubFetch();
    renderPage("/courses/1/quizzes/7/grading/11?attempt=7&regrade_request=11");

    expect(await screen.findByText("Regrade request #11")).toBeInTheDocument();
    expect(
      screen.getByText("I answered 42 but got zero credit."),
    ).toBeInTheDocument();
    expect(screen.getByText(/Current score 0\.00 \/ 5\.00/)).toBeInTheDocument();
    expect(screen.getByText("regrade request")).toBeInTheDocument();
    expect(
      await screen.findByRole("button", { name: "Hide grade editor" }),
    ).toBeInTheDocument();
  });

  it("rejects a regrade request for a different question", async () => {
    stubFetch({
      ...REGRADE_DETAIL,
      question: { id: 12, title: "Other question", question_type: "short_answer" },
    });
    renderPage("/courses/1/quizzes/7/grading/11?regrade_request=11");

    expect(
      await screen.findByText(
        "This regrade request belongs to a different question or attempt.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText("Regrade request #11")).not.toBeInTheDocument();
  });

  it("rejects a regrade request when the attempt param mismatches", async () => {
    stubFetch();
    renderPage("/courses/1/quizzes/7/grading/11?attempt=8&regrade_request=11");

    expect(
      await screen.findByText(
        "This regrade request belongs to a different question or attempt.",
      ),
    ).toBeInTheDocument();
  });

  it("resolves a pending regrade request from the grading view", async () => {
    const requests = stubFetch();
    renderPage("/courses/1/quizzes/7/grading/11?attempt=7&regrade_request=11");
    expect(await screen.findByText("Regrade request #11")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Resolve" }));
    await userEvent.selectOptions(screen.getByLabelText("Outcome"), "adjusted");
    await userEvent.type(screen.getByLabelText("Points"), "4.00");
    await userEvent.type(
      screen.getByLabelText(/Resolution note/),
      "Partial credit applied.",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Resolve request" }),
    );

    await waitFor(() => {
      const resolve = requests.find(
        (r) =>
          r.method === "POST" &&
          r.url.endsWith("/regrade-requests/11/resolve/"),
      );
      expect(resolve?.body).toMatchObject({
        outcome: "adjusted",
        note: "Partial credit applied.",
        expected_revision: 2,
        points: "4.00",
      });
    });
    expect(await screen.findByText("Adjusted")).toBeInTheDocument();
    expect(screen.getByText("Partial credit applied.")).toBeInTheDocument();
  });

  it("refreshes the regrade request after a grade change", async () => {
    const requests = stubFetch();
    renderPage("/courses/1/quizzes/7/grading/11?attempt=7&regrade_request=11");
    await screen.findByText("Regrade request #11");

    await userEvent.click(
      screen.getAllByRole("button", { name: "Apply to 2 selected" })[0],
    );
    await screen.findByText(/Applied to 2 attempts/);

    await waitFor(() => {
      const gets = requests.filter(
        (r) => r.method === "GET" && r.url.includes("/regrade-requests/11/"),
      );
      expect(gets.length).toBeGreaterThanOrEqual(2);
    });
  });

  it("applies a shared grade to the selected group members", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Define osmosis");

    // Uncheck Learner Two so only Learner One is targeted.
    await userEvent.click(
      screen.getByRole("checkbox", { name: "Include Learner Two in shared grade" }),
    );
    await userEvent.type(
      screen.getAllByLabelText("Shared points for this answer group")[0],
      "4",
    );
    await userEvent.type(
      screen.getAllByLabelText("Shared grade comment for this answer group")[0],
      "good",
    );
    await userEvent.click(
      screen.getAllByRole("button", { name: /Apply to 1 selected/ })[0],
    );

    await waitFor(() => {
      const post = requests.find(
        (r) => r.url.includes("/grades/apply/") && r.method === "POST",
      );
      expect(post).toBeDefined();
      expect(post?.body).toMatchObject({
        points: "4",
        comment: "good",
        targets: [{ attempt_id: 7, expected_revision: 2 }],
      });
      // `excluded` is omitted so the backend preserves per-member exclusion.
      expect(post?.body).not.toHaveProperty("excluded");
    });
    expect(await screen.findByText(/Applied to 1 attempt/)).toBeInTheDocument();
  });

  it("edits an individual member grade through the shared editor", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Define osmosis");

    await userEvent.click(screen.getAllByRole("button", { name: "Edit grade" })[0]);
    const editor = await screen.findByLabelText("Points for question 11");
    await userEvent.clear(editor);
    await userEvent.type(editor, "3");
    await userEvent.click(screen.getByRole("button", { name: "Save grade" }));

    await waitFor(() => {
      const put = requests.find(
        (r) => r.url.includes("/grades/11/") && r.method === "PUT",
      );
      expect(put).toBeDefined();
      expect(String(put?.url)).toContain("/attempts/7/grades/11/");
    });
  });
});
