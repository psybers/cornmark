import type { ReactNode } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  createMemoryRouter,
  createRoutesFromElements,
  RouterProvider,
} from "react-router";
import { describe, expect, it, vi } from "vitest";

import { appRoutes } from "../App";

// react-pdf/pdf.js cannot run in jsdom; other routed pages import it
// through App, so mock it the same way ScanBatchesPage.test does.
vi.mock("react-pdf", () => ({
  pdfjs: { GlobalWorkerOptions: { workerSrc: "" } },
  Document: ({ children }: { children: ReactNode }) => (
    <div data-testid="pdf-document">{children}</div>
  ),
  Page: () => <div data-testid="pdf-page" />,
}));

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

const REVISION = {
  id: 30,
  version: 1,
  revision: 1,
  page_count: 2,
  page_dimensions: null,
  regions: [{ kind: "name", page: 0, rect: [0.1, 0.1, 0.5, 0.1] }],
  settings: { rotation_degrees: 0 },
  processing_version: "test",
  created_at: "2026-01-01T00:00:00Z",
};

const TEMPLATE = {
  id: 3,
  assignment_id: 7,
  current_revision: REVISION,
  versions: [
    {
      id: 11,
      label: "A",
      position: 0,
      revision: 1,
      applicable_questions: [],
      marker_texts: [],
      has_marker: false,
      current_revision: REVISION,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    },
  ],
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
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
      if (url === "/api/v1/courses/") {
        return Promise.resolve(jsonResponse({ results: [COURSE] }));
      }
      if (url === "/api/v1/courses/c1/") {
        return Promise.resolve(jsonResponse(COURSE));
      }
      if (url === "/api/v1/courses/c1/assignments/7/exam-template/") {
        return Promise.resolve(jsonResponse(TEMPLATE));
      }
      if (url === "/api/v1/courses/c1/assignments/7/outline/") {
        return Promise.resolve(jsonResponse({ questions: [] }));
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
    initialEntries: ["/courses/c1/assignments/7/exam-template"],
  });
  return render(<RouterProvider router={router} />);
}

async function renderTemplatePage() {
  renderApp();
  // Version cards are collapsed by default; expand the first one.
  fireEvent.click(await screen.findByRole("button", { name: /Version A/ }));
  await screen.findByRole("img", { name: "Template page 1" });
}

describe("ExamTemplatePage versions", () => {
  it("shows version cards collapsed by default and expands on click", async () => {
    stubApi();
    renderApp();

    const toggle = await screen.findByRole("button", { name: /Version A/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(
      screen.queryByRole("img", { name: "Template page 1" }),
    ).not.toBeInTheDocument();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(
      await screen.findByRole("img", { name: "Template page 1" }),
    ).toBeInTheDocument();
  });
});

describe("ExamTemplatePage zoom", () => {
  it("zooms with the toolbar buttons, capped at 100% minimum", async () => {
    stubApi();
    const user = userEvent.setup();
    await renderTemplatePage();

    const zoomOut = screen.getByRole("button", { name: "Zoom out" });
    const zoomIn = screen.getByRole("button", { name: "Zoom in" });
    expect(zoomOut).toBeDisabled();
    expect(screen.getByText("100%")).toBeInTheDocument();

    await user.click(zoomIn);
    expect(screen.getByText("125%")).toBeInTheDocument();
    expect(zoomOut).toBeEnabled();

    await user.click(zoomOut);
    expect(screen.getByText("100%")).toBeInTheDocument();
    expect(zoomOut).toBeDisabled();
  });

  it("caps zoom at 400%", async () => {
    stubApi();
    const user = userEvent.setup();
    await renderTemplatePage();

    const zoomIn = screen.getByRole("button", { name: "Zoom in" });
    for (let i = 0; i < 12; i += 1) await user.click(zoomIn);
    expect(screen.getByText("400%")).toBeInTheDocument();
    expect(zoomIn).toBeDisabled();
  });

  it("resets zoom to 100% when switching pages", async () => {
    stubApi();
    const user = userEvent.setup();
    await renderTemplatePage();

    await user.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(screen.getByText("125%")).toBeInTheDocument();

    await user.selectOptions(screen.getByRole("combobox", { name: "Page" }), "1");
    expect(await screen.findByText("100%")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Zoom out" }),
    ).toBeDisabled();
  });

  it("ctrl+wheel pinch zooms the page image", async () => {
    stubApi();
    await renderTemplatePage();

    const viewer = screen.getByTestId("template-page-viewer");
    viewer.dispatchEvent(
      new WheelEvent("wheel", { ctrlKey: true, deltaY: -100, bubbles: true }),
    );
    expect(await screen.findByText("272%")).toBeInTheDocument();
  });

  it("plain wheel scroll does not change zoom", async () => {
    stubApi();
    await renderTemplatePage();

    const viewer = screen.getByTestId("template-page-viewer");
    viewer.dispatchEvent(
      new WheelEvent("wheel", { deltaX: 10, deltaY: 20, bubbles: true }),
    );
    expect(screen.getByText("100%")).toBeInTheDocument();
  });
});
