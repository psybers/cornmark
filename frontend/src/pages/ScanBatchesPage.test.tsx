import { render, screen } from "@testing-library/react";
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

function stubApi() {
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
        return Promise.resolve(jsonResponse(COURSE));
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

function renderApp() {
  const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
    initialEntries: ["/courses/c1/assignments/7/scan-batches"],
  });
  return render(<RouterProvider router={router} />);
}

describe("ScanBatchesPage PDF viewer", () => {
  it("opens the full-window viewer at the clicked packet page", async () => {
    stubApi();
    const user = userEvent.setup();
    renderApp();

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
