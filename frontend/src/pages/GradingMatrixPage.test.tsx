import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  createMemoryRouter,
  createRoutesFromElements,
  MemoryRouter,
  Route,
  RouterProvider,
  Routes,
} from "react-router";
import { describe, expect, it, vi } from "vitest";

import { appRoutes } from "../App";
import { GradingMatrixPage } from "./GradingMatrixPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const COURSE = {
  id: "c1",
  name: "Bio 101",
  role: "instructor",
  has_lms: true,
  last_sync_at: null,
  last_sync_error: "",
  last_roster_sync_at: "2026-01-01T00:00:00Z",
  sync_stale: false,
};

const MATRIX = {
  count: 3,
  page: 1,
  page_size: 50,
  supports_answer_groups: true,
  active_claimant_names: {},
  questions: [
    { id: 11, title: "Part A", points: "10.00" },
    { id: 12, title: "Part B", points: "10.00" },
  ],
  summary: {
    leaf_question_count: 2,
    eligible: 1,
    missing: 1,
    excluded: 0,
    import_failed: 0,
    pending_replacement: 0,
  },
  results: [
    {
      submission_id: 5,
      student_name: "Amy First",
      student_name_is_person: true,
      state: "submitted",
      attempt: 1,
      version_id: 101,
      gradable: true,
      ungradable_reason: null,
      import_error: null,
      pending_replacement: false,
      excluded_reason: "",
      excluded_by_email: null,
      excluded_at: null,
      first_ungraded_question_id: 12,
      cells: { "11": "graded", "12": "ungraded" },
      cell_scores: { "11": "5.00" },
    },
    {
      submission_id: 6,
      student_name: "Missing Mike",
      student_name_is_person: true,
      state: "missing",
      attempt: null,
      version_id: null,
      gradable: false,
      ungradable_reason: "missing",
      import_error: null,
      pending_replacement: false,
      excluded_reason: "",
      excluded_by_email: null,
      excluded_at: null,
      first_ungraded_question_id: null,
      cells: {},
      cell_scores: {},
    },
    {
      submission_id: 7,
      student_name: "Excluded Erin",
      student_name_is_person: true,
      state: "excluded",
      attempt: 1,
      version_id: 102,
      gradable: false,
      ungradable_reason: "excluded",
      import_error: null,
      pending_replacement: false,
      excluded_reason: "duplicate",
      excluded_by_email: "inst@example.com",
      excluded_at: "2026-01-02T00:00:00Z",
      first_ungraded_question_id: null,
      cells: { "11": "graded", "12": "graded" },
      cell_scores: { "11": "0.00", "12": "9.50" },
    },
  ],
};

const PROGRESS = {
  refreshed_at: "2026-01-03T00:00:00Z",
  leaf_question_count: 2,
  eligible_version_count: 4,
  total_cells: 8,
  draft_count: 1,
  graded_count: 3,
  ungraded_count: 4,
  percent_graded: "37.50",
  per_question: [
    {
      question_id: 11,
      title: "Part A",
      draft: 1,
      graded: 2,
      applicable: 4,
      first_grader_emails: [],
      last_grader_emails: [],
    },
    {
      question_id: 12,
      title: "Part B",
      draft: 0,
      graded: 1,
      applicable: 4,
      first_grader_emails: [],
      last_grader_emails: [],
    },
  ],
  submissions: {
    eligible: 4,
    missing: 0,
    excluded: 0,
    import_failed: 0,
    pending_replacement: 0,
  },
};

const NEXT = {
  exhausted: false,
  version_id: 101,
  submission_id: 5,
  student_name: "Amy First",
  attempt: 1,
  question_id: 12,
  question_title: "Part B",
  position: 1,
  total: 1,
};

interface RecordedCall {
  method: string;
  url: string;
  body: unknown;
}

function stubApi(opts: {
  matrix?: unknown;
  course?: unknown;
  next?: unknown;
  progress?: unknown;
  release?: unknown;
  matrixResponse?: (url: string) => Promise<Response>;
} = {}) {
  const calls: RecordedCall[] = [];
  const matrix = opts.matrix ?? MATRIX;
  const course = opts.course ?? COURSE;
  const next = opts.next ?? NEXT;
  const progress = opts.progress ?? PROGRESS;
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, url, body });

    if (url === "/api/v1/auth/me/") {
      return Promise.resolve(
        jsonResponse(
          { detail: "unauthenticated", code: "unauthenticated", request_id: "t" },
          401,
        ),
      );
    }
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "test-token" }));
    }
    if (url === "/api/v1/courses/c1/") {
      return Promise.resolve(jsonResponse(course));
    }
    if (url === "/api/v1/courses/c1/assignments/7/") {
      return Promise.resolve(
        jsonResponse({
          id: "7",
          has_pdf_assignment: false,
          has_quiz: false,
          has_code_project: false,
        }),
      );
    }
    if (url.includes("/grading/matrix/")) {
      return opts.matrixResponse?.(url) ?? Promise.resolve(jsonResponse(matrix));
    }
    if (url.includes("/grading/next-ungraded/")) {
      return Promise.resolve(jsonResponse(next));
    }
    if (url.includes("/grading/progress/")) {
      return Promise.resolve(jsonResponse(progress));
    }
    if (url.includes("/grading/release/")) {
      return Promise.resolve(
        jsonResponse(
          opts.release ?? {
            released: false,
            released_at: null,
            released_by_email: null,
            supported: true,
            pdf_id: null,
          },
        ),
      );
    }
    if (url.includes("/submissions/") && method === "POST") {
      return Promise.resolve(jsonResponse({ detail: "ok" }));
    }
    if (url.includes("/submissions/") && method === "DELETE") {
      return Promise.resolve(jsonResponse({ detail: "ok" }));
    }
    return Promise.resolve(
      jsonResponse(
        { detail: "not found", code: "not_found", request_id: "t" },
        404,
      ),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls };
}

function renderApp(path = "/courses/c1/exams/7/grading-matrix") {
  const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
    initialEntries: [path],
  });
  return render(<RouterProvider router={router} />);
}

function renderMatrixOnly() {
  return render(
    <MemoryRouter initialEntries={["/courses/c1/exams/7/grading-matrix"]}>
      <Routes>
        <Route
          path="/courses/:courseId/exams/:assignmentId/grading-matrix"
          element={<GradingMatrixPage />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

describe("GradingMatrixPage", () => {
  it("ignores a stale matrix response after a newer page request", async () => {
    type Resolver = () => void;
    const resolvers: Resolver[] = [];
    const pageOneMatrix = { ...MATRIX, count: 51 };
    const pageTwoMatrix = {
      ...MATRIX,
      count: 51,
      page: 2,
      results: [{ ...MATRIX.results[0], student_name: "Stale Second" }],
    };
    stubApi({
      matrixResponse: (url) => new Promise((resolve) => {
        const page = new URL(url, "http://test").searchParams.get("page") ?? "1";
        resolvers.push(() => resolve(jsonResponse(page === "2" ? pageTwoMatrix : pageOneMatrix)));
      }),
    });
    renderMatrixOnly();
    await waitFor(() => expect(resolvers).toHaveLength(1));
    await act(async () => resolvers[0]?.());
    expect(await screen.findByText("Amy First")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Next →" }));
    await waitFor(() => expect(resolvers).toHaveLength(2));
    await userEvent.click(screen.getByRole("button", { name: "← Previous" }));
    await waitFor(() => expect(resolvers).toHaveLength(3));
    await act(async () => resolvers[2]?.());
    await act(async () => resolvers[1]?.());

    expect(screen.queryByText("Stale Second")).not.toBeInTheDocument();
    expect(screen.getByText("Amy First")).toBeInTheDocument();
  });

  it("keeps task-specific contextual help in the grading matrix", async () => {
    stubApi();
    renderMatrixOnly();
    expect(await screen.findByText("Amy First")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: the grading matrix and workspace/ }),
    ).toHaveAttribute("href", "/help/grading-review-export#grading-matrix-and-workspace");
  });

  it("keeps the same task-specific help link for an assignment", async () => {
    stubApi({
      release: {
        released: false,
        released_at: null,
        released_by_email: null,
        supported: true,
        pdf_id: 8,
      },
    });
    renderMatrixOnly();
    expect(await screen.findByText("Amy First")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: the grading matrix and workspace/ }),
    ).toBeInTheDocument();
  });

  it("renders rows, cell statuses, and the summary strip", async () => {
    stubApi();
    renderApp();
    expect(await screen.findByText("Amy First")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Grading" })).toBeInTheDocument();
    expect(screen.getByText("Missing Mike")).toBeInTheDocument();
    expect(screen.getByText("Not gradable: missing")).toBeInTheDocument();
    expect(screen.getByText(/1 gradable · 1 missing/)).toBeInTheDocument();
    // Cell links carry status text, not color alone.
    const graded = screen.getAllByText("Graded");
    const ungraded = screen.getAllByText("Ungraded");
    expect(graded.length).toBeGreaterThan(0);
    expect(ungraded.length).toBeGreaterThan(0);
    const amyRow = screen.getByText("Amy First").closest("tr")!;
    const gradedLink = within(amyRow).getByRole("link", {
      name: "Grade Amy First, Part A — currently Graded, score 5 out of 10",
    });
    const gradedScore = within(amyRow).getByText("5/10");
    expect(gradedScore.nextElementSibling).toBe(gradedLink);
    expect(gradedScore).not.toHaveClass("rounded");
    expect(gradedLink).toHaveTextContent(/^Graded$/);
    expect(within(gradedLink).queryByText("5/10")).not.toBeInTheDocument();
    const ungradedLink = within(amyRow).getByRole("link", {
      name: "Grade Amy First, Part B — currently Ungraded, no score recorded out of 10",
    });
    const ungradedScore = within(amyRow).getByText("-/10");
    expect(ungradedScore.nextElementSibling).toBe(ungradedLink);
    expect(ungradedScore).not.toHaveClass("rounded");
    expect(ungradedLink).toHaveTextContent(/^Ungraded$/);
    expect(within(ungradedLink).queryByText("-/10")).not.toBeInTheDocument();
    const erinRow = screen.getByText("Excluded Erin").closest("tr")!;
    const historicalScore = within(erinRow).getByText("0/10");
    expect(historicalScore.nextElementSibling).toHaveTextContent(/^Graded$/);
    expect(historicalScore.nextElementSibling).not.toHaveTextContent("0/10");
    expect(within(erinRow).getByText("9.5/10")).toBeInTheDocument();
    // Missing row has no gradeable cells.
    const missingRow = screen.getByText("Missing Mike").closest("tr")!;
    const missingCells = within(missingRow).getAllByText("N/A");
    expect(missingCells).toHaveLength(2);
    expect(within(missingRow).queryByText("-/10")).not.toBeInTheDocument();
    for (const cell of missingCells) {
      expect(cell).not.toHaveAttribute("aria-label");
      expect(cell).toHaveClass("text-slate-600");
    }
  });

  it("shows the no-score placeholder on legacy draft cells", async () => {
    stubApi({
      matrix: {
        ...MATRIX,
        results: [
          {
            ...MATRIX.results[0],
            cells: { "11": "draft", "12": "ungraded" },
            cell_scores: {},
          },
        ],
      },
    });
    renderApp();
    const amyRow = (await screen.findByText("Amy First")).closest("tr")!;
    expect(within(amyRow).getAllByText("-/10")).toHaveLength(2);
    expect(
      within(amyRow).getByRole("link", {
        name: "Grade Amy First, Part A — currently Draft, no score recorded out of 10",
      }),
    ).toBeInTheDocument();
  });

  it("separates assignment-wide navigation from matrix filtering controls", async () => {
    stubApi();
    renderApp();
    await screen.findByText("Amy First");

    const navigation = screen.getByRole("region", { name: "Grading navigation" });
    const filters = screen.getByRole("region", { name: "Filter submissions" });

    expect(navigation.parentElement).toHaveClass(
      "grid",
      "lg:grid-cols-[18rem_minmax(0,1fr)]",
    );
    expect(navigation).toHaveClass("rounded-xl", "border", "bg-white", "shadow-sm");
    expect(filters).toHaveClass("rounded-xl", "border", "bg-white", "shadow-sm");
    const nextUngraded = within(navigation).getByRole("button", {
      name: "Next ungraded →",
    });
    expect(nextUngraded).toBeInTheDocument();
    expect(nextUngraded).toHaveAttribute(
      "aria-describedby",
      "matrix-next-ungraded-scope",
    );
    expect(
      within(navigation).getByText(
        /searches the whole assignment, not only the current search or filters/,
      ),
    ).toBeInTheDocument();
    expect(within(navigation).getByLabelText("Question")).toBeInTheDocument();
    expect(within(filters).getByLabelText("Student search")).toBeInTheDocument();
    expect(within(filters).getByLabelText("Submission state")).toBeInTheDocument();
    expect(within(filters).queryByLabelText("Student sort")).not.toBeInTheDocument();
    expect(
      within(filters).queryByRole("button", { name: "Next ungraded →" }),
    ).not.toBeInTheDocument();
  });

  it("hides question navigation when the matrix has no question columns", async () => {
    stubApi({ matrix: { ...MATRIX, questions: [] } });
    renderApp();
    await screen.findByText("Amy First");

    const navigation = screen.getByRole("region", { name: "Grading navigation" });
    expect(
      within(navigation).getByRole("button", { name: "Next ungraded →" }),
    ).toBeInTheDocument();
    expect(within(navigation).queryByLabelText("Question")).not.toBeInTheDocument();
    expect(
      within(navigation).queryByRole("button", { name: "Jump to question" }),
    ).not.toBeInTheDocument();
  });

  it("shows active soft-claim graders in an aligned row above their question column", async () => {
    stubApi({
      matrix: {
        ...MATRIX,
        active_claimant_names: { "12": ["Tessa Assistant", "Oliver Grader"] },
      },
    });
    renderApp();
    const amyRow = (await screen.findByText("Amy First")).closest("tr")!;
    const tessaClaim = screen.getByText(/Tessa Assistant currently grading/);
    expect(tessaClaim).toHaveTextContent(
      "Part B: Tessa Assistant currently grading",
    );

    const claimCell = tessaClaim.closest("td")! as HTMLTableCellElement;
    expect(
      within(claimCell).getByText(/Oliver Grader currently grading/),
    ).toBeInTheDocument();
    const questionHeader = document.getElementById(
      "matrix-question-12",
    )! as HTMLTableCellElement;
    const claimRow = claimCell.closest("tr")!;
    expect(claimRow.nextElementSibling).toBe(questionHeader.closest("tr"));
    expect(claimCell.cellIndex).toBe(questionHeader.cellIndex);
    expect(claimRow.firstElementChild).toHaveClass(
      "sticky",
      "left-0",
      "z-30",
      "bg-slate-50",
    );

    expect(
      screen.queryByRole("region", { name: "Active grading claims" }),
    ).not.toBeInTheDocument();
    expect(within(questionHeader).queryByText(/currently grading/)).not.toBeInTheDocument();
    expect(within(amyRow).queryByText(/currently grading/)).not.toBeInTheDocument();
    expect(
      within(amyRow).getByRole("link", {
        name: "Grade Amy First, Part B — currently Ungraded, no score recorded out of 10",
      }),
    ).toBeInTheDocument();
  });

  it("renders version-inapplicable questions as visible text without prohibited ARIA", async () => {
    stubApi({
      matrix: {
        ...MATRIX,
        results: [
          {
            ...MATRIX.results[0],
            cells: { "11": "graded", "12": "n/a" },
          },
        ],
      },
    });
    renderApp();
    const amyRow = (await screen.findByText("Amy First")).closest("tr")!;
    const naCell = within(amyRow).getByText("N/A");
    expect(naCell).toHaveClass("text-slate-600");
    expect(naCell).not.toHaveAttribute("aria-label");
    expect(within(amyRow).queryByText("historical — not gradable")).not.toBeInTheDocument();
  });

  it("exposes student rows as row headers with contextual cell link names", async () => {
    stubApi();
    renderApp();
    await screen.findByText("Amy First");

    const rowHeaders = screen.getAllByRole("rowheader");
    expect(rowHeaders.length).toBeGreaterThan(0);
    expect(rowHeaders[0]).toHaveTextContent("Amy First");
    // The row header's accessible name is the student alone — progress,
    // badges, and actions live in the Status data cell, not the header.
    expect(
      screen.getByRole("rowheader", { name: "Amy First" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Status" })).toBeInTheDocument();
    // Matrix cell links announce student, question, and current state.
    expect(
      screen.getAllByRole("link", {
        name: /^Grade Amy First, .+ — currently (Graded|Ungraded)/,
      }).length,
    ).toBeGreaterThan(0);
  });

  it("renders question columns in the API's outline order", async () => {
    stubApi({
      matrix: {
        ...MATRIX,
        questions: [
          { id: 12, title: "Part B", points: "10.00" },
          { id: 11, title: "Part A", points: "10.00" },
        ],
      },
    });
    renderApp();
    await screen.findByText("Amy First");
    const headers = screen
      .getAllByRole("columnheader")
      .map((h) => h.textContent ?? "");
    expect(headers[0]).toMatch(/^Student/);
    expect(headers[1]).toBe("Status");
    expect(headers[2]).toMatch(/^Part B/);
    expect(headers[3]).toMatch(/^Part A/);
  });

  it("renders the student header sort controls in neutral ink rather than link blue", async () => {
    stubApi();
    renderApp();
    await screen.findByText("Amy First");
    const studentHeader = screen.getAllByRole("columnheader")[0];
    const buttons = within(studentHeader).getAllByRole("button");
    expect(buttons.length).toBeGreaterThan(0);
    for (const button of buttons) {
      expect(button).toHaveClass("text-slate-900");
      expect(button).not.toHaveClass("text-sky-700");
    }
  });

  it("hides the grouping links when the assignment does not support them", async () => {
    stubApi({ matrix: { ...MATRIX, supports_answer_groups: false } });
    renderApp();
    await screen.findByText("Amy First");
    expect(
      screen.queryByRole("link", { name: /^Grouping for / }),
    ).not.toBeInTheDocument();
  });

  it("shows compact grouping links beside grade actions for uploaded-scan assignments", async () => {
    stubApi();
    renderApp();
    await screen.findByText("Amy First");
    expect(
      screen.getAllByRole("link", { name: /^Grouping for / }).length,
    ).toBe(2);

    const grade = screen.getByRole("button", { name: "Grade next ungraded for Part A" });
    const grouping = screen.getByRole("link", { name: "Grouping for Part A" });
    expect(grade).toHaveTextContent("Grade");
    expect(grouping).toHaveTextContent("Grouping");
    expect(grouping).toHaveAttribute(
      "href",
      "/courses/c1/exams/7/answer-groups?question=11",
    );
    expect(grouping).toHaveClass(
      "inline-flex",
      "min-h-6",
      "rounded",
      "text-sky-700",
      "hover:bg-sky-100",
      "whitespace-nowrap",
    );
    expect(grouping).not.toHaveClass("underline");
    expect(grouping.parentElement).toBe(grade.parentElement);
    expect(grouping.parentElement).toHaveClass("flex", "flex-nowrap");
  });

  it("hides grade and grouping actions only for fully graded questions", async () => {
    stubApi({
      progress: {
        ...PROGRESS,
        per_question: [
          { ...PROGRESS.per_question[0], graded: 2, applicable: 2 },
          PROGRESS.per_question[1],
        ],
      },
    });
    renderApp();
    await screen.findByText("Amy First");

    expect(
      screen.queryByRole("button", { name: "Grade next ungraded for Part A" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Grouping for Part A" }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Grade next ungraded for Part B" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Grouping for Part B" }),
    ).toBeInTheDocument();
    const partAProgress = screen.getByRole("progressbar", {
      name: "Part A graded progress",
    });
    expect(partAProgress).toHaveAttribute("aria-valuenow", "100");
    expect(partAProgress).toHaveAttribute("title", "2/2 submissions graded");
  });

  it("shows a per-question graded-progress bar in each column header", async () => {
    stubApi();
    renderApp();
    await screen.findByText("Amy First");
    const partA = await screen.findByRole("progressbar", {
      name: "Part A graded progress",
    });
    const partB = screen.getByRole("progressbar", {
      name: "Part B graded progress",
    });
    // graded / eligible_version_count: 2/4 = 50%, 1/4 = 25%.
    expect(partA).toHaveAttribute("aria-valuenow", "50");
    expect(partB).toHaveAttribute("aria-valuenow", "25");
    expect(partA).toHaveAttribute(
      "title",
      "2/4 submissions graded",
    );
  });

  it("shows a per-student graded-progress bar under each name", async () => {
    stubApi();
    renderApp();
    await screen.findByText("Amy First");
    // Amy: 1 of 2 questions graded; Erin (excluded, preserved history):
    // 2 of 2; Missing Mike has no cells, so no bar.
    const amy = screen.getByRole("progressbar", {
      name: "Amy First graded progress",
    });
    const erin = screen.getByRole("progressbar", {
      name: "Excluded Erin graded progress",
    });
    expect(amy).toHaveAttribute("aria-valuenow", "50");
    expect(erin).toHaveAttribute("aria-valuenow", "100");
    expect(amy).toHaveAttribute("title", "1/2 applicable questions graded");
    expect(
      screen.queryByRole("progressbar", {
        name: "Missing Mike graded progress",
      }),
    ).not.toBeInTheDocument();
  });

  it("renders preserved history on excluded rows read-only", async () => {
    stubApi();
    const { container } = renderApp();
    await screen.findByText("Excluded Erin");
    // Erin's two graded cells render as plain text, not workspace links.
    const historyCells = container.querySelectorAll(
      'span[data-cell-status="graded"]',
    );
    expect(historyCells.length).toBe(2);
    expect(historyCells[0].textContent).toBe("Graded");
    expect(historyCells[0].previousElementSibling?.textContent).toBe("0/10");
    expect(historyCells[1].textContent).toBe("Graded");
    expect(historyCells[1].previousElementSibling?.textContent).toBe("9.5/10");
    expect(within(screen.getByText("Excluded Erin").closest("tr")!).getAllByText(
      "historical — not gradable",
    )).toHaveLength(2);
    // Amy's graded cell remains a link; Erin's row has no cell links.
    const erinRow = screen.getByText("Excluded Erin").closest("tr")!;
    expect(erinRow.querySelectorAll("a")).toHaveLength(0);
    const amyRow = screen.getByText("Amy First").closest("tr")!;
    // Name link + one cell link (the other cell is "ungraded" — still linked).
    expect(amyRow.querySelectorAll("a").length).toBe(3);
  });

  it("links a gradable student's name to their first ungraded question", async () => {
    stubApi();
    renderApp();
    await screen.findByText("Amy First");
    const amyRow = screen.getByText("Amy First").closest("tr")!;
    const nameLink = within(amyRow).getByRole("link", { name: "Amy First" });
    expect(nameLink).toHaveAttribute(
      "href",
      "/courses/c1/exams/7/grading/101?question=12",
    );
    // Non-gradable rows keep their names as plain text.
    const missingRow = screen.getByText("Missing Mike").closest("tr")!;
    expect(within(missingRow).queryByRole("link")).not.toBeInTheDocument();
    const erinRow = screen.getByText("Excluded Erin").closest("tr")!;
    expect(within(erinRow).queryByRole("link", { name: "Excluded Erin" })).not.toBeInTheDocument();
  });

  it("keeps question sort buttons separate from explicit grade actions", async () => {
    const { calls } = stubApi();
    renderApp();
    await screen.findByText("Amy First");

    expect(
      screen.getByRole("button", {
        name: "Part A score, not sorted. Activate to sort ascending",
      }),
    ).toHaveTextContent("Part A");
    const action = screen.getByRole("button", { name: "Grade next ungraded for Part A" });
    expect(action).toHaveTextContent("Grade");
    await userEvent.click(action);
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.url.includes("/grading/next-ungraded/") &&
            c.url.includes("question_id=11"),
        ),
      ).toBe(true),
    );
  });

  it("keeps matrix headers sticky during vertical and horizontal scrolling", async () => {
    stubApi();
    renderApp();
    await screen.findByText("Amy First");

    expect(screen.getByRole("region", { name: "Grading matrix table" })).toHaveClass(
      "max-h-[70vh]",
      "[@media(max-width:26.667rem)]:max-h-[105vh]",
      "overflow-x-auto",
      "overflow-y-auto",
    );
    expect(screen.getByRole("columnheader", { name: /Student/ })).toHaveClass(
      "sticky",
      "left-0",
      "top-0",
      "z-30",
      "bg-slate-50",
      "align-bottom",
    );
    expect(screen.getByRole("columnheader", { name: "Status" })).toHaveClass(
      "sticky",
      "top-0",
      "z-20",
      "bg-slate-50",
      "align-bottom",
    );
    expect(document.getElementById("matrix-question-11")).toHaveClass(
      "sticky",
      "top-0",
      "z-20",
      "bg-slate-50",
      "align-bottom",
    );
    const studentHeader = screen.getByRole("columnheader", { name: /Student/ });
    expect(studentHeader.firstElementChild).toHaveClass("flex-nowrap");
    expect(screen.getByRole("rowheader", { name: "Amy First" })).toHaveClass(
      "sticky",
      "left-0",
      "w-48",
      "max-w-48",
      "bg-white",
    );
    expect(screen.getByRole("rowheader", { name: "Amy First" })).not.toHaveClass(
      "whitespace-nowrap",
    );
  });

  it("submits student search through the API across matrix pages", async () => {
    const { calls } = stubApi();
    renderApp();
    await screen.findByText("Amy First");

    await userEvent.type(screen.getByLabelText("Student search"), "amy");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    await waitFor(() =>
      expect(
        calls.some(
          (c) => c.url.includes("/grading/matrix/") && c.url.includes("search=amy"),
        ),
      ).toBe(true),
    );
  });

  it("clears an active student search and resets to the first page", async () => {
    const { calls } = stubApi();
    renderApp("/courses/c1/exams/7/grading-matrix?search=amy&page=2");
    await screen.findByText("Amy First");

    await userEvent.click(screen.getByRole("button", { name: "Clear search" }));
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.url.includes("/grading/matrix/") &&
            !c.url.includes("search=") &&
            !c.url.includes("page=2"),
        ),
      ).toBe(true),
    );
  });

  it("sorts students by name format and header direction through the API", async () => {
    const { calls } = stubApi();
    renderApp();
    await screen.findByText("Amy First");

    expect(screen.queryByLabelText("Student sort")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Sort names by")).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", {
        name: "Name format: first last. Activate to use last, first",
      }),
    ).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /Student/ })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );
    const ascendingButton = screen.getByRole("button", {
      name: "Student, sorted by first last, A–Z. Activate to sort Z–A",
    });
    expect(ascendingButton.querySelector("svg path")).toHaveAttribute("d", "M5 0l5 6H0Z");

    await userEvent.click(
      screen.getByRole("button", {
        name: "Name format: first last. Activate to use last, first",
      }),
    );
    await waitFor(() =>
      expect(
        calls.some(
          (c) => c.url.includes("/grading/matrix/") && c.url.includes("sort=last_first_asc"),
        ),
      ).toBe(true),
    );
    expect(
      await screen.findByRole("button", {
        name: "Student, sorted by last, first, A–Z. Activate to sort Z–A",
      }),
    ).toBeInTheDocument();
    expect(await screen.findByText("First, Amy")).toBeInTheDocument();
    expect(screen.queryByText("Amy First")).not.toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Grade First, Amy, Part B — currently Ungraded, no score recorded out of 10" }),
    ).toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("button", {
        name: "Student, sorted by last, first, A–Z. Activate to sort Z–A",
      }),
    );
    await waitFor(() =>
      expect(
        calls.some(
          (c) => c.url.includes("/grading/matrix/") && c.url.includes("sort=last_first_desc"),
        ),
      ).toBe(true),
    );
    const descendingButton = await screen.findByRole("button", {
      name: "Student, sorted by last, first, Z–A. Activate to sort A–Z",
    });
    expect(descendingButton.querySelector("svg path")).toHaveAttribute("d", "M0 0h10L5 6Z");
    expect(screen.getByRole("columnheader", { name: /Student/ })).toHaveAttribute(
      "aria-sort",
      "descending",
    );

    await userEvent.click(
      screen.getByRole("button", {
        name: "Name format: last, first. Activate to use first last",
      }),
    );
    await waitFor(() =>
      expect(
        calls.some(
          (c) => c.url.includes("/grading/matrix/") && c.url.includes("sort=first_last_desc"),
        ),
      ).toBe(true),
    );

    const matrixCallsBeforeSecondClick = calls.filter((c) =>
      c.url.includes("/grading/matrix/"),
    ).length;
    await userEvent.click(
      screen.getByRole("button", {
        name: "Student, sorted by first last, Z–A. Activate to sort A–Z",
      }),
    );
    await waitFor(() => {
      const matrixCalls = calls.filter((c) => c.url.includes("/grading/matrix/"));
      expect(matrixCalls.length).toBeGreaterThan(matrixCallsBeforeSecondClick);
      expect(matrixCalls.at(-1)?.url).not.toContain("sort=");
    });
    expect(
      await screen.findByRole("button", {
        name: "Student, sorted by first last, A–Z. Activate to sort Z–A",
      }),
    ).toBeInTheDocument();
    expect(await screen.findByText("Amy First")).toBeInTheDocument();
    expect(screen.queryByText("First, Amy")).not.toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /Student/ })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );
  });

  it("sorts a question column by awarded score through the API", async () => {
    const { calls } = stubApi();
    renderApp();
    await screen.findByText("Amy First");

    const questionHeader = document.getElementById("matrix-question-11")!;
    expect(questionHeader).not.toHaveAttribute("aria-sort");
    const inactiveButton = screen.getByRole("button", {
      name: "Part A score, not sorted. Activate to sort ascending",
    });
    expect(inactiveButton).toHaveTextContent("Part A");
    expect(inactiveButton).not.toHaveTextContent("score");

    await userEvent.click(inactiveButton);
    await waitFor(() =>
      expect(
        calls.some(
          (c) => c.url.includes("/grading/matrix/") && c.url.includes("sort=question_11_asc"),
        ),
      ).toBe(true),
    );
    expect(questionHeader).toHaveAttribute("aria-sort", "ascending");
    expect(
      await screen.findByRole("button", {
        name: "Part A score, sorted ascending. Activate to sort descending",
      }),
    ).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /Student/ })).not.toHaveAttribute(
      "aria-sort",
    );
    expect(document.querySelectorAll("th[aria-sort]")).toHaveLength(1);

    await userEvent.click(
      screen.getByRole("button", {
        name: "Part A score, sorted ascending. Activate to sort descending",
      }),
    );
    await waitFor(() =>
      expect(
        calls.some(
          (c) => c.url.includes("/grading/matrix/") && c.url.includes("sort=question_11_desc"),
        ),
      ).toBe(true),
    );
    expect(questionHeader).toHaveAttribute("aria-sort", "descending");
    expect(
      await screen.findByRole("button", {
        name: "Part A score, sorted descending. Activate to sort ascending",
      }),
    ).toBeInTheDocument();
  });

  it("sorts the status column by graded completion through the API", async () => {
    const { calls } = stubApi();
    renderApp();
    await screen.findByText("Amy First");

    const statusHeader = screen.getByRole("columnheader", { name: "Status" });
    expect(statusHeader).not.toHaveAttribute("aria-sort");
    const inactiveButton = screen.getByRole("button", {
      name: "Status by graded completion, not sorted. Activate to sort ascending",
    });
    expect(inactiveButton).toHaveTextContent("Status");
    expect(inactiveButton).not.toHaveTextContent("graded completion");

    await userEvent.click(inactiveButton);
    await waitFor(() =>
      expect(
        calls.some(
          (c) => c.url.includes("/grading/matrix/") && c.url.includes("sort=status_asc"),
        ),
      ).toBe(true),
    );
    expect(statusHeader).toHaveAttribute("aria-sort", "ascending");
    expect(
      await screen.findByRole("button", {
        name: "Status by graded completion, sorted ascending. Activate to sort descending",
      }),
    ).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /Student/ })).not.toHaveAttribute(
      "aria-sort",
    );

    await userEvent.click(
      screen.getByRole("button", {
        name: "Status by graded completion, sorted ascending. Activate to sort descending",
      }),
    );
    await waitFor(() =>
      expect(
        calls.some(
          (c) => c.url.includes("/grading/matrix/") && c.url.includes("sort=status_desc"),
        ),
      ).toBe(true),
    );
    expect(statusHeader).toHaveAttribute("aria-sort", "descending");
  });

  it("uses authoritative person-label metadata for last-first display", async () => {
    const matrix = {
      ...MATRIX,
      results: [
        {
          ...MATRIX.results[0],
          submission_id: 20,
          student_name: "AB12 CD34",
          student_name_is_person: false,
        },
        {
          ...MATRIX.results[0],
          submission_id: 21,
          student_name: "Group 12",
          student_name_is_person: false,
        },
        {
          ...MATRIX.results[0],
          submission_id: 22,
          student_name: "TEST USER",
          student_name_is_person: true,
        },
      ],
    };
    stubApi({ matrix });
    renderApp();
    await screen.findByText("TEST USER");

    await userEvent.click(
      screen.getByRole("button", {
        name: "Name format: first last. Activate to use last, first",
      }),
    );

    expect(await screen.findByText("USER, TEST")).toBeInTheDocument();
    expect(screen.getByText("AB12 CD34")).toBeInTheDocument();
    expect(screen.getByText("Group 12")).toBeInTheDocument();
    expect(screen.queryByText("CD34, AB12")).not.toBeInTheDocument();
    expect(screen.queryByText("12, Group")).not.toBeInTheDocument();
  });

  it("jumps to a question column with a keyboard-operable selector", async () => {
    const scrollIntoView = vi.fn();
    const original = HTMLElement.prototype.scrollIntoView;
    HTMLElement.prototype.scrollIntoView = scrollIntoView;
    try {
      stubApi();
      renderApp();
      await screen.findByText("Amy First");

      await userEvent.selectOptions(screen.getByLabelText("Question"), "12");
      await userEvent.click(screen.getByRole("button", { name: "Jump to question" }));
      expect(scrollIntoView).toHaveBeenCalledWith({ block: "nearest", inline: "start" });
      expect(screen.getByLabelText("Question")).toHaveValue("12");
      expect(document.getElementById("matrix-question-12")).toHaveFocus();
    } finally {
      HTMLElement.prototype.scrollIntoView = original;
    }
  });

  it("navigates to the advisory next-ungraded target", async () => {
    const { calls } = stubApi();
    renderApp();
    await screen.findByText("Amy First");
    await userEvent.click(
      screen.getByRole("button", { name: "Next ungraded →" }),
    );
    await waitFor(() =>
      expect(
        calls.some((c) => c.url.includes("/grading/next-ungraded/")),
      ).toBe(true),
    );
    // Navigates into the grading workspace for the target version.
    await waitFor(() =>
      expect(
        calls.some((c) => c.url.includes("/grading/versions/101/workspace/")),
      ).toBe(true),
    );
  });

  it("announces exhaustion without navigating", async () => {
    const { calls } = stubApi({ next: { ...NEXT, exhausted: true } });
    renderApp();
    await screen.findByText("Amy First");
    await userEvent.click(
      screen.getByRole("button", { name: "Next ungraded →" }),
    );
    expect(
      await screen.findByText("All submissions are fully graded."),
    ).toBeInTheDocument();
    expect(
      calls.some((c) => c.url.includes("/grading/versions/101/")),
    ).toBe(false);
  });

  it("announces claimed ungraded work distinctly from full completion", async () => {
    stubApi({
      next: { exhausted: true, total: 2, claimed_ungraded_count: 2 },
    });
    renderApp();
    await screen.findByText("Amy First");
    await userEvent.click(
      screen.getByRole("button", { name: "Next ungraded →" }),
    );
    expect(
      await screen.findByText(
        "No unclaimed ungraded work remains. 2 ungraded cells are currently claimed by other graders.",
      ),
    ).toBeInTheDocument();
  });

  it("applies state filters through the URL and refetches", async () => {
    const { calls } = stubApi();
    renderApp();
    await screen.findByText("Amy First");
    await userEvent.selectOptions(
      screen.getByLabelText("Submission state"),
      "missing",
    );
    await waitFor(() =>
      expect(
        calls.some((c) => c.url.includes("state=missing")),
      ).toBe(true),
    );
  });

  it("lets an instructor reinstate an excluded submission", async () => {
    const { calls } = stubApi();
    renderApp();
    await screen.findByText("Excluded Erin");
    const erinRow = screen.getByText("Excluded Erin").closest("tr")!;
    await userEvent.click(
      within(erinRow).getByRole("button", { name: "Reinstate" }),
    );
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "DELETE" &&
            c.url.includes("/submissions/7/exclusion/"),
        ),
      ).toBe(true),
    );
  });

  it("hides manage controls from TAs", async () => {
    stubApi({ course: { ...COURSE, role: "ta" } });
    renderApp();
    await screen.findByText("Amy First");
    expect(
      screen.queryByRole("button", { name: "Reinstate" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("columnheader", { name: "Manage" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Grade next ungraded for Part A" }),
    ).toBeInTheDocument(); // advisory nav stays available
  });
});
