import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, createRoutesFromElements, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { appRoutes } from "../App";

// react-pdf/pdf.js cannot run in jsdom; mock Document/Page with simple
// elements that still exercise our props and callbacks.
const pdfMock = vi.hoisted(() => ({
  failInkEnhance: true,
  seen: [] as string[],
}));
vi.mock("react-pdf", async () => {
  const React = await import("react");
  return {
    pdfjs: { GlobalWorkerOptions: { workerSrc: "" } },
    Document: ({
      children,
      file,
      onLoadSuccess,
      onLoadError,
    }: {
      children: React.ReactNode;
      file?: unknown;
      onLoadSuccess?: (doc: { numPages: number }) => void;
      onLoadError?: (error: Error) => void;
    }) => {
      React.useEffect(() => {
        if (typeof file === "string") pdfMock.seen.push(file);
        // Simulate pdf.js rejecting the ink-enhanced fetch (the
        // "Unexpected server response (400)" failure mode).
        if (
          pdfMock.failInkEnhance &&
          typeof file === "string" &&
          file.includes("ink=enhance")
        ) {
          onLoadError?.(new Error("Unexpected server response (400) while retrieving PDF."));
          return;
        }
        onLoadSuccess?.({ numPages: 3 });
      }, [file, onLoadSuccess, onLoadError]);
      return (
        <div data-testid="pdf-document" data-file={typeof file === "string" ? file : undefined}>
          {children}
        </div>
      );
    },
    Page: ({
      pageNumber,
      scale,
      rotate,
      onRenderSuccess,
      className,
      bufferId,
    }: {
      pageNumber: number;
      scale: number;
      rotate: number;
      onRenderSuccess?: (size: { width: number; height: number }) => void;
      className?: string;
      bufferId?: string;
    }) => {
      // Like pdf.js, render success fires only when the page actually
      // renders — not when the callback identity changes.
      const cbRef = React.useRef(onRenderSuccess);
      cbRef.current = onRenderSuccess;
      React.useEffect(() => {
        // Like react-pdf's page callback, dimensions arrive already
        // scaled by the scale prop (612x792 is the intrinsic size).
        cbRef.current?.({ width: 612 * scale, height: 792 * scale });
      }, [pageNumber, scale, rotate]);
      return (
        <div
          data-testid={className?.includes("hidden") ? "pdf-page-hidden" : "pdf-page"}
          data-buffer={bufferId}
          data-page={pageNumber}
          data-scale={scale}
          data-rotate={rotate}
        />
      );
    },
  };
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

// jsdom may serialise translate(0px, 0px) as the single-arg form.
function pdfTranslate(): [number, number] | null {
  const m = /translate\(([-+\deE.]+)px(?:,\s*([-+\deE.]+)px)?\)/.exec(
    document
      .querySelector('[data-testid="pdf-transform"]')
      ?.getAttribute("style") ?? "",
  );
  return m ? [Number(m[1]), Number(m[2] ?? 0)] : null;
}

const WORKSPACE = {
  version: {
    id: 11,
    attempt: 1,
    source_type: "exam_packet",
    superseded: false,
    excused: false,
    student_name: "Stu Dent",
    state: "submitted",
  },
  files: [
    { id: 101, filename: "front.pdf", position: 0, page_count: 3, status: "imported" },
    { id: 102, filename: "back.pdf", position: 1, page_count: 2, status: "imported" },
    { id: 103, filename: "bad.pdf", position: 2, page_count: null, status: "failed" },
  ],
  results: [
    { question_id: 2, status: "graded" },
    { question_id: 3, status: "graded" },
  ],
  question_regions: {},
  page_selections: [],
};

const RESULT = {
  id: 77,
  submission_version_id: 11,
  question_id: 2,
  status: "graded",
  graded_at: "2026-01-01T00:00:00Z",
  score: "0.00",
  max_points: "5.00",
  selected_item_ids: [],
  manual_score: null,
  adjustment: "0.00",
  comment: "",
  revision: 3,
  first_grader_email: null,
  last_grader_email: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const REGRADE_DETAIL = {
  id: 11,
  status: "pending",
  reason: "Rubric item 2 should have applied here.",
  resolution_note: "",
  student_label: "Stu Dent",
  question: { id: 2, title: "Question 1", scoring_mode: "additive" },
  version: { id: 11, attempt: 1 },
  previous_request_id: null,
  resolved_by_email: null,
  resolved_at: null,
  created_at: "2026-01-03T12:00:00Z",
  updated_at: "2026-01-03T12:00:00Z",
  superseded: false,
  target: {
    version_id: 11,
    version_attempt: 1,
    result_id: 77,
    score: "0.00",
    revision: 3,
    last_grader_email: "ta@example.com",
    rubric_items: [],
  },
  events: [],
};

const QUEUE = {
  versions: [
    {
      version_id: 11,
      submission_id: 21,
      student_name: "Stu Dent",
      attempt: 1,
      graded_question_ids: [2],
    },
    {
      version_id: 12,
      submission_id: 22,
      student_name: "Amy Poe",
      attempt: 1,
      graded_question_ids: [3],
    },
  ],
};

const PROGRESS = {
  refreshed_at: "2026-01-02T12:00:00Z",
  leaf_question_count: 2,
  eligible_version_count: 2,
  total_cells: 4,
  draft_count: 1,
  graded_count: 1,
  ungraded_count: 2,
  percent_graded: "25.00",
  per_question: [
    {
      question_id: 2,
      title: "Question 1",
      draft: 0,
      graded: 1,
      first_grader_emails: [],
      last_grader_emails: [],
    },
    {
      question_id: 3,
      title: "Question 2",
      draft: 0,
      graded: 0,
      first_grader_emails: [],
      last_grader_emails: [],
    },
  ],
  submissions: { eligible: 2, missing: 0, excluded: 0 },
};

const OUTLINE = {
  supports_answer_groups: true,
  questions: [
    { id: 1, parent_id: null, title: "Section A", points: null, position: 0, depth: 0 },
    { id: 2, parent_id: 1, title: "Question 1", points: "5.00", position: 0, depth: 1 },
    { id: 3, parent_id: 1, title: "Question 2", points: "5.00", position: 1, depth: 1 },
  ],
  summary: {},
};

interface RecordedCall {
  method: string;
  url: string;
  body: unknown;
}

function stubApi(
  opts: {
    savedView?: unknown;
    rotation?: number;
    rotationFails?: boolean;
    rotationDelayMs?: number;
    result?: unknown;
    results?: { question_id: number; status: string | null }[];
    progress?: unknown;
    progressFails?: boolean;
    queue?: unknown;
    nextUngraded?: unknown;
    nextUngradedDelayMs?: number;
    outline?: unknown;
    questionRegions?: Record<string, { page: number; rect: number[] }[]>;
    packet?: boolean;
    pageSelections?: unknown;
    applicableQuestionIds?: number[] | null;
    release?: unknown;
    regradeDetail?: unknown;
    resolveDetail?: unknown;
    resolveFails?: boolean;
    pageText?: unknown;
  } = {},
) {
  const calls: RecordedCall[] = [];
  const base = "/api/v1/courses/c1/assignments/7";

  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;

    if (url === "/api/v1/auth/me/") {
      return Promise.resolve(
        jsonResponse({ detail: "unauthenticated", code: "unauthenticated", request_id: "t" }, 401),
      );
    }
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "test-token" }));
    }
    if (url === `${base}/`) {
      return Promise.resolve(
        jsonResponse({
          id: "7",
          has_pdf_assignment: false,
          has_quiz: false,
          has_code_project: false,
        }),
      );
    }
    if (url === `${base}/grading/regrade-requests/11/`) {
      calls.push({ method, url, body });
      return Promise.resolve(jsonResponse(opts.regradeDetail ?? REGRADE_DETAIL));
    }
    if (
      url === `${base}/grading/regrade-requests/11/resolve/` &&
      method === "POST"
    ) {
      calls.push({ method, url, body });
      if (opts.resolveFails) {
        return Promise.resolve(
          jsonResponse(
            {
              detail: "The grade changed since this request was filed.",
              code: "conflict",
              request_id: "t",
            },
            409,
          ),
        );
      }
      if (opts.resolveDetail !== undefined) {
        return Promise.resolve(jsonResponse(opts.resolveDetail));
      }
      const outcome =
        typeof body?.outcome === "string" ? body.outcome : "upheld";
      return Promise.resolve(
        jsonResponse({
          ...REGRADE_DETAIL,
          status: outcome,
          resolution_note:
            typeof body?.note === "string" ? body.note : "",
          resolved_by_email: "grader@example.com",
          resolved_at: "2026-01-04T00:00:00Z",
          updated_at: "2026-01-04T00:00:00Z",
          target:
            outcome === "adjusted"
              ? { ...REGRADE_DETAIL.target, revision: 4, score: "1.00" }
              : REGRADE_DETAIL.target,
        }),
      );
    }
    if (url.includes("/grading/versions/") && url.endsWith("/workspace/")) {
      return Promise.resolve(
        jsonResponse({
          ...WORKSPACE,
          question_regions: opts.questionRegions ?? {},
          results: opts.results ?? WORKSPACE.results,
          ...(opts.packet ? { packet_id: 55, packet_page_count: 3 } : {}),
          ...(opts.applicableQuestionIds !== undefined
            ? { applicable_question_ids: opts.applicableQuestionIds }
            : {}),
          page_selections: opts.pageSelections ?? [],
        }),
      );
    }
    if (
      url.includes("/grading/versions/") &&
      url.endsWith("/selections/") &&
      method === "PUT"
    ) {
      calls.push({ method, url, body });
      const qid = (body as { question_id: number }).question_id;
      const pages = (body as { pages: number[] }).pages;
      const baseSelections = (opts.pageSelections ?? []) as {
        question_id: number;
        title: string;
        points: string | null;
        pages: number[];
      }[];
      return Promise.resolve(
        jsonResponse({
          selections: baseSelections.map((s) =>
            s.question_id === qid ? { ...s, pages } : s,
          ),
        }),
      );
    }
    if (url.includes("/grading/versions/") && url.includes("/view/")) {
      calls.push({ method, url, body });
      if (method === "PUT") {
        return Promise.resolve(
          jsonResponse({ file_id: 101, page: 2, zoom: "1.25", anchor_x: "0.5000", anchor_y: "0.5000" }),
        );
      }
      if (opts.savedView !== undefined) {
        return Promise.resolve(jsonResponse(opts.savedView));
      }
      return Promise.resolve(
        jsonResponse({ detail: "none", code: "not_found", request_id: "t" }, 404),
      );
    }
    if (url.startsWith(`${base}/grading/files/101/rotation/`)) {
      calls.push({ method, url, body });
      if (opts.rotationFails && method === "GET") {
        return Promise.resolve(
          jsonResponse({ detail: "boom", code: "server_error", request_id: "t" }, 500),
        );
      }
      if (method === "PUT") {
        return Promise.resolve(jsonResponse({ rotation: body?.rotation ?? 0 }));
      }
      const respond = () =>
        Promise.resolve(jsonResponse({ rotation: opts.rotation ?? 0 }));
      if (opts.rotationDelayMs) {
        return new Promise<Response>((resolve) =>
          setTimeout(() => void respond().then(resolve), opts.rotationDelayMs),
        );
      }
      return respond();
    }
    if (url.startsWith(`${base}/grading/files/102/rotation/`)) {
      return Promise.resolve(jsonResponse({ rotation: 0 }));
    }
    if (url === `${base}/grading/claims/` && method === "POST") {
      calls.push({ method, url, body });
      return Promise.resolve(
        jsonResponse({
          submission_version_id: body?.submission_version_id,
          question_id: body?.question_id,
          expires_at: "2026-01-02T12:05:00Z",
        }),
      );
    }
    if (url.startsWith(`${base}/grading/next-ungraded/`)) {
      calls.push({ method, url, body });
      const respond = () =>
        Promise.resolve(
          jsonResponse(
            opts.nextUngraded ?? {
              exhausted: false,
              version_id: 12,
              submission_id: 22,
              student_name: "Amy Poe",
              attempt: 1,
              question_id: 2,
              question_title: "Question 1",
              position: 2,
              total: 2,
              claimed_ungraded_count: 0,
            },
          ),
        );
      if (opts.nextUngradedDelayMs) {
        return new Promise<Response>((resolve) =>
          setTimeout(() => void respond().then(resolve), opts.nextUngradedDelayMs),
        );
      }
      return respond();
    }
    if (url === `${base}/grading/queue/`) {
      return Promise.resolve(jsonResponse(opts.queue ?? QUEUE));
    }
    if (url === `${base}/grading/progress/`) {
      calls.push({ method, url, body });
      if (opts.progressFails) {
        return Promise.resolve(
          jsonResponse({ detail: "boom", code: "server_error", request_id: "t" }, 500),
        );
      }
      return Promise.resolve(jsonResponse(opts.progress ?? PROGRESS));
    }
    if (url === `${base}/grading/release/`) {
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
    if (url === `${base}/grading/results/77/history/`) {
      return Promise.resolve(jsonResponse([]));
    }
    if (url === `${base}/outline/`) {
      return Promise.resolve(jsonResponse(opts.outline ?? OUTLINE));
    }
    if (url.startsWith(`${base}/outline/questions/`) && url.endsWith("/rubric/")) {
      return Promise.resolve(
        jsonResponse({
          scoring_mode: "additive",
          manual_base: null,
          allow_negative: false,
          allow_over_max: false,
          ready: true,
          entries: [
            {
              id: 501,
              parent_id: null,
              kind: "item",
              title: "Correct answer",
              description: "",
              points: "5.00",
              position: 0,
              depth: 0,
            },
          ],
        }),
      );
    }
    if (url.includes("/grading/versions/") && url.includes("/results/")) {
      calls.push({ method, url, body });
      return Promise.resolve(jsonResponse(opts.result ?? RESULT));
    }
    if (url === `${base}/grading/results/` && method === "POST") {
      calls.push({ method, url, body });
      return Promise.resolve(jsonResponse({ ...RESULT, id: 78, revision: 1 }));
    }
    if (url.startsWith(`${base}/grading/results/`)) {
      if (method === "PATCH") {
        calls.push({ method, url, body });
        return Promise.resolve(
          jsonResponse({
            ...RESULT,
            status: typeof body?.status === "string" ? body.status : RESULT.status,
            revision: 4,
          }),
        );
      }
      return Promise.resolve(jsonResponse(RESULT));
    }
    if (url.startsWith(`${base}/grading/questions/`) && url.endsWith("/comments/")) {
      return Promise.resolve(jsonResponse([]));
    }
    if (url === `${base}/grading/score-preview/`) {
      return Promise.resolve(
        jsonResponse({ score: "0.00", max_points: "10.00", scoring_mode: "additive" }),
      );
    }
    if (url.match(/\/api\/v1\/courses\/c1\/submission-files\/\d+\/page-text\/$/)) {
      return Promise.resolve(
        jsonResponse(
          opts.pageText ?? {
            status: "complete",
            pages: [
              { page: 1, text: "", source: "redacted" },
              { page: 2, text: "The answer to question one is forty-two.", source: "ocr" },
              { page: 3, text: "", source: "none" },
            ],
          },
        ),
      );
    }
    return Promise.resolve(
      jsonResponse({ detail: "not found", code: "not_found", request_id: "t" }, 404),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls };
}

function renderApp(path = "/courses/c1/exams/7/grading/11") {
  const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
    initialEntries: [path],
  });
  const utils = render(<RouterProvider router={router} />);
  return { ...utils, router };
}

beforeEach(() => {
  stubApi();
});

describe("GradingPage", () => {
  it("loads the workspace, file picker, and leaf-question selector", async () => {
    renderApp();
    expect(await screen.findByText(/Stu Dent/)).toBeInTheDocument();
    expect(screen.getByLabelText("Submission file")).toHaveValue("101");
    const select = screen.getByLabelText("Question");
    await waitFor(() => expect(select).toHaveValue("2"));
    expect(await screen.findByTestId("pdf-page")).toHaveAttribute("data-page", "1");
    expect(
      screen.getByRole("link", { name: /Help: the grading workspace/ }),
    ).toHaveAttribute("href", "/help/grading-review-export#grading-matrix-and-workspace");
  });

  it("explains non-applicable question chips without relying on a tooltip", async () => {
    stubApi({ applicableQuestionIds: [2] });
    renderApp();

    expect(await screen.findByText(/^Question 2: N\/A/)).toBeInTheDocument();
    expect(
      screen.getByText("(not on this student's exam version)"),
    ).toBeInTheDocument();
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
    renderApp();
    expect(await screen.findByText(/Stu Dent/)).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: the grading workspace/ }),
    ).toBeInTheDocument();
  });

  it("shows the answer-groups link only when the assignment supports it", async () => {
    stubApi({
      outline: { ...OUTLINE, supports_answer_groups: false },
    });
    renderApp("/courses/c1/exams/7/grading/11?question=2");
    expect(await screen.findByText(/Stu Dent/)).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Answer groups" }),
    ).not.toBeInTheDocument();
  });

  it("shows the answer-groups link for uploaded-scan assignments", async () => {
    renderApp("/courses/c1/exams/7/grading/11?question=2");
    expect(await screen.findByText(/Stu Dent/)).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Answer groups" }),
    ).toHaveAttribute(
      "href",
      "/courses/c1/exams/7/answer-groups?question=2",
    );
  });

  it("shows the linked regrade request for the selected question", async () => {
    renderApp(
      "/courses/c1/exams/7/grading/11?question=2&regrade_request=11",
    );

    expect(await screen.findByText("Regrade request #11")).toBeInTheDocument();
    expect(
      screen.getByText("Rubric item 2 should have applied here."),
    ).toBeInTheDocument();
    expect(screen.getByText(/Current score 0\.00/)).toBeInTheDocument();
    expect(screen.getByText(/last graded by ta@example\.com/)).toBeInTheDocument();
  });

  it("rejects a regrade request filed on a different version", async () => {
    stubApi({
      regradeDetail: {
        ...REGRADE_DETAIL,
        version: { id: 99, attempt: 1 },
        target: { ...REGRADE_DETAIL.target, version_id: 99 },
      },
    });
    renderApp(
      "/courses/c1/exams/7/grading/11?question=2&regrade_request=11",
    );

    expect(
      await screen.findByText(
        "This regrade request belongs to a different attempt version.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText("Regrade request #11")).not.toBeInTheDocument();
  });

  it("links a superseded regrade request to the current attempt", async () => {
    stubApi({
      regradeDetail: {
        ...REGRADE_DETAIL,
        superseded: true,
        target: { ...REGRADE_DETAIL.target, version_id: 12 },
      },
    });
    renderApp(
      "/courses/c1/exams/7/grading/11?question=2&regrade_request=11",
    );

    expect(await screen.findByText("Regrade request #11")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Open the current attempt" }),
    ).toHaveAttribute(
      "href",
      "/courses/c1/exams/7/grading/12?question=2&regrade_request=11",
    );
  });

  it("hides the regrade banner when the request is for another question", async () => {
    const { calls } = stubApi({
      regradeDetail: {
        ...REGRADE_DETAIL,
        question: { id: 3, title: "Question 2", scoring_mode: "additive" },
      },
    });
    renderApp(
      "/courses/c1/exams/7/grading/11?question=2&regrade_request=11",
    );
    await screen.findByText(/Stu Dent/);
    await waitFor(() =>
      expect(
        calls.some((c) => c.url.includes("/grading/regrade-requests/11/")),
      ).toBe(true),
    );
    expect(screen.queryByText("Regrade request #11")).not.toBeInTheDocument();
  });

  it("resolves a pending regrade request from the grading view", async () => {
    const user = userEvent.setup();
    const { calls } = stubApi();
    renderApp(
      "/courses/c1/exams/7/grading/11?question=2&regrade_request=11",
    );

    expect(await screen.findByText("Regrade request #11")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Resolve" }));
    await user.type(
      screen.getByLabelText(/Resolution note/),
      "Original grade stands.",
    );
    await user.click(screen.getByRole("button", { name: "Resolve request" }));

    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "POST" &&
            c.url.endsWith("/regrade-requests/11/resolve/"),
        ),
      ).toBe(true),
    );
    const resolveCall = calls.find(
      (c) =>
        c.method === "POST" && c.url.endsWith("/regrade-requests/11/resolve/"),
    );
    expect(resolveCall?.body).toMatchObject({
      outcome: "upheld",
      note: "Original grade stands.",
    });
    expect(await screen.findByText("Upheld")).toBeInTheDocument();
    expect(
      screen.getByText("Original grade stands."),
    ).toBeInTheDocument();
  });

  it("resolves an adjusted regrade request with the CAS revision", async () => {
    const user = userEvent.setup();
    const { calls } = stubApi();
    renderApp(
      "/courses/c1/exams/7/grading/11?question=2&regrade_request=11",
    );

    expect(await screen.findByText("Regrade request #11")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Resolve" }));
    await user.selectOptions(screen.getByLabelText(/Outcome/), "adjusted");
    await user.type(screen.getByLabelText(/Point adjustment/), "1.00");
    await user.type(
      screen.getByLabelText(/Resolution note/),
      "Adjusted upward.",
    );
    await user.click(screen.getByRole("button", { name: "Resolve request" }));

    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "POST" &&
            c.url.endsWith("/regrade-requests/11/resolve/"),
        ),
      ).toBe(true),
    );
    const resolveCall = calls.find(
      (c) =>
        c.method === "POST" && c.url.endsWith("/regrade-requests/11/resolve/"),
    );
    expect(resolveCall?.body).toMatchObject({
      outcome: "adjusted",
      note: "Adjusted upward.",
      expected_revision: 3,
      adjustment: "1.00",
    });
    expect(await screen.findByText("Adjusted")).toBeInTheDocument();
    // The grade change reloads GradingControls' result from the server.
    await waitFor(() => {
      const resultGets = calls.filter(
        (c) =>
          c.method === "GET" &&
          c.url.includes("/grading/versions/") &&
          c.url.includes("/results/"),
      );
      expect(resultGets.length).toBeGreaterThanOrEqual(2);
    });
  });

  it("keeps the resolve form and error visible when resolution fails", async () => {
    const user = userEvent.setup();
    stubApi({ resolveFails: true });
    renderApp(
      "/courses/c1/exams/7/grading/11?question=2&regrade_request=11",
    );

    expect(await screen.findByText("Regrade request #11")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Resolve" }));
    await user.type(
      screen.getByLabelText(/Resolution note/),
      "Try again.",
    );
    await user.click(screen.getByRole("button", { name: "Resolve request" }));

    // The banner stays mounted, the form keeps its input, and the
    // conflict message surfaces inside the form.
    expect(
      await screen.findByText(
        "The grade changed since this request was filed.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/Resolution note/)).toHaveValue("Try again.");
    expect(screen.getByText("Regrade request #11")).toBeInTheDocument();
  });

  it("navigates pages and zooms", async () => {
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    const pageInput = (await screen.findByLabelText("Page number")) as HTMLInputElement;
    await waitFor(() => expect(pageInput).toHaveValue(1));

    await user.click(screen.getByLabelText("Next page"));
    expect(pageInput).toHaveValue(2);
    expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "2");

    await user.click(screen.getByLabelText("Previous page"));
    expect(pageInput).toHaveValue(1);

    await user.click(screen.getByLabelText("Zoom in"));
    // Zoom commits after a short debounce so rapid clicks don't
    // re-render the PDF per click.
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-scale", "1.25"),
    );
  });

  it("resets zoom on page change and restores the view when returning", async () => {
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "1"),
    );
    const vp = screen.getByTestId("pdf-viewport");
    Object.defineProperty(vp, "clientWidth", { value: 800, configurable: true });
    Object.defineProperty(vp, "clientHeight", { value: 600, configurable: true });

    await user.click(screen.getByLabelText("Zoom in"));
    await user.click(screen.getByLabelText("Zoom in"));
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-scale", "1.5"),
    );
    const translateOf = () => {
      // jsdom may serialise translate(0px, 0px) as the single-arg form.
      const m = /translate\(([-+\deE.]+)px(?:,\s*([-+\deE.]+)px)?\)/.exec(
        screen.getByTestId("pdf-transform").getAttribute("style") ?? "",
      );
      return m ? [Number(m[1]), Number(m[2] ?? 0)] : null;
    };
    const before = translateOf();
    expect(before).not.toBeNull();

    // A new page opens fitted to the viewport: 612x792 in 800x600
    // gives min(800/612, 600/792)*0.95 = 0.72.
    await user.click(screen.getByLabelText("Next page"));
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "2"),
    );
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-scale", "0.72"),
    );

    // Returning restores the zoom *and* position the page had.
    await user.click(screen.getByLabelText("Previous page"));
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "1"),
    );
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-scale", "1.5"),
    );
    await waitFor(() => {
      const after = translateOf();
      expect(after).not.toBeNull();
      expect(Math.abs(after![0] - before![0])).toBeLessThan(0.01);
      expect(Math.abs(after![1] - before![1])).toBeLessThan(0.01);
    });
  });

  it("rotates the page and persists the per-file preference", async () => {
    const { calls } = stubApi();
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-rotate", "0"),
    );

    await waitFor(() =>
      expect(screen.getByLabelText("Rotate 90 degrees")).toBeEnabled(),
    );
    await user.click(screen.getByLabelText("Rotate 90 degrees"));
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-rotate", "90"),
    );
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "PUT" &&
            c.url.includes("/grading/files/101/rotation/") &&
            (c.body as { rotation: number }).rotation === 90,
        ),
      ).toBe(true),
    );
  });

  it("saves the current view for the selected question", async () => {
    const { calls } = stubApi();
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    const pageInput = (await screen.findByLabelText("Page number")) as HTMLInputElement;
    await waitFor(() => expect(pageInput).toHaveValue(1));
    const vp = screen.getByTestId("pdf-viewport");
    Object.defineProperty(vp, "clientWidth", { value: 800, configurable: true });
    Object.defineProperty(vp, "clientHeight", { value: 600, configurable: true });
    await user.click(screen.getByLabelText("Next page"));

    await user.click(screen.getByRole("button", { name: "Save view" }));
    await waitFor(() => expect(screen.getByText("View saved.")).toBeInTheDocument());

    const put = calls.find(
      (c) => c.method === "PUT" && c.url.includes("/grading/versions/11/view/"),
    );
    expect(put).toBeDefined();
    expect(put!.body).toMatchObject({
      question_id: 2,
      file_id: 101,
      page: 2,
      // Unvisited page opens at the viewport-fit zoom (0.72 in 800x600).
      zoom: "0.72",
    });
  });

  it("saves the previewed zoom when saving mid-gesture", async () => {
    // Zoom buttons preview instantly but commit only after a debounce
    // plus the back-buffer render. Saving inside that window must
    // persist the zoom on screen, not the stale committed value.
    const { calls } = stubApi();
    renderApp();
    await screen.findByText(/Stu Dent/);
    const pageInput = (await screen.findByLabelText("Page number")) as HTMLInputElement;
    await waitFor(() => expect(pageInput).toHaveValue(1));

    fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    fireEvent.click(screen.getByRole("button", { name: "Save view" }));

    await waitFor(() =>
      expect(
        calls.find(
          (c) => c.method === "PUT" && c.url.includes("/grading/versions/11/view/"),
        ),
      ).toBeDefined(),
    );
    const put = calls.find(
      (c) => c.method === "PUT" && c.url.includes("/grading/versions/11/view/"),
    );
    expect(put!.body).toMatchObject({ zoom: "1.25" });
  });

  it("restores a saved view for the question", async () => {
    stubApi({
      savedView: {
        file_id: 102,
        page: 2,
        zoom: "2.00",
        anchor_x: "0.2500",
        anchor_y: "0.7500",
      },
    });
    renderApp("/courses/c1/exams/7/grading/11?question=3");
    await screen.findByText(/Stu Dent/);
    await waitFor(() =>
      expect(screen.getByLabelText("Submission file")).toHaveValue("102"),
    );
    const pageInput = (await screen.findByLabelText("Page number")) as HTMLInputElement;
    await waitFor(() => expect(pageInput).toHaveValue(2));
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-scale", "2"),
    );
    // Anchor restore: normalized anchor (0.25, 0.75) applied against the
    // freshly rendered page size (612x792 pt @ zoom 2 -> 1224x1584 px).
    // jsdom reports a 0x0 viewport, so pan = -anchor * size.
    await waitFor(() => {
      expect(screen.getByTestId("pdf-transform")).toHaveStyle({
        transform: "translate(-306px, -1188px)",
      });
    });
  });

  it("frames the question's template region when no saved view exists", async () => {
    stubApi({
      questionRegions: { "2": [{ page: 1, rect: [0.1, 0.2, 0.5, 0.4] }] },
    });
    renderApp();
    await screen.findByText(/Stu Dent/);
    // Template pages are 0-based → viewer page 2. jsdom's 0x0 viewport
    // clamps the fit zoom to the pane minimum (0.5).
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "2"),
    );
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-scale", "0.5"),
    );
    // The marked region is outlined on the framed page.
    const rect = await screen.findByTestId("region-rect");
    expect(rect).toHaveStyle({ left: "30.6px", top: "79.2px" });
  });

  it("keeps the region outline aligned at every rotation", async () => {
    stubApi({
      questionRegions: { "2": [{ page: 1, rect: [0.1, 0.2, 0.5, 0.4] }] },
    });
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "2"),
    );
    await screen.findByTestId("region-rect");
    // Rendered page is 306x396 at 0/180 and 396x306 at 90/270 (612x792
    // at the clamped 0.5 zoom, swapped for quarter turns).
    const expected: Record<
      number,
      { left: string; top: string; width: string; height: string }
    > = {
      0: { left: "30.6px", top: "79.2px", width: "153px", height: "158.4px" },
      90: { left: "158.4px", top: "30.6px", width: "158.4px", height: "153px" },
      180: { left: "122.4px", top: "158.4px", width: "153px", height: "158.4px" },
      270: { left: "79.2px", top: "122.4px", width: "158.4px", height: "153px" },
    };
    for (const rot of [90, 180, 270, 0]) {
      await user.click(screen.getByLabelText("Rotate 90 degrees"));
      await waitFor(() =>
        expect(screen.getByTestId("pdf-page")).toHaveAttribute(
          "data-rotate",
          String(rot),
        ),
      );
      await waitFor(() =>
        expect(screen.getByTestId("region-rect")).toHaveStyle(expected[rot]),
      );
    }
  });

  it("frames the region when the saved rotation is not zero", async () => {
    stubApi({
      rotation: 90,
      questionRegions: { "2": [{ page: 1, rect: [0.1, 0.2, 0.5, 0.4] }] },
    });
    renderApp();
    await screen.findByText(/Stu Dent/);
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "2"),
    );
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-rotate", "90"),
    );
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-scale", "0.5"),
    );
    // Region maps to displayed space [0.4, 0.1, 0.4, 0.5] on a 792x612
    // base page; with a 0x0 viewport the fit clamps to 0.5 and the
    // region centre lands on the viewport origin.
    await waitFor(() => {
      const t = pdfTranslate();
      expect(t).not.toBeNull();
      expect(Math.abs(t![0] - -237.6)).toBeLessThan(0.01);
      expect(Math.abs(t![1] - -107.1)).toBeLessThan(0.01);
    });
  });

  it("frames the region when rotation resolves after the page rendered", async () => {
    stubApi({
      rotationDelayMs: 30,
      questionRegions: { "2": [{ page: 1, rect: [0.1, 0.2, 0.5, 0.4] }] },
    });
    renderApp();
    await screen.findByText(/Stu Dent/);
    // The page renders and reports its size while the rotation
    // preference is still in flight; framing must still apply once it
    // resolves — no second render event will arrive.
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "2"),
    );
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-scale", "0.5"),
    );
  });

  it("prefers a saved view over the template region", async () => {
    stubApi({
      savedView: {
        file_id: 101,
        page: 3,
        zoom: "1.00",
        anchor_x: "0.5000",
        anchor_y: "0.5000",
      },
      questionRegions: { "2": [{ page: 0, rect: [0.1, 0.2, 0.5, 0.4] }] },
    });
    renderApp();
    await screen.findByText(/Stu Dent/);
    const pageInput = (await screen.findByLabelText("Page number")) as HTMLInputElement;
    // Saved view says page 3; the region would have framed page 1.
    await waitFor(() => expect(pageInput).toHaveValue(3));
  });

  it("Zoom question re-frames the region over a saved view", async () => {
    const user = userEvent.setup();
    stubApi({
      savedView: {
        file_id: 101,
        page: 3,
        zoom: "1.00",
        anchor_x: "0.5000",
        anchor_y: "0.5000",
      },
      questionRegions: { "2": [{ page: 0, rect: [0.1, 0.2, 0.5, 0.4] }] },
    });
    renderApp();
    await screen.findByText(/Stu Dent/);
    const pageInput = (await screen.findByLabelText("Page number")) as HTMLInputElement;
    await waitFor(() => expect(pageInput).toHaveValue(3));

    await user.click(screen.getByRole("button", { name: "Zoom question" }));
    await waitFor(() => expect(pageInput).toHaveValue(1));
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-scale", "0.5"),
    );
  });

  it("frames the question when 0 is pressed in the PDF viewer", async () => {
    const user = userEvent.setup();
    stubApi({
      savedView: {
        file_id: 101,
        page: 3,
        zoom: "1.00",
        anchor_x: "0.5000",
        anchor_y: "0.5000",
      },
      questionRegions: { "2": [{ page: 0, rect: [0.1, 0.2, 0.5, 0.4] }] },
    });
    renderApp();
    await screen.findByText(/Stu Dent/);
    const pageInput = (await screen.findByLabelText("Page number")) as HTMLInputElement;
    await waitFor(() => expect(pageInput).toHaveValue(3));

    const viewer = screen.getByRole("group", { name: "PDF page viewer" });
    viewer.focus();
    await user.keyboard("0");
    await waitFor(() => expect(pageInput).toHaveValue(1));
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-scale", "0.5"),
    );
    expect(screen.getByRole("button", { name: "Zoom question" })).toHaveAttribute(
      "aria-keyshortcuts",
      "0",
    );
  });

  it("Zoom question is disabled without a marked region", async () => {
    renderApp();
    await screen.findByText(/Stu Dent/);
    const button = await screen.findByRole("button", { name: "Zoom question" });
    expect(button).toBeDisabled();
  });

  it("Full page fits the whole page inside the viewport", async () => {
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    const vp = await screen.findByTestId("pdf-viewport");
    Object.defineProperty(vp, "clientWidth", { value: 800, configurable: true });
    Object.defineProperty(vp, "clientHeight", { value: 600, configurable: true });
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-scale", "1"),
    );
    await user.click(screen.getByLabelText("Zoom in"));
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-scale", "1.25"),
    );
    await user.click(screen.getByRole("button", { name: "Full page" }));
    // 612x792 page in an 800x600 viewport: min(800/612, 600/792)*0.95
    // = 0.72, centred.
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-scale", "0.72"),
    );
    await waitFor(() =>
      expect(screen.getByTestId("pdf-transform")).toHaveStyle({
        transform: "translate(179.68px, 14.88px)",
      }),
    );
  });

  it("centres a newly opened page within the PDF viewport", async () => {
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    const vp = await screen.findByTestId("pdf-viewport");
    Object.defineProperty(vp, "clientWidth", { value: 800, configurable: true });
    Object.defineProperty(vp, "clientHeight", { value: 600, configurable: true });
    await user.click(screen.getByLabelText("Next page"));
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "2"),
    );
    // 612x792 page fitted to an 800x600 viewport (zoom 0.72), centred.
    await waitFor(() =>
      expect(screen.getByTestId("pdf-transform")).toHaveStyle({
        transform: "translate(179.68px, 14.88px)",
      }),
    );
  });

  it("ctrl+wheel pinch zooms the PDF instead of the browser", async () => {
    renderApp();
    await screen.findByText(/Stu Dent/);
    const vp = await screen.findByTestId("pdf-viewport");
    await act(async () => {});
    vp.dispatchEvent(
      new WheelEvent("wheel", { ctrlKey: true, deltaY: -100, bubbles: true }),
    );
    // exp(1) ≈ 2.72 after clamping/rounding.
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-scale", "2.72"),
    );
  });

  it("plain wheel scroll pans the page", async () => {
    renderApp();
    await screen.findByText(/Stu Dent/);
    const vp = await screen.findByTestId("pdf-viewport");
    await act(async () => {});
    vp.dispatchEvent(
      new WheelEvent("wheel", { deltaX: 10, deltaY: 20, bubbles: true }),
    );
    await waitFor(() => expect(pdfTranslate()).toEqual([-10, -20]));
    // Zoom is untouched by scroll pans.
    expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-scale", "1");
  });

  it("switches files via the picker and resets the page", async () => {
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    const pageInput = (await screen.findByLabelText("Page number")) as HTMLInputElement;
    await waitFor(() => expect(pageInput).toHaveValue(1));
    await user.click(screen.getByLabelText("Next page"));
    expect(pageInput).toHaveValue(2);

    await user.selectOptions(screen.getByLabelText("Submission file"), "102");
    await waitFor(() => expect(pageInput).toHaveValue(1));
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "1"),
    );
  });

  it("surfaces rotation-load failure and disables rotate", async () => {
    stubApi({ rotationFails: true });
    renderApp();
    await screen.findByText(/Stu Dent/);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /rotation/i,
    );
    await waitFor(() =>
      expect(screen.getByLabelText("Rotate 90 degrees")).toBeDisabled(),
    );
  });

  it("shows an error state when the workspace cannot be loaded", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/v1/auth/me/") {
          return Promise.resolve(
            jsonResponse({ detail: "unauthenticated", code: "unauthenticated", request_id: "t" }, 401),
          );
        }
        if (url === "/api/v1/auth/csrf/") {
          return Promise.resolve(jsonResponse({ csrf_token: "test-token" }));
        }
        return Promise.resolve(
          jsonResponse({ detail: "nope", code: "not_found", request_id: "t" }, 404),
        );
      }),
    );
    renderApp();
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });

  it("shows the per-leaf status strip", async () => {
    renderApp();
    expect(await screen.findByText(/Stu Dent/)).toBeInTheDocument();
    const group = screen.getByRole("group", { name: /per-question grading status/i });
    expect(group).toHaveTextContent("Question 1: Graded");
    expect(group).toHaveTextContent("Question 2: Graded");
  });

  it("guards question switches and flushes via the navigation dialog", async () => {
    const { calls } = stubApi();
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    const comment = await screen.findByLabelText("Comment");
    await user.type(comment, "note");
    await user.click(screen.getByRole("button", { name: /Question 2: Graded/ }));

    // Dirty state blocks the switch and offers explicit choices.
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(screen.getByLabelText("Question")).toHaveValue("2");

    await user.click(screen.getByRole("button", { name: /Save & leave/ }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "PATCH")).toBe(true),
      { timeout: 4000 },
    );
    await waitFor(() =>
      expect(screen.getByLabelText("Question")).toHaveValue("3"),
    );
  });

  it("lets the user stay on a question switch without saving", async () => {
    stubApi();
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    const comment = await screen.findByLabelText("Comment");
    await user.type(comment, "note");
    await user.click(screen.getByRole("button", { name: /Question 2: Graded/ }));

    await user.click(await screen.findByRole("button", { name: "Stay" }));
    expect(screen.getByLabelText("Question")).toHaveValue("2");
    expect(screen.getByLabelText("Comment")).toHaveValue("note");
  });

  it("refreshes the status strip after an autosave", async () => {
    // Question 1 has no result yet; the first autosave creates one and
    // the strip flips from "—" to "Graded" with no explicit save action.
    stubApi({ results: [{ question_id: 3, status: "graded" }] });
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    const group = screen.getByRole("group", { name: /per-question grading status/i });
    expect(group).toHaveTextContent("Question 1: —");

    const comment = await screen.findByLabelText("Comment");
    await user.type(comment, "note");
    await waitFor(() => expect(group).toHaveTextContent("Question 1: Graded"), {
      timeout: 4000,
    });
  });

  it("keeps the PDF view stable after a rubric selection autosaves", async () => {
    const { calls } = stubApi();
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    const pageInput = (await screen.findByLabelText("Page number")) as HTMLInputElement;
    await waitFor(() => expect(pageInput).toHaveValue(1));
    const viewGets = () =>
      calls.filter(
        (c) => c.method === "GET" && c.url.includes("/grading/versions/11/view/"),
      ).length;
    expect(viewGets()).toBe(1);

    await user.click(screen.getByLabelText("Next page"));
    await waitFor(() => expect(pageInput).toHaveValue(2));
    await user.click(screen.getByRole("checkbox", { name: /Correct answer/ }));
    await waitFor(
      () => expect(calls.some((c) => c.method === "PATCH")).toBe(true),
      { timeout: 4000 },
    );
    await waitFor(() =>
      expect(screen.getByTestId("save-state")).toHaveAttribute("data-state", "saved"),
    );

    expect(pageInput).toHaveValue(2);
    expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "2");
    expect(viewGets()).toBe(1);
  });

  it("navigates submissions with arrow keys and announces the action", async () => {
    renderApp();
    await screen.findByText(/Stu Dent/);
    // Queue and outline load independently of the workspace; wait for
    // both so the keypress isn't dropped by an early-returning handler.
    await screen.findByText("1 / 2");
    await waitFor(() => expect(screen.getByLabelText("Question")).toHaveValue("2"));

    fireEvent.keyDown(window, { key: "ArrowRight" });
    await waitFor(() => expect(screen.getByText("2 / 2")).toBeInTheDocument(), {
      timeout: 5000,
    });
    expect(screen.getByText("Next submission: Amy Poe")).toBeInTheDocument();
  });

  it("jumps to the next ungraded submission with z", async () => {
    const { calls } = stubApi();
    renderApp();
    await screen.findByText(/Stu Dent/);
    // The z handler no-ops until the queue and question outline load.
    await screen.findByText("1 / 2");
    await waitFor(() => expect(screen.getByLabelText("Question")).toHaveValue("2"));
    fireEvent.keyDown(window, { key: "z" });
    await waitFor(() => expect(screen.getByText("2 / 2")).toBeInTheDocument(), {
      timeout: 5000,
    });
    await waitFor(() =>
      expect(screen.getByText("Next ungraded: Amy Poe")).toBeInTheDocument(),
    );
    expect(
      calls.some((c) =>
        c.url.includes("/grading/next-ungraded/?question_id=2&after_version_id=11"),
      ),
    ).toBe(true);
  });

  it("suppresses duplicate and auto-repeat z requests while one is in flight", async () => {
    const { calls } = stubApi({ nextUngradedDelayMs: 25 });
    renderApp();
    await screen.findByText(/Stu Dent/);
    await screen.findByText("1 / 2");
    await waitFor(() => expect(screen.getByLabelText("Question")).toHaveValue("2"));

    fireEvent.keyDown(window, { key: "z", repeat: true });
    fireEvent.keyDown(window, { key: "z" });
    fireEvent.keyDown(window, { key: "z" });
    await waitFor(() => expect(screen.getByText("2 / 2")).toBeInTheDocument(), {
      timeout: 5000,
    });
    expect(
      calls.filter((c) => c.url.includes("/grading/next-ungraded/")),
    ).toHaveLength(1);
  });

  it("acquires a soft claim for the open grading cell", async () => {
    const { calls } = stubApi();
    renderApp();
    await screen.findByText(/Stu Dent/);
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "POST" &&
            c.url === "/api/v1/courses/c1/assignments/7/grading/claims/" &&
            (c.body as { submission_version_id?: number; question_id?: number })
              .submission_version_id === 11 &&
            (c.body as { question_id?: number }).question_id === 2,
        ),
      ).toBe(true),
    );
  });

  it("ignores a stale next-ungraded response after submission navigation", async () => {
    stubApi({
      nextUngraded: { exhausted: true, total: 2, claimed_ungraded_count: 0 },
      nextUngradedDelayMs: 25,
    });
    const { router } = renderApp();
    await screen.findByText(/Stu Dent/);
    await screen.findByText("1 / 2");
    await waitFor(() => expect(screen.getByLabelText("Question")).toHaveValue("2"));

    fireEvent.keyDown(window, { key: "z" });
    fireEvent.keyDown(window, { key: "ArrowRight" });
    await waitFor(() => expect(screen.getByText("2 / 2")).toBeInTheDocument(), {
      timeout: 5000,
    });
    expect(router.state.location.pathname).toBe("/courses/c1/exams/7/grading/12");

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    expect(router.state.location.pathname).toBe("/courses/c1/exams/7/grading/12");
  });

  it("explains when remaining ungraded work is claimed by other graders", async () => {
    stubApi({
      nextUngraded: { exhausted: true, total: 2, claimed_ungraded_count: 1 },
    });
    renderApp();
    await screen.findByText(/Stu Dent/);
    await screen.findByText("1 / 2");
    await waitFor(() => expect(screen.getByLabelText("Question")).toHaveValue("2"));
    fireEvent.keyDown(window, { key: "z" });
    expect(
      await screen.findByText(
        "No unclaimed ungraded work remains for this question. 1 ungraded cell is currently claimed by other graders.",
      ),
    ).toBeInTheDocument();
  });

  it("returns to the grading matrix when z finds nothing ungraded", async () => {
    stubApi({
      nextUngraded: { exhausted: true, total: 2, claimed_ungraded_count: 0 },
      queue: {
        versions: [
          {
            version_id: 11,
            submission_id: 21,
            student_name: "Stu Dent",
            attempt: 1,
            graded_question_ids: [2, 3],
          },
          {
            version_id: 12,
            submission_id: 22,
            student_name: "Amy Poe",
            attempt: 1,
            graded_question_ids: [2, 3],
          },
        ],
      },
    });
    const { router } = renderApp();
    await screen.findByText(/Stu Dent/);
    await screen.findByText("1 / 2");
    await waitFor(() => expect(screen.getByLabelText("Question")).toHaveValue("2"));
    fireEvent.keyDown(window, { key: "z" });
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(
        "/courses/c1/exams/7/grading-matrix",
      ),
    );
  });

  it("steps questions with comma and period", async () => {
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    await waitFor(() => expect(screen.getByLabelText("Question")).toHaveValue("2"));
    fireEvent.keyDown(window, { key: "." });
    await waitFor(() => expect(screen.getByLabelText("Question")).toHaveValue("3"));
    fireEvent.keyDown(window, { key: "." });
    expect(screen.getByLabelText("Question")).toHaveValue("3");
    fireEvent.keyDown(window, { key: "," });
    await waitFor(() => expect(screen.getByLabelText("Question")).toHaveValue("2"));
    fireEvent.keyDown(window, { key: "," });
    expect(screen.getByLabelText("Question")).toHaveValue("2");
    void user;
  });

  it("changes pages with PageUp/PageDown", async () => {
    renderApp();
    await screen.findByText(/Stu Dent/);
    const pane = await screen.findByTestId("pdf-page");
    expect(pane).toHaveAttribute("data-page", "1");
    fireEvent.keyDown(window, { key: "PageDown" });
    await waitFor(() => expect(pane).toHaveAttribute("data-page", "2"));
    fireEvent.keyDown(window, { key: "PageUp" });
    await waitFor(() => expect(pane).toHaveAttribute("data-page", "1"));
  });

  it("opens shortcut help with ? and suppresses shortcuts inside it", async () => {
    renderApp();
    await screen.findByText(/Stu Dent/);
    fireEvent.keyDown(window, { key: "?" });
    const dialog = await screen.findByRole("dialog", { name: "Keyboard shortcuts" });
    // While the dialog is open, digit shortcuts must not toggle items.
    const box = screen.getByRole("checkbox", { name: /Correct answer/ });
    expect(box).not.toBeChecked();
    fireEvent.keyDown(window, { key: "1" });
    expect(box).not.toBeChecked();
    fireEvent.mouseDown(dialog.parentElement as HTMLElement);
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Keyboard shortcuts" })).not.toBeInTheDocument(),
    );
  });

  it("ignores Shift-modified keys so browser selection still works", async () => {
    renderApp();
    await screen.findByText(/Stu Dent/);
    fireEvent.keyDown(window, { key: "ArrowRight", shiftKey: true });
    fireEvent.keyDown(window, { key: "PageDown", shiftKey: true });
    fireEvent.keyDown(window, { key: "z", shiftKey: true });
    expect(screen.getByText("1 / 2")).toBeInTheDocument();
    expect(await screen.findByTestId("pdf-page")).toHaveAttribute("data-page", "1");
    expect(screen.queryByRole("dialog", { name: "Keyboard shortcuts" })).not.toBeInTheDocument();
  });

  it("traps focus in the help dialog and restores it to the opener", async () => {
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    const opener = screen.getByRole("button", { name: "Shortcuts (?)" });
    await user.click(opener);

    const dialog = await screen.findByRole("dialog", { name: "Keyboard shortcuts" });
    const close = screen.getByRole("button", { name: "Close keyboard shortcuts" });
    await waitFor(() => expect(close).toHaveFocus());
    expect(dialog).toContainElement(document.activeElement as HTMLElement);

    // Only the corner close control is focusable — Tab and Shift+Tab must stay inside.
    fireEvent.keyDown(document.activeElement as Element, { key: "Tab" });
    expect(close).toHaveFocus();
    fireEvent.keyDown(document.activeElement as Element, { key: "Tab", shiftKey: true });
    expect(close).toHaveFocus();

    await user.click(close);
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Keyboard shortcuts" })).not.toBeInTheDocument(),
    );
    expect(opener).toHaveFocus();
  });

  it("does not announce a submission change the blocker stopped", async () => {
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    await screen.findByText("1 / 2");
    const comment = await screen.findByLabelText("Comment");
    await user.type(comment, "note");

    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(screen.queryByText(/Next submission:/)).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Stay" }));
    expect(screen.getByText("1 / 2")).toBeInTheDocument();
    expect(screen.queryByText(/Next submission:/)).not.toBeInTheDocument();
  });

  it("moves focus into the unsaved-changes dialog and Escape means stay", async () => {
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    const comment = await screen.findByLabelText("Comment");
    await user.type(comment, "note");

    fireEvent.keyDown(window, { key: "ArrowRight" });
    const dialog = await screen.findByRole("dialog", {
      name: "Unsaved grading changes",
    });
    // Focus moves inside the dialog and is trapped.
    await waitFor(() =>
      expect(dialog).toContainElement(document.activeElement as HTMLElement),
    );
    const first = document.activeElement as HTMLElement;
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(dialog).toContainElement(document.activeElement as HTMLElement);
    expect(document.activeElement).not.toBe(first);

    // Escape is treated as "stay" — edits are not implicitly discarded.
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() =>
      expect(
        screen.queryByRole("dialog", { name: "Unsaved grading changes" }),
      ).not.toBeInTheDocument(),
    );
    expect(screen.getByText("1 / 2")).toBeInTheDocument();
  });

  it("suppresses workspace shortcuts while the page-selections dialog is open", async () => {
    const user = userEvent.setup();
    stubApi({ pageSelections: PAGE_SELECTIONS });
    renderApp();
    await screen.findByText(/Stu Dent/);
    await screen.findByText("1 / 2");

    await user.click(
      await screen.findByRole("button", { name: "Page selections" }),
    );
    await screen.findByRole("dialog", { name: "Question page selections" });

    // Navigation shortcuts must not fire behind the modal.
    fireEvent.keyDown(window, { key: "ArrowRight" });
    fireEvent.keyDown(window, { key: "z" });
    expect(screen.getByText("1 / 2")).toBeInTheDocument();
    expect(screen.queryByText(/Next submission:/)).not.toBeInTheDocument();

    // "?" must not stack the help dialog on top.
    fireEvent.keyDown(window, { key: "?" });
    expect(
      screen.queryByRole("dialog", { name: "Keyboard shortcuts" }),
    ).not.toBeInTheDocument();

    // Escape closes the selections dialog.
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() =>
      expect(
        screen.queryByRole("dialog", { name: "Question page selections" }),
      ).not.toBeInTheDocument(),
    );
  });

  it("ignores shortcuts while typing in editable fields", async () => {
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    const comment = await screen.findByLabelText("Comment");
    await user.click(comment);
    fireEvent.keyDown(comment, { key: "ArrowRight" });
    fireEvent.keyDown(comment, { key: "z" });
    fireEvent.keyDown(comment, { key: "." });
    await screen.findByText("1 / 2");
    await waitFor(() => expect(screen.getByLabelText("Question")).toHaveValue("2"));
  });

  it("shows assignment progress with its refresh time and refetches on focus", async () => {
    const { calls } = stubApi();
    renderApp();
    await screen.findByText(/Stu Dent/);
    // Progress strip renders overall + current-question bars and the
    // server refresh time.
    const overall = await screen.findByRole("progressbar", {
      name: "Overall progress",
    });
    expect(overall).toHaveAttribute("aria-valuenow", "25");
    const question = await screen.findByRole("progressbar", {
      name: "Question 1 progress",
    });
    expect(question).toHaveAttribute("aria-valuenow", "50");
    expect(screen.getByText("1/4 cells graded")).toBeInTheDocument();
    expect(screen.getByText("1/2 submissions graded")).toBeInTheDocument();
    expect(screen.getByText(/updated .+ local/)).toBeInTheDocument();
    const before = calls.filter((c) => c.url.endsWith("/grading/progress/")).length;
    expect(before).toBeGreaterThan(0);

    // Window focus triggers another progress fetch (P08-03).
    window.dispatchEvent(new Event("focus"));
    await waitFor(() =>
      expect(
        calls.filter((c) => c.url.endsWith("/grading/progress/")).length,
      ).toBeGreaterThan(before),
    );
  });

  it("surfaces a failed progress refresh with a stale cue and retry", async () => {
    const user = userEvent.setup();
    stubApi({ progressFails: true });
    renderApp();
    await screen.findByText(/Stu Dent/);
    // Grading stays usable; progress reports unavailable + retry.
    expect(
      await screen.findByText("Progress unavailable."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();

    // A successful retry clears the error and shows the strip.
    stubApi();
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(
      await screen.findByRole("progressbar", { name: "Overall progress" }),
    ).toHaveAttribute("aria-valuenow", "25");
    expect(screen.queryByText("Progress unavailable.")).not.toBeInTheDocument();
  });

  it("flags a previously loaded progress snapshot as stale on refresh failure", async () => {
    stubApi();
    renderApp();
    await screen.findByText(/Stu Dent/);
    await screen.findByRole("progressbar", { name: "Overall progress" });

    // Next refresh fails: last good values stay, marked stale.
    stubApi({ progressFails: true });
    window.dispatchEvent(new Event("focus"));
    expect(
      await screen.findByText("Progress could not be refreshed."),
    ).toBeInTheDocument();
    expect(screen.getByText(/may be stale/)).toBeInTheDocument();
    expect(
      screen.getByRole("progressbar", { name: "Overall progress" }),
    ).toBeInTheDocument();
  });

  it("falls back to the plain PDF when the ink-enhanced load fails", async () => {
    const user = userEvent.setup();
    pdfMock.failInkEnhance = true;
    stubApi({ packet: true });
    renderApp();
    await screen.findByText(/Stu Dent/);
    const doc = await screen.findByTestId("pdf-document");
    expect(doc).toHaveAttribute(
      "data-file",
      "/api/v1/courses/c1/submission-files/101/",
    );

    // Enable ink enhancement: the enhanced URL fails to load (mocked
    // pdf.js rejection, like the HTTP 400 from the render sandbox).
    // The fallback can land before the toggle's "on" state is observed,
    // so assert the enhanced URL was requested and the end state below.
    const toggle = screen.getByRole("switch", { name: /ink/i });
    await user.click(toggle);
    await waitFor(() =>
      expect(pdfMock.seen).toContain(
        "/api/v1/courses/c1/assignments/7/exam-packets/55/file/?ink=enhance",
      ),
    );

    // The failure must not crash the route: an inline alert explains
    // the fallback, the toggle flips back to "original", and the pane
    // reloads the plain PDF so grading can continue.
    expect(
      await screen.findByText(
        "Ink enhancement is unavailable for this packet; showing the original scan.",
      ),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByRole("switch", { name: /ink/i })).toHaveAttribute(
        "aria-checked",
        "false",
      ),
    );
    await waitFor(() =>
      expect(screen.getByTestId("pdf-document")).toHaveAttribute(
        "data-file",
        "/api/v1/courses/c1/submission-files/101/",
      ),
    );
    expect(await screen.findByTestId("pdf-page")).toBeInTheDocument();
  });

  // --- P23-01: page selections in the grading workspace --------------------

  const PAGE_SELECTIONS = [
    { question_id: 2, title: "Question 1", points: "5.00", pages: [2, 3] },
    { question_id: 3, title: "Question 2", points: "5.00", pages: [] },
  ];

  it("shows the student's selected pages for the current question", async () => {
    stubApi({ pageSelections: PAGE_SELECTIONS });
    renderApp("/courses/c1/exams/7/grading/11?question=2");
    await screen.findByText(/Stu Dent/);
    expect(await screen.findByText("Selected pages: p2, p3")).toBeInTheDocument();
    // Question 2 has no narrowing → whole document.
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("Question"), "3");
    expect(
      await screen.findByText("Selected pages: whole document"),
    ).toBeInTheDocument();
  });

  it("hides selection UI when the workspace has none", async () => {
    renderApp();
    await screen.findByText(/Stu Dent/);
    expect(screen.queryByText(/Selected pages:/)).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Page selections" }),
    ).not.toBeInTheDocument();
  });

  it("jumps to the first selected page when no saved view exists", async () => {
    stubApi({ pageSelections: PAGE_SELECTIONS });
    renderApp("/courses/c1/exams/7/grading/11?question=2");
    await screen.findByText(/Stu Dent/);
    const pageInput = (await screen.findByLabelText("Page number")) as HTMLInputElement;
    await waitFor(() => expect(pageInput).toHaveValue(2));
    expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "2");
  });

  it("prefers a saved view over the first-selected-page fallback", async () => {
    stubApi({
      pageSelections: PAGE_SELECTIONS,
      savedView: {
        file_id: 101,
        page: 3,
        zoom: "1.00",
        anchor_x: "0.5000",
        anchor_y: "0.5000",
      },
    });
    renderApp("/courses/c1/exams/7/grading/11?question=2");
    await screen.findByText(/Stu Dent/);
    const pageInput = (await screen.findByLabelText("Page number")) as HTMLInputElement;
    await waitFor(() => expect(pageInput).toHaveValue(3));
    expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "3");
  });

  it("lets staff override a selection from the workspace dialog", async () => {
    const { calls } = stubApi({ pageSelections: PAGE_SELECTIONS });
    const user = userEvent.setup();
    renderApp("/courses/c1/exams/7/grading/11?question=2");
    await screen.findByText(/Stu Dent/);
    await user.click(
      await screen.findByRole("button", { name: "Page selections" }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Question page selections",
    });
    // Question 1 currently [2,3]: swap p2 for p1 → saves [1,3].
    const picker = within(dialog).getByRole("group", {
      name: "Pages for Question 1",
    });
    await user.click(within(picker).getByLabelText("p2"));
    await user.click(within(picker).getByLabelText("p1"));
    const fieldset = picker.closest("fieldset") as HTMLElement;
    await user.click(
      within(fieldset).getByRole("button", { name: "Save selection" }),
    );
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "PUT" &&
            c.url.endsWith("/grading/versions/11/selections/") &&
            (c.body as { question_id: number; pages: number[] }).question_id ===
              2 &&
            (c.body as { pages: number[] }).pages.join() === "1,3",
        ),
      ).toBe(true),
    );
    expect(await within(dialog).findByText("Saved.")).toBeInTheDocument();
    // Indicator reflects the override without a reload.
    expect(
      await screen.findByText("Selected pages: p1, p3"),
    ).toBeInTheDocument();
  });
});

describe("GradingPage page-text transcript", () => {
  it("renders the current file's transcript with redacted and OCR states", async () => {
    renderApp();
    expect(await screen.findByText(/Stu Dent/)).toBeInTheDocument();
    // Extraction is lazy: nothing fetches until the disclosure is opened.
    await userEvent.click(
      await screen.findByText("Text transcript of the PDF"),
    );
    expect(
      await screen.findByText(/withheld because it contains the student/),
    ).toBeInTheDocument();
    expect(
      screen.getByText("The answer to question one is forty-two."),
    ).toBeInTheDocument();
    expect(screen.getByText(/Recognized by OCR/)).toBeInTheDocument();
    expect(
      screen.getByText(/No text could be recovered from this page/),
    ).toBeInTheDocument();
    // Staff copy must not send graders to "their instructor".
    expect(
      screen.queryByText(/Ask\s*your instructor/),
    ).not.toBeInTheDocument();
  });

  it("announces extraction progress while pending", async () => {
    stubApi({ pageText: { status: "pending", pages: [] } });
    renderApp();
    expect(await screen.findByText(/Stu Dent/)).toBeInTheDocument();
    await userEvent.click(
      await screen.findByText("Text transcript of the PDF"),
    );
    await waitFor(() =>
      expect(screen.getAllByRole("status").some((el) =>
        /Text extraction is in progress/.test(el.textContent ?? ""),
      )).toBe(true),
    );
  });

  it("says when extraction failed", async () => {
    stubApi({ pageText: { status: "failed", pages: [] } });
    renderApp();
    await userEvent.click(
      await screen.findByText("Text transcript of the PDF"),
    );
    expect(
      await screen.findByText(/Text could not be extracted automatically/),
    ).toBeInTheDocument();
  });
});
