import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, createRoutesFromElements, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { appRoutes } from "../App";

// react-pdf/pdf.js cannot run in jsdom; mock Document/Page with simple
// elements that still exercise our props and callbacks.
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
        onLoadSuccess?.({ numPages: 3 });
      }, [onLoadSuccess]);
      return <div data-testid="pdf-document">{children}</div>;
    },
    Page: ({
      pageNumber,
      scale,
      rotate,
      onRenderSuccess,
    }: {
      pageNumber: number;
      scale: number;
      rotate: number;
      onRenderSuccess?: (size: { width: number; height: number }) => void;
    }) => {
      React.useEffect(() => {
        // pdf.js reports intrinsic unscaled page dimensions.
        onRenderSuccess?.({ width: 612, height: 792 });
      }, [onRenderSuccess]);
      return (
        <div
          data-testid="pdf-page"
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
    { question_id: 2, status: "draft" },
    { question_id: 3, status: "graded" },
  ],
};

const RESULT = {
  id: 77,
  submission_version_id: 11,
  question_id: 2,
  status: "draft",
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

const OUTLINE = {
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
    result?: unknown;
    results?: { question_id: number; status: string | null }[];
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
    if (url === `${base}/grading/versions/11/workspace/`) {
      return Promise.resolve(
        jsonResponse({ ...WORKSPACE, results: opts.results ?? WORKSPACE.results }),
      );
    }
    if (url.startsWith(`${base}/grading/versions/11/view/`)) {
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
      return Promise.resolve(jsonResponse({ rotation: opts.rotation ?? 0 }));
    }
    if (url.startsWith(`${base}/grading/files/102/rotation/`)) {
      return Promise.resolve(jsonResponse({ rotation: 0 }));
    }
    if (url === `${base}/outline/`) {
      return Promise.resolve(jsonResponse(OUTLINE));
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
    if (url.startsWith(`${base}/grading/versions/11/results/`)) {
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
    return Promise.resolve(
      jsonResponse({ detail: "not found", code: "not_found", request_id: "t" }, 404),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls };
}

function renderApp(path = "/courses/c1/assignments/7/grading/11") {
  const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
    initialEntries: [path],
  });
  return render(<RouterProvider router={router} />);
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
    expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "1");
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
    expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-scale", "1.25");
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
      zoom: "1.00",
    });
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
    renderApp("/courses/c1/assignments/7/grading/11?question=3");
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
    expect(group).toHaveTextContent("Question 1: Draft");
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

  it("refreshes the status strip after Mark graded", async () => {
    stubApi();
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    const group = screen.getByRole("group", { name: /per-question grading status/i });
    expect(group).toHaveTextContent("Question 1: Draft");

    await user.click(await screen.findByRole("button", { name: "Mark graded" }));
    await waitFor(() => expect(group).toHaveTextContent("Question 1: Graded"));
  });

  it("refreshes the status strip after Reopen", async () => {
    stubApi({
      result: { ...RESULT, status: "graded" },
      results: [
        { question_id: 2, status: "graded" },
        { question_id: 3, status: "graded" },
      ],
    });
    const user = userEvent.setup();
    renderApp();
    await screen.findByText(/Stu Dent/);
    const group = screen.getByRole("group", { name: /per-question grading status/i });
    expect(group).toHaveTextContent("Question 1: Graded");

    await user.click(await screen.findByRole("button", { name: "Reopen" }));
    await waitFor(() => expect(group).toHaveTextContent("Question 1: Draft"));
    expect(group).not.toHaveTextContent("Question 1: Graded");
  });
});
