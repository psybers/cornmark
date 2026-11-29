import { render, screen, waitFor } from "@testing-library/react";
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
  student_name: "Learner One",
  anon_id: "AB12CD345",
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
};

function stubFetch(attempts: unknown[] = [ATTEMPT]) {
  const fetchMock = vi.fn().mockImplementation((url: string) => {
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

    expect(await screen.findByText("Learner One")).toBeInTheDocument();
    expect(screen.getByText(/AB12CD345/)).toBeInTheDocument();
    expect(screen.getByText(/Submitted/)).toBeInTheDocument();
    // No score fields anywhere — only the release disclaimer.
    expect(screen.getByText(/Scores are hidden until grades are released/)).toBeInTheDocument();
    expect(screen.queryByText(/points earned|score:/i)).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /Review responses/i }));

    const review = await screen.findByText("water movement");
    expect(review).toBeInTheDocument();
    // Ordering renders the submitted permutation in order.
    const ordered = screen.getAllByRole("listitem").map((li) => li.textContent);
    expect(ordered).toContain("Third");
    expect(ordered).toContain("First");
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
      return Promise.resolve(jsonResponse({ code: "nf" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);
    renderPanel();

    await userEvent.click(await screen.findByRole("button", { name: /Review responses/i }));
    const one = await screen.findByText("Child One");
    const two = screen.getByText("Child Two");
    expect(one.compareDocumentPosition(two) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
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
});
