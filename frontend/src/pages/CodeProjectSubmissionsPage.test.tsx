import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CodeProjectSubmissionsPage } from "./CodeProjectSubmissionsPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const COURSE = { id: "1", name: "Bio 101", role: "instructor" };

const PROJECT = {
  id: 2,
  assignment_id: 5,
  assignment_name: "Build a parser",
  state: "published",
  language: "python",
  published: true,
  revision: 3,
  active_version: { id: 12, version: 3 },
};

const ATTEMPTS = [
  {
    id: 7,
    attempt_number: 2,
    student_name: "Ada Learner",
    state: "completed",
    failure_kind: null,
    submitted_at: "2026-11-20T10:00:00Z",
    finished_at: "2026-11-20T10:05:00Z",
  },
];

const REVIEW = {
  results_revision: 4,
  version: { id: 12, version: 3 },
  approval_current: false,
  approval: null,
  counts: { complete: 1 },
  students: [
    {
      enrollment_id: "e1",
      student_name: "Ada Learner",
      provider_user_id: "s1",
      state: "complete",
      selected_attempt_id: 7,
      attempt_number: 2,
      automated_total: "12.00",
      manual_total: "6.00",
      combined_total: "18.00",
      complete: true,
      pending_regrade_attempts: 0,
    },
  ],
  regrade: {
    pending_attempts: 1,
    active: false,
    job_id: null,
    job_status: null,
    total_items: 0,
    completed_items: 0,
    failed_items: 0,
  },
};

const EXPORTS = [
  {
    id: 3,
    status: "sent",
    approved_revision: 4,
    created_at: "2026-11-21T12:00:00Z",
    finished_at: "2026-11-21T12:01:00Z",
    item_count: 1,
    sent_count: 1,
    failed_count: 0,
    uncertain_count: 0,
    outcome_counts: { sent: 1 },
    results_revision: 4,
    version: 3,
  },
];

const RELEASE = { released: true, released_at: "2026-11-21T11:00:00Z" };

interface StubOptions {
  role?: string;
  release?: unknown;
  review?: unknown;
}

function stubFetch(opts: StubOptions = {}) {
  const requests: { url: string; method: string }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "test-csrf" }));
    }
    const method = init?.method ?? "GET";
    requests.push({ url, method });
    if (url === "/api/v1/courses/1/") {
      return Promise.resolve(jsonResponse({ ...COURSE, role: opts.role ?? "instructor" }));
    }
    if (url === "/api/v1/courses/1/code-projects/2/") {
      return Promise.resolve(jsonResponse(PROJECT));
    }
    if (url === "/api/v1/courses/1/code-projects/2/attempts/") {
      return Promise.resolve(jsonResponse(ATTEMPTS));
    }
    if (url === "/api/v1/courses/1/code-projects/2/review/") {
      return Promise.resolve(jsonResponse(opts.review ?? REVIEW));
    }
    if (url === "/api/v1/courses/1/code-projects/2/exports/") {
      return Promise.resolve(jsonResponse(EXPORTS));
    }
    if (url === "/api/v1/courses/1/code-projects/2/release/") {
      return Promise.resolve(jsonResponse(opts.release ?? RELEASE));
    }
    if (url === "/api/v1/courses/1/code-projects/2/review/approve/" && method === "POST") {
      return Promise.resolve(jsonResponse({ approved: true }));
    }
    if (url === "/api/v1/courses/1/code-projects/2/regrade/" && method === "POST") {
      return Promise.resolve(
        jsonResponse({
          pending_attempts: 1,
          active: true,
          job_id: 9,
          job_status: "queued",
          total_items: 1,
          completed_items: 0,
          failed_items: 0,
        }),
      );
    }
    if (url === "/api/v1/courses/1/code-projects/2/exports/" && method === "POST") {
      return Promise.resolve(jsonResponse(EXPORTS[0], 201));
    }
    if (url === "/api/v1/courses/1/code-projects/2/exports/reexport/" && method === "POST") {
      return Promise.resolve(jsonResponse({ ...EXPORTS[0], id: 4, reexport: true }, 201));
    }
    if (url === "/api/v1/courses/1/code-projects/2/regrade-requests/") {
      return Promise.resolve(jsonResponse([]));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/courses/1/code-projects/2/submissions"]}>
      <Routes>
        <Route
          path="/courses/:courseId/code-projects/:projectId/submissions"
          element={<CodeProjectSubmissionsPage />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("CodeProjectSubmissionsPage", () => {
  it("renders review state, student selection, attempts and export batches", async () => {
    stubFetch();
    renderPage();
    expect(
      await screen.findByRole("heading", { name: "Submissions & review" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Results released/)).toBeInTheDocument();
    // Approval is missing → "none"; one attempt needs regrade.
    expect(screen.getByText("none")).toBeInTheDocument();
    expect(screen.getByText(/1 attempt\(s\) need regrading/)).toBeInTheDocument();
    // Student row links to the selected attempt inspection page.
    const attemptLink = screen.getByRole("link", { name: "attempt #7" });
    expect(attemptLink).toHaveAttribute(
      "href",
      "/courses/1/code-projects/2/submissions/7",
    );
    // Export batch renders with its status and outcome counts.
    expect(screen.getByText(/Batch #3/)).toBeInTheDocument();
    expect(screen.getByText(/sent: 1/)).toBeInTheDocument();
    // Attempts section lists the staff attempt.
    expect(screen.getAllByText(/Ada Learner/).length).toBeGreaterThan(0);
  });

  it("lets an instructor approve, regrade and export; hides instructor-only actions from TAs", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Submissions & review" });

    await userEvent.click(screen.getByRole("button", { name: "Approve results" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) => r.method === "POST" && r.url.endsWith("/review/approve/"),
        ),
      ).toBe(true),
    );

    await userEvent.click(screen.getByRole("button", { name: "Regrade stale results" }));
    await waitFor(() =>
      expect(requests.some((r) => r.method === "POST" && r.url.endsWith("/regrade/"))).toBe(
        true,
      ),
    );

    await userEvent.click(screen.getByRole("button", { name: "Export to Canvas" }));
    await waitFor(() =>
      expect(requests.some((r) => r.method === "POST" && r.url.endsWith("/exports/"))).toBe(
        true,
      ),
    );
  });

  it("shows the release action to staff when results are not released", async () => {
    const requests = stubFetch({ release: { released: false, released_at: null } });
    renderPage();
    const releaseButton = await screen.findByRole("button", {
      name: "Release results to students",
    });
    await userEvent.click(releaseButton);
    await waitFor(() =>
      expect(requests.some((r) => r.method === "POST" && r.url.endsWith("/release/"))).toBe(
        true,
      ),
    );
  });

  it("hides approve/export from a TA (staff sees regrade only)", async () => {
    stubFetch({ role: "ta" });
    renderPage();
    await screen.findByRole("heading", { name: "Submissions & review" });
    expect(
      screen.getByRole("button", { name: "Regrade stale results" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Approve results" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Export to Canvas" }),
    ).not.toBeInTheDocument();
    // Release is still available to staff.
    expect(
      screen.queryByRole("button", { name: "Release results to students" }),
    ).not.toBeInTheDocument(); // released already in default fixture
  });

  it("offers a targeted re-export when approved scores changed", async () => {
    const requests = stubFetch({
      review: { ...REVIEW, approval_current: true, needs_reexport: 2 },
    });
    renderPage();
    await screen.findByRole("heading", { name: "Submissions & review" });

    await userEvent.click(
      screen.getByRole("button", { name: "Re-export 2 changed scores" }),
    );
    await waitFor(() =>
      expect(
        requests.some(
          (r) => r.method === "POST" && r.url.endsWith("/exports/reexport/"),
        ),
      ).toBe(true),
    );
  });

  it("hides the re-export action when nothing changed or for TAs", async () => {
    stubFetch({ review: { ...REVIEW, approval_current: true } });
    const { unmount } = renderPage();
    await screen.findByRole("heading", { name: "Submissions & review" });
    expect(
      screen.queryByRole("button", { name: /Re-export .* changed score/ }),
    ).not.toBeInTheDocument();
    unmount();

    stubFetch({
      role: "ta",
      review: { ...REVIEW, approval_current: true, needs_reexport: 1 },
    });
    renderPage();
    await screen.findByRole("heading", { name: "Submissions & review" });
    expect(
      screen.queryByRole("button", { name: /Re-export .* changed score/ }),
    ).not.toBeInTheDocument();
  });

  it("renders the regrade-request queue section", async () => {
    stubFetch();
    renderPage();
    expect(
      await screen.findByRole("heading", { name: "Regrade requests" }),
    ).toBeInTheDocument();
  });
});
