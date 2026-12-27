import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router";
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


type MockRow = Record<string, unknown> & {
  enrollment_id: number;
  student_name?: string;
  state?: string;
};

function paginatedAttemptBody(attemptsInput: unknown[], nonAttemptsInput: unknown[], url: string) {
  const attempts = attemptsInput as MockRow[];
  const nonAttempts = nonAttemptsInput as MockRow[];
  const parsed = new URL(url, "https://cornmark.test");
  const requestedPage = Math.max(1, Number(parsed.searchParams.get("page") ?? "1") || 1);
  const pageSize = Math.max(1, Number(parsed.searchParams.get("page_size") ?? "50") || 50);
  const state = parsed.searchParams.get("state") ?? "all";
  const query = (parsed.searchParams.get("q") ?? "").trim().toLowerCase();
  const rows = [
    ...attempts.map((row) => ({ kind: "attempt" as const, row })),
    ...nonAttempts.map((row) => ({ kind: "non_attempt" as const, row })),
  ];
  const stateRows = rows.filter(({ kind, row }) => {
    if (state === "no_attempt") return kind === "non_attempt";
    if (state === "submitted" || state === "in_progress") {
      return kind === "attempt" && row.state === state;
    }
    return true;
  });
  const totalRows = stateRows.length;
  const matchingRows = stateRows.filter(({ row }) =>
    !query || String(row.student_name ?? "").toLowerCase().includes(query),
  );
  matchingRows.sort((a, b) => {
    const diff = String(a.row.student_name ?? "").localeCompare(String(b.row.student_name ?? ""));
    return diff || a.row.enrollment_id - b.row.enrollment_id;
  });
  const totalPages = Math.max(1, Math.ceil(matchingRows.length / pageSize));
  const page = Math.min(requestedPage, totalPages);
  const slice = matchingRows.slice((page - 1) * pageSize, page * pageSize);
  return {
    attempts: slice.filter((row) => row.kind === "attempt").map(({ row }) => row),
    non_attempts: slice.filter((row) => row.kind === "non_attempt").map(({ row }) => row),
    pagination: {
      page,
      page_size: pageSize,
      total_pages: totalPages,
      total_rows: totalRows,
      matching_rows: matchingRows.length,
    },
  };
}

function stubFetch(
  attempts: unknown[] = [ATTEMPT],
  release: unknown = { released: false, released_at: null, released_by: null },
  nonAttempts: unknown[] = [],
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
    if (url.startsWith("/api/v1/courses/1/quizzes/5/attempts/")) {
      return Promise.resolve(jsonResponse(paginatedAttemptBody(attempts, nonAttempts, url)));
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

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location-search">{location.search}</output>;
}

function renderPanel() {
  return render(
    <MemoryRouter initialEntries={["/courses/1/quizzes/5/submissions"]}>
      <QuizAttemptsPanel courseId="1" quizId={5} timeZone={null} />
      <LocationProbe />
    </MemoryRouter>,
  );
}

describe("QuizAttemptsPanel", () => {
  it("lists attempts and expands response review per question type", async () => {
    stubFetch();
    renderPanel();

    expect(await screen.findByText("AB12 CD34")).toBeInTheDocument();
    expect(screen.getAllByText("AB12 CD34")).toHaveLength(1);
    expect(screen.getAllByText(/Submitted/).length).toBeGreaterThan(0);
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

  it("searches, filters, and paginates learner attempts", async () => {
    const attempts = Array.from({ length: 51 }, (_, index) => ({
      ...ATTEMPT,
      id: 100 + index,
      enrollment_id: 200 + index,
      student_name: index === 50 ? "Zed Last" : `Student ${String(index + 1).padStart(2, "0")}`,
      state: index === 50 ? "in_progress" : "submitted",
      responses: [],
      grades: {},
    }));
    const fetchMock = stubFetch(attempts);
    renderPanel();

    await screen.findByText("Student 01");
    expect(screen.queryByText("Zed Last")).not.toBeInTheDocument();
    expect(screen.getByText(/Page 1 of 2/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Next/ }));
    expect(await screen.findByText("Zed Last")).toBeInTheDocument();

    const attemptUrls = () =>
      fetchMock.mock.calls
        .map(([url]) => String(url))
        .filter((url) => url.includes("/quizzes/5/attempts/"));
    expect(attemptUrls().some((url) => url.includes("page=2"))).toBe(true);
    expect(attemptUrls().every((url) => url.includes("page_size=50"))).toBe(true);
    expect(screen.getByTestId("location-search").textContent).toContain("page=2");

    await userEvent.selectOptions(screen.getByLabelText("Submission state"), "submitted");
    await waitFor(() => expect(screen.queryByText("Zed Last")).not.toBeInTheDocument());
    expect(await screen.findByText(/Page 1 of 1/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Search student"), "student 02");
    expect(await screen.findByText("Showing 1 of 50 attempts.")).toBeInTheDocument();
    expect(screen.getByText("Student 02")).toBeInTheDocument();
    expect(screen.queryByText("Student 01")).not.toBeInTheDocument();
    const finalUrl = attemptUrls().at(-1) ?? "";
    const finalParams = new URL(finalUrl, "https://cornmark.test").searchParams;
    expect(finalParams.get("state")).toBe("submitted");
    expect(finalParams.get("q")).toBe("student 02");
    const locationParams = new URLSearchParams(
      screen.getByTestId("location-search").textContent ?? "",
    );
    expect(locationParams.get("state")).toBe("submitted");
    expect(locationParams.get("q")).toBe("student 02");
    expect(locationParams.get("page")).toBeNull();
  });

  it("shows active learners without attempts through the shareable no-attempt filter", async () => {
    stubFetch(
      [ATTEMPT],
      { released: false, released_at: null, released_by: null },
      [
        { enrollment_id: 88, student_name: "No Start", anon_id: "" },
        { enrollment_id: 89, student_name: "Another Start", anon_id: "" },
      ],
    );
    render(
      <MemoryRouter initialEntries={["/courses/1/quizzes/5/submissions?state=no_attempt"]}>
        <QuizAttemptsPanel courseId="1" quizId={5} timeZone={null} />
      </MemoryRouter>,
    );

    expect(await screen.findByText("No Start")).toBeInTheDocument();
    expect(screen.getByText("Another Start")).toBeInTheDocument();
    expect(screen.queryByText("AB12 CD34")).not.toBeInTheDocument();
    expect(screen.getAllByText("No attempt started", { selector: "span" })).toHaveLength(2);
    expect(screen.getByLabelText("Submission state")).toHaveValue("no_attempt");
    expect(screen.getByText("Showing 2 of 2 learners without attempts.")).toBeInTheDocument();
  });

  it("shows the empty state when there are no attempts", async () => {
    stubFetch([]);
    renderPanel();
    expect(await screen.findByText("No roster learners")).toBeInTheDocument();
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
      if (url.startsWith("/api/v1/courses/1/quizzes/5/attempts/")) {
        return Promise.resolve(jsonResponse(paginatedAttemptBody([ATTEMPT], [], url)));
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

  it("shows timing information read-only and no longer assigns extra time", async () => {
    stubFetch([
      {
        ...ATTEMPT,
        state: "in_progress",
        extra_time_minutes: 15,
        auto_submit_at: "2026-01-02T12:30:00Z",
      },
    ]);
    renderPanel();

    expect(await screen.findByText(/15 min extra time granted/)).toBeInTheDocument();
    expect(screen.getByText(/auto-submit/)).toBeInTheDocument();
    expect(screen.queryByRole("spinbutton")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /grant extra time|revoke/i })).not.toBeInTheDocument();
  });

  it("does not render extra-time controls even for timed quiz attempts", async () => {
    stubFetch();
    renderPanel();
    expect(await screen.findByText("AB12 CD34")).toBeInTheDocument();
    expect(screen.queryByRole("spinbutton")).not.toBeInTheDocument();
    expect(screen.queryByText(/Extra time:/)).not.toBeInTheDocument();
  });

});
