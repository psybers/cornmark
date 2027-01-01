import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  createMemoryRouter,
  createRoutesFromElements,
  RouterProvider,
} from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { appRoutes } from "../App";

// react-pdf/pdf.js cannot run in jsdom; mock Document/Page so the
// viewer dialog renders deterministically. getDocument is controlled
// separately for upload preflight page-count tests.
const { getDocumentMock } = vi.hoisted(() => ({
  getDocumentMock: vi.fn(),
}));
vi.mock("react-pdf", async () => {
  const React = await import("react");
  return {
    pdfjs: {
      GlobalWorkerOptions: { workerSrc: "" },
      getDocument: getDocumentMock,
    },
    Document: ({
      children,
      onLoadSuccess,
    }: {
      children: React.ReactNode;
      onLoadSuccess?: (doc: { numPages: number }) => void;
    }) => {
      React.useEffect(() => {
        onLoadSuccess?.({ numPages: 2 });
      }, [onLoadSuccess]);
      return <div data-testid="pdf-document">{children}</div>;
    },
    Page: ({ pageNumber }: { pageNumber: number }) => (
      <div data-testid="pdf-page">page {pageNumber}</div>
    ),
  };
});

beforeEach(() => {
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    value: vi.fn(() => "blob:scan-preflight"),
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    value: vi.fn(() => undefined),
  });
  getDocumentMock.mockReset();
  getDocumentMock.mockReturnValue({
    promise: Promise.resolve({ numPages: 2 }),
    destroy: vi.fn(() => Promise.resolve()),
  });
});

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
  has_lms: false,
  last_sync_at: null,
  last_sync_error: "",
  last_roster_sync_at: null,
  sync_stale: false,
};

const BATCH = {
  id: 1,
  packet_count: 1,
  job_id: null,
  version: 1,
  version_label: "A",
  version_hold: false,
  page_correction_hold: false,
  version_detection: {},
  original_filename: "scan-week3.pdf",
  page_count: 4,
  ignored_page_count: 0,
  status: "completed",
  error: "",
  created_at: "2026-01-01T00:00:00Z",
};

const DETAIL = {
  ...BATCH,
  packet_size: 2,
  ignored_pages: [],
  packets: [
    {
      id: 11,
      packet_index: 0,
      page_map: [0, 1],
      page_map_history: [],
      page_order_version: 1,
      status: "candidate",
      student_name: null,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    },
  ],
  page_order: [0, 1, 2, 3],
  page_order_history: [],
  page_order_version: 1,
};

function stubApi({
  courseRole = "instructor",
  detail,
}: { courseRole?: string; detail?: Record<string, unknown> } = {}) {
  const layoutBodies: Record<string, unknown>[] = [];
  let detailResponse: Record<string, unknown> = detail ?? DETAIL;
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "token" }));
      }
      if (url === "/api/v1/auth/me/") {
        return Promise.resolve(
          jsonResponse(
            { detail: "unauthenticated", code: "unauthenticated", request_id: "t" },
            401,
          ),
        );
      }
      if (url === "/api/v1/courses/c1/") {
        return Promise.resolve(jsonResponse({ ...COURSE, role: courseRole }));
      }
      if (url === "/api/v1/courses/c1/assignments/7/") {
        return Promise.resolve(jsonResponse({ id: "7" }));
      }
      if (url === "/api/v1/courses/c1/assignments/7/exam-batches/1/page-order/") {
        const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        layoutBodies.push(body);
        const ignoredPages = (body.ignored_pages as number[] | undefined) ?? [];
        detailResponse = {
          ...detailResponse,
          page_order: (body.page_order as number[] | undefined) ?? detailResponse.page_order,
          ignored_pages: ignoredPages,
          ignored_page_count: ignoredPages.length,
          page_order_version: (detailResponse.page_order_version as number) + 1,
        };
        return Promise.resolve(jsonResponse(detailResponse));
      }
      if (url === "/api/v1/courses/c1/assignments/7/exam-batches/1/") {
        return Promise.resolve(jsonResponse(detailResponse));
      }
      if (url === "/api/v1/courses/c1/assignments/7/exam-batches/") {
        return Promise.resolve(
          jsonResponse({ results: [BATCH], max_file_bytes: 50 * 1024 * 1024, max_file_pages: 200 }),
        );
      }
      return Promise.resolve(
        jsonResponse(
          { detail: "not found", code: "not_found", request_id: "t" },
          404,
        ),
      );
    }),
  );
  return layoutBodies;
}

const BATCHES_URL = "/api/v1/courses/c1/assignments/7/exam-batches/";
const TEMPLATE_VERSIONS = [
  { id: 1, label: "A", current_revision: { page_count: 2 } },
  { id: 2, label: "B", current_revision: { page_count: 2 } },
];

function detailFor(batch: Record<string, unknown>) {
  return {
    ...batch,
    packet_size: 2,
    ignored_pages: [],
    packets: [],
    page_order: [0, 1, 2, 3],
    page_order_history: [],
    page_order_version: 1,
  };
}

function stubUploadApi({
  postBatch,
  detail,
  onPost,
  onPut,
  limits = { max_file_bytes: 50 * 1024 * 1024, max_file_pages: 200 },
}: {
  postBatch: unknown;
  detail: () => unknown;
  onPost?: () => Promise<Response>;
  onPut?: (body: Record<string, unknown>) => unknown;
  limits?: { max_file_bytes: number; max_file_pages: number };
}) {
  const calls: { url: string; method: string; body: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      calls.push({ url, method, body: init?.body });
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "token" }));
      }
      if (url === "/api/v1/auth/me/") {
        return Promise.resolve(
          jsonResponse(
            { detail: "unauthenticated", code: "unauthenticated", request_id: "t" },
            401,
          ),
        );
      }
      if (url === "/api/v1/courses/c1/") {
        return Promise.resolve(jsonResponse(COURSE));
      }
      if (url === "/api/v1/courses/c1/assignments/7/") {
        return Promise.resolve(jsonResponse({ id: "7" }));
      }
      if (url === "/api/v1/courses/c1/assignments/7/exam-template/versions/") {
        return Promise.resolve(jsonResponse(TEMPLATE_VERSIONS));
      }
      if (url === BATCHES_URL && method === "GET") {
        return Promise.resolve(
            jsonResponse({ results: [], ...limits }),
          );
      }
      if (url === BATCHES_URL && method === "POST") {
        return onPost?.() ?? Promise.resolve(jsonResponse(postBatch, 201));
      }
      if (url === `${BATCHES_URL}1/` && method === "GET") {
        return Promise.resolve(jsonResponse(detail()));
      }
      if (url === `${BATCHES_URL}1/version/` && method === "PUT") {
        const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        return Promise.resolve(jsonResponse(onPut?.(body) ?? {}));
      }
      return Promise.resolve(
        jsonResponse(
          { detail: "not found", code: "not_found", request_id: "t" },
          404,
        ),
      );
    }),
  );
  return calls;
}

function renderApp(initialEntry = "/courses/c1/exams/7/scan-batches") {
  const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
    initialEntries: [initialEntry],
  });
  return render(<RouterProvider router={router} />);
}

describe("ScanBatchesPage batch deep links", () => {
  it("opens the requested batch detail from the shareable batch query parameter", async () => {
    stubApi();
    renderApp("/courses/c1/exams/7/scan-batches?batch=1");

    const heading = await screen.findByRole("heading", { name: /Batch 1 — scan-week3.pdf/ });
    expect(heading).toBeInTheDocument();
    expect(heading).toHaveFocus();
  });

  it("retries a failed detail load when the same deep-linked batch is clicked", async () => {
    let detailAttempts = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/v1/auth/me/") {
          return Promise.resolve(
            jsonResponse(
              { detail: "unauthenticated", code: "unauthenticated", request_id: "t" },
              401,
            ),
          );
        }
        if (url === "/api/v1/courses/c1/") return Promise.resolve(jsonResponse(COURSE));
        if (url === "/api/v1/courses/c1/assignments/7/") {
          return Promise.resolve(jsonResponse({ id: "7" }));
        }
        if (url === "/api/v1/courses/c1/assignments/7/exam-batches/1/") {
          detailAttempts += 1;
          if (detailAttempts === 1) {
            return Promise.resolve(
              jsonResponse({ detail: "temporary failure", code: "error", request_id: "t" }, 500),
            );
          }
          return Promise.resolve(jsonResponse(DETAIL));
        }
        if (url === "/api/v1/courses/c1/assignments/7/exam-batches/") {
          return Promise.resolve(
            jsonResponse({ results: [BATCH], max_file_bytes: 1000, max_file_pages: 100 }),
          );
        }
        return Promise.resolve(
          jsonResponse({ detail: "not found", code: "not_found", request_id: "t" }, 404),
        );
      }),
    );
    const user = userEvent.setup();
    renderApp("/courses/c1/exams/7/scan-batches?batch=1");

    expect(await screen.findByText("temporary failure")).toBeInTheDocument();
    await user.click(screen.getByText("scan-week3.pdf"));

    expect(
      await screen.findByRole("heading", { name: /Batch 1 — scan-week3.pdf/ }),
    ).toBeInTheDocument();
    expect(detailAttempts).toBe(2);
  });

  it("polling follows the URL-requested batch rather than the previously loaded detail", async () => {
    const processingBatch = {
      ...BATCH,
      id: 1,
      original_filename: "scan-a.pdf",
      status: "processing",
    };
    const otherBatch = {
      ...BATCH,
      id: 2,
      original_filename: "scan-b.pdf",
      status: "completed",
    };
    let resolveFirstBatchTwo!: (response: Response) => void;
    const firstBatchTwo = new Promise<Response>((resolve) => {
      resolveFirstBatchTwo = resolve;
    });
    let batchTwoRequests = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/v1/auth/me/") {
          return Promise.resolve(
            jsonResponse(
              { detail: "unauthenticated", code: "unauthenticated", request_id: "t" },
              401,
            ),
          );
        }
        if (url === "/api/v1/courses/c1/") return Promise.resolve(jsonResponse(COURSE));
        if (url === "/api/v1/courses/c1/assignments/7/") {
          return Promise.resolve(jsonResponse({ id: "7" }));
        }
        if (url === "/api/v1/courses/c1/assignments/7/exam-batches/1/") {
          return Promise.resolve(jsonResponse(detailFor(processingBatch)));
        }
        if (url === "/api/v1/courses/c1/assignments/7/exam-batches/2/") {
          batchTwoRequests += 1;
          const body = jsonResponse(detailFor(otherBatch));
          return batchTwoRequests === 1 ? firstBatchTwo : Promise.resolve(body);
        }
        if (url === "/api/v1/courses/c1/assignments/7/exam-batches/") {
          return Promise.resolve(
            jsonResponse({
              results: [processingBatch, otherBatch],
              max_file_bytes: 1000,
              max_file_pages: 100,
            }),
          );
        }
        return Promise.resolve(
          jsonResponse({ detail: "not found", code: "not_found", request_id: "t" }, 404),
        );
      }),
    );
    const user = userEvent.setup();
    renderApp();

    await user.click(await screen.findByText("scan-a.pdf"));
    expect(await screen.findByRole("heading", { name: /Batch 1 — scan-a.pdf/ })).toBeInTheDocument();

    await user.click(screen.getByText("scan-b.pdf"));
    // Let the two-second processing poll fire while the first batch-2
    // request is still unresolved. The poll must refresh requested batch 2,
    // not stale detail batch 1.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 2100));
    });
    await act(async () => {
      resolveFirstBatchTwo(jsonResponse(detailFor(otherBatch)));
    });

    expect(await screen.findByRole("heading", { name: /Batch 2 — scan-b.pdf/ })).toBeInTheDocument();
    expect(batchTwoRequests).toBeGreaterThanOrEqual(2);
  }, 7000);
});

describe("ScanBatchesPage PDF viewer", () => {
  it("opens the full-window viewer at the clicked packet page", async () => {
    stubApi();
    const user = userEvent.setup();
    renderApp();

    expect(
      await screen.findByRole("link", { name: /Help: uploading scan batches/ }),
    ).toHaveAttribute("href", "/help/scan-batches-matching#uploading-scans");
    await user.click(await screen.findByText("scan-week3.pdf"));
    await user.click(await screen.findByRole("button", { name: /Packet 1/ }));

    // Second thumbnail opens the viewer at packet page 2.
    await user.click(
      await screen.findByRole("button", {
        name: "View Packet 1 page 2 (source page 2) in PDF viewer",
      }),
    );

    expect(
      await screen.findByRole("dialog", { name: "PDF viewer — Packet 1" }),
    ).toBeInTheDocument();
    expect(await screen.findByText("page 2")).toBeInTheDocument();
    expect(screen.getByText("2 / 2")).toBeInTheDocument();
  });

  it("closes the viewer with Escape", async () => {
    stubApi();
    const user = userEvent.setup();
    renderApp();

    await user.click(await screen.findByText("scan-week3.pdf"));
    await user.click(await screen.findByRole("button", { name: /Packet 1/ }));
    await user.click(
      await screen.findByRole("button", {
        name: "View Packet 1 page 1 (source page 1) in PDF viewer",
      }),
    );
    await screen.findByRole("dialog");

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

describe("ScanBatchesPage batch PDF correction", () => {
  it("stages a multi-page move and ignored pages, then saves the complete layout once", async () => {
    const layoutBodies = stubApi();
    const user = userEvent.setup();
    renderApp();

    await user.click(await screen.findByText("scan-week3.pdf"));
    await user.click(await screen.findByRole("button", { name: /Batch PDF correction/ }));

    await user.type(screen.getByLabelText("Selection range start position"), "3");
    await user.type(screen.getByLabelText("Selection range end position"), "4");
    await user.click(screen.getByRole("button", { name: "Select range" }));
    expect(screen.getByText("2 selected")).toBeInTheDocument();

    await user.type(screen.getByLabelText("Target position for selected pages"), "1");
    await user.click(screen.getByRole("button", { name: "Move selected as a block" }));
    expect(screen.getByText(/Staged 2 pages at position 1/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save layout and re-split batch" })).toBeEnabled();

    // After the move, positions 3-4 are source pages 1-2; ignore them as a block.
    await user.click(screen.getByRole("button", { name: "Clear included selection" }));
    await user.click(screen.getByRole("button", { name: "Select range" }));
    await user.click(screen.getByRole("button", { name: "Ignore selected pages" }));
    expect(screen.getByText(/Staged 2 pages as ignored/)).toBeInTheDocument();
    expect(screen.getByText("Unsaved batch layout changes.")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Save layout and re-split batch" }));

    await waitFor(() => expect(layoutBodies).toHaveLength(1));
    expect(layoutBodies[0]).toEqual({
      page_order: [2, 3, 0, 1],
      ignored_pages: [0, 1],
      expected_page_order_version: 1,
    });

    // Saving collapses the editor but must not remount it: focus moves to
    // the persistent disclosure control and the saved confirmation remains
    // in the live region after the refreshed detail (with a newer layout
    // version) replaces the staged baseline.
    const disclosure = screen.getByRole("button", { name: /Batch PDF correction/ });
    await waitFor(() => expect(disclosure).toHaveFocus());
    expect(disclosure).toHaveAttribute("aria-expanded", "false");
    expect(
      screen.queryByRole("button", { name: "Save layout and re-split batch" }),
    ).not.toBeInTheDocument();
    expect(screen.getByText("Batch layout saved. Packet splitting is being refreshed.")).toBeInTheDocument();
    expect(disclosure).toHaveFocus();

    // Reopening shows the refreshed baseline layout from the saved detail.
    await user.click(disclosure);
    await waitFor(() =>
      expect(screen.getByText(/2 included pages of 2 per packet/)).toBeInTheDocument(),
    );
    expect(screen.getByText("Batch layout saved. Packet splitting is being refreshed.")).toBeInTheDocument();
  });

  it("opens a zoomable scan viewer from a page thumbnail instead of a new-tab link", async () => {
    stubApi();
    const user = userEvent.setup();
    renderApp();

    await user.click(await screen.findByText("scan-week3.pdf"));
    await user.click(await screen.findByRole("button", { name: /Batch PDF correction/ }));

    expect(screen.queryByRole("link", { name: /Open large render/ })).not.toBeInTheDocument();
    const thumb = screen.getByRole("button", {
      name: "View batch scan Included position 1, source page 1 in scan viewer",
    });
    await user.click(thumb);

    const dialog = await screen.findByRole("dialog", { name: "Scan viewer — Batch 1" });
    expect(within(dialog).getByText("1 / 4")).toBeInTheDocument();
    expect(within(dialog).getByText("100%")).toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Zoom in" }));
    expect(within(dialog).getByText("125%")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Zoom in" }));
    expect(within(dialog).getByText("150%")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Zoom out" }));
    expect(within(dialog).getByText("125%")).toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Next page" }));
    expect(within(dialog).getByText("2 / 4")).toBeInTheDocument();
    expect(within(dialog).getByRole("img", { name: "Batch scan source page 2" })).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Previous page" }));
    expect(within(dialog).getByText("1 / 4")).toBeInTheDocument();

    // Keyboard model matches the packet PDF viewer: arrows step pages,
    // +/- zoom.
    await user.keyboard("{ArrowRight}");
    expect(within(dialog).getByText("2 / 4")).toBeInTheDocument();
    await user.keyboard("{ArrowLeft}");
    expect(within(dialog).getByText("1 / 4")).toBeInTheDocument();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("shift+click selects and deselects the inclusive range between two checkbox clicks", async () => {
    stubApi();
    const user = userEvent.setup();
    renderApp();

    await user.click(await screen.findByText("scan-week3.pdf"));
    await user.click(await screen.findByRole("button", { name: /Batch PDF correction/ }));

    // Plain click anchors at position 1.
    await user.click(screen.getByRole("checkbox", { name: "Select included position 1" }));
    expect(screen.getByText("1 selected")).toBeInTheDocument();

    // Shift+click position 3 extends the selection over positions 1-3.
    await user.keyboard("{Shift>}");
    await user.click(screen.getByRole("checkbox", { name: "Select included position 3" }));
    await user.keyboard("{/Shift}");
    expect(screen.getByText("3 selected")).toBeInTheDocument();
    expect(screen.getByText("Selected included positions 1 through 3.")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Select included position 2" })).toBeChecked();

    // Plain-clicking position 3 deselects it alone and re-anchors there;
    // shift+clicking position 1 then deselects the whole range between.
    await user.click(screen.getByRole("checkbox", { name: "Select included position 3" }));
    expect(screen.getByText("2 selected")).toBeInTheDocument();
    await user.keyboard("{Shift>}");
    await user.click(screen.getByRole("checkbox", { name: "Select included position 1" }));
    await user.keyboard("{/Shift}");
    expect(screen.getByText("0 selected")).toBeInTheDocument();
    expect(screen.getByText("Deselected included positions 1 through 3.")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Select included position 2" })).not.toBeChecked();
  });

  it("restores ignored pages at their original order instead of the end", async () => {
    stubApi();
    const user = userEvent.setup();
    renderApp();

    await user.click(await screen.findByText("scan-week3.pdf"));
    await user.click(await screen.findByRole("button", { name: /Batch PDF correction/ }));

    // Ignore positions 1 and 3 (source pages 1 and 3).
    await user.click(screen.getByRole("checkbox", { name: "Select included position 1" }));
    await user.click(screen.getByRole("checkbox", { name: "Select included position 3" }));
    await user.click(screen.getByRole("button", { name: "Ignore selected pages" }));
    expect(screen.getByText(/2 included pages of 2 per packet/)).toBeInTheDocument();

    // Restore both at once: they return to their original positions,
    // making the staged layout match the committed baseline again.
    await user.click(screen.getByRole("button", { name: "Select all ignored" }));
    await user.click(screen.getByRole("button", { name: "Restore selected in original order" }));
    expect(
      screen.getByText(/back in original order among the included pages/),
    ).toBeInTheDocument();
    expect(screen.queryByText("Unsaved batch layout changes.")).not.toBeInTheDocument();
    expect(screen.getByText(/4 included pages of 2 per packet/)).toBeInTheDocument();

    // Ignore positions 2 and 3, then restore only source page 2: it
    // returns to position 2 between its original neighbors rather than
    // being appended at the end.
    await user.click(screen.getByRole("checkbox", { name: "Select included position 2" }));
    await user.click(screen.getByRole("checkbox", { name: "Select included position 3" }));
    await user.click(screen.getByRole("button", { name: "Ignore selected pages" }));
    await user.click(screen.getByRole("checkbox", { name: "Select ignored source page 2" }));
    await user.click(screen.getByRole("button", { name: "Restore selected in original order" }));

    const captions = screen.getAllByText(/Position \d · source \d/).map((el) => el.textContent);
    expect(captions).toEqual(["Position 1 · source 1", "Position 2 · source 2", "Position 3 · source 4"]);
  });

  it("restores pages by scan order even when the saved layout stored ignored pages at the end", async () => {
    // Regression: saved permutations append ignored pages after all
    // included ones ([...included, ...ignored]), so anchoring restores
    // to the committed order placed every restored page at the end.
    stubApi({
      detail: {
        ...DETAIL,
        page_order: [2, 3, 0, 1],
        ignored_pages: [0, 1],
        ignored_page_count: 2,
      },
    });
    const user = userEvent.setup();
    renderApp();

    await user.click(await screen.findByText("scan-week3.pdf"));
    await user.click(await screen.findByRole("button", { name: /Batch PDF correction/ }));

    await user.click(screen.getByRole("checkbox", { name: "Select ignored source page 1" }));
    await user.click(screen.getByRole("button", { name: "Restore selected in original order" }));

    // Source page 1 returns to the front — before source pages 3/4 —
    // rather than being appended after the last included page.
    const captions = screen.getAllByText(/Position \d · source \d/).map((el) => el.textContent);
    expect(captions).toEqual([
      "Position 1 · source 1",
      "Position 2 · source 3",
      "Position 3 · source 4",
    ]);
  });

  it("restores beside the nearest scan neighbor after a block move", async () => {
    // Regression: with scan page 1 moved to the end, restoring scan
    // page 3 must land after scan page 2 — not after the moved block,
    // which an any-smaller-page-in-list-order anchor would do.
    stubApi();
    const user = userEvent.setup();
    renderApp();

    await user.click(await screen.findByText("scan-week3.pdf"));
    await user.click(await screen.findByRole("button", { name: /Batch PDF correction/ }));

    // Move scan page 1 to the end: [2, 3, 4, 1] in display terms.
    await user.click(screen.getByRole("checkbox", { name: "Select included position 1" }));
    await user.type(screen.getByLabelText("Target position for selected pages"), "4");
    await user.click(screen.getByRole("button", { name: "Move selected as a block" }));

    // Ignore scan page 3 (now at position 2), then restore it. The
    // moved page stays selected after the block move, so clear first.
    await user.click(screen.getByRole("button", { name: "Clear included selection" }));
    await user.click(screen.getByRole("checkbox", { name: "Select included position 2" }));
    await user.click(screen.getByRole("button", { name: "Ignore selected pages" }));
    await user.click(screen.getByRole("checkbox", { name: "Select ignored source page 3" }));
    await user.click(screen.getByRole("button", { name: "Restore selected in original order" }));

    const captions = screen.getAllByText(/Position \d · source \d/).map((el) => el.textContent);
    expect(captions).toEqual([
      "Position 1 · source 2",
      "Position 2 · source 3",
      "Position 3 · source 4",
      "Position 4 · source 1",
    ]);
  });

  it("supports rotate plus staged ignore/restore from the scan viewer", async () => {
    stubApi();
    const user = userEvent.setup();
    renderApp();

    await user.click(await screen.findByText("scan-week3.pdf"));
    await user.click(await screen.findByRole("button", { name: /Batch PDF correction/ }));
    await user.click(
      screen.getByRole("button", {
        name: "View batch scan Included position 1, source page 1 in scan viewer",
      }),
    );

    const dialog = await screen.findByRole("dialog", { name: "Scan viewer — Batch 1" });
    await user.click(within(dialog).getByRole("button", { name: "Rotate 90 degrees" }));
    expect(within(dialog).getByRole("img", { name: "Batch scan source page 1" })).toHaveStyle({
      transform: "translate(-50%, -50%) rotate(90deg)",
    });

    // Ignoring from the viewer stages the edit in the editor behind it.
    await user.click(within(dialog).getByRole("button", { name: "Ignore this page" }));
    expect(screen.getByText("Staged source page 1 as ignored. Save the layout to apply the change.")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Restore this page" })).toBeInTheDocument();

    // Navigating to another page still offers ignore for included pages.
    await user.click(within(dialog).getByRole("button", { name: "Next page" }));
    expect(within(dialog).getByRole("button", { name: "Ignore this page" })).toBeInTheDocument();

    // Restoring returns the page in original order (position 1 here):
    // the editor's staged status updates behind the dialog while the
    // dialog-local live region carries the announcement for screen
    // readers, since the modal hides the editor's status.
    await user.click(within(dialog).getByRole("button", { name: "Previous page" }));
    await user.click(within(dialog).getByRole("button", { name: "Restore this page" }));
    expect(
      screen.getByText(
        "Staged 1 page back in original order among the included pages. Save the layout to apply the change.",
      ),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByText(
        "Source page 1 staged back in original order among the included pages.",
      ),
    ).toBeInTheDocument();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.queryByText("Unsaved batch layout changes.")).not.toBeInTheDocument();
  });

  it("keeps save disabled with an explained error while included pages cannot form complete packets", async () => {
    stubApi();
    const user = userEvent.setup();
    renderApp();

    await user.click(await screen.findByText("scan-week3.pdf"));
    await user.click(await screen.findByRole("button", { name: /Batch PDF correction/ }));
    await user.click(
      screen.getByRole("checkbox", { name: "Select included position 1" }),
    );
    await user.click(screen.getByRole("button", { name: "Ignore selected pages" }));

    expect(
      screen.getByText(/3 included pages is not a positive multiple of the packet size \(2\)/),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save layout and re-split batch" })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Discard changes" }));
    expect(screen.queryByText("Unsaved batch layout changes.")).not.toBeInTheDocument();
    expect(screen.getByText(/4 included pages of 2 per packet/)).toBeInTheDocument();
  });
});

describe("ScanBatchesPage upload guidance and preflight", () => {
  it("shows server limits, fixed packet expectations, and splitting guidance", async () => {
    stubUploadApi({
      postBatch: BATCH,
      detail: () => detailFor(BATCH),
    });
    renderApp();

    expect(
      await screen.findByText(/Server limits: up to 50 MiB and 200 pages per scan PDF/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Fixed packet size:/)).toHaveTextContent(
      "version A: 2 pages per packet; version B: 2 pages per packet",
    );
    expect(
      screen.getByText(/split files at packet boundaries before upload or reduce the scan resolution/),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Scanned exam batch PDF")).toHaveAttribute(
      "aria-describedby",
      "scan-upload-constraints",
    );
  });

  it("rejects an oversize file before upload with remediation guidance", async () => {
    const calls = stubUploadApi({
      postBatch: BATCH,
      detail: () => detailFor(BATCH),
      limits: { max_file_bytes: 10, max_file_pages: 200 },
    });
    const user = userEvent.setup();
    renderApp();

    await screen.findByText(/Server limits: up to 10 bytes/);
    await user.upload(
      screen.getByLabelText("Scanned exam batch PDF"),
      new File(["12345678901"], "large-scan.pdf", { type: "application/pdf" }),
    );

    expect(
      await screen.findByText(
        /This file is 11 bytes; the maximum is 10 bytes\. Reduce the scan resolution or split/,
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Upload batch" })).toBeDisabled();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("rejects a PDF over the server page limit before upload", async () => {
    getDocumentMock.mockReturnValue({
      promise: Promise.resolve({ numPages: 5 }),
      destroy: vi.fn(() => Promise.resolve()),
    });
    const calls = stubUploadApi({
      postBatch: BATCH,
      detail: () => detailFor(BATCH),
      limits: { max_file_bytes: 50 * 1024 * 1024, max_file_pages: 4 },
    });
    const user = userEvent.setup();
    renderApp();

    await user.upload(
      await screen.findByLabelText("Scanned exam batch PDF"),
      new File(["pdf"], "scan.pdf", { type: "application/pdf" }),
    );

    expect(
      await screen.findByText(
        /This PDF has 5 pages; the maximum is 4 pages\. Split the scan into smaller files/,
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Upload batch" })).toBeDisabled();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("warns about packet-size mismatches while allowing correction after upload", async () => {
    getDocumentMock.mockReturnValue({
      promise: Promise.resolve({ numPages: 5 }),
      destroy: vi.fn(() => Promise.resolve()),
    });
    const calls = stubUploadApi({
      postBatch: BATCH,
      detail: () => detailFor(BATCH),
      limits: { max_file_bytes: 50 * 1024 * 1024, max_file_pages: 200 },
    });
    const user = userEvent.setup();
    renderApp();

    await user.upload(
      await screen.findByLabelText("Scanned exam batch PDF"),
      new File(["pdf"], "scan.pdf", { type: "application/pdf" }),
    );

    expect(
      await screen.findByText(
        /This PDF has 5 pages, which does not initially form complete packets for version A: 2 pages per packet/,
      ),
    ).toBeInTheDocument();
    expect(screen.getByText(/use batch PDF correction to ignore or reorder pages/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Upload batch" })).toBeEnabled();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("shows a persistent explained indeterminate state while upload is pending", async () => {
    let resolvePost: ((response: Response) => void) | null = null;
    const postPromise = new Promise<Response>((resolve) => {
      resolvePost = resolve;
    });
    const batch = {
      ...BATCH,
      packet_count: 0,
      version: 2,
      version_label: "B",
      version_detection: { status: "detected", detail: "Detected version B." },
      status: "queued",
    };
    stubUploadApi({
      postBatch: batch,
      detail: () => detailFor(batch),
      onPost: () => postPromise,
    });
    const user = userEvent.setup();
    renderApp();

    await user.upload(
      await screen.findByLabelText("Scanned exam batch PDF"),
      new File(["pdf"], "scan.pdf", { type: "application/pdf" }),
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Upload batch" })).toBeEnabled(),
    );
    await user.click(screen.getByRole("button", { name: "Upload batch" }));

    expect(
      await screen.findByText(
        /Large scans can take several minutes; keep this page open\. Validation and packet splitting begin/,
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Scan upload progress" })).toBeInTheDocument();

    await act(async () => {
      resolvePost?.(jsonResponse(batch, 201));
      await postPromise;
    });
    expect(await screen.findByText("Detected version B.")).toBeInTheDocument();
  });

  it("adds concrete splitting guidance to server byte-limit rejections", async () => {
    stubUploadApi({
      postBatch: BATCH,
      detail: () => detailFor(BATCH),
      onPost: () =>
        Promise.resolve(
          jsonResponse(
            {
              code: "validation_error",
              detail: "Invalid input.",
              field_errors: { file: ["PDF exceeds the 52428800-byte limit."] },
              request_id: "t",
            },
            400,
          ),
        ),
    });
    const user = userEvent.setup();
    renderApp();

    await user.upload(
      await screen.findByLabelText("Scanned exam batch PDF"),
      new File(["pdf"], "scan.pdf", { type: "application/pdf" }),
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Upload batch" })).toBeEnabled(),
    );
    await user.click(screen.getByRole("button", { name: "Upload batch" }));

    expect(
      await screen.findByText(
        /Split the scan into complete-packet-aligned files or reduce the scan resolution/,
      ),
    ).toBeInTheDocument();
    expect(screen.getByText(/PDF exceeds the 50 MiB limit/)).toBeInTheDocument();
  });
});

describe("ScanBatchesPage staff permissions", () => {
  it("lets a TA upload, reorder, and delete scans", async () => {
    stubApi({ courseRole: "ta" });
    const user = userEvent.setup();
    renderApp();

    expect(
      await screen.findByLabelText("Scanned exam batch PDF"),
    ).toBeInTheDocument();
    await user.click(await screen.findByText("scan-week3.pdf"));
    await user.click(await screen.findByRole("button", { name: /Packet 1/ }));
    expect(
      (await screen.findAllByRole("button", { name: "Move page later" })).length,
    ).toBeGreaterThan(0);
    expect(
      screen.getByRole("button", { name: "Delete batch" }),
    ).toBeInTheDocument();
  });

  it("keeps batch deletion visible to instructors", async () => {
    stubApi();
    const user = userEvent.setup();
    renderApp();

    await user.click(await screen.findByText("scan-week3.pdf"));
    expect(
      await screen.findByRole("button", { name: "Delete batch" }),
    ).toBeInTheDocument();
  });
});

describe("ScanBatchesPage upload version detection", () => {
  it("uploads without a version prompt and shows the detected version", async () => {
    const batch = {
      ...BATCH,
      packet_count: 0,
      version: 2,
      version_label: "B",
      version_hold: false,
      version_detection: {
        status: "detected",
        version_id: 2,
        label: "B",
        detail: "Detected version B.",
      },
      status: "ready",
      page_count: 4,
    };
    const calls = stubUploadApi({
      postBatch: batch,
      detail: () => detailFor(batch),
    });
    const user = userEvent.setup();
    renderApp();

    expect(await screen.findByText("No batches uploaded yet.")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Detect version" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Exam version")).not.toBeInTheDocument();

    await user.upload(
      await screen.findByLabelText("Scanned exam batch PDF"),
      new File(["pdf"], "scan.pdf", { type: "application/pdf" }),
    );
    await user.click(screen.getByRole("button", { name: "Upload batch" }));

    expect(await screen.findByText("Detected version B.")).toBeInTheDocument();
    expect(screen.getByLabelText("Batch version")).toHaveValue("2");
    const post = calls.find((c) => c.url === BATCHES_URL && c.method === "POST");
    expect(post?.body).toBeInstanceOf(FormData);
    expect((post?.body as FormData).get("version_id")).toBeNull();
  });

  it("holds ambiguous detection and confirms a version override", async () => {
    let confirmed = false;
    const held = {
      ...BATCH,
      packet_count: 0,
      version: null,
      version_label: null,
      version_hold: true,
      version_detection: {
        status: "ambiguous",
        version_id: null,
        label: "",
        detail: "Version detection was ambiguous.",
      },
      status: "queued",
      page_count: 4,
    };
    const confirmedBatch = {
      ...held,
      version: 2,
      version_label: "B",
      version_hold: false,
      version_detection: {
        status: "manual",
        version_id: 2,
        label: "B",
        detail: "Version set to B.",
      },
      status: "ready",
    };
    const calls = stubUploadApi({
      postBatch: held,
      detail: () => detailFor(confirmed ? confirmedBatch : held),
      onPut: () => {
        confirmed = true;
        return confirmedBatch;
      },
    });
    const user = userEvent.setup();
    renderApp();

    expect(await screen.findByText("No batches uploaded yet.")).toBeInTheDocument();
    await user.upload(
      await screen.findByLabelText("Scanned exam batch PDF"),
      new File(["pdf"], "scan.pdf", { type: "application/pdf" }),
    );
    await user.click(screen.getByRole("button", { name: "Upload batch" }));

    expect(
      await screen.findByText(
        "Version detection was ambiguous. Choose a version below to start splitting.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("version needed")).toBeInTheDocument();
    const select = screen.getByLabelText("Batch version");
    expect(screen.getByRole("button", { name: "Confirm version" })).toBeDisabled();

    await user.selectOptions(select, "2");
    await user.click(screen.getByRole("button", { name: "Confirm version" }));

    await waitFor(() => {
      expect(
        calls.some(
          (c) => c.url === `${BATCHES_URL}1/version/` && c.method === "PUT",
        ),
      ).toBe(true);
    });
    const put = calls.find(
      (c) => c.url === `${BATCHES_URL}1/version/` && c.method === "PUT",
    );
    expect(JSON.parse(String(put?.body))).toEqual({ version_id: 2 });
    await waitFor(() => expect(screen.getByLabelText("Batch version")).toHaveValue("2"));
  });
});
