import { unzipSync } from "fflate";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LearnerCodeProjectPage } from "./LearnerCodeProjectPage";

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
  due_at: null,
  attempt_limit: 3,
  cooldown: null,
  allow_student_dependencies: true,
  description: "",
  attempts_used: 1,
  attempts_remaining: 2,
  cooldown_until: null,
  revision: 2,
  active_version: { id: 11, version: 1 },
};

const ATTEMPT = {
  id: 42,
  attempt_number: 1,
  state: "completed",
  failure_kind: null,
  failure_detail: "",
  selected_for_grade: false,
  automated_total: "12.00",
  manual_total: "8.00",
  combined_total: "20.00",
  submitted_at: "2026-11-20T10:00:00Z",
  finished_at: "2026-11-20T10:05:00Z",
};

const RESULTS = {
  attempt_id: 42,
  attempt_number: 1,
  state: "completed",
  failure_kind: null,
  version: 1,
  tests: [
    {
      name: "unit suite",
      score: "12.00",
      passed: true,
      kind: "unit_test",
      points: "12.00",
      status: "passed",
      exit_code: 0,
      stdout: "3 passed",
      stderr: "",
      truncated: false,
      cases: [
        { index: 0, name: "test_ok", status: "passed" },
        { index: 1, name: "test_bad", status: "failed" },
      ],
    },
  ],
  manual: [
    {
      stable_key: "k1",
      name: "style",
      max_points: "8.00",
      score: "8.00",
      comment: "Clean",
    },
  ],
  automated_total: "12.00",
  manual_total: "8.00",
  combined_total: "20.00",
  complete: true,
  released: true,
  regrade_requests_enabled: true,
  regrade_request_deadline: "2099-06-01T05:59:59Z",
  time_zone: "America/Chicago",
  selected_attempt_id: 42,
  submitted_at: "2026-11-20T10:00:00Z",
  finished_at: "2026-11-20T10:05:00Z",
};

const FILES = {
  files: [{ path: "solution.py", size: 20, text: "def main():\n    return 1\n" }],
};

interface StubOptions {
  attempts?: unknown[];
  resultsStatus?: number;
  results?: unknown;
  project?: Record<string, unknown>;
  projects?: unknown[];
  files?: unknown;
  groupDoc?: unknown;
  addResponse?: () => Promise<Response>;
  /** When set, the first files fetch fails with this status; retries succeed. */
  filesFailFirst?: number;
  maxUploadBytes?: number;
  maxArchiveMembers?: number;
  /** When true, the app-config request fails with a 500. */
  configFail?: boolean;
}

function stubFetch(opts: StubOptions = {}) {
  const attempts = opts.attempts ?? [ATTEMPT];
  const project = opts.project ?? PROJECT;
  const projects = opts.projects ?? [project];
  const files = opts.files ?? FILES;
  let filesCalls = 0;
  let submissionPosted = false;
  const requests: { url: string; method: string; body: unknown }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "test-csrf" }));
    }
    if (url === "/api/v1/config/") {
      if (opts.configFail) {
        return Promise.resolve(jsonResponse({ detail: "boom" }, 500));
      }
      return Promise.resolve(
        jsonResponse({
          demo_mode: false,
          version: "test",
          lms_providers: [],
          code_project_submission_limits: {
            max_upload_bytes: opts.maxUploadBytes ?? 8 * 1024 * 1024,
            max_archive_members: opts.maxArchiveMembers ?? 500,
            max_file_bytes: 2 * 1024 * 1024,
            max_total_uncompressed_bytes: 16 * 1024 * 1024,
          },
        }),
      );
    }
    const method = init?.method ?? "GET";
    requests.push({ url, method, body: init?.body });
    if (url === "/api/v1/learner/courses/1/code-projects/") {
      return Promise.resolve(jsonResponse(projects));
    }
    if (url === "/api/v1/learner/courses/1/code-projects/7/submissions/" && method === "GET") {
      const newAttempt = {
        ...ATTEMPT,
        id: 43,
        attempt_number: 2,
        state: "pending",
      };
      return Promise.resolve(
        jsonResponse(submissionPosted ? [...attempts, newAttempt] : attempts),
      );
    }
    if (url === "/api/v1/learner/courses/1/code-projects/7/submissions/" && method === "POST") {
      submissionPosted = true;
      return Promise.resolve(
        jsonResponse({ ...ATTEMPT, id: 43, attempt_number: 2, state: "pending" }, 201),
      );
    }
    const resultMatch = /^\/api\/v1\/learner\/courses\/1\/code-projects\/7\/submissions\/(\d+)\/results\/$/.exec(url);
    if (resultMatch) {
      const resultAttemptId = Number(resultMatch[1]);
      const baseResults = (opts.results ?? RESULTS) as Record<string, unknown>;
      return Promise.resolve(
        opts.resultsStatus === 404
          ? jsonResponse({ detail: "not released" }, 404)
          : jsonResponse({
              ...baseResults,
              attempt_id: resultAttemptId,
              selected_attempt_id: resultAttemptId,
            }),
      );
    }
    const annotationMatch = /^\/api\/v1\/learner\/courses\/1\/code-projects\/7\/submissions\/(\d+)\/annotations\/$/.exec(url);
    if (annotationMatch) {
      return Promise.resolve(
        jsonResponse([
          {
            id: 5,
            attempt_id: Number(annotationMatch[1]),
            file_path: "solution.py",
            start_offset: 0,
            end_offset: 3,
            body: "Nice start.",
          },
        ]),
      );
    }
    if (/^\/api\/v1\/learner\/courses\/1\/code-projects\/7\/submissions\/\d+\/files\/$/.test(url)) {
      filesCalls += 1;
      if (opts.filesFailFirst !== undefined && filesCalls === 1) {
        return Promise.resolve(jsonResponse({ detail: "boom" }, opts.filesFailFirst));
      }
      return Promise.resolve(jsonResponse(files));
    }
    if (
      /^\/api\/v1\/learner\/courses\/1\/code-projects\/7\/submissions\/\d+\/regrade-requests\/$/.test(url) &&
      method === "POST"
    ) {
      const body = JSON.parse(String(init?.body ?? "{}")) as { reason?: string };
      return Promise.resolve(
        jsonResponse(
          {
            id: 9,
            reason: body.reason ?? "",
            status: "pending",
            resolution_note: "",
            created_at: "2026-11-21T00:00:00Z",
            resolved_at: null,
          },
          201,
        ),
      );
    }
    if (url === "/api/v1/learner/courses/1/code-projects/7/group/") {
      return Promise.resolve(
        opts.groupDoc !== undefined
          ? jsonResponse(opts.groupDoc)
          : jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404),
      );
    }
    if (url === "/api/v1/learner/courses/1/code-projects/7/group/members/" && method === "POST") {
      return opts.addResponse?.() ?? Promise.resolve(
        jsonResponse({
          enabled: true,
          group_max_size: 3,
          enrollment_id: 9,
          group: {
            id: 5,
            members: [
              { enrollment_id: 9, name: "Learner" },
              { enrollment_id: 10, name: "Ben" },
            ],
          },
          candidates: [{ enrollment_id: 11, name: "Cid" }],
        }),
      );
    }
    if (/\/group\/members\/\d+\/$/.test(url) && method === "DELETE") {
      return Promise.resolve(
        jsonResponse({
          enabled: true,
          group_max_size: 3,
          enrollment_id: 9,
          group: { id: 5, members: [{ enrollment_id: 9, name: "Learner" }] },
          candidates: [
            { enrollment_id: 10, name: "Ben" },
            { enrollment_id: 11, name: "Cid" },
          ],
        }),
      );
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/learner/courses/1/code-projects/7"]}>
      <Routes>
        <Route
          path="/learner/courses/:courseId/code-projects/:projectId"
          element={<LearnerCodeProjectPage />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("LearnerCodeProjectPage", () => {
  it("shows an unavailable state when the project is not learner-visible", async () => {
    stubFetch({ projects: [], attempts: [] });
    renderPage();
    expect(await screen.findByText("Project unavailable")).toBeInTheDocument();
    expect(
      screen.getByText("This project is not published or is not available to you."),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Back to coursework" }),
    ).toHaveAttribute("href", "/?course=1");
  });

  it("does not offer submission before the open date", async () => {
    stubFetch({
      project: {
        ...PROJECT,
        open_at: "2099-01-01T00:00:00Z",
        time_zone: "America/Chicago",
      },
    });
    renderPage();

    expect(await screen.findByRole("heading", { name: "Build a parser" })).toBeInTheDocument();
    await waitFor(() =>
      expect(document.title).toBe("CornMark — Build a parser — Project")
    );
    expect(screen.getByText(/Submissions open /)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Submit" })).not.toBeInTheDocument();
  });

  it("explains when all attempts have been used", async () => {
    stubFetch({
      project: {
        ...PROJECT,
        attempt_limit: 1,
        attempts_used: 1,
        attempts_remaining: 0,
      },
    });
    renderPage();

    expect(await screen.findByRole("heading", { name: "Build a parser" })).toBeInTheDocument();
    expect(screen.getByText("Your attempt has been used.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Submit" })).not.toBeInTheDocument();
  });

  it("shows a retryable error when attempt results fail to load", async () => {
    const requests = stubFetch({ resultsStatus: 404 });
    renderPage();

    await userEvent.click(await screen.findByRole("button", { name: /Attempt 1/ }));
    expect(await screen.findByText("Could not load results")).toBeInTheDocument();
    expect(screen.getByText("not released")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() =>
      expect(
        requests.filter(
          (request) =>
            request.url === "/api/v1/learner/courses/1/code-projects/7/submissions/42/results/",
        ),
      ).toHaveLength(2),
    );
  });

  it("recovers from a source-files load failure on retry", async () => {
    stubFetch({ filesFailFirst: 500 });
    renderPage();

    await userEvent.click(await screen.findByRole("button", { name: /Attempt 1/ }));
    expect(await screen.findByText("boom")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    // The retry must both refetch and clear the error panel so the
    // recovered source view is actually visible.
    expect(await screen.findByText("Source & annotations")).toBeInTheDocument();
    expect(screen.queryByText("boom")).not.toBeInTheDocument();
  });

  it("renders project, attempts, and loads released results on selection", async () => {
    stubFetch();
    renderPage();
    expect(await screen.findByRole("heading", { name: "Build a parser" })).toBeInTheDocument();
    const attemptButton = await screen.findByRole("button", { name: /Attempt 1/ });
    expect(attemptButton).toHaveAttribute("aria-expanded", "false");

    expect(attemptButton).toHaveTextContent("Automated: 12.00 pts");
    expect(attemptButton).toHaveTextContent("Manual: 8.00 pts");
    expect(attemptButton).toHaveTextContent("Combined: 20.00 pts");

    await userEvent.click(attemptButton);
    expect(attemptButton).toHaveAttribute("aria-expanded", "true");
    expect(await screen.findByText("Clean")).toBeInTheDocument();
    expect(screen.getAllByText("20.00 pts").length).toBeGreaterThan(0);
    expect(
      screen.queryByText("Best attempt — selected for your grade"),
    ).not.toBeInTheDocument();
    expect(screen.getByText("Nice start.")).toBeInTheDocument();
    expect((await screen.findAllByText("solution.py")).length).toBeGreaterThan(0);
    // Per-case pytest outcomes render inside the expanded test row.
    await userEvent.click(
      await screen.findByRole("button", { name: /unit suite/ }),
    );
    expect(await screen.findByText(/Case 1 · test_ok · passed/)).toBeInTheDocument();
    expect(screen.getByText(/Case 2 · test_bad · failed/)).toBeInTheDocument();

    // Scrollable output/source regions are keyboard-focusable and named (LA-11):
    // browsers other than Chromium do not auto-focus scroll containers.
    const scrollables = document.querySelectorAll('pre[tabindex="0"]');
    expect(scrollables.length).toBeGreaterThan(0);
    scrollables.forEach((el) => expect(el).toHaveAccessibleName());
    expect(
      screen.getByRole("region", { name: "Source code: solution.py" }),
    ).toHaveAttribute("tabindex", "0");
  });

  it("keeps multiple attempts expanded with independent results state", async () => {
    stubFetch({
      attempts: [
        ATTEMPT,
        {
          ...ATTEMPT,
          id: 43,
          attempt_number: 2,
          submitted_at: "2026-11-21T10:00:00Z",
          finished_at: "2026-11-21T10:05:00Z",
        },
      ],
    });
    renderPage();

    const firstButton = await screen.findByRole("button", { name: /Attempt 1/ });
    const secondButton = screen.getByRole("button", { name: /Attempt 2/ });
    expect(firstButton).toHaveAttribute("aria-expanded", "false");
    expect(secondButton).toHaveAttribute("aria-expanded", "false");
    expect(
      screen.queryByRole("heading", { name: /Attempt \d+ results/ }),
    ).not.toBeInTheDocument();

    await userEvent.click(firstButton);
    expect(
      await screen.findByRole("heading", { name: "Attempt 1 results" }),
    ).toBeInTheDocument();

    await userEvent.click(secondButton);
    expect(
      await screen.findByRole("heading", { name: "Attempt 2 results" }),
    ).toBeInTheDocument();
    expect(firstButton).toHaveAttribute("aria-expanded", "true");
    expect(secondButton).toHaveAttribute("aria-expanded", "true");
    expect(
      screen.getByRole("heading", { name: "Attempt 1 results" }),
    ).toBeInTheDocument();

    await userEvent.click(firstButton);
    expect(firstButton).toHaveAttribute("aria-expanded", "false");
    expect(secondButton).toHaveAttribute("aria-expanded", "true");
    expect(
      screen.queryByRole("heading", { name: "Attempt 1 results" }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Attempt 2 results" }),
    ).toBeInTheDocument();
  });

  it("links a failing-test summary to the expanded, focused test detail", async () => {
    const baseTest = RESULTS.tests[0];
    stubFetch({
      results: {
        ...RESULTS,
        tests: [
          {
            ...baseTest,
            id: "passing-test",
            name: "happy path",
            passed: true,
            status: "passed",
            cases: [],
          },
          {
            ...baseTest,
            id: "failing-test",
            name: "edge cases",
            score: "0.00",
            passed: false,
            status: "failed",
            stdout: "expected value mismatch",
            cases: [],
          },
        ],
      },
    });
    renderPage();

    await userEvent.click(await screen.findByRole("button", { name: /Attempt 1/ }));
    expect(await screen.findByText("1 of 2 tests not passing")).toBeInTheDocument();

    const detailButton = screen.getByRole("button", { name: /^edge cases/ });
    expect(detailButton).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(
      screen.getByRole("link", {
        name: "edge cases in attempt 1",
      }),
    );

    await waitFor(() => expect(detailButton).toHaveFocus());
    expect(detailButton).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("expected value mismatch")).toBeInTheDocument();
  });

  it("shows available totals in the collapsed attempt row", async () => {
    stubFetch();
    renderPage();

    const attemptButton = await screen.findByRole("button", { name: /Attempt 1/ });
    expect(attemptButton).toHaveAttribute("aria-expanded", "false");
    expect(within(attemptButton).getByText(/Automated:/)).toHaveTextContent(
      "Automated: 12.00 pts",
    );
    expect(within(attemptButton).getByText(/Manual:/)).toHaveTextContent(
      "Manual: 8.00 pts",
    );
    expect(within(attemptButton).getByText(/Combined:/)).toHaveTextContent(
      "Combined: 20.00 pts",
    );
  });

  it("omits release-gated totals when the attempt payload leaves them null", async () => {
    stubFetch({
      attempts: [
        {
          ...ATTEMPT,
          manual_total: null,
          combined_total: null,
        },
      ],
    });
    renderPage();

    const attemptButton = await screen.findByRole("button", { name: /Attempt 1/ });
    expect(within(attemptButton).getByText(/Automated:/)).toHaveTextContent(
      "Automated: 12.00 pts",
    );
    expect(within(attemptButton).queryByText(/Manual:/)).not.toBeInTheDocument();
    expect(within(attemptButton).queryByText(/Combined:/)).not.toBeInTheDocument();
  });

  it("labels function tests with their target function", async () => {
    stubFetch({
      results: {
        ...RESULTS,
        tests: [
          {
            id: "fn-test",
            name: "test",
            kind: "function",
            score: "2.00",
            passed: true,
            points: "2.00",
            status: "passed",
            target_function: "f",
            cases: [{ index: 0, status: "passed" }],
          },
          {
            id: "cli-test",
            name: "program behavior",
            kind: "cli",
            score: "1.00",
            passed: true,
            points: "1.00",
            status: "passed",
            target_function: "",
            cases: [],
          },
        ],
        manual: [],
      },
    });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /Attempt 1/ }));
    const functionButton = await screen.findByRole("button", {
      name: /test - calling function f/,
    });
    expect(functionButton).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /program behavior/ }),
    ).not.toHaveTextContent("calling function");

    await userEvent.click(functionButton);
    expect(screen.queryByText("target_function")).not.toBeInTheDocument();
  });

  it("formats function case details as readable call expressions", async () => {
    stubFetch({
      results: {
        ...RESULTS,
        tests: [
          {
            id: "fn-test",
            name: "addition",
            kind: "function",
            score: "1.00",
            passed: false,
            points: "2.00",
            status: "failed",
            target_function: "foo",
            cases: [
              {
                index: 0,
                status: "failed",
                arguments: ["2", "3"],
                expected: { literal: "5" },
                actual: "4",
              },
              {
                index: 1,
                status: "failed",
                arguments: ["[1, 2]", "'x'"],
                expected: { matcher: "len($result) > 0" },
                actual: "[]",
              },
            ],
          },
        ],
        manual: [],
      },
    });
    renderPage();

    await userEvent.click(await screen.findByRole("button", { name: /Attempt 1/ }));
    await userEvent.click(
      await screen.findByRole("button", { name: /addition - calling function foo/ }),
    );

    expect(screen.getByText("foo(2, 3)").tagName).toBe("PRE");
    expect(screen.getByText("5").tagName).toBe("PRE");
    expect(screen.getByText("foo([1, 2], 'x')").tagName).toBe("PRE");
    expect(screen.getByText("Matcher: len($result) > 0").tagName).toBe("PRE");
    expect(screen.queryByText(/"literal"/)).not.toBeInTheDocument();
    expect(screen.queryByText(/"matcher"/)).not.toBeInTheDocument();
  });

  it("omits the Prolog arity annotation in case call labels", async () => {
    stubFetch({
      project: { ...PROJECT, language: "prolog" },
      results: {
        ...RESULTS,
        tests: [
          {
            id: "fn-test",
            name: "predicate",
            kind: "function",
            score: "1.00",
            passed: true,
            points: "1.00",
            status: "passed",
            target_function: "foo/2",
            cases: [
              {
                index: 0,
                status: "passed",
                arguments: ["2", "3"],
                expected: { literal: "5" },
              },
            ],
          },
        ],
        manual: [],
      },
    });
    renderPage();

    await userEvent.click(await screen.findByRole("button", { name: /Attempt 1/ }));
    await userEvent.click(
      await screen.findByRole("button", { name: /predicate - calling function foo\/2/ }),
    );

    expect(screen.getByText("foo(2, 3)")).toBeInTheDocument();
    expect(screen.queryByText("foo/2(2, 3)")).not.toBeInTheDocument();
  });

  it("formats CLI arguments as command-line text", async () => {
    stubFetch({
      results: {
        ...RESULTS,
        tests: [
          {
            id: "cli-test",
            name: "program behavior",
            kind: "cli",
            score: "0.00",
            passed: false,
            points: "2.00",
            status: "failed",
            cases: [
              {
                index: 0,
                status: "failed",
                arguments: ["--name", "Alex Doe", "", "it's"],
                stdout: "actual",
                expected_stdout: "expected",
              },
              {
                index: 1,
                status: "passed",
                arguments: [],
                stdout: "ok",
                expected_stdout: "ok",
              },
            ],
          },
        ],
        manual: [],
      },
    });
    renderPage();

    await userEvent.click(await screen.findByRole("button", { name: /Attempt 1/ }));
    await userEvent.click(
      await screen.findByRole("button", { name: /program behavior/ }),
    );

    expect(
      screen.getByText(`--name 'Alex Doe' '' 'it'\\''s'`).tagName,
    ).toBe("PRE");
    expect(screen.getByText("(no arguments)").tagName).toBe("PRE");
    expect(screen.queryByText(/\[\s*"--name"/)).not.toBeInTheDocument();
  });

  it("shows expansion affordances on attempts and tests", async () => {
    stubFetch();
    renderPage();

    const attemptButton = await screen.findByRole("button", { name: /Attempt 1/ });
    expect(attemptButton).toHaveClass("cursor-pointer");
    expect(attemptButton.querySelector("svg")).not.toHaveClass("rotate-90");

    await userEvent.click(attemptButton);
    expect(attemptButton.querySelector("svg")).toHaveClass("rotate-90");

    const testButton = await screen.findByRole("button", { name: /unit suite/ });
    expect(testButton).toHaveClass("cursor-pointer");
    expect(testButton.querySelector("svg")).not.toHaveClass("rotate-90");

    await userEvent.click(testButton);
    expect(testButton.querySelector("svg")).toHaveClass("rotate-90");
  });

  it("omits placeholder test-level run details for case-based tests", async () => {
    stubFetch({
      results: {
        ...RESULTS,
        tests: [
          {
            name: "cli suite",
            score: "0.00",
            passed: false,
            kind: "cli",
            points: "12.00",
            status: "failed",
            exit_code: null,
            stdout: "",
            stderr: "",
            truncated: false,
            source: "",
            cases: [
              {
                index: 0,
                status: "failed",
                arguments: ["1", "2"],
                stdin: "input",
                stdout: "actual output",
                stderr: "actual error",
                exit_code: 1,
                expected_stdout: "expected output",
              },
            ],
          },
        ],
      },
    });
    renderPage();

    await userEvent.click(await screen.findByRole("button", { name: /Attempt 1/ }));
    await userEvent.click(
      await screen.findByRole("button", { name: /cli suite/ }),
    );

    expect(await screen.findByText(/Case 1 · failed/)).toBeInTheDocument();
    expect(screen.getByText("actual output")).toBeInTheDocument();
    expect(screen.getByText("actual error")).toBeInTheDocument();
    expect(screen.queryByText(/^Status:/)).not.toBeInTheDocument();
    expect(screen.queryByText("Test source")).not.toBeInTheDocument();
    expect(screen.queryByText("truncated")).not.toBeInTheDocument();
    // The only stdout/stderr/exit-code blocks are the real per-case run.
    expect(screen.getAllByText("stdout")).toHaveLength(1);
    expect(screen.getAllByText("stderr")).toHaveLength(1);
    expect(screen.getAllByText("Exit code")).toHaveLength(1);
  });

  it("keeps meaningful suite output for unit tests while omitting placeholders", async () => {
    stubFetch();
    renderPage();

    await userEvent.click(await screen.findByRole("button", { name: /Attempt 1/ }));
    await userEvent.click(
      await screen.findByRole("button", { name: /unit suite/ }),
    );

    expect(await screen.findByText("3 passed")).toBeInTheDocument();
    expect(screen.queryByText(/^Status:/)).not.toBeInTheDocument();
    expect(screen.queryByText("stderr")).not.toBeInTheDocument();
    expect(screen.queryByText("truncated")).not.toBeInTheDocument();
  });

  it("marks the selected attempt without expanding it", async () => {
    stubFetch({
      attempts: [
        { ...ATTEMPT, id: 42, attempt_number: 1, selected_for_grade: false },
        {
          ...ATTEMPT,
          id: 43,
          attempt_number: 2,
          submitted_at: "2026-11-21T10:00:00Z",
          finished_at: "2026-11-21T10:05:00Z",
          selected_for_grade: true,
        },
      ],
    });
    renderPage();

    const selectedButton = await screen.findByRole("button", { name: /Attempt 2/ });
    expect(selectedButton).toHaveAttribute("aria-expanded", "false");
    expect(selectedButton).toHaveTextContent("Selected for grade");
    expect(
      screen.getByRole("button", { name: /Attempt 1/ }),
    ).not.toHaveTextContent("Selected for grade");
  });

  it("renders the project description as Markdown at the top", async () => {
    stubFetch({
      project: {
        ...PROJECT,
        description: "# Brief\n\nImplement `fizzbuzz` and see [docs](https://example.com).",
      },
    });
    renderPage();
    expect(await screen.findByRole("heading", { name: "Build a parser" })).toBeInTheDocument();
    // Rendered before the submit section.
    const heading = screen.getByRole("heading", { name: "Brief" });
    expect(heading.tagName).toBe("H1");
    expect(screen.getByText("fizzbuzz").tagName).toBe("CODE");
    const link = screen.getByRole("link", {
      name: "docs opens in a new tab",
    });
    expect(link).toHaveAttribute("href", "https://example.com");
    expect(link).toHaveAttribute("target", "_blank");
  });

  it("hides the description block when empty", async () => {
    stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Build a parser" });
    expect(screen.queryByRole("heading", { name: "Brief" })).not.toBeInTheDocument();
  });

  it("keeps results collapsed and shows failure copy for failed attempts", async () => {
    stubFetch({
      attempts: [
        {
          ...ATTEMPT,
          id: 44,
          state: "failed",
          failure_kind: "dependency_resolution",
          failure_detail:
            "package installation failed (exit 1): ERROR: No matching distribution found for fakepkg",
        },
      ],
      resultsStatus: 404,
    });
    renderPage();
    const attemptButton = await screen.findByRole("button", { name: /Attempt 1/ });
    await userEvent.click(attemptButton);
    expect(
      await screen.findByText(
        /Dependencies for this submission could not be resolved; this attempt did not count against your limit — you can submit again/,
      ),
    ).toBeInTheDocument();
    // The sanitized package-install tail is shown so the student can fix
    // their own dependency.
    expect(
      screen.getByText(/No matching distribution found for fakepkg/),
    ).toBeInTheDocument();
    // Results fetch 404s (not released) — the failure banner still shows
    // and no crash occurs.
    await waitFor(() =>
      expect(
        screen.queryByText("Best attempt — selected for your grade"),
      ).not.toBeInTheDocument(),
    );
  });

  it("shows compile-error copy and the compiler output for failed attempts", async () => {
    stubFetch({
      attempts: [
        {
          ...ATTEMPT,
          id: 45,
          state: "failed",
          failure_kind: "compile_error",
          failure_detail: "javac: error: ';' expected",
        },
      ],
      resultsStatus: 404,
    });
    renderPage();
    const attemptButton = await screen.findByRole("button", { name: /Attempt 1/ });
    await userEvent.click(attemptButton);
    expect(
      await screen.findByText(
        /Your code could not be compiled; this attempt did not count against your limit — you can submit again/,
      ),
    ).toBeInTheDocument();
    expect(screen.getByText(/javac: error: ';' expected/)).toBeInTheDocument();
  });

  it("shows remaining attempts and the exhausted state", async () => {
    stubFetch();
    renderPage();
    expect(
      await screen.findByText(/2 of 3 attempts remaining/),
    ).toBeInTheDocument();
  });

  it("shows unlimited attempts when no limit is set", async () => {
    stubFetch({
      project: { ...PROJECT, attempt_limit: null, attempts_remaining: null },
    });
    renderPage();
    expect(await screen.findByText(/Unlimited attempts/)).toBeInTheDocument();
  });

  it("shows the cooldown notice and disables submit while cooling down", async () => {
    const until = new Date(Date.now() + 30 * 60 * 1000).toISOString();
    stubFetch({
      project: {
        ...PROJECT,
        cooldown_until: until,
        attempts_remaining: 2,
      },
    });
    renderPage();
    expect(await screen.findByText(/On cooldown/)).toBeInTheDocument();
    const fileInput = screen.getByLabelText("Source files or zip archive");
    const file = new File(["zip"], "p.zip", { type: "application/zip" });
    await userEvent.upload(fileInput, file);
    expect(screen.getByRole("button", { name: "Submit" })).toBeDisabled();
  });

  it("shows the submit area while the deadline is still open", async () => {
    stubFetch({
      project: {
        ...PROJECT,
        due_at: new Date(Date.now() + 60 * 60 * 1000).toISOString(),
      },
    });
    renderPage();
    expect(
      await screen.findByRole("heading", { name: "Submit your work" }),
    ).toBeInTheDocument();
  });

  it("shows the closed reason after the deadline passes", async () => {
    stubFetch({
      project: {
        ...PROJECT,
        due_at: "2000-01-01T00:00:00Z",
      },
      attempts: [],
    });
    renderPage();
    expect(
      await screen.findByRole("heading", { name: "Build a parser" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Submit your work" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByLabelText("Source files or zip archive"),
    ).not.toBeInTheDocument();
    expect(screen.getAllByText(/The submission deadline passed on /).length).toBeGreaterThan(0);
  });

  it("shows release closure instead of the submit form", async () => {
    stubFetch({
      project: { ...PROJECT, grade_released: true },
      attempts: [],
    });
    renderPage();
    expect(
      await screen.findByRole("heading", { name: "Submit your work" }),
    ).toBeInTheDocument();
    expect(
      screen.getAllByText("Grades have been released; submissions are closed.").length,
    ).toBeGreaterThan(0);
    expect(screen.queryByLabelText("Source files or zip archive")).not.toBeInTheDocument();
  });

  it("keeps submitted attempts visible after the deadline passes", async () => {
    stubFetch({
      project: {
        ...PROJECT,
        due_at: "2000-01-01T00:00:00Z",
      },
    });
    renderPage();
    expect(
      await screen.findByRole("button", { name: /Attempt 1/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Submit your work" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/The submission deadline passed on /)).toBeInTheDocument();
  });

  it("closes the submit form when the deadline passes while the page is open", async () => {
    stubFetch({
      project: {
        ...PROJECT,
        due_at: new Date(Date.now() + 500).toISOString(),
      },
    });
    renderPage();
    expect(
      await screen.findByRole("heading", { name: "Submit your work" }),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(
        screen.queryByLabelText("Source files or zip archive"),
      ).not.toBeInTheDocument();
    });
    expect(
      screen.getByRole("heading", { name: "Submit your work" }),
    ).toBeInTheDocument();
  });

  it("submits a source archive and refreshes the attempt list", async () => {
    const requests = stubFetch({ attempts: [] });
    renderPage();
    expect(await screen.findByText("No submissions yet")).toBeInTheDocument();

    const fileInput = screen.getByLabelText("Source files or zip archive");
    const file = new File(["zip-bytes"], "project.zip", { type: "application/zip" });
    await userEvent.upload(fileInput, file);
    await userEvent.type(
      screen.getByLabelText("Additional Python packages (optional)"),
      "requests>=2",
    );
    // jsdom does not perform implicit form submission on button click.
    fireEvent.submit(fileInput.closest("form")!);

    await waitFor(() => {
      const post = requests.find(
        (r) => r.url.endsWith("/submissions/") && r.method === "POST",
      );
      expect(post).toBeDefined();
      expect(post?.body).toBeInstanceOf(FormData);
      const form = post?.body as FormData;
      expect(form.get("file")).toBeInstanceOf(File);
      expect(form.get("requirements")).toBe("requests>=2");
    });
    // The completion is announced in a polite live region (LA-08).
    const notice = await screen.findByText(/Submission received/);
    expect(notice.closest("[role='status']")).not.toBeNull();
    // Refreshing the list must not implicitly expand the new attempt: row
    // expansion is always an explicit learner action, including after submit.
    const newAttemptButton = await screen.findByRole("button", { name: /Attempt 2/ });
    expect(newAttemptButton).toHaveAttribute("aria-expanded", "false");
    expect(
      screen.queryByRole("heading", { name: "Attempt 2 results" }),
    ).not.toBeInTheDocument();
  });

  it("hides the dependencies input when the project disallows them", async () => {
    stubFetch({
      attempts: [],
      project: { ...PROJECT, allow_student_dependencies: false },
    });
    renderPage();
    expect(await screen.findByText("No submissions yet")).toBeInTheDocument();
    expect(
      screen.queryByLabelText("Additional Python packages (optional)"),
    ).not.toBeInTheDocument();
  });

  it("bundles multiple selected files into a zip archive", async () => {
    const requests = stubFetch({ attempts: [] });
    renderPage();
    expect(await screen.findByText("No submissions yet")).toBeInTheDocument();

    const fileInput = screen.getByLabelText("Source files or zip archive");
    await userEvent.upload(fileInput, [
      new File(["print(1)\n"], "main.py"),
      new File(["X = 1\n"], "util.py"),
    ]);
    expect(
      await screen.findByText(
        /Upload up to 8 MiB; at most 500 archive entries \(folders count\), 2 MiB per extracted file, and 16 MiB total extracted\./,
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/These files will be placed flat at the archive root/),
    ).toBeInTheDocument();
    expect(screen.getByText("main.py", { selector: "code" })).toBeInTheDocument();
    fireEvent.submit(fileInput.closest("form")!);

    await waitFor(() => {
      const post = requests.find(
        (r) => r.url.endsWith("/submissions/") && r.method === "POST",
      );
      expect(post).toBeDefined();
      const form = post?.body as FormData;
      const uploaded = form.get("file") as File;
      expect(uploaded.name).toBe("submission.zip");
    });
    const post = requests.find(
      (r) => r.url.endsWith("/submissions/") && r.method === "POST",
    );
    const uploaded = (post?.body as FormData).get("file") as File;
    const entries = unzipSync(new Uint8Array(await uploaded.arrayBuffer()));
    expect(Object.keys(entries).sort()).toEqual(["main.py", "util.py"]);
  });

  it("previews and submits browser-provided folder paths", async () => {
    const requests = stubFetch({ attempts: [] });
    renderPage();
    expect(await screen.findByText("No submissions yet")).toBeInTheDocument();

    const folderPicker = screen.getByLabelText("Project folder");
    expect(folderPicker).toHaveAttribute("webkitdirectory");
    const main = new File(["print(1)"], "main.py");
    const helper = new File(["x = 1"], "helper.py");
    Object.defineProperty(main, "webkitRelativePath", {
      value: "project/src/main.py",
    });
    Object.defineProperty(helper, "webkitRelativePath", {
      value: "project/lib/helper.py",
    });
    fireEvent.change(folderPicker, { target: { files: [main, helper] } });

    expect(await screen.findByText("project/src/main.py", { selector: "code" })).toBeInTheDocument();
    expect(screen.getByText("project/lib/helper.py", { selector: "code" })).toBeInTheDocument();
    expect(
      screen.queryByText(/These files will be placed flat at the archive root/),
    ).not.toBeInTheDocument();
    fireEvent.submit(folderPicker.closest("form")!);

    await waitFor(() => {
      const post = requests.find(
        (request) => request.url.endsWith("/submissions/") && request.method === "POST",
      );
      expect(post).toBeDefined();
    });
    const post = requests.find(
      (request) => request.url.endsWith("/submissions/") && request.method === "POST",
    );
    const uploaded = (post?.body as FormData).get("file") as File;
    expect(
      Object.keys(unzipSync(new Uint8Array(await uploaded.arrayBuffer()))).sort(),
    ).toEqual(["project/lib/helper.py", "project/src/main.py"]);
  });

  it("explains duplicate archive paths in the preview", async () => {
    stubFetch({ attempts: [] });
    renderPage();
    const fileInput = await screen.findByLabelText("Source files or zip archive");
    await userEvent.upload(fileInput, [
      new File(["first"], "main.py"),
      new File(["second"], "main.py"),
    ]);

    expect(screen.getAllByText("main (2).py", { selector: "code" })).toHaveLength(2);
    expect(
      screen.getByText(/Repeated archive paths are renamed with a number/),
    ).toBeInTheDocument();
  });

  it("explains that a zip is uploaded unchanged with its structure preserved", async () => {
    stubFetch({ attempts: [] });
    renderPage();
    const fileInput = await screen.findByLabelText("Source files or zip archive");
    await userEvent.upload(fileInput, new File(["zip-bytes"], "project.zip"));

    expect(
      await screen.findByText(/is uploaded unchanged, so the folder structure inside the ZIP is preserved/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/placed flat at the archive root/)).not.toBeInTheDocument();
  });

  it("shows static fallback guidance instead of loading forever when limits fail to load", async () => {
    stubFetch({ attempts: [], configFail: true });
    renderPage();
    expect(await screen.findByText("No submissions yet")).toBeInTheDocument();

    expect(
      await screen.findByText(/submission limits could not be loaded/),
    ).toBeInTheDocument();
    expect(screen.getByText(/validated when you submit/)).toBeInTheDocument();
    expect(
      screen.queryByText(/Loading the current submission limits/),
    ).not.toBeInTheDocument();
  });

  it("shows actionable configured byte-limit errors before sending", async () => {
    const requests = stubFetch({ attempts: [], maxUploadBytes: 4 });
    renderPage();
    const fileInput = await screen.findByLabelText("Source files or zip archive");
    await userEvent.upload(fileInput, new File(["print(1)"], "main.py"));
    fireEvent.submit(fileInput.closest("form")!);

    expect(
      await screen.findByText(/the limit is 4 bytes/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/Remove large files or choose a smaller ZIP/)).toBeInTheDocument();
    expect(requests.some((request) => request.method === "POST")).toBe(false);
  });

  it("shows actionable archive-entry errors for an oversized selection", async () => {
    const requests = stubFetch({ attempts: [], maxArchiveMembers: 1 });
    renderPage();
    const fileInput = await screen.findByLabelText("Source files or zip archive");
    await userEvent.upload(fileInput, [
      new File(["a"], "main.py"),
      new File(["b"], "helper.py"),
    ]);
    fireEvent.submit(fileInput.closest("form")!);

    expect(
      await screen.findByText(/selection contains 2 entries; the limit is 1 entry, including folders/),
    ).toBeInTheDocument();
    expect(requests.some((request) => request.method === "POST")).toBe(false);
  });

  it("renders nested source paths as a directory tree", async () => {
    stubFetch({
      files: {
        files: [
          { path: "pkg/util.py", size: 26, text: "def helper():\n    return 2\n" },
          { path: "main.py", size: 24, text: "def main():\n    return 1\n" },
        ],
      },
    });
    const { container } = renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /Attempt 1/ }));
    // Directory row + basenames; full path stays in the title attribute.
    expect(await screen.findByText("pkg/")).toBeInTheDocument();
    const utilButton = screen.getByRole("button", { name: /util\.py/ });
    expect(utilButton).toHaveAttribute("title", "pkg/util.py");
    // Selecting a file shows its contents in the highlighted source viewer.
    await userEvent.click(utilButton);
    await waitFor(() => {
      const viewer = container.querySelector(".source-viewer");
      expect(viewer?.textContent).toContain("def helper");
    });
  });

  it("shows released source with marks and a clickable annotation list", async () => {
    stubFetch();
    const { container } = renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /Attempt 1/ }));
    // Annotation list renders with location + markdown body.
    const card = await screen.findByText(/Nice start\./);
    expect(card).toBeInTheDocument();
    expect(screen.getByText(/solution\.py · line 1, chars 1–3/)).toBeInTheDocument();
    // Keyboard users activate the native jump button to select the file and range.
    const jumpButton = screen.getByRole("button", {
      name: /^Jump to annotation at solution\.py/,
    });
    jumpButton.focus();
    await userEvent.keyboard("{Enter}");
    await waitFor(() => {
      const marks = container.querySelectorAll(".source-viewer mark");
      expect(marks.length).toBeGreaterThan(0);
      expect(marks[0].textContent).toBe("def");
    });
    expect(jumpButton).toHaveAttribute("aria-pressed", "true");
    expect(card.closest("li")?.className).toContain("ring-violet-400");

    // Hovering a mark shows a tooltip with the annotation body.
    const mark = container.querySelector(".source-viewer mark");
    expect(mark).not.toBeNull();
    fireEvent.mouseOver(mark as Element);
    const tip = container.querySelector(".source-viewer + div");
    expect(tip?.className).toContain("shadow-lg");
    expect(tip?.textContent).toContain("Nice start.");

    // Keyboard parity (LA-06): the first fragment of an annotated range is
    // focusable, carries the tooltip as its description, and reveals the
    // same tip on focus; Escape dismisses it.
    const focusable = container.querySelector('.source-viewer mark[tabindex="0"]');
    expect(focusable).not.toBeNull();
    fireEvent.focus(focusable as Element);
    expect(tip?.textContent).toContain("Nice start.");
    expect(focusable?.getAttribute("aria-describedby")).toBe(tip?.id || null);
    fireEvent.keyDown(container.querySelector(".source-viewer") as Element, {
      key: "Escape",
    });

    // Escape deselects the annotation.
    fireEvent.keyDown(document.body, { key: "Escape" });
    await waitFor(() => {
      expect(card.closest("li")?.className).not.toContain("ring-violet-400");
    });

    // Clicking outside the annotation list also deselects it.
    await userEvent.click(card.closest("li") as HTMLElement);
    await waitFor(() => {
      expect(card.closest("li")?.className).toContain("ring-violet-400");
    });
    fireEvent.mouseDown(document.body);
    await waitFor(() => {
      expect(card.closest("li")?.className).not.toContain("ring-violet-400");
    });
  });

  it("shows the group section and adds a member from the roster dropdown", async () => {
    const requests = stubFetch({
      project: { ...PROJECT, group_submissions: true, group_max_size: 3 },
      groupDoc: {
        enabled: true,
        group_max_size: 3,
        enrollment_id: 9,
        group: null,
        candidates: [
          { enrollment_id: 10, name: "Ben" },
          { enrollment_id: 11, name: "Cid" },
        ],
      },
    });
    renderPage();
    expect(await screen.findByRole("heading", { name: "Your group" })).toBeInTheDocument();
    expect(screen.getByText(/not in a group/)).toBeInTheDocument();
    const select = screen.getByLabelText("Add a classmate");
    await userEvent.selectOptions(select, "10");
    await userEvent.click(screen.getByRole("button", { name: "Start group" }));
    expect(
      screen.getByText(/Adding Ben gives them access to this group’s shared attempts/),
    ).toBeInTheDocument();
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Confirm add" }),
    );
    expect(
      requests.some((request) => request.method === "POST" && request.url.includes("/group/")),
    ).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Confirm add" }));
    // After the POST the refreshed document lists both members, and the
    // outcome is announced in a polite live region (LA-08).
    expect(await screen.findByText("Ben")).toBeInTheDocument();
    expect(screen.getByText("(you)")).toBeInTheDocument();
    const notice = await screen.findByText("Ben added to your group.");
    expect(notice.closest("[role='status']")).not.toBeNull();
    expect(document.activeElement).toBe(
      screen.getByRole("heading", { name: "Your group" }),
    );
  });

  it("shows project-group add progress and keeps the confirmation available after an error", async () => {
    let finishAdd!: (response: Response) => void;
    stubFetch({
      project: { ...PROJECT, group_submissions: true, group_max_size: 3 },
      groupDoc: {
        enabled: true,
        group_max_size: 3,
        enrollment_id: 9,
        group: null,
        candidates: [{ enrollment_id: 10, name: "Ben" }],
      },
      addResponse: () =>
        new Promise<Response>((resolve) => {
          finishAdd = resolve;
        }),
    });
    renderPage();
    await screen.findByRole("heading", { name: "Your group" });
    await userEvent.selectOptions(screen.getByLabelText("Add a classmate"), "10");
    await userEvent.click(screen.getByRole("button", { name: "Start group" }));
    await userEvent.click(screen.getByRole("button", { name: "Confirm add" }));
    expect(screen.getByText("Updating group membership…")).toHaveAttribute("role", "status");
    expect(screen.getByRole("button", { name: "Adding…" })).toBeDisabled();
    finishAdd(jsonResponse({ detail: "Group membership could not be updated." }, 400));
    expect(
      await screen.findByText("Group membership could not be updated."),
    ).toHaveAttribute("role", "alert");
    expect(screen.getByRole("button", { name: "Confirm add" })).toBeInTheDocument();
  });

  it("keeps the classmate selector operable after an enrollment_id error and closes the stale confirmation on change", async () => {
    stubFetch({
      project: { ...PROJECT, group_submissions: true, group_max_size: 3 },
      groupDoc: {
        enabled: true,
        group_max_size: 3,
        enrollment_id: 9,
        group: null,
        candidates: [
          { enrollment_id: 10, name: "Ben" },
          { enrollment_id: 11, name: "Cid" },
        ],
      },
      addResponse: () =>
        Promise.resolve(
          jsonResponse(
            {
              code: "validation_error",
              detail: "Validation failed.",
              field_errors: {
                enrollment_id: ["This student already belongs to a group in this project."],
              },
              request_id: "r1",
            },
            400,
          ),
        ),
    });
    const user = userEvent.setup();
    renderPage();
    await screen.findByRole("heading", { name: "Your group" });
    const select = screen.getByLabelText("Add a classmate");
    await user.selectOptions(select, "10");
    await user.click(screen.getByRole("button", { name: "Start group" }));
    await user.click(screen.getByRole("button", { name: "Confirm add" }));
    // The field error renders inline and in the repair summary; the
    // confirmation stays open but the selector must stay operable so the
    // repair link can move focus to it.
    expect(
      await screen.findByText("This student already belongs to a group in this project."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm add" })).toBeInTheDocument();
    expect(select).toBeEnabled();
    await user.click(screen.getByRole("link", { name: "Add a classmate" }));
    expect(document.activeElement).toBe(select);
    // Choosing a different candidate invalidates the open confirmation —
    // its copy names the previous choice — without dropping focus.
    await user.selectOptions(select, "11");
    expect(screen.queryByRole("button", { name: "Confirm add" })).not.toBeInTheDocument();
    expect(document.activeElement).toBe(select);
  });

  it("hides the group section when group submissions are disabled", async () => {
    stubFetch({ project: { ...PROJECT, group_submissions: false, group_max_size: null } });
    renderPage();
    await screen.findByRole("heading", { name: "Build a parser" });
    expect(screen.queryByRole("heading", { name: "Your group" })).not.toBeInTheDocument();
  });

  it("offers removal only for teammates and disables adds at max size", async () => {
    const requests = stubFetch({
      project: { ...PROJECT, group_submissions: true, group_max_size: 2 },
      groupDoc: {
        enabled: true,
        group_max_size: 2,
        enrollment_id: 9,
        group: {
          id: 5,
          members: [
            { enrollment_id: 9, name: "Learner" },
            { enrollment_id: 10, name: "Ben" },
          ],
        },
        candidates: [{ enrollment_id: 11, name: "Cid" }],
      },
    });
    renderPage();
    expect(await screen.findByRole("heading", { name: "Your group" })).toBeInTheDocument();
    // At max size (2/2) the add widgets are disabled.
    expect(screen.getByLabelText("Add a classmate")).toBeDisabled();
    expect(screen.getByRole("button", { name: "Add" })).toBeDisabled();
    expect(screen.getByText(/group is full/i)).toBeInTheDocument();
    // The caller has no remove control; the teammate does. Removal asks
    // for confirmation first and "Keep" cancels without a request.
    expect(
      screen.queryByRole("button", { name: /Remove Learner/ }),
    ).not.toBeInTheDocument();
    const removeTrigger = screen.getByRole("button", { name: /Remove Ben/ });
    await userEvent.click(removeTrigger);
    expect(screen.getByText(/Remove Ben\?/)).toBeInTheDocument();
    expect(screen.getByText(/They will lose access to shared attempts they didn’t submit/))
      .toBeInTheDocument();
    expect(screen.getByText(/To leave yourself, ask a teammate or course staff to remove you/))
      .toBeInTheDocument();
    // Focus moves into the confirmation when it opens (LA-07).
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Confirm" }));
    await userEvent.click(screen.getByRole("button", { name: "Keep" }));
    expect(
      requests.some((r) => r.method === "DELETE"),
    ).toBe(false);
    // Cancelling restores focus to the trigger (LA-07).
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: /Remove Ben/ }),
    );
    await userEvent.click(screen.getByRole("button", { name: /Remove Ben/ }));
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => {
      expect(
        requests.some(
          (r) => r.method === "DELETE" && r.url.endsWith("/group/members/10/"),
        ),
      ).toBe(true);
    });
  });

  it("keeps add widgets enabled just below max size", async () => {
    stubFetch({
      project: { ...PROJECT, group_submissions: true, group_max_size: 3 },
      groupDoc: {
        enabled: true,
        group_max_size: 3,
        enrollment_id: 9,
        group: {
          id: 5,
          members: [
            { enrollment_id: 9, name: "Learner" },
            { enrollment_id: 10, name: "Ben" },
          ],
        },
        candidates: [{ enrollment_id: 11, name: "Cid" }],
      },
    });
    renderPage();
    expect(await screen.findByRole("heading", { name: "Your group" })).toBeInTheDocument();
    expect(screen.getByLabelText("Add a classmate")).toBeEnabled();
    expect(screen.queryByText(/group is full/i)).not.toBeInTheDocument();
  });

  it("lets a learner dispute a test result and shows the pending status", async () => {
    const requests = stubFetch({
      results: {
        ...RESULTS,
        tests: [
          {
            id: "t-ref-1",
            name: "unit suite",
            score: "12.00",
            passed: true,
            points: "12.00",
            status: "passed",
            cases: [],
            regrade_requests: [],
          },
        ],
        manual: [
          {
            stable_key: "11111111-1111-1111-1111-111111111111",
            name: "style",
            max_points: "8.00",
            score: "8.00",
            comment: "Clean",
            regrade_requests: [],
          },
        ],
      },
    });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /Attempt 1/ }));

    // Dispute a hidden-safe test by its opaque ref — the test row's
    // button renders before the manual-criterion table's.
    const disputeTrigger = (await screen.findAllByRole("button", { name: "Request a regrade" }))[0];
    await userEvent.click(disputeTrigger);
    // The form autofocuses its textarea while open; cancelling returns
    // focus to the trigger (LA-07).
    expect(document.activeElement).toBe(
      screen.getByLabelText(/Why should this grade be reviewed/),
    );
    await userEvent.click(screen.getByRole("button", { name: "Cancel regrade request" }));
    expect(document.activeElement).toBe(
      screen.getAllByRole("button", { name: "Request a regrade" })[0],
    );
    await userEvent.click(
      screen.getAllByRole("button", { name: "Request a regrade" })[0],
    );
    await userEvent.type(
      screen.getByLabelText(/Why should this grade be reviewed/),
      "Case 2 looks miscounted",
    );
    await userEvent.click(screen.getByRole("button", { name: "Submit request" }));

    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.method === "POST" &&
            r.url.endsWith("/submissions/42/regrade-requests/") &&
            typeof r.body === "string" &&
            r.body.includes('"target_kind":"test"') &&
            r.body.includes('"target_ref":"t-ref-1"'),
        ),
      ).toBe(true),
    );
    expect(
      await screen.findByText("Pending"),
    ).toBeInTheDocument();
    // The filed request's own text shows in the history entry.
    expect(
      await screen.findByText(/Case 2 looks miscounted/),
    ).toBeInTheDocument();
  });

  it("shows the resolution note and re-dispute action after a resolution", async () => {
    stubFetch({
      results: {
        ...RESULTS,
        tests: [],
        manual: [
          {
            stable_key: "k1",
            name: "style",
            max_points: "8.00",
            score: "8.00",
            comment: "Clean",
            regrade_requests: [
              {
                id: 4,
                reason: "I think this was graded too harshly.",
                status: "upheld",
                resolution_note: "Rubric applied as written.",
                created_at: "2026-11-21T00:00:00Z",
                resolved_at: "2026-11-22T00:00:00Z",
              },
            ],
          },
        ],
      },
    });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /Attempt 1/ }));

    expect(await screen.findByText("Upheld")).toBeInTheDocument();
    expect(screen.getByText(/Rubric applied as written/)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Request another regrade" }),
    ).toBeInTheDocument();
  });

  it("places the regrade-window note below the per-item regrade areas", async () => {
    stubFetch({
      results: {
        ...RESULTS,
        regrade_requests_enabled: false,
        regrade_request_deadline: null,
        tests: [
          {
            ...RESULTS.tests[0],
            id: "t-ref-1",
            regrade_requests: [],
          },
        ],
        manual: [
          {
            ...RESULTS.manual[0],
            regrade_requests: [],
          },
        ],
      },
    });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /Attempt 1/ }));

    const note = await screen.findByText("Regrade requests are closed");
    const testButton = screen.getByRole("button", { name: /unit suite/ });
    const manualCard = screen.getByText("style").closest("li");
    expect(manualCard).not.toBeNull();
    expect(
      testButton.compareDocumentPosition(note) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(
      (manualCard as HTMLElement).compareDocumentPosition(note) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("hides dispute actions and their empty container before results are released", async () => {
    stubFetch({
      results: {
        ...RESULTS,
        released: false,
        tests: [
          {
            ...RESULTS.tests[0],
            id: "t-ref-1",
            regrade_requests: [],
          },
        ],
        manual: [],
      },
    });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /Attempt 1/ }));
    expect((await screen.findAllByText(/Automated:/)).length).toBeGreaterThan(0);
    expect(
      screen.queryByRole("button", { name: "Request a regrade" }),
    ).not.toBeInTheDocument();

    const testButton = await screen.findByRole("button", { name: /unit suite/ });
    expect(testButton.parentElement?.children).toHaveLength(1);

    await userEvent.click(testButton);
    expect(testButton.parentElement?.children).toHaveLength(2);
  });
});
