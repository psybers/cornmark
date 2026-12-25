import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CodeProjectAttemptPage } from "./CodeProjectAttemptPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const COURSE = { id: "1", name: "Bio 101", role: "instructor" };

const PROJECT = { id: 2, assignment_name: "Program 1" };

const ATTEMPT = {
  id: 7,
  attempt_number: 2,
  student_name: "Ada Learner",
  state: "completed",
  failure_kind: null,
  failure_detail: "",
  project_version: 3,
  requirements_text: "",
  submitted_at: "2026-11-20T10:00:00Z",
  finished_at: "2026-11-20T10:05:00Z",
  archive_checksum: "abc",
};

const RESULTS = {
  attempt_id: 7,
  version: { id: 12, version: 3 },
  state: "completed",
  tests: [
    {
      id: 31,
      name: "unit suite",
      kind: "unit_test",
      test_ref: "unit-suite",
      points: "12.00",
      status: "passed",
      score: "12.00",
      details: {
        exit_code: 0,
        stdout: "3 passed",
        stderr: "",
        cases: [
          { name: "test_ok", status: "passed" },
          { name: "test_bad", status: "failed" },
        ],
      },
    },
  ],
  manual_criteria: [
    {
      stable_key: "11111111-1111-1111-1111-111111111111",
      name: "style",
      max_points: "8.00",
      position: 0,
      score: "6.00",
      comment: "Mostly clean",
      score_revision: 2,
      graded_by_name: "Ivy Instructor",
      graded_by_email: "instructor@example.com",
      graded_at: "2026-11-21T09:00:00Z",
      needs_regrade: false,
    },
  ],
  totals: {
    automated_total: "12.00",
    manual_total: "6.00",
    combined_total: "18.00",
    manual_complete: true,
    automated_complete: true,
    complete: true,
  },
};

const SCORES = RESULTS.manual_criteria;

const FILES = {
  files: [{ path: "solution.py", size: 24, text: "def main():\n    return 1\n" }],
};

const ANNOTATIONS = [
  {
    id: 9,
    attempt_id: 7,
    file_path: "solution.py",
    start_offset: 0,
    end_offset: 3,
    body: "Nice start.",
    revision: 1,
    author_name: "TA One",
    author_email: "ta@example.com",
    deleted: false,
    created_at: "2026-11-21T10:00:00Z",
  },
  {
    id: 10,
    attempt_id: 7,
    file_path: "solution.py",
    start_offset: 16,
    end_offset: 22,
    body: "Magic return.",
    revision: 1,
    author_name: "TA Two",
    author_email: "ta2@example.com",
    deleted: false,
    created_at: "2026-11-21T10:05:00Z",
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
    pending_attempts: 0,
    active: false,
    job_id: null,
    job_status: null,
    total_items: 0,
    completed_items: 0,
    failed_items: 0,
  },
};

const REGRADE_DETAIL = {
  id: 21,
  status: "pending",
  reason: "This criterion should have earned full credit.",
  resolution_note: "",
  target_kind: "criterion",
  target_ref: "11111111-1111-1111-1111-111111111111",
  target_label: "style",
  student_label: "Ada Learner",
  attempt: { id: 7, attempt_number: 2 },
  group: null,
  version: { id: 12, version: 3 },
  previous_request_id: null,
  rerun_item_status: null,
  resolved_by_email: null,
  resolved_at: null,
  created_at: "2026-11-22T10:00:00Z",
  updated_at: "2026-11-22T10:00:00Z",
  target: {
    superseded: false,
    version_id: 12,
    version: 3,
    criterion_present: true,
    test_present: false,
    score: {
      id: 88,
      score: "6.00",
      comment: "Minor issues",
      revision: 2,
      last_grader_email: "ta@example.com",
    },
    run: null,
  },
  events: [],
};

const DEBUG = {
  request_id: "attempt-7",
  kind: "evaluate",
  language: "python",
  runtime_version: "3.13",
  recorded_at: "2026-11-21T10:04:00Z",
  status: "ok",
  image: "cornmark-runner-sandbox:py3.13",
  runtime: "runsc",
  resolved_requirements: "requests==2.31.0\n",
  timing: { package_seconds: 1.5, execution_seconds: 0.25 },
  package_seconds: 1.5,
  execution_seconds: 0.25,
  total_seconds: 2.1,
  containers: [
    {
      stage: "exec",
      name: "cornmark-exec-abc123",
      image: "cornmark-runner-sandbox:py3.13",
      exit_code: 0,
      timed_out: false,
      duration_seconds: 0.24,
      stdout: JSON.stringify({
        ok: true,
        resolved_requirements: "requests==2.31.0\n",
        tests: [
          {
            id: "t1",
            kind: "function",
            file: "solution.py",
            target_function: "test",
            cases: [
              {
                arguments: ["5", "7"],
                exit_code: 0,
                stdout: "working\n",
                stderr: "",
                timed_out: false,
                output_exceeded: false,
                spawn_error: null,
                truncated: false,
                worker: { ok: true, result: { t: "int", v: 42 } },
              },
            ],
          },
        ],
      }),
      stderr: "",
      inspect: { runtime: "runsc", memory: 536870912, network_mode: "none" },
    },
  ],
};

function stubFetch(
  attempt: unknown = ATTEMPT,
  debug: unknown = DEBUG,
  annotations: unknown[] = ANNOTATIONS,
  files: unknown = FILES,
  regradeDetail: unknown = REGRADE_DETAIL,
) {
  const requests: { url: string; method: string; body: unknown }[] = [];
  let retried = false;
  const currentAnnotations = annotations.map((a) => ({
    ...(a as Record<string, unknown>),
  }));
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "test-csrf" }));
    }
    const method = init?.method ?? "GET";
    let body: unknown;
    if (typeof init?.body === "string") {
      try {
        body = JSON.parse(init.body);
      } catch {
        body = init.body;
      }
    }
    requests.push({ url, method, body });
    const base = "/api/v1/courses/1/code-projects/2/attempts/7";
    if (url === "/api/v1/courses/1/") return Promise.resolve(jsonResponse(COURSE));
    if (url === "/api/v1/courses/1/code-projects/2/") {
      return Promise.resolve(jsonResponse(PROJECT));
    }
    const pendingAttempt = { ...(attempt as object), state: "pending", failure_kind: null };
    if (url === `${base}/` && method === "GET") {
      return Promise.resolve(jsonResponse(retried ? pendingAttempt : attempt));
    }
    if (url === `${base}/retry/` && method === "POST") {
      retried = true;
      return Promise.resolve(jsonResponse(pendingAttempt));
    }
    if (url === `${base}/results/`) return Promise.resolve(jsonResponse(RESULTS));
    if (url === `${base}/debug/`) {
      if (debug === null) {
        return Promise.resolve(
          jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404),
        );
      }
      return Promise.resolve(jsonResponse(debug));
    }
    if (url === `${base}/scores/`) return Promise.resolve(jsonResponse(SCORES));
    if (url === `${base}/files/`) return Promise.resolve(jsonResponse(files));
    if (url === `${base}/annotations/` && method === "GET") {
      return Promise.resolve(jsonResponse(currentAnnotations));
    }
    if (url === `${base}/annotations/` && method === "POST") {
      const created = { ...ANNOTATIONS[0], id: 11, ...((body as object) ?? {}) };
      currentAnnotations.push(created);
      return Promise.resolve(jsonResponse(created, 201));
    }
    if (url.startsWith(`${base}/scores/`) && method === "PUT") {
      return Promise.resolve(jsonResponse({ ...SCORES[0], score: "7.00" }));
    }
    if (url.startsWith(`${base}/annotations/`) && method === "PATCH") {
      return Promise.resolve(jsonResponse({ ...ANNOTATIONS[0], body: "Updated." }));
    }
    if (url.startsWith(`${base}/annotations/`) && method === "DELETE") {
      return Promise.resolve(jsonResponse({ ...ANNOTATIONS[0], deleted: true }));
    }
    if (url === "/api/v1/courses/1/code-projects/2/regrade-requests/21/resolve/" && method === "POST") {
      const outcome =
        typeof (body as { outcome?: unknown })?.outcome === "string"
          ? ((body as { outcome: string }).outcome)
          : "upheld";
      return Promise.resolve(
        jsonResponse({
          ...REGRADE_DETAIL,
          status: outcome === "reexecute" ? "pending" : outcome,
          resolution_note:
            typeof (body as { note?: unknown })?.note === "string"
              ? (body as { note: string }).note
              : "",
          resolved_by_email: "grader@example.com",
          resolved_at: "2026-11-23T00:00:00Z",
          updated_at: "2026-11-23T00:00:00Z",
          rerun_item_status: outcome === "reexecute" ? "queued" : null,
          events:
            outcome === "reexecute"
              ? [
                  {
                    id: 5,
                    kind: "rerun",
                    created_at: "2026-11-23T00:00:00Z",
                    payload: {},
                  },
                ]
              : [],
          target: {
            ...REGRADE_DETAIL.target,
            score:
              outcome === "adjusted"
                ? { ...(REGRADE_DETAIL.target.score as object), score: "8.00", revision: 3 }
                : REGRADE_DETAIL.target.score,
          },
        }),
      );
    }
    if (url === "/api/v1/courses/1/code-projects/2/regrade-requests/21/") {
      return Promise.resolve(jsonResponse(regradeDetail));
    }
    if (url === "/api/v1/courses/1/code-projects/2/review/") {
      return Promise.resolve(jsonResponse(REVIEW));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderPage(path = "/courses/1/code-projects/2/submissions/7") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route
          path="/courses/:courseId/code-projects/:projectId/submissions/:attemptId"
          element={<CodeProjectAttemptPage />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("CodeProjectAttemptPage", () => {
  it("renders attempt header, automated runs, manual criteria, source and annotations", async () => {
    stubFetch();
    renderPage();
    expect(
      await screen.findByRole("heading", { name: /Ada Learner — attempt 2/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: inspecting project attempts/ }),
    ).toHaveAttribute("href", "/help/code-project-submissions#inspecting-an-attempt");
    expect(await screen.findByText(/selected for review/)).toBeInTheDocument();
    expect(screen.getByText(/Program 1/)).toBeInTheDocument();
    // Run row expands to show bounded output (a11y: aria-expanded).
    const runButton = screen.getByRole("button", { name: /unit suite/ });
    expect(runButton).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(runButton);
    expect(runButton).toHaveAttribute("aria-expanded", "true");
    expect(await screen.findByText("3 passed")).toBeInTheDocument();
    // Per-case outcomes render with name + status.
    expect(await screen.findByText(/test_ok — passed/)).toBeInTheDocument();
    expect(screen.getByText(/test_bad — failed/)).toBeInTheDocument();
    // Manual criterion row with labeled inputs (a11y). The narrow
    // stacked layout also renders persistent visible labels associated
    // with the same inputs.
    const scoreInput = screen.getByLabelText("Manual score for style");
    const commentInput = screen.getByLabelText("Manual comment for style");
    expect(scoreInput).toHaveValue("6.00");
    expect(commentInput).toHaveValue("Mostly clean");
    expect(scoreInput.id).toBe("score-11111111-1111-1111-1111-111111111111");
    expect(commentInput.id).toBe("comment-11111111-1111-1111-1111-111111111111");
    expect(document.querySelector(`label[for="${scoreInput.id}"]`)).toHaveTextContent("Manual score");
    expect(document.querySelector(`label[for="${commentInput.id}"]`)).toHaveTextContent("Manual comment");
    // The table keeps the A11Y-20 named scroll region at wider widths. In
    // jsdom it fits without clipping, so the dynamic tab stop is inert.
    const manualRegion = screen.getByRole("region", { name: "Manual criteria table" });
    expect(manualRegion).not.toHaveAttribute("tabindex");
    expect(manualRegion.querySelector("table")).toHaveClass("max-sm:block");
    // Source file + existing annotation render.
    expect(await screen.findByText("Nice start.")).toBeInTheDocument();
    expect(screen.getByText(/TA One/)).toBeInTheDocument();
    expect(screen.queryByText(/ta@example\.com/)).not.toBeInTheDocument();
    // The annotated char range is highlighted in the named source region. In jsdom it fits without clipping, so the dynamic A11Y-20 tab stop is correctly absent; overflow-dependent focus is covered by ScrollRegion tests.
    const sourceRegion = screen.getByRole("region", { name: "Source code: solution.py" });
    expect(sourceRegion).not.toHaveAttribute("tabindex");
    const sourceDescriptionId = sourceRegion.getAttribute("aria-describedby");
    expect(sourceDescriptionId).toBeTruthy();
    expect(document.getElementById(sourceDescriptionId!)).toHaveTextContent(
      "scrolled with the keyboard",
    );
    const mark = document.querySelector("mark");
    expect(mark?.textContent).toBe("def");
    expect(mark).toHaveAttribute("tabindex", "0");
    // The annotation list shows file + line/char location.
    expect(
      screen.getByText(/solution\.py · line 1, chars 1–3/),
    ).toBeInTheDocument();
    // Source archive download link present.
    expect(screen.getByRole("link", { name: "Download source archive" })).toHaveAttribute(
      "href",
      "/api/v1/courses/1/code-projects/2/attempts/7/source/",
    );
  });

  it("shows the linked regrade request and marks the disputed criterion", async () => {
    stubFetch();
    renderPage("/courses/1/code-projects/2/submissions/7?regrade_request=21");

    expect(await screen.findByText("Regrade request #21")).toBeInTheDocument();
    expect(
      screen.getByText("This criterion should have earned full credit."),
    ).toBeInTheDocument();
    expect(screen.getByText(/Criterion: style/)).toBeInTheDocument();
    expect(screen.getAllByText("regrade request").length).toBeGreaterThan(0);
  });

  it("rejects a regrade request for a different attempt", async () => {
    stubFetch(ATTEMPT, DEBUG, ANNOTATIONS, FILES, {
      ...REGRADE_DETAIL,
      attempt: { id: 99, attempt_number: 1 },
    });
    renderPage("/courses/1/code-projects/2/submissions/7?regrade_request=21");

    expect(
      await screen.findByText(
        "This regrade request belongs to a different attempt.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText("Regrade request #21")).not.toBeInTheDocument();
  });

  it("marks the disputed automated test for test-kind requests", async () => {
    stubFetch(ATTEMPT, DEBUG, ANNOTATIONS, FILES, {
      ...REGRADE_DETAIL,
      target_kind: "test",
      target_ref: "unit-suite",
      target_label: "unit suite",
    });
    renderPage("/courses/1/code-projects/2/submissions/7?regrade_request=21");

    expect(await screen.findByText("Regrade request #21")).toBeInTheDocument();
    expect(screen.getByText(/Test: unit suite/)).toBeInTheDocument();
    expect(screen.getAllByText("regrade request")).toHaveLength(1);
  });

  it("resolves a pending regrade request from the attempt view", async () => {
    const requests = stubFetch();
    renderPage("/courses/1/code-projects/2/submissions/7?regrade_request=21");
    expect(await screen.findByText("Regrade request #21")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Resolve" }));
    await userEvent.selectOptions(screen.getByLabelText("Outcome"), "adjusted");
    await userEvent.type(screen.getByLabelText("Score"), "8.00");
    await userEvent.type(
      screen.getByLabelText(/Resolution note/),
      "Full credit restored.",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Resolve request" }),
    );

    await waitFor(() => {
      const resolve = requests.find(
        (r) =>
          r.method === "POST" &&
          r.url.endsWith("/regrade-requests/21/resolve/"),
      );
      expect(resolve?.body).toMatchObject({
        outcome: "adjusted",
        note: "Full credit restored.",
        expected_revision: 2,
        score: "8.00",
      });
    });
    expect(await screen.findByText("Adjusted")).toBeInTheDocument();
    expect(screen.getByText("Full credit restored.")).toBeInTheDocument();
  });

  it("queues a forced re-run for test-kind regrade requests", async () => {
    const requests = stubFetch(ATTEMPT, DEBUG, ANNOTATIONS, FILES, {
      ...REGRADE_DETAIL,
      target_kind: "test",
      target_ref: "unit-suite",
      target_label: "unit suite",
    });
    renderPage("/courses/1/code-projects/2/submissions/7?regrade_request=21");
    expect(await screen.findByText("Regrade request #21")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Resolve" }));
    // Test-kind requests default to the re-execute outcome.
    await userEvent.type(
      screen.getByLabelText(/Resolution note/),
      "Re-run please.",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Resolve request" }),
    );

    await waitFor(() => {
      const resolve = requests.find(
        (r) =>
          r.method === "POST" &&
          r.url.endsWith("/regrade-requests/21/resolve/"),
      );
      expect(resolve?.body).toMatchObject({
        outcome: "reexecute",
        note: "Re-run please.",
      });
    });
    // The request stays pending and the banner shows the queued re-run.
    expect(await screen.findByText("Pending")).toBeInTheDocument();
    expect(
      await screen.findByText(/Forced re-run: queued/),
    ).toBeInTheDocument();
  });

  it("refreshes the regrade request after saving a manual score", async () => {
    const requests = stubFetch();
    renderPage("/courses/1/code-projects/2/submissions/7?regrade_request=21");
    await screen.findByText("Regrade request #21");

    const scoreInput = await screen.findByLabelText("Manual score for style");
    await userEvent.clear(scoreInput);
    await userEvent.type(scoreInput, "7.00");
    const row = scoreInput.closest("tr")!;
    await userEvent.click(row.querySelector("button")!);

    await waitFor(() => {
      const gets = requests.filter(
        (r) => r.method === "GET" && r.url.includes("/regrade-requests/21/"),
      );
      expect(gets.length).toBeGreaterThanOrEqual(2);
    });
  });

  it("renders nested source paths as a directory tree", async () => {
    stubFetch(ATTEMPT, DEBUG, ANNOTATIONS, {
      files: [
        { path: "pkg/__init__.py", size: 0, text: "" },
        { path: "pkg/util.py", size: 26, text: "def helper():\n    return 2\n" },
        { path: "main.py", size: 24, text: "def main():\n    return 1\n" },
      ],
    });
    renderPage();
    // Directory rows and basenames render; full paths are accessible names.
    expect(await screen.findByText("pkg/")).toBeInTheDocument();
    const initButton = screen.getByRole("button", { name: "pkg/__init__.py" });
    expect(initButton).toHaveAttribute("title", "pkg/__init__.py");
    const utilButton = screen.getByRole("button", { name: "pkg/util.py" });
    expect(utilButton).toHaveAttribute("title", "pkg/util.py");
    // Clicking a nested file selects it (selected-row styling).
    await userEvent.click(utilButton);
    expect(utilButton.className).toContain("bg-sky-100");
  });

  it("saves a manual score with the criterion revision (CAS)", async () => {
    const requests = stubFetch();
    renderPage();
    const scoreInput = await screen.findByLabelText("Manual score for style");
    await userEvent.clear(scoreInput);
    await userEvent.type(scoreInput, "7.00");
    // There are two "Save" buttons (score row + possibly annotation edit);
    // scope to the criterion row via the input's row.
    const row = scoreInput.closest("tr")!;
    await userEvent.click(row.querySelector("button")!);
    await waitFor(() => {
      const put = requests.find(
        (r) =>
          r.method === "PUT" &&
          r.url.includes("/scores/11111111-1111-1111-1111-111111111111/"),
      );
      expect(put).toBeDefined();
      expect(put?.body).toMatchObject({
        score: "7.00",
        comment: "Mostly clean",
        expected_revision: 2,
      });
    });
  });

  it("edits and deletes an annotation with revision checks", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Nice start.");
    const card = screen.getByText("Nice start.").closest("li")!;
    const editButton = within(card).getByRole("button", { name: /^Edit annotation at/ });
    await userEvent.click(editButton);
    const editDialog = await screen.findByRole("dialog", {
      name: /Editing annotation/,
    });
    const editInput = within(editDialog).getByDisplayValue("Nice start.");
    await userEvent.clear(editInput);
    await userEvent.type(editInput, "Updated note.");
    await userEvent.click(
      within(editDialog).getByRole("button", { name: "Save" }),
    );
    await waitFor(() => {
      const patch = requests.find(
        (r) => r.method === "PATCH" && r.url.includes("/annotations/9/"),
      );
      expect(patch).toBeDefined();
      expect(patch?.body).toMatchObject({ body: "Updated note.", expected_revision: 1 });
    });
    await waitFor(() => {
      expect(editButton).toHaveFocus();
    });
    await userEvent.click(
      within(card).getByRole("button", { name: /^Delete annotation at/ }),
    );
    await waitFor(() => {
      const del = requests.find(
        (r) => r.method === "DELETE" && r.url.includes("/annotations/9/"),
      );
      expect(del).toBeDefined();
    });
    const annotationsHeading = screen.getByRole("heading", { name: /^Annotations \(/ });
    await waitFor(() => {
      expect(annotationsHeading).toHaveFocus();
    });
    expect(screen.getByText("Annotation deleted.")).toBeInTheDocument();
  });

  it("shows Retry attempt for refunded failures and posts to the retry endpoint", async () => {
    const infraAttempt = {
      ...ATTEMPT,
      state: "failed",
      failure_kind: "infrastructure",
      failure_detail: "runner unreachable",
    };
    const requests = stubFetch(infraAttempt);
    renderPage();
    const retryButton = await screen.findByRole("button", { name: "Retry attempt" });
    await userEvent.click(retryButton);
    await waitFor(() => {
      const post = requests.find(
        (r) =>
          r.method === "POST" &&
          r.url === "/api/v1/courses/1/code-projects/2/attempts/7/retry/",
      );
      expect(post).toBeDefined();
    });
    // After a successful retry the attempt reloads and shows pending.
    await waitFor(() => {
      expect(
        screen.queryByRole("button", { name: "Retry attempt" }),
      ).not.toBeInTheDocument();
    });
    expect(await screen.findByText("pending")).toBeInTheDocument();
  });

  it("shows Retry attempt for dependency-resolution failures", async () => {
    stubFetch({
      ...ATTEMPT,
      state: "failed",
      failure_kind: "dependency_resolution",
      failure_detail: "pip could not resolve requirements",
    });
    renderPage();
    expect(
      await screen.findByRole("button", { name: "Retry attempt" }),
    ).toBeInTheDocument();
  });

  it("hides Retry attempt for deterministic failures", async () => {
    stubFetch({ ...ATTEMPT, state: "failed", failure_kind: "invalid_source" });
    renderPage();
    await screen.findByText("failed (invalid source)");
    expect(screen.queryByRole("button", { name: "Retry attempt" })).not.toBeInTheDocument();
  });

  it("opens the debug dialog with stage, timing and logs", async () => {
    stubFetch();
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Debug" }));
    const dialog = await screen.findByRole("dialog", { name: /Debug — attempt/ });
    expect(dialog).toBeInTheDocument();
    // Fetch hit the staff debug endpoint for this attempt.
    expect(
      await within(dialog).findByText("exec stage"),
    ).toBeInTheDocument();
    expect(within(dialog).getAllByText("exit 0").length).toBeGreaterThan(0);
    expect(within(dialog).getAllByText(/runsc/).length).toBeGreaterThan(0);
    // Resolved requirements + collapsible container logs.
    expect(within(dialog).getByText("Resolved requirements")).toBeInTheDocument();
    await userEvent.click(within(dialog).getByText("Container logs"));
    // Exec stdout is rendered as a structured harness report, not raw JSON.
    expect(
      await within(dialog).findByText("Harness result — 1 test"),
    ).toBeInTheDocument();
    expect(within(dialog).getByText("solution.py")).toBeInTheDocument();
    expect(within(dialog).getByText("test(5, 7)")).toBeInTheDocument();
    expect(within(dialog).getByText(/=\s*42/)).toBeInTheDocument();
    expect(within(dialog).queryByText(/"ok":\s*true/)).not.toBeInTheDocument();
    // Pressing the backdrop closes the dialog.
    fireEvent.mouseDown(dialog);
    expect(screen.getByRole("dialog", { name: /Debug — attempt/ })).toBeInTheDocument();
    fireEvent.mouseDown(dialog.parentElement as HTMLElement);
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
  });

  it("shows a graceful notice when no debug record exists", async () => {
    stubFetch(ATTEMPT, null);
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Debug" }));
    const dialog = await screen.findByRole("dialog", { name: /Debug — attempt/ });
    expect(
      await within(dialog).findByText(/No debug record is available/),
    ).toBeInTheDocument();
  });

  it("debug dialog moves focus inside on open and restores it to the opener on close", async () => {
    stubFetch();
    renderPage();
    const opener = await screen.findByRole("button", { name: "Debug" });
    opener.focus();
    await userEvent.click(opener);
    const dialog = await screen.findByRole("dialog", { name: /Debug — attempt/ });

    // Focus starts inside the dialog and Tab stays trapped within it.
    expect(dialog.contains(document.activeElement)).toBe(true);
    const closeButton = within(dialog).getByRole("button", {
      name: "Close debug dialog",
    });
    closeButton.focus();
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(dialog.contains(document.activeElement)).toBe(true);

    // Escape closes and focus returns to the Debug opener.
    await userEvent.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(document.activeElement).toBe(opener);
  });

  it("selects an annotation from its native jump button and clears on Escape or outside click", async () => {
    stubFetch();
    renderPage();
    const card = (await screen.findByText("Nice start.")).closest("li")!;
    const jump = within(card).getByRole("button", {
      name: /^Show annotation at solution\.py/,
    });
    jump.focus();
    await userEvent.keyboard("{Enter}");
    expect(jump).toHaveAttribute("aria-pressed", "true");
    expect(card.className).toContain("ring-violet-400");
    // The selected range receives its persistent selected-state treatment.
    expect(document.querySelector("mark.selected-annotation")?.textContent).toBe("def");
    // Re-activating the same button deselects it.
    await userEvent.click(jump);
    await waitFor(() =>
      expect(card.className).not.toContain("ring-violet-400"),
    );
    // Select again, then Escape clears.
    await userEvent.click(jump);
    expect(card.className).toContain("ring-violet-400");
    await userEvent.keyboard("{Escape}");
    await waitFor(() =>
      expect(card.className).not.toContain("ring-violet-400"),
    );
    expect(document.querySelector("mark.selected-annotation")).toBeNull();
    // Outside mousedown also clears.
    await userEvent.click(jump);
    expect(card.className).toContain("ring-violet-400");
    fireEvent.mouseDown(document.body);
    await waitFor(() =>
      expect(card.className).not.toContain("ring-violet-400"),
    );
  });

  it("moves annotation selection with j/k and arrow keys", async () => {
    stubFetch();
    renderPage();
    const card9 = (await screen.findByText("Nice start.")).closest("li")!;
    const card10 = screen.getByText("Magic return.").closest("li")!;
    await userEvent.click(
      within(card9).getByRole("button", { name: /^Show annotation at/ }),
    );
    expect(card9.className).toContain("ring-violet-400");
    fireEvent.keyDown(document.body, { key: "j" });
    await waitFor(() =>
      expect(card10.className).toContain("ring-violet-400"),
    );
    expect(card9.className).not.toContain("ring-violet-400");
    // The selected-range indicator moved to the second annotation's range.
    expect(document.querySelector("mark.selected-annotation")?.textContent).toBe(
      "return",
    );
    fireEvent.keyDown(document.body, { key: "ArrowUp" });
    await waitFor(() =>
      expect(card9.className).toContain("ring-violet-400"),
    );
    fireEvent.keyDown(document.body, { key: "ArrowDown" });
    await waitFor(() =>
      expect(card10.className).toContain("ring-violet-400"),
    );
    // Keys inside form fields must not navigate: card10 is still selected
    // after ArrowDown, and k inside the input would move it to card9 if
    // the guard failed.
    const input = screen.getByLabelText("Manual comment for style");
    input.focus();
    fireEvent.keyDown(input, { key: "k" });
    await waitFor(() =>
      expect(card10.className).toContain("ring-violet-400"),
    );
    expect(card9.className).not.toContain("ring-violet-400");
  });

  it("does not move annotation selection for arrow keys inside scroll regions (A11Y-20)", async () => {
    stubFetch();
    renderPage();
    const card9 = (await screen.findByText("Nice start.")).closest("li")!;
    const card10 = screen.getByText("Magic return.").closest("li")!;
    await userEvent.click(card9);
    expect(card9.className).toContain("ring-violet-400");
    // Arrow keys inside the focused source/output scroll regions belong to
    // keyboard scrolling — the annotation navigation must not preventDefault
    // or move the selection.
    const source = screen.getByRole("region", {
      name: /Source code: /,
    });
    fireEvent.keyDown(source, { key: "ArrowDown" });
    // Give the (incorrect) navigation a chance to happen.
    await new Promise((r) => setTimeout(r, 50));
    expect(card9.className).toContain("ring-violet-400");
    expect(card10.className).not.toContain("ring-violet-400");
    // Control: the same key outside any scroll region still navigates.
    fireEvent.keyDown(document.body, { key: "ArrowDown" });
    await waitFor(() =>
      expect(card10.className).toContain("ring-violet-400"),
    );
  });

  it("shows a title-bar tooltip with author and Markdown on mark hover", async () => {
    stubFetch();
    renderPage();
    // Async syntax highlighting rebuilds the mark nodes; re-query the
    // live mark on each poll so mouseOver never lands on a detached
    // node (a detached target never bubbles to the <pre> handler).
    await waitFor(
      () => {
        const m = document.querySelector("mark");
        expect(m).not.toBeNull();
        fireEvent.mouseOver(m!);
        expect(screen.queryByText("TA One")).not.toBeNull();
      },
      { timeout: 3000, interval: 50 },
    );
    // The author renders as a full-width title strip; the body as Markdown.
    const title = screen.getByText("TA One");
    expect(title.className).toContain("bg-slate-100");
    const tipRoot = title.parentElement!.parentElement as HTMLElement;
    expect(within(tipRoot).getByText("Nice start.")).toBeInTheDocument();
    // Leaving the marked region hides it after the intentional hoverable-
    // content bridge delay. Fire mouseOut once; repeated events would keep
    // restarting that delay and would not reflect a real pointer departure.
    const liveMark = document.querySelector("mark");
    if (liveMark) fireEvent.mouseOut(liveMark, { relatedTarget: document.body });
    await waitFor(() => {
      expect(screen.queryByText("TA One")).toBeNull();
    });
  });

  it("exposes annotation details when a marked range receives keyboard focus", async () => {
    stubFetch();
    renderPage();
    await screen.findByText("Nice start.");
    await waitFor(() => {
      expect(document.querySelector("mark")).toHaveAttribute("tabindex", "0");
    });
    const mark = document.querySelector("mark") as HTMLElement;
    act(() => {
      mark.focus();
    });
    expect(await screen.findByText("TA One")).toBeInTheDocument();
    const descriptionId = mark.getAttribute("aria-describedby");
    expect(descriptionId).toBeTruthy();
    expect(document.getElementById(descriptionId!)).toHaveTextContent("Nice start.");
    await userEvent.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByText("TA One")).not.toBeInTheDocument();
    });
  });

  it("exposes all overlapping staff annotations through the merged keyboard-focusable range", async () => {
    const overlapping = [
      {
        ...ANNOTATIONS[0],
        id: 9,
        start_offset: 0,
        end_offset: 5,
        body: "first overlapping staff note",
      },
      {
        ...ANNOTATIONS[1],
        id: 10,
        start_offset: 3,
        end_offset: 8,
        body: "second overlapping staff note",
      },
    ];
    stubFetch(ATTEMPT, DEBUG, overlapping);
    renderPage();
    await screen.findByRole("heading", { name: "Annotations (2)" });
    await waitFor(() => {
      expect(document.querySelector("mark[tabindex='0']")).not.toBeNull();
    });
    const focusable = [...document.querySelectorAll("mark")].filter(
      (mark) => mark.getAttribute("tabindex") === "0",
    );
    expect(focusable).toHaveLength(1);
    expect(focusable[0]).toHaveAttribute("data-s", "0");
    expect(focusable[0]).toHaveAttribute("data-e", "8");

    act(() => {
      (focusable[0] as HTMLElement).focus();
    });
    const descriptionId = focusable[0].getAttribute("aria-describedby");
    expect(descriptionId).toBeTruthy();
    await waitFor(() => {
      const description = document.getElementById(descriptionId!)!;
      expect(description).toHaveTextContent("first overlapping staff note");
      expect(description).toHaveTextContent("second overlapping staff note");
    });

    fireEvent.scroll(document.querySelector("pre.source-viewer")!);
    expect(document.getElementById(descriptionId!)).toHaveTextContent(
      "first overlapping staff note",
    );
  });

  it("creates an annotation through the keyboard-operable exact-range form", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Nice start.");
    const summary = screen.getByText("Add annotation by exact range");
    summary.focus();
    await userEvent.keyboard("{Enter}");

    await userEvent.type(screen.getByLabelText("Start line"), "1");
    await userEvent.type(screen.getByLabelText("Start character"), "4");
    await userEvent.type(screen.getByLabelText("End line"), "1");
    await userEvent.type(screen.getByLabelText("End character"), "8");
    await userEvent.keyboard("{Tab}{Enter}");

    const dialog = await screen.findByRole("dialog", {
      name: /Annotating line 1, chars 4–8 of solution\.py/,
    });
    const input = within(dialog).getByRole("textbox", { name: "Annotation comment" });
    expect(input).toHaveFocus();
    const dialogDescriptionId = dialog.getAttribute("aria-describedby");
    expect(dialogDescriptionId).toBeTruthy();
    expect(document.getElementById(dialogDescriptionId!)).toHaveTextContent(
      "Selected source excerpt: main",
    );
    expect(
      Array.from(document.querySelectorAll("mark.draft-selection"))
        .map((part) => part.textContent)
        .join(""),
    ).toBe(" main");
    await userEvent.keyboard("Exact range note{Enter}");

    await waitFor(() => {
      const post = requests.find(
        (r) => r.method === "POST" && r.url.endsWith("/annotations/"),
      );
      expect(post?.body).toMatchObject({
        file_path: "solution.py",
        start_offset: 3,
        end_offset: 8,
        body: "Exact range note",
      });
    });
    expect(await screen.findByText("Annotation added.")).toBeInTheDocument();
    const createdJump = await screen.findByRole("button", {
      name: /Show annotation at solution\.py · line 1, chars 4–8/,
    });
    await waitFor(() => {
      expect(createdJump).toHaveFocus();
    });
  });

  it("associates exact-range validation errors with the range fields", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Nice start.");
    await userEvent.click(screen.getByText("Add annotation by exact range"));
    await userEvent.click(screen.getByRole("button", { name: "Annotate range" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Enter whole line and character numbers of 1 or greater.");
    for (const label of ["Start line", "Start character", "End line", "End character"]) {
      const input = screen.getByLabelText(label);
      expect(input).toHaveAttribute("aria-invalid", "true");
      expect(input.getAttribute("aria-describedby")).toContain(alert.id);
    }
    await waitFor(() => {
      expect(screen.getByLabelText("Start line")).toHaveFocus();
    });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(
      requests.find((r) => r.method === "POST" && r.url.endsWith("/annotations/")),
    ).toBeUndefined();
  });

  it("cancels a file-bound exact-range draft when the file tree is activated by keyboard", async () => {
    const requests = stubFetch(ATTEMPT, DEBUG, ANNOTATIONS, {
      files: [
        { path: "solution.py", size: 24, text: "def main():\n    return 1\n" },
        { path: "helper.py", size: 20, text: "def helper():\n    return 2\n" },
      ],
    });
    renderPage();
    await screen.findByText("Nice start.");
    await userEvent.click(screen.getByText("Add annotation by exact range"));
    await userEvent.type(screen.getByLabelText("Start line"), "1");
    await userEvent.type(screen.getByLabelText("Start character"), "1");
    await userEvent.type(screen.getByLabelText("End line"), "1");
    await userEvent.type(screen.getByLabelText("End character"), "3");
    await userEvent.click(screen.getByRole("button", { name: "Annotate range" }));
    await screen.findByRole("dialog", {
      name: /Annotating line 1, chars 1–3 of solution\.py/,
    });
    await userEvent.keyboard("Would attach here");

    const helperButton = screen.getByRole("button", { name: "helper.py" });
    helperButton.focus();
    await userEvent.keyboard("{Enter}");

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(await screen.findByText("Annotation draft canceled because the file changed."))
      .toBeInTheDocument();
    expect(helperButton).toHaveFocus();
    expect((screen.getByLabelText("Start line") as HTMLInputElement).value).toBe("");
    expect(
      requests.find((r) => r.method === "POST" && r.url.endsWith("/annotations/")),
    ).toBeUndefined();
  });

  it("preserves an edit when its own cross-file jump changes the displayed file", async () => {
    const twoFiles = {
      files: [
        { path: "solution.py", size: 24, text: "def main():\n    return 1\n" },
        { path: "helper.py", size: 28, text: "def helper():\n    return 2\n" },
      ],
    };
    const helperAnnotation = {
      ...ANNOTATIONS[0],
      id: 12,
      file_path: "helper.py",
      start_offset: 0,
      end_offset: 3,
      body: "Helper note.",
    };
    stubFetch(ATTEMPT, DEBUG, [...ANNOTATIONS, helperAnnotation], twoFiles);
    renderPage();
    await screen.findByText("Helper note.");

    await userEvent.click(
      screen.getByRole("button", { name: /^Edit annotation at helper\.py/ }),
    );

    expect(
      await screen.findByRole("dialog", { name: /Editing annotation/ }),
    ).toBeInTheDocument();
    expect(screen.queryByText("Annotation edit canceled because the file changed."))
      .not.toBeInTheDocument();
  });

  it("cancels an in-progress edit with status when keyboard activation switches files", async () => {
    const requests = stubFetch(ATTEMPT, DEBUG, ANNOTATIONS, {
      files: [
        { path: "solution.py", size: 24, text: "def main():\n    return 1\n" },
        { path: "helper.py", size: 28, text: "def helper():\n    return 2\n" },
      ],
    });
    renderPage();
    const card = (await screen.findByText("Nice start.")).closest("li")!;
    await userEvent.click(within(card).getByRole("button", { name: /^Edit annotation at/ }));
    expect(
      await screen.findByRole("dialog", { name: /Editing annotation/ }),
    ).toBeInTheDocument();
    await userEvent.keyboard("Unsaved edit text");

    const helperButton = screen.getByRole("button", { name: "helper.py" });
    helperButton.focus();
    await userEvent.keyboard("{Enter}");

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(await screen.findByText("Annotation edit canceled because the file changed."))
      .toBeInTheDocument();
    expect(helperButton).toHaveFocus();
    expect(
      requests.find((r) => r.method === "PATCH" && r.url.includes("/annotations/")),
    ).toBeUndefined();
  });

  it("returns focus to the exact-range submitter when the draft is cancelled", async () => {
    stubFetch();
    renderPage();
    await screen.findByText("Nice start.");
    await userEvent.click(screen.getByText("Add annotation by exact range"));
    await userEvent.type(screen.getByLabelText("Start line"), "1");
    await userEvent.type(screen.getByLabelText("Start character"), "1");
    await userEvent.type(screen.getByLabelText("End line"), "1");
    await userEvent.type(screen.getByLabelText("End character"), "3");
    const submitter = screen.getByRole("button", { name: "Annotate range" });
    await userEvent.click(submitter);
    expect(
      await screen.findByRole("dialog", { name: /Annotating line 1, chars 1–3/ }),
    ).toBeInTheDocument();

    await userEvent.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    await waitFor(() => {
      expect(submitter).toHaveFocus();
    });
  });

  it("returns focus to the edit button after cancelling an edit", async () => {
    stubFetch();
    renderPage();
    const card = (await screen.findByText("Nice start.")).closest("li")!;
    const edit = within(card).getByRole("button", { name: /^Edit annotation at/ });
    edit.focus();
    await userEvent.keyboard("{Enter}");
    expect(
      await screen.findByRole("dialog", { name: /Editing annotation/ }),
    ).toBeInTheDocument();

    await userEvent.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    await waitFor(() => {
      expect(edit).toHaveFocus();
    });
  });

  it("does not render previously deleted annotations", async () => {
    stubFetch(ATTEMPT, DEBUG, [{ ...ANNOTATIONS[0], deleted: true }]);
    renderPage();
    await screen.findByRole("heading", { name: /Ada Learner — attempt 2/ });
    expect(screen.queryByText("Nice start.")).not.toBeInTheDocument();
    expect(document.querySelector("mark")).toBeNull();
    expect(
      screen.getByRole("heading", { name: "Annotations (0)" }),
    ).toBeInTheDocument();
    expect(screen.getByText("No annotations yet.")).toBeInTheDocument();
  });

  // Select the first text node's first three chars ("def") inside the
  // source viewer, then release the mouse to open the annotation editor.
  async function openAnnotationEditorFromSelection() {
    await screen.findByText("Nice start.");
    const pre = document.querySelector("pre.source-viewer")!;
    const walker = document.createTreeWalker(pre, NodeFilter.SHOW_TEXT);
    const node = walker.nextNode() as Text;
    const range = document.createRange();
    range.setStart(node, 0);
    range.setEnd(node, Math.min(3, node.textContent?.length ?? 0));
    const sel = window.getSelection()!;
    sel.removeAllRanges();
    sel.addRange(range);
    fireEvent.mouseUp(pre);
    return screen.findByRole("dialog", { name: /Annotating line 1/ });
  }

  it("adds an annotation from a source selection via the floating editor", async () => {
    const requests = stubFetch();
    renderPage();
    const dialog = await openAnnotationEditorFromSelection();
    const input = within(dialog).getByPlaceholderText("Annotation comment");
    expect(input).toHaveFocus();
    expect(window.getSelection()?.toString()).toBe("");
    expect(document.querySelector("mark.draft-selection")?.textContent).toBe("def");
    await userEvent.keyboard("Nice code");
    expect(input).toHaveValue("Nice code");
    await userEvent.keyboard("{Enter}");
    await waitFor(() => {
      const post = requests.find(
        (r) => r.method === "POST" && r.url.endsWith("/annotations/"),
      );
      expect(post).toBeDefined();
      expect(post?.body).toMatchObject({
        file_path: "solution.py",
        start_offset: 0,
        end_offset: 3,
        body: "Nice code",
      });
    });
  });

  it("cancels the annotation editor on Escape without posting", async () => {
    const requests = stubFetch();
    renderPage();
    await openAnnotationEditorFromSelection();
    await userEvent.keyboard("{Escape}");
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    expect(
      requests.find((r) => r.method === "POST" && r.url.endsWith("/annotations/")),
    ).toBeUndefined();
  });
});
