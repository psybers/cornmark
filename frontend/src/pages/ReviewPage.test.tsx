import { render, screen } from "@testing-library/react";
import {
  createMemoryRouter,
  createRoutesFromElements,
  RouterProvider,
} from "react-router";
import { describe, expect, it, vi } from "vitest";

import { appRoutes } from "../App";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const REVIEW = {
  assignment_id: 7,
  leaf_question_count: 2,
  counts: {
    eligible: 3,
    incomplete: 1,
    missing: 1,
    excluded: 1,
    import_failed: 0,
    pending_replacement: 0,
  },
  complete_count: 2,
  totals: {
    count: 2,
    mean: "13.00",
    median: "13.00",
    stddev: "1.00",
    min: "12.00",
    max: "14.00",
  },
  per_question: [
    {
      question_id: 11,
      title: "Part A",
      points: "10.00",
      count: 2,
      mean: "9.00",
      median: "9.00",
      stddev: "1.00",
      min: "8.00",
      max: "10.00",
    },
    {
      question_id: 12,
      title: "Part B",
      points: "10.00",
      count: 2,
      mean: "4.00",
      median: "4.00",
      stddev: "2.00",
      min: "2.00",
      max: "6.00",
    },
  ],
  histogram: [
    { lower: "12.00", upper: "12.20", count: 1 },
    { lower: "12.20", upper: "12.40", count: 0 },
    { lower: "13.80", upper: "14.00", count: 1 },
  ],
  students: [
    {
      submission_id: 5,
      student_name: "Amy First",
      state: "complete",
      scores: { "11": "8.00", "12": "6.00" },
      total: "14.00",
    },
    {
      submission_id: 6,
      student_name: "Bob Second",
      state: "complete",
      scores: { "11": "10.00", "12": "2.00" },
      total: "12.00",
    },
    {
      submission_id: 7,
      student_name: "Cid Third",
      state: "incomplete",
      scores: { "11": "9.00", "12": null },
      total: null,
    },
  ],
};

function stubApi(review: unknown = REVIEW) {
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "t" }));
    }
    if (url.includes("/grading/review/")) {
      return Promise.resolve(jsonResponse(review));
    }
    return Promise.resolve(
      jsonResponse({ detail: "not found", code: "not_found", request_id: "t" }, 404),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
}

function renderApp() {
  const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
    initialEntries: ["/courses/c1/assignments/7/review"],
  });
  return render(<RouterProvider router={router} />);
}

describe("ReviewPage", () => {
  it("renders labeled counts, statistics, histogram, and student totals", async () => {
    stubApi();
    renderApp();

    // Eligibility denominator and distinct non-eligible counts.
    expect(await screen.findByText("Eligible:")).toBeInTheDocument();
    expect(screen.getByText("Fully graded:")).toBeInTheDocument();
    expect(screen.getByText("Incomplete:")).toBeInTheDocument();
    expect(screen.getByText("Missing:")).toBeInTheDocument();
    expect(screen.getByText("Excluded:")).toBeInTheDocument();
    expect(
      screen.getByText(/Statistics below cover only the 2 fully graded/),
    ).toBeInTheDocument();

    // Distribution stats (Mean also heads the per-question table).
    expect(screen.getAllByText("Mean").length).toBeGreaterThan(0);
    expect(screen.getAllByText("13.00").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Std dev").length).toBeGreaterThan(0);
    expect(screen.getAllByText("1.00").length).toBeGreaterThan(0);

    // Histogram bucket labels and counts.
    expect(screen.getByText("12.00–12.20")).toBeInTheDocument();

    // Per-question breakdown rows.
    expect(screen.getByText("Part A")).toBeInTheDocument();
    expect(screen.getByText("Part B")).toBeInTheDocument();

    // Student totals: complete rows show totals, incomplete shows dash.
    expect(screen.getByText("Amy First")).toBeInTheDocument();
    expect(screen.getAllByText("14.00").length).toBeGreaterThan(0);
    expect(screen.getByText("Cid Third")).toBeInTheDocument();
    expect(screen.getByText("Incomplete")).toBeInTheDocument();

    // CSV export link points at the authenticated endpoint.
    const csv = screen.getByRole("link", { name: "Download CSV" });
    expect(csv).toHaveAttribute(
      "href",
      "/api/v1/courses/c1/assignments/7/grading/review/export/",
    );
  });

  it("shows the empty state when nothing is fully graded", async () => {
    stubApi({
      ...REVIEW,
      complete_count: 0,
      totals: {
        count: 0,
        mean: null,
        median: null,
        stddev: null,
        min: null,
        max: null,
      },
      histogram: [],
    });
    renderApp();
    expect(
      await screen.findByText("No fully graded eligible submissions yet"),
    ).toBeInTheDocument();
    expect(screen.queryByText("Students")).not.toBeInTheDocument();
  });

  it("shows an error state when the review fetch fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() =>
        Promise.resolve(
          jsonResponse(
            { detail: "boom", code: "server_error", request_id: "t" },
            500,
          ),
        ),
      ),
    );
    renderApp();
    expect(
      await screen.findByText("Could not load review totals"),
    ).toBeInTheDocument();
  });
});
