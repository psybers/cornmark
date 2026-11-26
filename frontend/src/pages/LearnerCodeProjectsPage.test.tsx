import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LearnerCodeProjectsPage } from "./LearnerCodeProjectsPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const PROJECT = {
  id: 7,
  assignment_id: 5,
  assignment_name: "Build a parser",
  points_possible: "20.00",
  state: "published",
  language: "python",
  published: true,
  open_at: null,
  due_at: "2026-12-01T23:59:00Z",
  attempt_limit: 3,
  attempts_used: 1,
  attempts_remaining: 2,
  cooldown_until: null,
  revision: 2,
  active_version: { id: 11, version: 1 },
};

function stubFetch(projects: unknown[] | null = [PROJECT], status = 200) {
  const fetchMock = vi.fn().mockImplementation((url: string) => {
    if (url === "/api/v1/learner/courses/1/code-projects/") {
      return Promise.resolve(
        status === 200 ? jsonResponse(projects ?? []) : jsonResponse({ detail: "nope" }, status),
      );
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/learner/courses/1/code-projects"]}>
      <Routes>
        <Route
          path="/learner/courses/:courseId/code-projects"
          element={<LearnerCodeProjectsPage />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("LearnerCodeProjectsPage", () => {
  it("lists published projects with schedule and attempt limit", async () => {
    stubFetch();
    renderPage();
    expect(await screen.findByRole("heading", { name: "Build a parser" })).toBeInTheDocument();
    expect(screen.getByText(/2 of 3 attempts remaining/)).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Open project" });
    expect(link).toHaveAttribute("href", "/learner/courses/1/code-projects/7");
  });

  it("shows the empty state when no projects are published", async () => {
    stubFetch([]);
    renderPage();
    expect(await screen.findByText("No published projects")).toBeInTheDocument();
  });

  it("surfaces load errors with a working retry", async () => {
    let calls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(() => {
        calls += 1;
        return Promise.resolve(
          calls === 1
            ? jsonResponse({ detail: "boom" }, 500)
            : jsonResponse([PROJECT]),
        );
      }),
    );
    renderPage();
    expect(await screen.findByText(/boom|Failed to load/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /try again/i }));
    await waitFor(() =>
      expect(screen.getByRole("heading", { name: "Build a parser" })).toBeInTheDocument(),
    );
  });
});
