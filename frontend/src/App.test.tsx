import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import {
  createMemoryRouter,
  createRoutesFromElements,
  MemoryRouter,
  Route,
  RouterProvider,
  useSearchParams,
} from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App, { appRoutes } from "./App";
import { AppShell } from "./components/AppShell";
import { EmptyState, ErrorState, LoadingState } from "./components/states";

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  // AccountMenu probes /api/v1/auth/me/; unauthenticated by default.
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          code: "unauthenticated",
          detail: "Authentication credentials were not provided.",
          request_id: "test",
        }),
        { status: 401, headers: { "Content-Type": "application/json" } },
      ),
    ),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("AppShell", () => {
  it("renders the shell with navigation and home content", async () => {
    renderAt("/");
    expect(
      await screen.findByRole("heading", {
        name: "Grade exams, quizzes, and code projects without the spreadsheet gymnastics",
      }),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "CornMark" })).toBeInTheDocument();
    expect(screen.getByRole("main")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "GitHub opens in a new tab" }),
    ).toHaveAttribute("target", "_blank");
  });

  it("shows the backend-reported version stamp in the footer", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url === "/api/v1/config/") {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                demo_mode: false,
                version: "v0.9.0-3-gabcdef1",
                lms_providers: [],
              }),
              { status: 200, headers: { "Content-Type": "application/json" } },
            ),
          );
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({
              code: "unauthenticated",
              detail: "Authentication credentials were not provided.",
              request_id: "test",
            }),
            { status: 401, headers: { "Content-Type": "application/json" } },
          ),
        );
      }),
    );
    renderAt("/");
    expect(await screen.findByText(/Version v0\.9\.0-3-gabcdef1/)).toBeInTheDocument();
  });

  it("shows a static overview instead of course errors when logged out", async () => {
    renderAt("/");
    expect(
      await screen.findByRole("heading", { name: "How CornMark works" }),
    ).toBeInTheDocument();
    expect(
      screen.getAllByRole("link", { name: "Log in" }).length,
    ).toBeGreaterThan(0);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("redirects to login when a data request returns 401", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            code: "unauthenticated",
            detail: "Authentication credentials were not provided.",
            request_id: "test",
          }),
          { status: 401, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );
    renderAt("/courses/c1");
    expect(
      await screen.findByRole("heading", { name: "Log in" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/session expired/)).toBeInTheDocument();
  });

  it("redirects the legacy quiz rubric path to the outline path", async () => {
    const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
      initialEntries: ["/courses/1/quizzes/7/rubric"],
    });
    render(<RouterProvider router={router} />);

    await waitFor(() =>
      expect(router.state.location.pathname).toBe("/courses/1/quizzes/7/outline"),
    );
  });

  it("redirects legacy exam workflow paths into the exams namespace", async () => {
    const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
      initialEntries: ["/courses/1/assignments/7/verify-matches"],
    });
    render(<RouterProvider router={router} />);

    await waitFor(() =>
      expect(router.state.location.pathname).toBe("/courses/1/exams/7/verify-matches"),
    );
  });

  it("does not redirect an unknown assignment outline into the exam workflow", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url === "/api/v1/courses/1/assignments/") {
          return Promise.resolve(
            new Response(
              JSON.stringify({ count: 0, next: null, previous: null, results: [] }),
              { status: 200, headers: { "Content-Type": "application/json" } },
            ),
          );
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({ code: "not_found", detail: "not found", request_id: "t" }),
            { status: 404, headers: { "Content-Type": "application/json" } },
          ),
        );
      }),
    );
    const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
      initialEntries: ["/courses/1/assignments/999/outline"],
    });
    render(<RouterProvider router={router} />);

    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(document.title).toBe("CornMark — Assignment outline error");
    expect(router.state.location.pathname).toBe("/courses/1/assignments/999/outline");
  });

  it("rejects a non-decimal shared assignment outline id", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url === "/api/v1/courses/1/assignments/7/") {
          return Promise.resolve(
            new Response(JSON.stringify({ id: "7" }), {
              status: 200,
              headers: { "Content-Type": "application/json" },
            }),
          );
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({ code: "not_found", detail: "not found", request_id: "t" }),
            { status: 404, headers: { "Content-Type": "application/json" } },
          ),
        );
      }),
    );
    const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
      initialEntries: ["/courses/1/assignments/7.0/outline"],
    });
    render(<RouterProvider router={router} />);

    expect(await screen.findByText("Assignment not found.")).toBeInTheDocument();
    expect(document.title).toBe("CornMark — Assignment outline error");
    expect(router.state.location.pathname).toBe("/courses/1/assignments/7.0/outline");
  });

  it("keeps the exam workflow root on the not-found page", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url === "/api/v1/courses/1/assignments/7/") {
          return Promise.resolve(
            new Response(JSON.stringify({ id: "7" }), {
              status: 200,
              headers: { "Content-Type": "application/json" },
            }),
          );
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({ code: "not_found", detail: "not found", request_id: "t" }),
            { status: 404, headers: { "Content-Type": "application/json" } },
          ),
        );
      }),
    );
    const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
      initialEntries: ["/courses/1/exams/7"],
    });
    render(<RouterProvider router={router} />);

    expect(
      await screen.findByRole("heading", { name: "Page not found" }),
    ).toBeInTheDocument();
  });

  it("redirects a real unmapped assignment outline to the canonical exam path", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url === "/api/v1/courses/1/assignments/7/") {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                id: "7",
                has_pdf_assignment: false,
                has_quiz: false,
                has_code_project: false,
              }),
              { status: 200, headers: { "Content-Type": "application/json" } },
            ),
          );
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({ code: "not_found", detail: "not found", request_id: "t" }),
            { status: 404, headers: { "Content-Type": "application/json" } },
          ),
        );
      }),
    );
    const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
      initialEntries: ["/courses/1/assignments/7/outline"],
    });
    render(<RouterProvider router={router} />);

    await waitFor(() =>
      expect(router.state.location.pathname).toBe("/courses/1/exams/7/outline"),
    );
  });

  it("does not redirect a quiz-mapped assignment outline into the exam workflow", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url === "/api/v1/courses/1/assignments/7/") {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                id: "7",
                has_pdf_assignment: false,
                has_quiz: true,
                has_code_project: false,
              }),
              { status: 200, headers: { "Content-Type": "application/json" } },
            ),
          );
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({ code: "not_found", detail: "not found", request_id: "t" }),
            { status: 404, headers: { "Content-Type": "application/json" } },
          ),
        );
      }),
    );
    const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
      initialEntries: ["/courses/1/assignments/7/outline"],
    });
    render(<RouterProvider router={router} />);

    expect(
      await screen.findByText("This assignment does not use the exam or PDF assignment workflow."),
    ).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/courses/1/assignments/7/outline");
  });

  it("redirects legacy learner assignment paths into the assignments namespace", async () => {
    const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
      initialEntries: ["/learner/courses/1/pdf-assignments/7"],
    });
    render(<RouterProvider router={router} />);

    await waitFor(() =>
      expect(router.state.location.pathname).toBe("/learner/courses/1/assignments/7"),
    );
  });

  it("redirects legacy staff assignment paths to the underlying assignment id", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url === "/api/v1/courses/1/pdf-assignments/7/") {
          return Promise.resolve(
            new Response(JSON.stringify({ id: 7, assignment_id: 5 }), {
              status: 200,
              headers: { "Content-Type": "application/json" },
            }),
          );
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({ code: "not_found", detail: "not found", request_id: "t" }),
            { status: 404, headers: { "Content-Type": "application/json" } },
          ),
        );
      }),
    );
    const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
      initialEntries: ["/courses/1/pdf-assignments/7/submissions"],
    });
    render(<RouterProvider router={router} />);

    await waitFor(() =>
      expect(router.state.location.pathname).toBe("/courses/1/assignments/5/submissions"),
    );
  });

  it("renders the not-found page for unknown deep links", () => {
    renderAt("/no-such-page");
    expect(
      screen.getByRole("heading", { name: "Page not found" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to home" })).toBeInTheDocument();
  });

  it("sets a descriptive document title per page", () => {
    renderAt("/login");
    expect(document.title).toBe("CornMark — Log in");
  });

  it("moves focus to the main landmark on route changes", async () => {
    renderAt("/login");
    const main = screen.getByRole("main");
    fireEvent.click(screen.getByRole("link", { name: "CornMark" }));
    expect(
      await screen.findByRole("heading", {
        name: "Grade exams, quizzes, and code projects without the spreadsheet gymnastics",
      }),
    ).toBeInTheDocument();
    expect(document.activeElement).toBe(main);
    // The title flips to the signed-out landing title in an effect after
    // the async session probe resolves — wait for it rather than racing it.
    await waitFor(() =>
      expect(document.title).toBe("CornMark — Exam & code project grading"),
    );
  });

  it("preserves focus across search-parameter-only navigation", async () => {
    function QueryNavigationProbe() {
      const [, setSearchParams] = useSearchParams();
      return (
        <button type="button" onClick={() => setSearchParams({ probe: "1" }, { replace: true })}>
          Update query
        </button>
      );
    }
    const router = createMemoryRouter(
      createRoutesFromElements(
        <Route element={<AppShell />}>
          <Route path="probe" element={<QueryNavigationProbe />} />
        </Route>,
      ),
      { initialEntries: ["/probe"] },
    );
    render(<RouterProvider router={router} />);
    const button = await screen.findByRole("button", { name: "Update query" });
    button.focus();

    fireEvent.click(button);

    await waitFor(() => expect(router.state.location.search).toBe("?probe=1"));
    expect(button).toHaveFocus();
    expect(document.activeElement).not.toBe(screen.getByRole("main"));
  });

  it("shows a recognizable offline banner on offline/online events", () => {
    renderAt("/");
    expect(screen.queryByText(/You are offline/)).not.toBeInTheDocument();

    act(() => {
      window.dispatchEvent(new Event("offline"));
    });
    const banner = screen.getByText(/You are offline/);
    expect(banner).toBeInTheDocument();
    expect(banner.closest('[role="status"]')).not.toBeNull();

    act(() => {
      window.dispatchEvent(new Event("online"));
    });
    expect(screen.queryByText(/You are offline/)).not.toBeInTheDocument();
  });

  it("shows the offline banner when the browser loads offline", () => {
    const original = navigator.onLine;
    Object.defineProperty(navigator, "onLine", {
      value: false,
      configurable: true,
    });
    try {
      renderAt("/");
      expect(screen.getByText(/You are offline/)).toBeInTheDocument();
    } finally {
      Object.defineProperty(navigator, "onLine", {
        value: original,
        configurable: true,
      });
    }
  });
});

describe("state components", () => {
  it("LoadingState exposes a status region", () => {
    render(<LoadingState label="Fetching courses" />);
    expect(screen.getByRole("status")).toHaveTextContent("Fetching courses");
  });

  it("EmptyState renders title and description", () => {
    render(<EmptyState title="Nothing here" description="Add items to begin" />);
    expect(
      screen.getByRole("heading", { name: "Nothing here" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Add items to begin")).toBeInTheDocument();
  });

  it("ErrorState exposes an alert region and retry action", () => {
    let retried = false;
    render(
      <ErrorState
        title="Load failed"
        detail="Network error"
        onRetry={() => {
          retried = true;
        }}
      />,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("Load failed");
    screen.getByRole("button", { name: "Try again" }).click();
    expect(retried).toBe(true);
  });
});
