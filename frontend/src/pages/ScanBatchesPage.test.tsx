import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  createMemoryRouter,
  createRoutesFromElements,
  RouterProvider,
} from "react-router";
import { describe, expect, it, vi } from "vitest";

import { appRoutes } from "../App";

// react-pdf/pdf.js cannot run in jsdom; mock Document/Page so the
// viewer dialog renders deterministically.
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
        onLoadSuccess?.({ numPages: 2 });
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
  version_detection: {},
  original_filename: "scan-week3.pdf",
  page_count: 4,
  status: "completed",
  error: "",
  created_at: "2026-01-01T00:00:00Z",
};

const DETAIL = {
  ...BATCH,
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

function stubApi({ courseRole = "instructor" }: { courseRole?: string } = {}) {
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
      if (url === "/api/v1/courses/c1/") {
        return Promise.resolve(jsonResponse({ ...COURSE, role: courseRole }));
      }
      if (url === "/api/v1/courses/c1/assignments/7/") {
        return Promise.resolve(jsonResponse({ id: "7" }));
      }
      if (url === "/api/v1/courses/c1/assignments/7/exam-batches/1/") {
        return Promise.resolve(jsonResponse(DETAIL));
      }
      if (url === "/api/v1/courses/c1/assignments/7/exam-batches/") {
        return Promise.resolve(jsonResponse({ results: [BATCH] }));
      }
      return Promise.resolve(
        jsonResponse(
          { detail: "not found", code: "not_found", request_id: "t" },
          404,
        ),
      );
    }),
  );
}

const BATCHES_URL = "/api/v1/courses/c1/assignments/7/exam-batches/";
const TEMPLATE_VERSIONS = [
  { id: 1, label: "A" },
  { id: 2, label: "B" },
];

function detailFor(batch: Record<string, unknown>) {
  return {
    ...batch,
    packets: [],
    page_order: [0, 1, 2, 3],
    page_order_history: [],
    page_order_version: 1,
  };
}

function stubUploadApi({
  postBatch,
  detail,
  onPut,
}: {
  postBatch: unknown;
  detail: () => unknown;
  onPut?: (body: Record<string, unknown>) => unknown;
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
        return Promise.resolve(jsonResponse({ results: [] }));
      }
      if (url === BATCHES_URL && method === "POST") {
        return Promise.resolve(jsonResponse(postBatch, 201));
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

function renderApp() {
  const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
    initialEntries: ["/courses/c1/exams/7/scan-batches"],
  });
  return render(<RouterProvider router={router} />);
}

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
