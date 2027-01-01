import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  createMemoryRouter,
  createRoutesFromElements,
  RouterProvider,
} from "react-router";
import { describe, expect, it, vi } from "vitest";

import { appRoutes } from "../App";

// react-pdf/pdf.js cannot run in jsdom; mock Document/Page so the
// packet viewer dialog (opened from an answer crop) renders
// deterministically.
vi.mock("react-pdf", async () => {
  const React = await import("react");
  return {
    pdfjs: { GlobalWorkerOptions: { workerSrc: "" } },
    Document: ({
      children,
      onLoadSuccess,
    }: {
      children: React.ReactNode;
      onLoadSuccess?: (doc: { numPages: number }) => void;
    }) => {
      React.useEffect(() => {
        onLoadSuccess?.({ numPages: 4 });
      }, [onLoadSuccess]);
      return <div data-testid="pdf-document">{children}</div>;
    },
    Page: ({ pageNumber }: { pageNumber: number }) => (
      <div data-testid="pdf-page">page {pageNumber}</div>
    ),
  };
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function errorResponse(detail: string, status: number, code = "error"): Response {
  return jsonResponse({ detail, code, request_id: "t" }, status);
}

const COURSE_INSTRUCTOR = {
  id: "c1",
  name: "Bio 101",
  role: "instructor",
  has_lms: false,
  last_sync_at: null,
  last_sync_error: "",
  last_roster_sync_at: null,
  sync_stale: false,
};

const COURSE_TA = { ...COURSE_INSTRUCTOR, role: "ta" };

const OUTLINE = {
  questions: [
    {
      id: 5,
      parent_id: null,
      title: "Question 1",
      points: "5",
      position: 0,
      depth: 0,
      total_points: "5",
      descendant_count: 0,
      rubric_ready: null,
    },
  ],
  summary: { leaf_total: "5", leaf_count: 1 },
  published_at: null,
  published_by_email: null,
  revision: 1,
};

const CONFIG = {
  id: 1,
  question_id: 5,
  answer_kind: "short_answer",
  options: [],
  option_regions: [],
  allow_multiple: false,
  case_policy: "fold",
  recognizer: "rapidocr",
  revision: 3,
  configured: true,
  updated_at: "2026-01-01T00:00:00Z",
};

const RUN_DETAIL = {
  id: 9,
  assignment_id: 7,
  question_id: 5,
  status: "succeeded",
  pins: {},
  engine: "rapidocr",
  engine_version: "1.0",
  total_answers: 4,
  processed_answers: 4,
  job: null,
  stale: false,
  stale_reason: "",
  stale_reasons: [],
  error: "",
  requested_by_email: "instructor@example.com",
  requested_by_name: "Ivy Instructor",
  created_at: "2026-01-01T00:00:00Z",
  finished_at: "2026-01-01T00:01:00Z",
};

const RUN_SUMMARY = { ...RUN_DETAIL };
delete (RUN_SUMMARY as Record<string, unknown>).stale_reasons;

function member(id: number, versionId: number, name: string) {
  return {
    id,
    submission_version_id: versionId,
    submission_id: id + 100,
    packet_id: null,
    student_name: name,
    origin: "machine",
    position: 0,
    created_at: "2026-01-01T00:00:00Z",
  };
}

const GROUPS = {
  results: [
    {
      id: 101,
      origin: "machine",
      machine_key: "math:1/2",
      label: "",
      position: 0,
      finalized: false,
      revision: 2,
      members: [member(1, 501, "Ada"), member(2, 502, "Bo")],
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    },
    {
      id: 102,
      origin: "manual",
      machine_key: "",
      label: "Hand grouped",
      position: 1,
      finalized: true,
      revision: 1,
      members: [member(3, 503, "Cy")],
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    },
  ],
};

function recognition(
  id: number,
  versionId: number,
  name: string,
  status: string,
  extra: Record<string, unknown> = {},
) {
  return {
    id,
    submission_version_id: versionId,
    submission_id: id + 100,
    packet_id: null,
    student_name: name,
    status,
    detail: "",
    raw_text: "0.5",
    normalized_text: "0.5",
    comparison_key: "math:1/2",
    confidence: 0.9,
    engine: "rapidocr",
    engine_version: "1.0",
    page: 0,
    region: {},
    has_crop: true,
    group_id: null,
    group_position: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...extra,
  };
}

const ANSWERS = {
  results: [
    recognition(1, 501, "Ada", "grouped", { group_id: 101, group_position: 0 }),
    recognition(2, 502, "Bo", "grouped", { group_id: 101, group_position: 1 }),
    recognition(3, 503, "Cy", "grouped", { group_id: 102, group_position: 0 }),
    recognition(4, 504, "Dee", "ungrouped"),
    recognition(5, 505, "Eli", "blank", { has_crop: false, raw_text: "", normalized_text: "" }),
    recognition(6, 506, "Fay", "failed", { detail: "engine_error" }),
  ],
};

const NEXT_UNGRADED = {
  exhausted: false,
  version_id: 501,
  submission_id: 601,
  student_name: "Ada",
  attempt: 1,
  question_id: 5,
  question_title: "Question 1",
  position: 1,
  total: 4,
};

const MC_CONFIG_Q6 = {
  ...CONFIG,
  id: 2,
  question_id: 6,
  answer_kind: "multiple_choice",
  options: ["A", "B"],
  option_regions: [
    { rect: [0.1, 0.1, 0.05, 0.05] },
    { rect: [0.3, 0.1, 0.05, 0.05] },
  ],
  revision: 1,
  configured: true,
};

interface StubOptions {
  course?: Record<string, unknown>;
  outline?: unknown;
  runStatus?: string;
  stale?: boolean;
  groups?: unknown;
  patchStatus?: number;
  createStatus?: number;
  emptyRuns?: boolean;
  answers?: unknown;
  nextUngraded?: unknown;
  release?: unknown;
  detectRegions?: { rect: number[] }[];
  detectOptions?: string[];
  detectStatus?: number;
  configQ6?: unknown;
}

function stubApi(opts: StubOptions = {}) {
  const course = opts.course ?? COURSE_INSTRUCTOR;
  const runDetail = {
    ...RUN_DETAIL,
    status: opts.runStatus ?? "succeeded",
    ...(opts.runStatus === "queued" || opts.runStatus === "running"
      ? { finished_at: null }
      : {}),
    ...(opts.stale
      ? { stale: true, stale_reason: "template_revision" }
      : {}),
  };
  const groups = opts.groups ?? GROUPS;
  const outline = opts.outline ?? OUTLINE;
  const calls: { method: string; url: string; body: unknown }[] = [];
  let deletedGroupId: number | null = null;
  let deletedMemberIds = new Set<number>();
  const groupResults = () =>
    (groups as { results?: { id: number; members?: { submission_version_id: number }[] }[] })
      .results ?? [];
  const currentGroups = () =>
    deletedGroupId === null
      ? groups
      : { results: groupResults().filter((g) => g.id !== deletedGroupId) };
  const baseAnswers = (opts.answers ?? ANSWERS) as {
    results: {
      submission_version_id: number;
      status: string;
      group_id: number | null;
      group_position: number | null;
    }[];
  };
  const currentAnswers = () => {
    if (deletedMemberIds.size === 0) return baseAnswers;
    return {
      results: baseAnswers.results.map((a) =>
        deletedMemberIds.has(a.submission_version_id)
          ? { ...a, status: "ungrouped", group_id: null, group_position: null }
          : a,
      ),
    };
  };
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ method, url, body });
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "test-csrf" }));
      }
      if (url === "/api/v1/auth/me/") {
        return Promise.resolve(
          errorResponse("unauthenticated", 401, "unauthenticated"),
        );
      }
      if (url === "/api/v1/courses/c1/") return Promise.resolve(jsonResponse(course));
      if (url === "/api/v1/courses/c1/assignments/7/") {
        return Promise.resolve(jsonResponse({ id: "7" }));
      }
      if (url === "/api/v1/courses/c1/assignments/7/outline/") {
        return Promise.resolve(jsonResponse(outline));
      }
      if (url === "/api/v1/courses/c1/assignments/7/grading/release/") {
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
      if (url === "/api/v1/courses/c1/assignments/7/answer-questions/5/config/") {
        if (method === "PUT") return Promise.resolve(jsonResponse(CONFIG));
        return Promise.resolve(jsonResponse(CONFIG));
      }
      if (url === "/api/v1/courses/c1/assignments/7/answer-questions/5/runs/") {
        if (method === "POST") return Promise.resolve(jsonResponse(runDetail, 201));
        return Promise.resolve(
          jsonResponse(opts.emptyRuns ? { results: [] } : { results: [RUN_SUMMARY] }),
        );
      }
      if (url === "/api/v1/courses/c1/assignments/7/answer-questions/6/config/") {
        if (method === "PUT") return Promise.resolve(jsonResponse(MC_CONFIG_Q6));
        return Promise.resolve(
          jsonResponse(
            opts.configQ6 ?? {
              ...CONFIG,
              id: null,
              question_id: 6,
              configured: false,
              revision: 0,
            },
          ),
        );
      }
      if (
        url ===
        "/api/v1/courses/c1/assignments/7/answer-questions/6/detect-option-regions/"
      ) {
        if ((opts.detectStatus ?? 200) !== 200) {
          return Promise.resolve(errorResponse("no_marked_region", opts.detectStatus ?? 400));
        }
        const regions = opts.detectRegions ?? [];
        const options =
          opts.detectOptions ?? regions.map((_, i) => String.fromCharCode(65 + i));
        return Promise.resolve(
          jsonResponse({
            regions,
            options,
            detected_options: opts.detectOptions?.length ?? 0,
          }),
        );
      }
      if (url === "/api/v1/courses/c1/assignments/7/answer-questions/6/runs/") {
        return Promise.resolve(jsonResponse({ results: [] }));
      }
      if (url === "/api/v1/courses/c1/assignments/7/answer-group-runs/9/") {
        return Promise.resolve(jsonResponse(runDetail));
      }
      if (url === "/api/v1/courses/c1/assignments/7/answer-group-runs/9/groups/") {
        if (method === "POST") {
          if ((opts.createStatus ?? 201) === 409) {
            return Promise.resolve(
              errorResponse("Answers already belong to a group; reload and retry.", 409, "conflict"),
            );
          }
          return Promise.resolve(jsonResponse(groups, 201));
        }
        return Promise.resolve(jsonResponse(currentGroups()));
      }
      const groupDetailMatch =
        /^\/api\/v1\/courses\/c1\/assignments\/7\/answer-group-runs\/9\/groups\/(\d+)\/$/.exec(
          url,
        );
      if (groupDetailMatch && method === "DELETE") {
        deletedGroupId = Number(groupDetailMatch[1]);
        const deleted = groupResults().find((g) => g.id === deletedGroupId);
        deletedMemberIds = new Set(
          (deleted?.members ?? []).map((m) => m.submission_version_id),
        );
        return Promise.resolve(jsonResponse(currentGroups()));
      }
      if (groupDetailMatch && method === "PATCH") {
        if ((opts.patchStatus ?? 200) === 409) {
          return Promise.resolve(
            errorResponse("Group changed since you loaded it; reload and retry.", 409, "conflict"),
          );
        }
        return Promise.resolve(jsonResponse(groups));
      }
      if (url === "/api/v1/courses/c1/assignments/7/answer-group-runs/9/groups/merge/") {
        return Promise.resolve(jsonResponse(groups));
      }
      if (url === "/api/v1/courses/c1/assignments/7/answer-group-runs/9/groups/101/split/") {
        return Promise.resolve(jsonResponse(groups));
      }
      if (url === "/api/v1/courses/c1/assignments/7/answer-group-runs/9/answers/") {
        return Promise.resolve(jsonResponse(currentAnswers()));
      }
      if (url === "/api/v1/courses/c1/assignments/7/answer-group-runs/9/answers/move/") {
        return Promise.resolve(jsonResponse(groups));
      }
      if (url.startsWith("/api/v1/courses/c1/assignments/7/grading/next-ungraded/")) {
        return Promise.resolve(jsonResponse(opts.nextUngraded ?? NEXT_UNGRADED));
      }
      if (url === "/api/v1/courses/c1/assignments/7/answer-group-runs/9/cancel/") {
        return Promise.resolve(jsonResponse({ ...runDetail, status: "cancelled" }));
      }
      if (url === "/api/v1/courses/c1/assignments/7/answer-group-runs/9/retry/") {
        return Promise.resolve(jsonResponse({ ...runDetail, id: 10 }, 201));
      }
      return Promise.resolve(errorResponse("not found", 404, "not_found"));
    }),
  );
  return calls;
}

function renderApp(entry = "/courses/c1/exams/7/answer-groups?question=5") {
  const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
    initialEntries: [entry],
  });
  const view = render(<RouterProvider router={router} />);
  return { ...view, router };
}

describe("AnswerGroupsPage", () => {
  it("renders groups, members, evidence, and distinct answer states", async () => {
    stubApi();
    renderApp();

    const manualGroup = await screen.findByRole("article", {
      name: "Group Hand grouped",
    });
    const machineGroup = screen.getByRole("article", { name: "Group 101" });
    expect(manualGroup).toBeInTheDocument();
    expect(within(machineGroup).getByText("2 answers")).toBeInTheDocument();
    expect(machineGroup).not.toHaveTextContent("revision");
    expect(manualGroup).not.toHaveTextContent("revision");
    const runPanel = screen.getByRole("region", { name: "Analysis run" });
    expect(runPanel).toHaveTextContent("Requested by Ivy Instructor on");
    expect(runPanel).toHaveTextContent("Finished on");
    expect(runPanel).toHaveTextContent("Time taken 1 minute");
    expect(runPanel.querySelector('time[datetime="2026-01-01T00:00:00Z"]')).not.toBeNull();
    expect(runPanel.querySelector('time[datetime="2026-01-01T00:01:00Z"]')).not.toBeNull();
    expect(screen.queryByText(/instructor@example\.com/)).not.toBeInTheDocument();
    expect(screen.getByText("Machine proposal")).toBeInTheDocument();
    expect(screen.getByText("Finalized")).toBeInTheDocument();
    // Member names + links into the grading workspace.
    expect(screen.getAllByText("Ada").length).toBeGreaterThan(0);
    expect(
      screen.getAllByRole("link", { name: /Open in grading workspace/ }).length,
    ).toBeGreaterThan(0);
    // Evidence line shows normalized text + confidence.
    expect(screen.getAllByText(/0\.5/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/confidence 90%/).length).toBeGreaterThan(0);
    // Distinct states in Other answers.
    expect(screen.getByText("Ungrouped")).toBeInTheDocument();
    expect(screen.getByText("Blank")).toBeInTheDocument();
    expect(screen.getByText("Failed")).toBeInTheDocument();
    expect(screen.getByText(/Not comparable \(2\)/)).toBeInTheDocument();
    // Non-comparable answers still offer a manual "move to" override.
    expect(screen.getByLabelText("Move answer 506 to group")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: answer groups/ }),
    ).toHaveAttribute("href", "/help/grading-review-export#answer-groups");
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

    expect(
      await screen.findByRole("article", { name: "Group Hand grouped" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: answer groups/ }),
    ).toBeInTheDocument();
  });

  it("shows the selected question's template crop", async () => {
    stubApi({
      outline: {
        ...OUTLINE,
        questions: [
          OUTLINE.questions[0],
          { ...OUTLINE.questions[0], id: 6, title: "Question 2", position: 1 },
        ],
        summary: { leaf_total: "10", leaf_count: 2 },
      },
    });
    const user = userEvent.setup();
    renderApp();

    const firstCrop = await screen.findByRole("img", {
      name: "Blank template region for Question 1",
    });
    expect(firstCrop).toHaveAttribute(
      "src",
      "/api/v1/courses/c1/assignments/7/answer-questions/5/region-preview/",
    );

    await user.selectOptions(screen.getByRole("combobox", { name: "Question" }), "6");

    const secondCrop = await screen.findByRole("img", {
      name: "Blank template region for Question 2",
    });
    expect(secondCrop).toHaveAttribute(
      "src",
      "/api/v1/courses/c1/assignments/7/answer-questions/6/region-preview/",
    );
  });

  it("exposes complete math keys through an operable group-header disclosure", async () => {
    stubApi({
      groups: {
        results: [
          {
            ...GROUPS.results[0],
            id: 103,
            machine_key: "math:2/1",
            label: "2",
            members: [member(7, 507, "Gus")],
          },
        ],
      },
    });
    renderApp();

    const summary = await screen.findByText("Machine comparison key");
    expect(summary.tagName).toBe("SUMMARY");
    expect(summary.closest("details")).not.toHaveAttribute("open");
    expect(await screen.findByText("key math:2")).toBeInTheDocument();
    expect(screen.queryByText(/math:2\/1/)).not.toBeInTheDocument();
  });

  it("shows the answer configuration before the first analysis run", async () => {
    stubApi({ emptyRuns: true });
    renderApp();

    expect(await screen.findByText("No analysis yet")).toBeInTheDocument();
    // The collapsed configuration section is visible and expandable
    // without any run having been created.
    const summary = await screen.findByText("Answer configuration");
    expect(summary).toBeInTheDocument();
    expect(summary).not.toHaveTextContent("revision");
    expect(summary.closest("details")).not.toHaveAttribute("open");
  });

  const TWO_QUESTION_OUTLINE = {
    ...OUTLINE,
    questions: [
      OUTLINE.questions[0],
      { ...OUTLINE.questions[0], id: 6, title: "Question 2", position: 1 },
    ],
    summary: { leaf_total: "10", leaf_count: 2 },
  };

  it("auto-configures multiple choice when option boxes are detected", async () => {
    const calls = stubApi({
      outline: TWO_QUESTION_OUTLINE,
      detectRegions: [
        { rect: [0.1, 0.1, 0.05, 0.05] },
        { rect: [0.3, 0.1, 0.05, 0.05] },
      ],
    });
    renderApp("/courses/c1/exams/7/answer-groups?question=6");

    expect(await screen.findByText(/Detected 2 option boxes/)).toBeInTheDocument();
    const put = calls.find(
      (c) => c.method === "PUT" && c.url.endsWith("/answer-questions/6/config/"),
    );
    expect(put?.body).toMatchObject({
      expected_revision: 0,
      answer_kind: "multiple_choice",
      options: ["A", "B"],
      option_regions: [
        { rect: [0.1, 0.1, 0.05, 0.05] },
        { rect: [0.3, 0.1, 0.05, 0.05] },
      ],
    });
    // The config section now reflects the saved MC configuration and
    // is expanded so the reviewer can verify the detected options.
    const summary = await screen.findByText("Answer configuration");
    await waitFor(() => {
      expect(summary.closest("details")).toHaveTextContent("Multiple choice");
    });
    expect(summary.closest("details")).toHaveAttribute("open");
    expect(summary.closest("details")).not.toHaveTextContent("(defaults)");
  });

  it("uses OCR-detected option identifiers when available", async () => {
    const calls = stubApi({
      outline: TWO_QUESTION_OUTLINE,
      detectRegions: [
        { rect: [0.1, 0.1, 0.05, 0.05] },
        { rect: [0.3, 0.1, 0.05, 0.05] },
      ],
      detectOptions: ["1", "2"],
    });
    renderApp("/courses/c1/exams/7/answer-groups?question=6");

    expect(await screen.findByText(/Detected 2 option boxes/)).toBeInTheDocument();
    const put = calls.find(
      (c) => c.method === "PUT" && c.url.endsWith("/answer-questions/6/config/"),
    );
    expect(put?.body).toMatchObject({ options: ["1", "2"] });
  });

  it("fills option identifiers from the manual detect button", async () => {
    const user = userEvent.setup();
    stubApi({
      outline: TWO_QUESTION_OUTLINE,
      configQ6: MC_CONFIG_Q6,
      detectRegions: [
        { rect: [0.1, 0.1, 0.05, 0.05] },
        { rect: [0.3, 0.1, 0.05, 0.05] },
      ],
      detectOptions: ["1", "2"],
    });
    renderApp("/courses/c1/exams/7/answer-groups?question=6");

    await user.click(await screen.findByText("Answer configuration"));
    await user.click(await screen.findByRole("button", { name: "Auto-detect regions" }));
    expect(screen.getByPlaceholderText("A, B, C, D")).toHaveValue("1, 2");
  });

  it("keeps instructor-edited option identifiers on manual detect", async () => {
    const user = userEvent.setup();
    stubApi({
      outline: TWO_QUESTION_OUTLINE,
      configQ6: MC_CONFIG_Q6,
      detectRegions: [
        { rect: [0.1, 0.1, 0.05, 0.05] },
        { rect: [0.3, 0.1, 0.05, 0.05] },
      ],
      detectOptions: ["1", "2"],
    });
    renderApp("/courses/c1/exams/7/answer-groups?question=6");

    await user.click(await screen.findByText("Answer configuration"));
    const input = screen.getByPlaceholderText("A, B, C, D");
    await user.clear(input);
    await user.type(input, "X, Y");
    await user.click(screen.getByRole("button", { name: "Auto-detect regions" }));
    expect(screen.getByPlaceholderText("A, B, C, D")).toHaveValue("X, Y");
  });

  it("leaves option identifiers untouched when detect finds no labels", async () => {
    const user = userEvent.setup();
    stubApi({
      outline: TWO_QUESTION_OUTLINE,
      configQ6: MC_CONFIG_Q6,
      detectRegions: [
        { rect: [0.1, 0.1, 0.05, 0.05] },
        { rect: [0.3, 0.1, 0.05, 0.05] },
      ],
    });
    renderApp("/courses/c1/exams/7/answer-groups?question=6");

    await user.click(await screen.findByText("Answer configuration"));
    await user.click(await screen.findByRole("button", { name: "Auto-detect regions" }));
    expect(screen.getByPlaceholderText("A, B, C, D")).toHaveValue("A, B");
  });

  it("keeps the default config when detection finds too few option boxes", async () => {
    const calls = stubApi({
      outline: TWO_QUESTION_OUTLINE,
      detectRegions: [{ rect: [0.1, 0.1, 0.05, 0.05] }],
    });
    renderApp("/courses/c1/exams/7/answer-groups?question=6");

    await waitFor(() => {
      expect(
        calls.some((c) => c.url.endsWith("/answer-questions/6/detect-option-regions/")),
      ).toBe(true);
    });
    expect(
      calls.find((c) => c.method === "PUT" && c.url.endsWith("/answer-questions/6/config/")),
    ).toBeUndefined();
    expect(screen.queryByText(/Detected .* option boxes/)).not.toBeInTheDocument();
  });

  it("keeps the default config when detection fails", async () => {
    const calls = stubApi({
      outline: TWO_QUESTION_OUTLINE,
      detectStatus: 400,
    });
    renderApp("/courses/c1/exams/7/answer-groups?question=6");

    await screen.findByText("Answer configuration");
    await waitFor(() => {
      expect(
        calls.some((c) => c.url.endsWith("/answer-questions/6/detect-option-regions/")),
      ).toBe(true);
    });
    expect(
      calls.find((c) => c.method === "PUT" && c.url.endsWith("/answer-questions/6/config/")),
    ).toBeUndefined();
  });

  it("does not run detection for an already-configured question", async () => {
    const calls = stubApi();
    renderApp();

    await screen.findByRole("article", { name: "Group Hand grouped" });
    expect(
      calls.some((c) => c.url.includes("detect-option-regions")),
    ).toBe(false);
  });

  it("creates a manual group from selected ungrouped answers", async () => {
    const calls = stubApi();
    const user = userEvent.setup();
    renderApp();

    await screen.findByRole("article", { name: "Group Hand grouped" });
    // Dee is the only selectable ungrouped answer.
    await user.click(
      screen.getByRole("checkbox", { name: "Select Dee for new group" }),
    );
    await user.click(
      screen.getByRole("button", { name: /Create group from 1 selected/ }),
    );

    await waitFor(() => {
      const post = calls.find(
        (c) =>
          c.method === "POST" &&
          c.url ===
            "/api/v1/courses/c1/assignments/7/answer-group-runs/9/groups/",
      );
      expect(post).toBeDefined();
      expect(post?.body).toMatchObject({
        submission_version_ids: [504],
      });
    });
    expect(await screen.findByText("Manual group created.")).toBeInTheDocument();
  });

  it("merges selected groups with revision checks", async () => {
    const calls = stubApi();
    const user = userEvent.setup();
    renderApp();

    await screen.findByRole("article", { name: "Group Hand grouped" });
    await user.click(
      screen.getByRole("checkbox", { name: "Select group 101 for merge" }),
    );
    await user.click(
      screen.getByRole("checkbox", { name: "Select group Hand grouped for merge" }),
    );
    await user.click(screen.getByRole("button", { name: "Merge selected" }));

    await waitFor(() => {
      const post = calls.find((c) => c.url.endsWith("/groups/merge/"));
      expect(post?.body).toMatchObject({
        group_ids: [101, 102],
        expected_revisions: { "101": 2, "102": 1 },
      });
    });
  });

  it("requires confirmation before deleting a group and moves answers to Other answers", async () => {
    const calls = stubApi();
    const user = userEvent.setup();
    renderApp();

    const card = await screen.findByRole("article", { name: "Group 101" });
    await user.click(within(card).getByRole("button", { name: "Delete group 101" }));
    expect(
      await within(card).findByText(/Delete group\? 2 answers move to Other answers/),
    ).toBeInTheDocument();
    expect(
      calls.find((c) => c.method === "DELETE" && c.url.endsWith("/groups/101/")),
    ).toBeUndefined();

    await user.click(within(card).getByRole("button", { name: "Keep group" }));
    expect(
      calls.find((c) => c.method === "DELETE" && c.url.endsWith("/groups/101/")),
    ).toBeUndefined();

    await user.click(within(card).getByRole("button", { name: "Delete group 101" }));
    await user.click(within(card).getByRole("button", { name: "Confirm delete" }));

    await waitFor(() => {
      const del = calls.find(
        (c) => c.method === "DELETE" && c.url.endsWith("/groups/101/"),
      );
      expect(del).toBeDefined();
      expect(del?.body).toMatchObject({ expected_revision: 2 });
    });
    expect(
      await screen.findByText("Group deleted; its answers moved to Other answers."),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByRole("article", { name: "Group 101" })).not.toBeInTheDocument();
    });

    const otherAnswers = screen.getByRole("region", { name: "Other answers" });
    expect(within(otherAnswers).getByText("Ada")).toBeInTheDocument();
    expect(within(otherAnswers).getByText("Bo")).toBeInTheDocument();
    expect(within(otherAnswers).getAllByText("Ungrouped").length).toBeGreaterThanOrEqual(2);
  });

  it("moves selected group members to another group via the header dropdown", async () => {
    const calls = stubApi();
    const user = userEvent.setup();
    renderApp();

    const card = await screen.findByRole("article", { name: "Group 101" });
    const moveSelect = within(card).getByLabelText(
      "Move selected answers of group 101 to group",
    );
    expect(moveSelect).toBeDisabled();

    await user.click(within(card).getByRole("checkbox", { name: "Select Ada" }));
    expect(moveSelect).toBeEnabled();
    await user.selectOptions(moveSelect, "102");

    await waitFor(() => {
      const post = calls.find(
        (c) => c.method === "POST" && c.url.endsWith("/answers/move/"),
      );
      expect(post?.body).toMatchObject({
        submission_version_ids: [501],
        target_group_id: 102,
        expected_revisions: { "101": 2, "102": 1 },
      });
    });
  });

  it("moves selected ungrouped answers into a group", async () => {
    const calls = stubApi();
    const user = userEvent.setup();
    renderApp();

    const other = await screen.findByRole("region", { name: "Other answers" });
    const moveSelect = within(other).getByLabelText("Move selected answers to group");
    expect(moveSelect).toBeDisabled();

    await user.click(
      within(other).getByRole("checkbox", { name: "Select Dee for new group" }),
    );
    expect(moveSelect).toBeEnabled();
    await user.selectOptions(moveSelect, "101");

    await waitFor(() => {
      const post = calls.find(
        (c) => c.method === "POST" && c.url.endsWith("/answers/move/"),
      );
      expect(post?.body).toMatchObject({
        submission_version_ids: [504],
        target_group_id: 101,
        expected_revisions: { "101": 2 },
      });
    });
  });

  it("bulk-moves selected non-comparable answers into a group", async () => {
    const calls = stubApi();
    const user = userEvent.setup();
    renderApp();

    const other = await screen.findByRole("region", { name: "Other answers" });
    const moveSelect = within(other).getByLabelText(
      "Move selected non-comparable answers to group",
    );
    expect(moveSelect).toBeDisabled();

    await user.click(
      within(other).getByRole("checkbox", { name: "Select Eli for bulk move" }),
    );
    await user.click(
      within(other).getByRole("checkbox", { name: "Select Fay for bulk move" }),
    );
    expect(moveSelect).toBeEnabled();
    // The non-comparable selection is separate from the create-group one.
    expect(
      within(other).getByRole("button", { name: "Create group from 0 selected" }),
    ).toBeInTheDocument();
    await user.selectOptions(moveSelect, "101");

    await waitFor(() => {
      const post = calls.find(
        (c) => c.method === "POST" && c.url.endsWith("/answers/move/"),
      );
      expect(post).toBeDefined();
      expect(post?.body).toMatchObject({
        target_group_id: 101,
        expected_revisions: { "101": 2 },
      });
      const vids = (post?.body as { submission_version_ids: number[] })
        .submission_version_ids;
      expect(vids.sort()).toEqual([505, 506]);
    });
    expect(await screen.findByText("Answers moved.")).toBeInTheDocument();
  });

  it("creates a manual group from selected non-comparable answers", async () => {
    const calls = stubApi();
    const user = userEvent.setup();
    renderApp();

    const other = await screen.findByRole("region", { name: "Other answers" });
    const createButton = within(other).getByRole("button", {
      name: "Create group from 0 selected non-comparable answers",
    });
    expect(createButton).toBeDisabled();

    await user.click(
      within(other).getByRole("checkbox", { name: "Select Eli for bulk move" }),
    );
    await user.click(
      within(other).getByRole("checkbox", { name: "Select Fay for bulk move" }),
    );
    await user.type(
      within(other).getByLabelText("New group label for selected answers"),
      "Unreadable pair",
    );
    await user.click(
      within(other).getByRole("button", {
        name: "Create group from 2 selected non-comparable answers",
      }),
    );

    await waitFor(() => {
      const post = calls.find(
        (c) =>
          c.method === "POST" &&
          c.url ===
            "/api/v1/courses/c1/assignments/7/answer-group-runs/9/groups/",
      );
      expect(post).toBeDefined();
      expect(post?.body).toMatchObject({ label: "Unreadable pair" });
      const vids = (post?.body as { submission_version_ids: number[] })
        .submission_version_ids;
      expect(vids.sort()).toEqual([505, 506]);
    });
    expect(await screen.findByText("Manual group created.")).toBeInTheDocument();
  });

  it("moves a member to another group via the move endpoint", async () => {
    const calls = stubApi();
    const user = userEvent.setup();
    renderApp();

    await screen.findByRole("article", { name: "Group Hand grouped" });
    // First member MoveSelect inside group 101 (Ada).
    const selects = screen.getAllByLabelText("Move answer 501 to group");
    await user.selectOptions(selects[0], "102");

    await waitFor(() => {
      const post = calls.find((c) => c.url.endsWith("/answers/move/"));
      expect(post?.body).toMatchObject({
        submission_version_id: 501,
        target_group_id: 102,
        expected_revisions: { "101": 2, "102": 1 },
      });
    });
  });

  it("shows a conflict banner on 409 and preserves the label draft", async () => {
    stubApi({ patchStatus: 409 });
    const user = userEvent.setup();
    renderApp();

    await screen.findByRole("article", { name: "Group Hand grouped" });
    const card = screen.getByRole("article", { name: "Group Hand grouped" });
    const labelInput = within(card).getByLabelText("Label for group Hand grouped");
    await user.clear(labelInput);
    await user.type(labelInput, "My edited label");
    await user.click(within(card).getByRole("button", { name: "Save label" }));

    expect(
      await screen.findByText(/changed since this page loaded/),
    ).toBeInTheDocument();
    // Local input preserved for explicit resolution.
    expect(labelInput).toHaveValue("My edited label");
  });

  it("keeps the loose-answer selection when create conflicts (409)", async () => {
    stubApi({ createStatus: 409 });
    const user = userEvent.setup();
    renderApp();

    await screen.findByRole("article", { name: "Group Hand grouped" });
    const checkbox = screen.getByRole("checkbox", {
      name: "Select Dee for new group",
    });
    await user.click(checkbox);
    await user.click(
      screen.getByRole("button", { name: /Create group from 1 selected/ }),
    );

    expect(
      await screen.findByText(/changed since this page loaded/),
    ).toBeInTheDocument();
    // Contract §7: local input survives the conflict for re-apply.
    expect(checkbox).toBeChecked();
    expect(
      screen.getByRole("button", { name: /Create group from 1 selected/ }),
    ).toBeInTheDocument();
  });

  it("toggles enhanced-ink crop URLs from the toolbar button", async () => {
    stubApi();
    const user = userEvent.setup();
    renderApp();

    await screen.findByRole("article", { name: "Group Hand grouped" });
    const toggle = screen.getByRole("switch", { name: "Ink: original" });
    const cropSrc = () =>
      document.querySelector("img[alt^='Answer crop']")?.getAttribute("src") ?? "";
    expect(cropSrc()).not.toContain("ink=enhance");

    await user.click(toggle);
    expect(
      screen.getByRole("switch", { name: "Ink: enhanced" }),
    ).toBeInTheDocument();
    expect(cropSrc()).toContain("ink=enhance");

    await user.click(screen.getByRole("switch", { name: "Ink: enhanced" }));
    expect(cropSrc()).not.toContain("ink=enhance");
  });

  it("shows run progress and cancel control for TAs on active runs", async () => {
    stubApi({ course: COURSE_TA, runStatus: "running" });
    renderApp();

    expect(await screen.findByText(/Analysis in progress/)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Cancel run" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Retry as new run" }),
    ).not.toBeInTheDocument();
    // TAs still edit groups.
    expect(
      screen.getByRole("button", { name: "Run analysis" }),
    ).toBeInTheDocument();
  });

  it("shows retry control for TAs on failed runs", async () => {
    stubApi({ course: COURSE_TA, runStatus: "failed" });
    renderApp();

    expect(
      await screen.findByRole("button", { name: "Retry as new run" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Cancel run" }),
    ).not.toBeInTheDocument();
  });

  it("shows cancel/retry for instructors on active runs", async () => {
    stubApi({ runStatus: "running" });
    renderApp();

    expect(
      await screen.findByRole("button", { name: "Cancel run" }),
    ).toBeInTheDocument();
    const runPanel = screen.getByRole("region", { name: "Analysis run" });
    expect(runPanel).toHaveTextContent("Requested by Ivy Instructor on");
    expect(runPanel).not.toHaveTextContent("Finished on");
    expect(runPanel).not.toHaveTextContent("Time taken");
  });

  it("shows the stale-run notice with its reason", async () => {
    stubApi({ stale: true });
    renderApp();

    const notice = await screen.findByText(/Stale run/);
    expect(notice).toHaveTextContent(/template revision/);
    expect(notice).toHaveTextContent(/run a new analysis for current data/);
    // Stale results stay visible — groups and evidence still render.
    expect(
      await screen.findByRole("article", { name: "Group Hand grouped" }),
    ).toBeInTheDocument();
  });

  it("opens the packet PDF on the answer's page with its region framed", async () => {
    const zoomed = {
      ...ANSWERS,
      results: ANSWERS.results.map((a) =>
        a.submission_version_id === 501
          ? {
              ...a,
              packet_id: 55,
              page: 1,
              region: { kind: "question", page: 1, rect: [0.1, 0.2, 0.3, 0.4] },
            }
          : a.submission_version_id === 502
            ? {
                ...a,
                // Pinned location but an out-of-bounds rect → no zoom.
                packet_id: 55,
                page: 0,
                region: { kind: "question", page: 0, rect: [0.9, 0.9, 0.5, 0.5] },
              }
            : a,
      ),
    };
    stubApi({ answers: zoomed });
    const user = userEvent.setup();
    renderApp();

    await screen.findByRole("article", { name: "Group Hand grouped" });
    // Crops without a usable pinned page/region stay plain images.
    expect(
      screen.queryByRole("button", { name: "View full submission PDF for Bo" }),
    ).not.toBeInTheDocument();
    // The plain crop's alternative exposes the packet page (A11Y-15);
    // handwritten content itself has no faithful transcription, stated in
    // the grouping interface.
    expect(
      screen.getByRole("img", { name: "Answer crop for Bo on page 1 of the submission" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/no\s+faithful text transcription/)).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: "View full submission PDF for Ada" }),
    );

    const dialog = await screen.findByRole("dialog", {
      name: "PDF viewer — Submission — Ada",
    });
    // Packet page index 1 → viewer page 2, region outlined, rotate disabled.
    expect(await within(dialog).findByText("page 2")).toBeInTheDocument();
    expect(within(dialog).getByTestId("pdf-highlight")).toHaveStyle({
      left: "10%",
      top: "20%",
      width: "30%",
      height: "40%",
    });
    expect(
      within(dialog).getByRole("button", { name: "Rotate 90 degrees" }),
    ).toBeDisabled();
    expect(
      within(dialog).getByRole("button", { name: "Zoom in" }),
    ).toBeEnabled();
  });

  it("keeps crops non-zoomable on stale runs", async () => {
    const zoomed = {
      ...ANSWERS,
      results: ANSWERS.results.map((a) =>
        a.submission_version_id === 501
          ? {
              ...a,
              packet_id: 55,
              page: 1,
              region: { kind: "question", page: 1, rect: [0.1, 0.2, 0.3, 0.4] },
            }
          : a,
      ),
    };
    stubApi({ answers: zoomed, stale: true });
    renderApp();

    await screen.findByRole("article", { name: "Group Hand grouped" });
    // A stale run's pinned page/region may no longer match the packet
    // layout, so the crop stays a plain image.
    expect(
      screen.queryByRole("button", { name: "View full submission PDF for Ada" }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("img", { name: /^Answer crop for Ada/ }),
    ).toBeInTheDocument();
  });

  it("is operable by keyboard: tab reaches controls and Enter/Space activate", async () => {
    const calls = stubApi();
    const user = userEvent.setup();
    renderApp();

    await screen.findByRole("article", { name: "Group Hand grouped" });

    // Tab forward to the first group's Finalize button (group 101 is
    // the only unfinalized group, so the name is unique) and activate
    // it with Enter.
    const finalize = screen.getByRole("button", { name: "Finalize" });
    for (let i = 0; i < 80 && document.activeElement !== finalize; i += 1) {
      await user.tab();
    }
    expect(finalize).toHaveFocus();
    await user.keyboard("{Enter}");

    await waitFor(() => {
      const patch = calls.find(
        (c) =>
          c.method === "PATCH" &&
          c.url.endsWith("/answer-group-runs/9/groups/101/"),
      );
      expect(patch).toBeDefined();
      expect(patch?.body).toMatchObject({ finalized: true, expected_revision: 2 });
    });
    expect(await screen.findByText("Group finalized.")).toBeInTheDocument();

    // Continue tabbing to the second group's merge checkbox and toggle
    // it with Space.
    const mergeBox = screen.getByRole("checkbox", {
      name: "Select group Hand grouped for merge",
    });
    for (let i = 0; i < 80 && document.activeElement !== mergeBox; i += 1) {
      await user.tab();
    }
    expect(mergeBox).toHaveFocus();
    await user.keyboard(" ");
    expect(mergeBox).toBeChecked();
  });

  it("shift+click selects and deselects a member range within a group", async () => {
    stubApi({
      groups: {
        results: [
          {
            id: 201,
            origin: "manual",
            machine_key: "",
            label: "Range",
            position: 0,
            finalized: false,
            revision: 1,
            members: [601, 602, 603, 604, 605, 606].map((v, i) =>
              member(300 + i, v, `S${i + 1}`),
            ),
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          },
        ],
      },
    });
    renderApp();

    const card = await screen.findByRole("article", { name: "Group Range" });
    expect(
      within(card).getByText(
        "Select answers below to split or move them. Shift+click selects a range.",
      ),
    ).toBeInTheDocument();
    const box = (n: number) =>
      within(card).getByRole("checkbox", {
        name: `Select S${n}`,
      });

    // Click S1, shift+click S6 → the whole 1-6 range is selected.
    await userEvent.setup().click(box(1));
    fireEvent.click(box(6), { shiftKey: true });
    for (let i = 1; i <= 6; i += 1) expect(box(i)).toBeChecked();

    // Click S5 (deselects it, anchors there), shift+click S3 → the
    // 3-5 range is deselected, leaving 1, 2, and 6.
    const user = userEvent.setup();
    await user.click(box(5));
    fireEvent.click(box(3), { shiftKey: true });
    expect(box(1)).toBeChecked();
    expect(box(2)).toBeChecked();
    expect(box(3)).not.toBeChecked();
    expect(box(4)).not.toBeChecked();
    expect(box(5)).not.toBeChecked();
    expect(box(6)).toBeChecked();
    expect(
      within(card).getByRole("button", { name: /Split 3 selected/ }),
    ).toBeInTheDocument();
  });

  it("shift+click selects a range of ungrouped answers for a new group", async () => {
    stubApi({
      answers: {
        results: [504, 505, 506, 507].map((v, i) =>
          recognition(i + 10, v, `U${i + 1}`, "ungrouped"),
        ),
      },
    });
    renderApp();

    await screen.findByRole("article", { name: "Group Hand grouped" });
    const user = userEvent.setup();
    await user.click(
      screen.getByRole("checkbox", { name: "Select U1 for new group" }),
    );
    fireEvent.click(screen.getByRole("checkbox", { name: "Select U4 for new group" }), {
      shiftKey: true,
    });
    expect(
      screen.getByRole("button", { name: /Create group from 4 selected/ }),
    ).toBeInTheDocument();

    // Deselect the middle: click U3, shift+click U2.
    await user.click(
      screen.getByRole("checkbox", { name: "Select U3 for new group" }),
    );
    fireEvent.click(screen.getByRole("checkbox", { name: "Select U2 for new group" }), {
      shiftKey: true,
    });
    expect(
      screen.getByRole("checkbox", { name: "Select U1 for new group" }),
    ).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Select U2 for new group" }),
    ).not.toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Select U3 for new group" }),
    ).not.toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Select U4 for new group" }),
    ).toBeChecked();
    expect(
      screen.getByRole("button", { name: /Create group from 2 selected/ }),
    ).toBeInTheDocument();
  });

  it("warns before grading while groups are unfinalized; cancel stays put", async () => {
    const calls = stubApi();
    const user = userEvent.setup();
    renderApp();

    await screen.findByRole("article", { name: "Group Hand grouped" });
    await user.click(
      screen.getByRole("button", { name: "Grade this question →" }),
    );

    const dialog = await screen.findByRole("dialog", {
      name: "Some groups are not finalized",
    });
    expect(
      within(dialog).getByText(/1 group is still unfinalized/),
    ).toBeInTheDocument();
    expect(
      calls.find((c) => c.url.includes("grading/next-ungraded/")),
    ).toBeUndefined();

    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(
      calls.find((c) => c.url.includes("grading/next-ungraded/")),
    ).toBeUndefined();
  });

  it("grade warning dialog moves focus inside, traps Tab, closes on Escape, and restores focus", async () => {
    const calls = stubApi();
    const user = userEvent.setup();
    renderApp();

    await screen.findByRole("article", { name: "Group Hand grouped" });
    const opener = screen.getByRole("button", { name: "Grade this question →" });
    await user.click(opener);

    const dialog = await screen.findByRole("dialog", {
      name: "Some groups are not finalized",
    });
    // Focus starts inside the dialog on the first action (Cancel).
    expect(document.activeElement).toBe(
      within(dialog).getByRole("button", { name: "Cancel" }),
    );

    // Tab from the last focusable element wraps back to the first.
    within(dialog).getByRole("button", { name: "Grade anyway" }).focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toBe(
      within(dialog).getByRole("button", { name: "Cancel" }),
    );

    // Escape cancels (no grading navigation) and focus returns to the opener.
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(opener);
    expect(
      calls.find((c) => c.url.includes("grading/next-ungraded/")),
    ).toBeUndefined();
  });

  it("grade anyway opens the next ungraded submission for the question", async () => {
    const calls = stubApi();
    const user = userEvent.setup();
    const { router } = renderApp();

    await screen.findByRole("article", { name: "Group Hand grouped" });
    await user.click(
      screen.getByRole("button", { name: "Grade this question →" }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Some groups are not finalized",
    });
    await user.click(within(dialog).getByRole("button", { name: "Grade anyway" }));

    await waitFor(() => {
      const call = calls.find((c) =>
        c.url.startsWith(
          "/api/v1/courses/c1/assignments/7/grading/next-ungraded/",
        ),
      );
      expect(call).toBeDefined();
      expect(call?.url).toContain("question_id=5");
    });
    await waitFor(() => {
      expect(router.state.location.pathname).toBe(
        "/courses/c1/exams/7/grading/501",
      );
      expect(router.state.location.search).toBe("?question=5");
    });
  });

  it("goes straight to grading when every group is finalized", async () => {
    const calls = stubApi({
      groups: {
        results: [
          { ...GROUPS.results[1], finalized: true },
        ],
      },
    });
    const user = userEvent.setup();
    const { router } = renderApp();

    await screen.findByRole("article", { name: "Group Hand grouped" });
    await user.click(
      screen.getByRole("button", { name: "Grade this question →" }),
    );

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await waitFor(() => {
      expect(router.state.location.pathname).toBe(
        "/courses/c1/exams/7/grading/501",
      );
    });
    expect(
      calls.find((c) => c.url.includes("grading/next-ungraded/")),
    ).toBeDefined();
  });

  it("explains when remaining ungraded work is claimed by other graders", async () => {
    stubApi({
      nextUngraded: { exhausted: true, total: 4, claimed_ungraded_count: 2 },
    });
    const user = userEvent.setup();
    renderApp();

    await screen.findByRole("article", { name: "Group Hand grouped" });
    await user.click(
      screen.getByRole("button", { name: "Grade this question →" }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Some groups are not finalized",
    });
    await user.click(within(dialog).getByRole("button", { name: "Grade anyway" }));

    expect(
      await screen.findByText(
        "No unclaimed ungraded work remains for this question. 2 ungraded cells are currently claimed by other graders.",
      ),
    ).toBeInTheDocument();
  });

  it("announces when every submission is already graded", async () => {
    stubApi({ nextUngraded: { exhausted: true, total: 4 } });
    const user = userEvent.setup();
    renderApp();

    await screen.findByRole("article", { name: "Group Hand grouped" });
    await user.click(
      screen.getByRole("button", { name: "Grade this question →" }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Some groups are not finalized",
    });
    await user.click(within(dialog).getByRole("button", { name: "Grade anyway" }));

    expect(
      await screen.findByText("All submissions are graded for this question."),
    ).toBeInTheDocument();
  });
});
