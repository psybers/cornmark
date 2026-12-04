import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { QuizAttemptsPanel } from "./QuizAttemptsPanel";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const QUESTIONS_DOC = {
  revision: 3,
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
      expected: { accepted: ["water"] },
      options: [],
      match_items: [],
    },
    {
      id: 12,
      parent_id: null,
      position: 1,
      depth: 0,
      title: "Order the steps",
      body: "",
      kind: "leaf",
      question_type: "ordering",
      selection_mode: null,
      points: "5.00",
      expected: null,
      options: [
        { id: 21, position: 0, text: "First", is_correct: false },
        { id: 22, position: 1, text: "Second", is_correct: false },
        { id: 23, position: 2, text: "Third", is_correct: false },
      ],
      match_items: [],
    },
    {
      id: 13,
      parent_id: null,
      position: 2,
      depth: 0,
      title: "Upload your work",
      body: "",
      kind: "leaf",
      question_type: "file_upload",
      selection_mode: null,
      points: "0.00",
      expected: null,
      options: [],
      match_items: [],
    },
  ],
};

const ATTEMPT = {
  id: 7,
  state: "submitted",
  submitted_at: "2026-01-02T12:00:00Z",
  created_at: "2026-01-01T00:00:00Z",
  enrollment_id: 42,
  student_name: "AB12 CD34",
  anon_id: "AB12 CD34",
  responses: [
    {
      question_id: 11,
      revision: 1,
      payload: { text: "water movement" },
      file: null,
    },
    {
      question_id: 12,
      revision: 0,
      payload: { option_ids: [23, 21, 22] },
      file: null,
    },
    {
      question_id: 13,
      revision: 0,
      payload: {},
      file: {
        filename: "answers.pdf",
        content_type: "application/pdf",
        size: 1024,
        url: "/api/v1/courses/1/quizzes/5/attempts/7/responses/13/file/",
      },
    },
  ],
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
  grade_totals: { earned: "5.00", possible: "15.00", ungraded: 2, complete: false },
  answer_feedback: {
    "11": {
      question_type: "short_answer",
      status: "incorrect",
      answered: true,
      details: {
        accepted: ["water"],
        regex_enabled: false,
        strip_spaces: true,
        lowercase: true,
      },
    },
    "12": {
      question_type: "ordering",
      status: "incorrect",
      answered: true,
      details: { submitted_ids: [23, 21, 22], correct_ids: [21, 22, 23] },
    },
  },
};

function stubFetch(
  attempts: unknown[] = [ATTEMPT],
  release: unknown = { released: false, released_at: null, released_by: null },
) {
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/courses/1/quizzes/5/release/" && (init?.method ?? "GET") === "GET") {
      return Promise.resolve(jsonResponse(release));
    }
    if (url === "/api/v1/courses/1/quizzes/5/release/" && init?.method === "POST") {
      return Promise.resolve(
        jsonResponse({ released: true, released_at: "2026-01-03T00:00:00Z", released_by: "Prof X" }),
      );
    }
    if (url.includes("/grades/") && init?.method === "PUT") {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
      return Promise.resolve(
        jsonResponse({
          state: body.excluded ? "excluded" : "graded",
          points: body.excluded ? null : (body.points ?? null),
          max_points: "5.00",
          source: "manual",
          comment: body.comment ?? "",
          revision: 1,
        }),
      );
    }
    if (url === "/api/v1/courses/1/quizzes/5/attempts/") {
      return Promise.resolve(jsonResponse({ attempts }));
    }
    if (url === "/api/v1/courses/1/quizzes/5/questions/") {
      return Promise.resolve(jsonResponse(QUESTIONS_DOC));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

function renderPanel() {
  return render(<QuizAttemptsPanel courseId="1" quizId={5} timeZone={null} />);
}

describe("QuizAttemptsPanel", () => {
  it("lists attempts and expands response review per question type", async () => {
    stubFetch();
    renderPanel();

    expect(await screen.findByText("AB12 CD34")).toBeInTheDocument();
    expect(screen.getAllByText("AB12 CD34")).toHaveLength(1);
    expect(screen.getByText(/Submitted/)).toBeInTheDocument();
    // Staff see grades regardless of release; learners do not.
    expect(screen.getByText(/cannot see scores until grades are released/)).toBeInTheDocument();
    expect(screen.queryByText(/points earned|score:/i)).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /Review responses/i }));

    const review = await screen.findByText("water movement");
    expect(review).toBeInTheDocument();
    // Auto-graded leaves carry server-computed right/wrong marks.
    expect(screen.getAllByText("Incorrect")).toHaveLength(2);
    expect(screen.getByText("Accepted answers: water")).toBeInTheDocument();
    expect(screen.getByText("Correct order")).toBeInTheDocument();
    // Ordering renders the submitted permutation in order.
    const ordered = screen.getAllByRole("listitem").map((li) => li.textContent);
    expect(ordered.some((text) => text?.includes("1. Third"))).toBe(true);
    expect(ordered.some((text) => text?.includes("2. First"))).toBe(true);
    // File answer links to the authenticated download.
    const link = screen.getByRole("link", { name: "answers.pdf" });
    expect(link).toHaveAttribute(
      "href",
      "/api/v1/courses/1/quizzes/5/attempts/7/responses/13/file/",
    );
  });

  it("shows the empty state when there are no attempts", async () => {
    stubFetch([]);
    renderPanel();
    expect(await screen.findByText("No attempts yet")).toBeInTheDocument();
  });

  it("reviews nested questions in authored document order", async () => {
    // Sibling-scoped positions repeat across groups; the review must
    // follow the depth-first document order, not a position re-sort.
    const nestedDoc = {
      revision: 1,
      questions: [
        { id: 10, parent_id: null, position: 0, depth: 0, title: "Group A", body: "", kind: "group", question_type: null, selection_mode: null, points: null, expected: null, options: [], match_items: [] },
        { id: 20, parent_id: 10, position: 0, depth: 1, title: "Child One", body: "", kind: "leaf", question_type: "short_answer", selection_mode: null, points: "1.00", expected: null, options: [], match_items: [] },
        { id: 11, parent_id: null, position: 1, depth: 0, title: "Group B", body: "", kind: "group", question_type: null, selection_mode: null, points: null, expected: null, options: [], match_items: [] },
        { id: 15, parent_id: 11, position: 0, depth: 1, title: "Child Two", body: "", kind: "leaf", question_type: "short_answer", selection_mode: null, points: "1.00", expected: null, options: [], match_items: [] },
      ],
    };
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (url === "/api/v1/courses/1/quizzes/5/attempts/") {
        return Promise.resolve(jsonResponse({ attempts: [ATTEMPT] }));
      }
      if (url === "/api/v1/courses/1/quizzes/5/questions/") {
        return Promise.resolve(jsonResponse(nestedDoc));
      }
      if (url === "/api/v1/courses/1/quizzes/5/release/") {
        return Promise.resolve(
          jsonResponse({ released: false, released_at: null, released_by: null }),
        );
      }
      return Promise.resolve(jsonResponse({ code: "nf" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);
    renderPanel();

    await userEvent.click(await screen.findByRole("button", { name: /Review responses/i }));
    const one = await screen.findByText("Child One");
    const two = screen.getByText("Child Two");
    expect(one.compareDocumentPosition(two) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("saves a manual grade with CAS revision", async () => {
    const fetchMock = stubFetch();
    renderPanel();

    await userEvent.click(await screen.findByRole("button", { name: /Review responses/i }));
    const item = (await screen.findByText("Order the steps")).closest("li")!;
    const points = within(item).getByRole("textbox", { name: "Points for question 12" });
    await userEvent.type(points, "3.5");
    await userEvent.click(within(item).getByRole("button", { name: "Save grade" }));

    await waitFor(() => {
      const put = fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).includes("/grades/12/") && (init as RequestInit | undefined)?.method === "PUT",
      );
      expect(put).toBeDefined();
      const body = JSON.parse(String((put![1] as RequestInit).body)) as Record<string, unknown>;
      expect(body.points).toBe("3.5");
      expect(body.expected_revision).toBe(0); // no prior grade row for q12
    });
  });

  it("shows unanswered questions as empty", async () => {
    stubFetch([
      {
        ...ATTEMPT,
        responses: [],
      },
    ]);
    renderPanel();
    await userEvent.click(await screen.findByRole("button", { name: /Review responses/i }));
    await waitFor(() => {
      expect(screen.getAllByText("No answer").length).toBeGreaterThan(0);
    });
  });

  it("grants extra time on a timed quiz attempt", async () => {
    const fetchMock = stubFetch();
    render(
      <QuizAttemptsPanel courseId="1" quizId={5} timeZone={null} timeLimitMinutes={30} />,
    );

    expect(await screen.findByText(/Extra time: none granted/)).toBeInTheDocument();
    await userEvent.type(
      screen.getByRole("spinbutton", { name: /Extra minutes for attempt 7/ }),
      "15",
    );
    await userEvent.click(screen.getByRole("button", { name: "Grant extra time" }));

    await waitFor(() => {
      const post = fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).includes("/attempts/7/extra-time/") &&
          (init as RequestInit | undefined)?.method === "POST",
      );
      expect(post).toBeDefined();
      expect(JSON.parse(String((post![1] as RequestInit).body))).toEqual({ minutes: 15 });
    });
  });

  it("revokes extra time with a negative adjustment", async () => {
    const fetchMock = stubFetch();
    render(
      <QuizAttemptsPanel courseId="1" quizId={5} timeZone={null} timeLimitMinutes={30} />,
    );

    await screen.findByText(/Extra time: none granted/);
    const input = screen.getByRole("spinbutton", {
      name: /Extra minutes for attempt 7/,
    });
    await userEvent.type(input, "-5");
    await userEvent.click(screen.getByRole("button", { name: "Revoke" }));

    await waitFor(() => {
      const post = fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).includes("/attempts/7/extra-time/") &&
          (init as RequestInit | undefined)?.method === "POST",
      );
      expect(post).toBeDefined();
      expect(JSON.parse(String((post![1] as RequestInit).body))).toEqual({ minutes: -5 });
    });
  });

  it("hides the extra-time control on untimed quizzes", async () => {
    stubFetch();
    renderPanel();
    expect(await screen.findByText("AB12 CD34")).toBeInTheDocument();
    expect(screen.queryByText(/Extra time:/)).not.toBeInTheDocument();
  });
});
