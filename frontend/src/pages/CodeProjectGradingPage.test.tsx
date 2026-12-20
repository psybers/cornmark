import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CodeProjectGradingPage } from "./CodeProjectGradingPage";
import { ProjectManualGradePage } from "./ProjectManualGradePage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const MATRIX = {
  project_id: 2,
  results_revision: 4,
  version: { id: 12, version: 3 },
  tests: [
    { test_ref: "tests.py::test_parse", name: "test_parse", kind: "unit_test", points: "10.00", position: 1 },
  ],
  criteria: [
    { criterion_key: "style", name: "Style", max_points: "5.00", position: 1 },
  ],
  summary: { complete: 1, incomplete: 1, missing: 0, regrade_pending: 0 },
  rows: [
    {
      enrollment_id: 1,
      student_name: "Ada Learner",
      provider_user_id: "s1",
      enrollment_state: "active",
      group_id: null,
      state: "complete",
      selected_attempt_id: 7,
      attempt_number: 1,
      automated_total: "10.00",
      manual_total: "4.00",
      combined_total: "14.00",
      adjusted_total: "14.00",
      late: false,
      late_penalty: "0.00",
      complete: true,
      attempts_considered: 1,
      pending_regrade_attempts: 0,
      test_cells: [
        { test_ref: "tests.py::test_parse", state: "graded", status: "passed", score: "10.00", run_id: 70 },
      ],
      manual_cells: [
        { criterion_key: "style", state: "graded", score: "4.00", revision: 2, needs_regrade: false },
      ],
    },
    {
      enrollment_id: 2,
      student_name: "Grace Learner",
      provider_user_id: "s2",
      enrollment_state: "active",
      group_id: null,
      state: "incomplete",
      selected_attempt_id: 8,
      attempt_number: 1,
      automated_total: "8.00",
      manual_total: "0.00",
      combined_total: "8.00",
      adjusted_total: "8.00",
      late: false,
      late_penalty: "0.00",
      complete: false,
      attempts_considered: 1,
      pending_regrade_attempts: 0,
      test_cells: [
        { test_ref: "tests.py::test_parse", state: "graded", status: "failed", score: "8.00", run_id: 80 },
      ],
      manual_cells: [
        { criterion_key: "style", state: "ungraded", score: null, revision: 0, needs_regrade: false },
      ],
    },
  ],
};

const RESULTS = {
  attempt_id: 8,
  version: { id: 12, version: 3 },
  state: "completed",
  tests: [],
  manual_criteria: [
    {
      stable_key: "style",
      name: "Style",
      max_points: "5.00",
      position: 1,
      score: null,
      comment: "",
      score_revision: 0,
      graded_by_name: null,
      graded_by_email: null,
      graded_at: null,
      needs_regrade: false,
    },
  ],
  totals: {
    automated_total: "8.00",
    manual_total: "0.00",
    combined_total: "8.00",
    manual_complete: false,
    automated_complete: true,
    complete: false,
  },
};

function stubFetch(saveResponder?: () => Promise<Response>) {
  const requests: { url: string; method: string; body?: string }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "test-csrf" }));
    }
    const method = init?.method ?? "GET";
    requests.push({ url, method, body: typeof init?.body === "string" ? init.body : undefined });
    if (url === "/api/v1/courses/1/code-projects/2/grading-matrix/") {
      return Promise.resolve(jsonResponse(MATRIX));
    }
    if (url === "/api/v1/courses/1/code-projects/2/attempts/8/results/") {
      return Promise.resolve(jsonResponse(RESULTS));
    }
    if (url === "/api/v1/courses/1/code-projects/2/attempts/7/results/") {
      return Promise.resolve(
        jsonResponse({
          ...RESULTS,
          attempt_id: 7,
          manual_criteria: [
            {
              ...RESULTS.manual_criteria[0],
              score: "4.00",
              comment: "already graded",
              score_revision: 2,
            },
          ],
        }),
      );
    }
    if (url === "/api/v1/courses/1/code-projects/2/attempts/8/scores/style/" && method === "PUT") {
      if (saveResponder) return saveResponder();
      return Promise.resolve(jsonResponse({ criterion_key: "style", score: "4.50", comment: "clear", revision: 1 }));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderMatrix() {
  return render(
    <MemoryRouter initialEntries={["/courses/1/code-projects/2/grading"]}>
      <Routes>
        <Route
          path="/courses/:courseId/code-projects/:projectId/grading"
          element={<CodeProjectGradingPage />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

function ManualNavigationHarness() {
  const navigate = useNavigate();
  return (
    <>
      <button
        type="button"
        onClick={() =>
          navigate("/courses/1/code-projects/2/grading/criteria/style/attempts/7")
        }
      >
        Jump to attempt 7
      </button>
      <Routes>
        <Route
          path="/courses/:courseId/code-projects/:projectId/grading/criteria/:criterionKey/attempts/:attemptId"
          element={<ProjectManualGradePage />}
        />
      </Routes>
    </>
  );
}

function renderManual(
  path = "/courses/1/code-projects/2/grading/criteria/style/attempts/8",
) {
  return render(
    <MemoryRouter
      initialEntries={[path]}
    >
      <Routes>
        <Route
          path="/courses/:courseId/code-projects/:projectId/grading/criteria/:criterionKey/attempts/:attemptId"
          element={<ProjectManualGradePage />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => vi.unstubAllGlobals());

async function flushEffects() {
  await act(async () => {});
}


describe("CodeProjectGradingPage", () => {
  it("renders automated and manual matrix cells with focused grading links", async () => {
    stubFetch();
    renderMatrix();
    expect(await screen.findByRole("heading", { name: "Grading" })).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: grading code projects/ }),
    ).toHaveAttribute("href", "/help/code-projects-staff#grading");
    expect(screen.getByText("test_parse")).toBeInTheDocument();
    expect(screen.getByText("Style")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Style graded progress" })).toBeInTheDocument();
    expect(screen.getByText("Page 1 of 1 (2 submissions)")).toBeInTheDocument();
    expect(screen.getByText("14.00 pts")).toBeInTheDocument();
    expect(screen.getAllByText("10.00 pts").length).toBeGreaterThan(0);

    const student = screen.getByRole("link", { name: "Ada Learner" });
    expect(student).toHaveAttribute("href", "/courses/1/code-projects/2/submissions/7");
    const focused = screen.getByRole("link", { name: /^Grade .+, Style — currently Ungraded$/ });
    expect(focused).toHaveAttribute(
      "href",
      "/courses/1/code-projects/2/grading/criteria/style/attempts/8",
    );
  });

  it("filters to rows that need manual grading", async () => {
    stubFetch();
    renderMatrix();
    await screen.findByRole("heading", { name: "Grading" });
    await userEvent.selectOptions(screen.getByLabelText("Grading state"), "needs_manual");
    expect(screen.queryByRole("link", { name: "Ada Learner" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Grace Learner" })).toBeInTheDocument();
  });
});

describe("ProjectManualGradePage", () => {
  it("saves a manual score with the CAS revision and navigable student context", async () => {
    const requests = stubFetch();
    renderManual();
    expect(await screen.findByRole("heading", { name: "Style" })).toBeInTheDocument();
    expect(screen.getByText(/Grace Learner/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View entire project" })).toHaveAttribute(
      "href",
      "/courses/1/code-projects/2/submissions/8",
    );

    await userEvent.type(screen.getByLabelText("Score for Style"), "4.50");
    await userEvent.type(screen.getByLabelText("Comment for Style"), "clear");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      const put = requests.find(
        (r) => r.method === "PUT" && r.url.endsWith("/attempts/8/scores/style/"),
      );
      expect(put).toBeDefined();
      expect(JSON.parse(put!.body!)).toEqual({
        score: "4.50",
        comment: "clear",
        expected_revision: 0,
      });
    });
    expect(await screen.findByText("Saved.")).toBeInTheDocument();
  });

  it("removes the matrix return and exposes save shortcuts plus shortcut help", async () => {
    const requests = stubFetch();
    renderManual();

    expect(await screen.findByRole("heading", { name: "Style" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Back to matrix/i })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Shortcuts (?)" }));
    const dialog = await screen.findByRole("dialog", { name: "Keyboard shortcuts" });
    expect(dialog).toHaveTextContent("Previous / next student");
    expect(dialog).toHaveTextContent("Save and go to next ungraded student");
    await userEvent.click(screen.getByRole("button", { name: "Close keyboard shortcuts" }));

    const score = screen.getByLabelText("Score for Style");
    await userEvent.type(score, "4.50");
    await userEvent.type(screen.getByLabelText("Comment for Style"), "clear");
    const before = requests.filter((r) => r.method === "PUT").length;
    fireEvent.keyDown(score, { key: "s", ctrlKey: true });

    await waitFor(() => {
      expect(requests.filter((r) => r.method === "PUT").length).toBe(before + 1);
    });
  });

  it("navigates students with arrow and next-ungraded shortcuts", async () => {
    stubFetch();
    renderManual("/courses/1/code-projects/2/grading/criteria/style/attempts/7");

    expect(await screen.findByText(/Ada Learner/)).toBeInTheDocument();
    await flushEffects();
    fireEvent.keyDown(window, { key: "z" });
    expect(await screen.findByText(/Grace Learner/)).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(await screen.findByText(/Ada Learner/)).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(await screen.findByText(/Grace Learner/)).toBeInTheDocument();
  });

  it("confirms before discarding unsaved manual grading edits", async () => {
    stubFetch();
    renderManual();

    expect(await screen.findByText(/Grace Learner/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Score for Style"), "4");
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);

    await userEvent.click(screen.getByRole("link", { name: "View entire project" }));
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(confirmSpy).toHaveBeenCalledWith("Discard unsaved manual grading changes?");
    expect(screen.getByText(/Grace Learner/)).toBeInTheDocument();

    confirmSpy.mockReturnValue(true);
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(await screen.findByText(/Ada Learner/)).toBeInTheDocument();
    confirmSpy.mockRestore();
  });

  it("does not advance past edits made while save-and-next is in flight", async () => {
    let resolveSave!: (response: Response) => void;
    const saveResponse = new Promise<Response>((resolve) => {
      resolveSave = resolve;
    });
    const requests = stubFetch(() => saveResponse);
    renderManual();

    expect(await screen.findByText(/Grace Learner/)).toBeInTheDocument();
    const score = screen.getByLabelText("Score for Style");
    await userEvent.type(score, "4");
    const saveNext = screen.getByRole("button", { name: "Save & next ungraded" });
    // Emphasis variant: neutral dark, distinct from the primary Save button.
    expect(saveNext).toHaveClass("bg-slate-700");
    expect(saveNext).not.toHaveClass("bg-sky-700");
    await userEvent.click(saveNext);
    await waitFor(() => {
      expect(requests.some((r) => r.method === "PUT")).toBe(true);
    });

    await userEvent.type(score, "5");
    resolveSave(jsonResponse({ criterion_key: "style", score: "4", comment: "", revision: 1 }));

    expect(await screen.findByText("Saved.")).toBeInTheDocument();
    expect(screen.getByText(/Grace Learner/)).toBeInTheDocument();
    expect(screen.queryByText(/Ada Learner/)).not.toBeInTheDocument();
    expect(screen.getByLabelText("Score for Style")).toHaveValue("45");
  });

  it("ignores stale attempt responses during fast manual-entry navigation", async () => {
    const pending = new Map<number, (response: Response) => void>();
    const requested: string[] = [];
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "test-csrf" }));
      }
      requested.push(url);
      if (url === "/api/v1/courses/1/code-projects/2/grading-matrix/") {
        return Promise.resolve(jsonResponse(MATRIX));
      }
      for (const id of [7, 8]) {
        if (url === `/api/v1/courses/1/code-projects/2/attempts/${id}/results/`) {
          return new Promise<Response>((resolve) => pending.set(id, resolve));
        }
      }
      return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <MemoryRouter
        initialEntries={["/courses/1/code-projects/2/grading/criteria/style/attempts/8"]}
      >
        <ManualNavigationHarness />
      </MemoryRouter>,
    );

    await waitFor(() =>
      expect(requested).toContain("/api/v1/courses/1/code-projects/2/attempts/8/results/"),
    );
    await userEvent.click(screen.getByRole("button", { name: "Jump to attempt 7" }));
    expect(await screen.findByText("Loading manual entry…")).toBeInTheDocument();

    const results7 = {
      ...RESULTS,
      attempt_id: 7,
      manual_criteria: [
        {
          ...RESULTS.manual_criteria[0],
          score: "1.00",
          comment: "attempt seven",
          score_revision: 3,
        },
      ],
    };
    pending.get(7)!(jsonResponse(results7));
    expect(await screen.findByText(/Ada Learner/)).toBeInTheDocument();
    expect(screen.getByLabelText("Score for Style")).toHaveValue("1.00");

    pending.get(8)!(jsonResponse(RESULTS));
    await waitFor(() => {
      expect(screen.getByText(/Ada Learner/)).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "View entire project" })).toHaveAttribute(
        "href",
        "/courses/1/code-projects/2/submissions/7",
      );
      expect(screen.getByLabelText("Score for Style")).toHaveValue("1.00");
      expect(screen.getByLabelText("Comment for Style")).toHaveValue("attempt seven");
    });
  });
});
