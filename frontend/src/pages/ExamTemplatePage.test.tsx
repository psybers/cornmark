import type { ReactNode } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  createMemoryRouter,
  createRoutesFromElements,
  RouterProvider,
} from "react-router";
import { describe, expect, it, vi } from "vitest";

import { appRoutes } from "../App";
import { parsePagePermutation } from "./ExamTemplatePage";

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

function stubApi(course = COURSE) {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "test-token" }));
      }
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
        return Promise.resolve(jsonResponse(course));
      }
      if (url === "/api/v1/courses/c1/assignments/7/") {
        return Promise.resolve(jsonResponse({ id: "7" }));
      }
      if (url === "/api/v1/courses/c1/assignments/7/exam-template/") {
        return Promise.resolve(jsonResponse(TEMPLATE));
      }
      if (url === "/api/v1/courses/c1/assignments/7/outline/") {
        return Promise.resolve(jsonResponse({ questions: [] }));
      }
      if (url.includes("/preview-crops/")) {
        return Promise.resolve(
          jsonResponse({
            crops: [{ kind: "name", image: "data:image/png;base64,AAAA" }],
          }),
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
}

function renderApp() {
  const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
    initialEntries: ["/courses/c1/exams/7/exam-template"],
  });
  return render(<RouterProvider router={router} />);
}

async function renderTemplatePage() {
  renderApp();
  await screen.findByRole("img", { name: /^Template page 1 of/ });
}


describe("ExamTemplatePage route validation", () => {
  it("shows an error instead of the workflow for a nonexistent assignment", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/v1/courses/c1/") {
          return Promise.resolve(jsonResponse(COURSE));
        }
        return Promise.resolve(
          jsonResponse(
            { detail: "not found", code: "not_found", request_id: "t" },
            404,
          ),
        );
      }),
    );
    const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
      initialEntries: ["/courses/c1/exams/999/exam-template"],
    });
    render(<RouterProvider router={router} />);

    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByText("not found")).toBeInTheDocument();
    await waitFor(() =>
      expect(document.title).toBe("CornMark — Exam workflow error"),
    );
    expect(
      screen.queryByRole("heading", { name: "Exam template" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Choose blank template PDF")).not.toBeInTheDocument();
  });

  it("rejects non-decimal exam assignment IDs instead of coercing them", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/v1/courses/c1/assignments/7/") {
          return Promise.resolve(jsonResponse({ id: "7" }));
        }
        return Promise.resolve(
          jsonResponse(
            { detail: "not found", code: "not_found", request_id: "t" },
            404,
          ),
        );
      }),
    );
    const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
      initialEntries: ["/courses/c1/exams/7.0/exam-template"],
    });
    render(<RouterProvider router={router} />);

    expect(await screen.findByText("Exam not found.")).toBeInTheDocument();
    await waitFor(() =>
      expect(document.title).toBe("CornMark — Exam workflow error"),
    );
    expect(screen.queryByRole("heading", { name: "Exam template" })).not.toBeInTheDocument();
  });

  it("replaces a child page title when SPA navigation reaches an invalid exam", async () => {
    stubApi();
    const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
      initialEntries: ["/courses/c1/exams/7/exam-template"],
    });
    render(<RouterProvider router={router} />);

    await screen.findByRole("img", { name: /^Template page 1 of/ });
    await waitFor(() => expect(document.title).toBe("CornMark — Exam template"));

    act(() => {
      void router.navigate("/courses/c1/exams/999/exam-template");
    });

    expect(await screen.findByRole("alert")).toBeInTheDocument();
    await waitFor(() =>
      expect(document.title).toBe("CornMark — Exam workflow error"),
    );
  });

  it("shows an error instead of the exam workflow for a quiz assignment", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/v1/courses/c1/assignments/7/") {
          return Promise.resolve(
            jsonResponse({
              id: "7",
              has_pdf_assignment: false,
              has_quiz: true,
              has_code_project: false,
            }),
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
    renderApp();

    expect(
      await screen.findByText("This assignment is configured for another workflow."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Exam template" })).not.toBeInTheDocument();
  });

  it("still offers initial template upload for a real unconfigured assignment", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/v1/courses/c1/") {
          return Promise.resolve(jsonResponse(COURSE));
        }
        if (url === "/api/v1/courses/c1/assignments/7/") {
          return Promise.resolve(jsonResponse({ id: "7" }));
        }
        return Promise.resolve(
          jsonResponse(
            { detail: "No exam template configured.", code: "not_found", request_id: "t" },
            404,
          ),
        );
      }),
    );
    renderApp();

    expect(
      await screen.findByLabelText("Blank template PDF"),
    ).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Exam template" })).toBeInTheDocument();
  });
});

describe("ExamTemplatePage staff permissions", () => {
  it("labels preview crops with their sample-scan provenance (A11Y-15)", async () => {
    stubApi();
    const user = userEvent.setup();
    renderApp();
    await screen.findByRole("img", { name: /^Template page 1 of/ });

    await user.upload(
      screen.getByLabelText("Sample scan PDF for crop preview"),
      new File(["pdf"], "scan.pdf", { type: "application/pdf" }),
    );
    await user.click(screen.getByRole("button", { name: "Preview crops" }));

    // One programmatic source: the visible caption labels the image.
    expect(
      await screen.findByText("name identity crop — sample scan page 1"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("img", { name: "name identity crop — sample scan page 1" }),
    ).toBeInTheDocument();
  });

  it("does not render the template editor or crop preview action to a TA", async () => {
    stubApi({ ...COURSE, role: "ta" });
    renderApp();

    expect(
      await screen.findByText("Template managed by instructors"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: exam templates/ }),
    ).toHaveAttribute("href", "/help/exam-template-outline#exam-templates");
    expect(screen.queryByRole("img", { name: /^Template page 1 of/ })).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Preview crops" }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Scan batches →" })).toBeInTheDocument();
  });
});

describe("ExamTemplatePage versions", () => {
  it("shows version settings cards collapsed by default and expands on click", async () => {
    stubApi();
    renderApp();
    await screen.findByRole("img", { name: /^Template page 1 of/ });

    const toggle = screen.getByRole("button", { name: /Version A/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(
      screen.queryByRole("button", { name: "Save version info" }),
    ).not.toBeInTheDocument();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(
      await screen.findByRole("button", { name: "Save version info" }),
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

describe("NewVersionDialog page order", () => {
  async function openDialog() {
    stubApi();
    const user = userEvent.setup();
    await renderTemplatePage();
    await user.click(screen.getByRole("button", { name: "Add version" }));
    return {
      user,
      dialog: await screen.findByRole("dialog", { name: "Add exam version" }),
    };
  }

  it("pre-fills the next label and shows source→new page mapping", async () => {
    const { dialog } = await openDialog();

    // Version A exists, so the suggested label is B and it is pre-filled.
    expect(within(dialog).getByLabelText("Label")).toHaveValue("B");
    // Two source pages → two mapping rows reading "A [src] → B n".
    expect(
      within(dialog).getByLabelText("B page 1 source page"),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByLabelText("B page 2 source page"),
    ).toBeInTheDocument();
    expect(within(dialog).getByText("→ B 1")).toBeInTheDocument();
    expect(within(dialog).getByText("→ B 2")).toBeInTheDocument();
    expect(dialog).toHaveTextContent(
      /For each page of B, pick the page of A/,
    );
  });

  it("requires a label before creating a version", async () => {
    const { user, dialog } = await openDialog();

    await user.clear(within(dialog).getByLabelText("Label"));
    await user.click(
      within(dialog).getByRole("button", { name: "Create version" }),
    );
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Enter a version label.",
    );
  });

  it("describes the permutation input as 1-based source page numbers", async () => {
    const { user, dialog } = await openDialog();

    await user.selectOptions(
      within(dialog).getByLabelText(/How does this version differ/),
      "permutation",
    );
    expect(dialog).toHaveTextContent(
      /comma-separated source page numbers, 1-based/,
    );
  });

  it("moves focus inside on open, traps Tab, closes on Escape, and restores focus", async () => {
    const { user, dialog } = await openDialog();

    // Focus starts inside the dialog (the × close button is the first
    // focusable element).
    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(
      within(dialog).getByRole("button", { name: "Close" }),
    );

    // Tab from the last focusable element wraps back to the first.
    within(dialog).getByRole("button", { name: "Create version" }).focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toBe(
      within(dialog).getByRole("button", { name: "Close" }),
    );

    // Escape cancels and focus returns to the Add version opener.
    const opener = screen.getByRole("button", { name: "Add version" });
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(opener);
  });

  it("closes when the backdrop is pressed, but not when the card is pressed", async () => {
    const { dialog } = await openDialog();

    fireEvent.mouseDown(dialog);
    expect(screen.getByRole("dialog", { name: "Add exam version" })).toBeInTheDocument();

    fireEvent.mouseDown(dialog.parentElement as HTMLElement);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

describe("parsePagePermutation", () => {
  it("converts 1-based source page numbers to the 0-based API order", () => {
    expect(parsePagePermutation("3,1,2", 3)).toEqual([2, 0, 1]);
    expect(parsePagePermutation(" 2 , 1 ", 2)).toEqual([1, 0]);
  });

  it("rejects empty, non-numeric, out-of-range, and repeated pages", () => {
    expect(() => parsePagePermutation("", 3)).toThrow(/page permutation/);
    expect(() => parsePagePermutation("1,x,2", 3)).toThrow(/page permutation/);
    expect(() => parsePagePermutation("0,1,2", 3)).toThrow(/between 1 and 3/);
    expect(() => parsePagePermutation("1,2,4", 3)).toThrow(/between 1 and 3/);
    expect(() => parsePagePermutation("1,2,2", 3)).toThrow(/must not repeat/);
  });
});

describe("ExamTemplatePage numeric region editing", () => {
  it("exposes region type, page, and labelled numeric geometry inputs", async () => {
    stubApi();
    await renderTemplatePage();
    expect(screen.getAllByText(/NAME region/).length).toBeGreaterThan(0);
    expect(screen.getByLabelText(/X \(0–1 of page width\)/)).toHaveValue(0.1);
    expect(screen.getByLabelText(/Width \(0–1\)/)).toHaveValue(0.5);
    expect(screen.getByLabelText(/Page \(1–2\)/)).toHaveValue(1);
  });

  it("labels the shaded on-page identity region with its concise type", async () => {
    stubApi();
    await renderTemplatePage();
    const box = screen.getByRole("group", { name: /^NAME region on page 1,/ });
    expect(box).toHaveClass("bg-sky-300/20");
    expect(within(box).getByText("Name")).toBeInTheDocument();
  });

  it("commits numeric edits into the in-progress region state", async () => {
    stubApi();
    await renderTemplatePage();
    const input = screen.getByLabelText(/X \(0–1 of page width\)/);
    fireEvent.change(input, { target: { value: "0.3" } });
    fireEvent.blur(input);
    expect((input as HTMLInputElement).value).toBe("0.3");
  });

  it("rejects out-of-page edits with error text and preserves the draft", async () => {
    stubApi();
    await renderTemplatePage();
    const input = screen.getByLabelText(/X \(0–1 of page width\)/);
    fireEvent.change(input, { target: { value: "0.9" } });
    fireEvent.blur(input);
    expect((await screen.findAllByText(/X \+ width must not exceed 1/)).length).toBeGreaterThanOrEqual(1);
    expect((input as HTMLInputElement).value).toBe("0.9");
  });

  it("exposes page rotation as editable geometry context", async () => {
    stubApi();
    await renderTemplatePage();
    expect(screen.getByLabelText(/Rotation \(°\)/)).toBeInTheDocument();
    expect(screen.getByText(/rotation 0°/)).toBeInTheDocument();
  });
});

describe("ExamTemplatePage keyboard region editing (A11Y-03)", () => {
  it("shows visible keyboard instructions that do not present dragging as the only method", async () => {
    stubApi();
    await renderTemplatePage();
    const instructions = screen.getByText(/Keyboard: Tab to a region/);
    expect(instructions).toBeInTheDocument();
    expect(instructions).toHaveTextContent(/arrow keys to move/);
    expect(instructions).toHaveTextContent(/Shift \+ arrow keys to resize/);
    expect(screen.getByText(/or use the Add region button to create one without dragging/)).toBeInTheDocument();
  });

  it("creates a focused, keyboard-editable region with the Add region button and announces it", async () => {
    const user = userEvent.setup();
    stubApi();
    await renderTemplatePage();
    await user.click(screen.getByRole("button", { name: "Add region" }));
    const box = screen.getByRole("group", { name: /^NAME region on page 1, x 0.080/ });
    expect(box).toHaveFocus();
    expect(box).toHaveAttribute("aria-roledescription", "editable region");
    expect(screen.getByText(/NAME region on page 1 created/)).toBeInTheDocument();
  });

  it("moves and resizes a region with arrow keys and announces the settled geometry", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      stubApi();
      await renderTemplatePage();
      const box = screen.getByRole("group", { name: /^NAME region on page 1,/ });
      box.focus();
      await user.keyboard("{ArrowRight}");
      expect(
        screen.getByRole("group", { name: /^NAME region on page 1, x 0\.105/ }),
      ).toBeInTheDocument();
      await user.keyboard("{Shift>}{ArrowDown}{/Shift}");
      expect(
        screen.getByRole("group", { name: /^NAME region on page 1, x 0\.105, y 0\.100, width 0\.500, height 0\.105/ }),
      ).toBeInTheDocument();
      // The move/resize stream coalesces into one announcement of the
      // final settled geometry after the input settles.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(500);
      });
      const announcements = screen.getAllByText(/NAME region on page 1 resized — /);
      expect(announcements).toHaveLength(1);
      expect(announcements[0]).toHaveTextContent("x 0.105");
      expect(announcements[0]).toHaveTextContent("height 0.105");
    } finally {
      vi.useRealTimers();
    }
  });

  it("removes the focused region with Delete and announces the removal", async () => {
    const user = userEvent.setup();
    stubApi();
    await renderTemplatePage();
    const box = screen.getByRole("group", { name: /^NAME region on page 1,/ });
    box.focus();
    await user.keyboard("{Delete}");
    expect(screen.queryByRole("group", { name: /^NAME region on page 1,/ })).not.toBeInTheDocument();
    expect(screen.getByText("NAME region on page 1 removed.")).toBeInTheDocument();
  });

  it("Escape leaves the region by moving focus to the Add region button", async () => {
    const user = userEvent.setup();
    stubApi();
    await renderTemplatePage();
    const box = screen.getByRole("group", { name: /^NAME region on page 1,/ });
    box.focus();
    expect(box).toHaveFocus();
    await user.keyboard("{Escape}");
    // Predictable documented target — never a silent drop to <body>.
    expect(screen.getByRole("button", { name: "Add region" })).toHaveFocus();
  });

  it("moves focus to the surviving region input when the focused region is deleted", async () => {
    const user = userEvent.setup();
    stubApi();
    await renderTemplatePage();
    const box = screen.getByRole("group", { name: /^NAME region on page 1,/ });
    box.focus();
    await user.keyboard("{Delete}");
    // The only region is gone, so focus lands on the Add region
    // button — never the document body.
    expect(screen.getByRole("button", { name: "Add region" })).toHaveFocus();
  });

  it("keyboard edits flow into the same region state the numeric inputs show", async () => {
    const user = userEvent.setup();
    stubApi();
    await renderTemplatePage();
    const box = screen.getByRole("group", { name: /^NAME region on page 1,/ });
    box.focus();
    await user.keyboard("{ArrowRight}");
    expect(screen.getByLabelText(/X \(0–1 of page width\)/)).toHaveValue(0.105);
  });
});
