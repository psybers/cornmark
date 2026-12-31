import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GradingControls } from "./GradingControls";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const RUBRIC = {
  scoring_mode: "additive",
  manual_base: null,
  allow_negative: false,
  allow_over_max: false,
  ready: true,
  entries: [
    {
      id: 501,
      parent_id: null,
      kind: "group",
      title: "Method",
      description: "",
      points: null,
      position: 0,
      depth: 0,
    },
    {
      id: 502,
      parent_id: 501,
      kind: "item",
      title: "Correct setup",
      description: "",
      points: "3.00",
      position: 0,
      depth: 1,
    },
    {
      id: 503,
      parent_id: null,
      kind: "item",
      title: "Final answer",
      description: "",
      points: "2.00",
      position: 1,
      depth: 0,
    },
  ],
};

const RESULT = {
  id: 77,
  submission_version_id: 11,
  question_id: 2,
  status: "graded",
  graded_at: "2026-01-01T00:00:00Z",
  score: "3.00",
  max_points: "5.00",
  selected_item_ids: [502],
  manual_score: null,
  adjustment: "0.00",
  comment: "prior note",
  revision: 3,
  first_grader_email: "instructor@example.com",
  last_grader_email: "instructor@example.com",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const HISTORY = [
  {
    id: 1,
    revision: 1,
    actor_email: "instructor@example.com",
    created_at: "2026-01-01T00:00:00Z",
    before: null,
    after: { ...RESULT, revision: 1, comment: "" },
  },
  {
    id: 2,
    revision: 2,
    actor_email: "ta@example.com",
    created_at: "2026-01-01T01:00:00Z",
    before: { ...RESULT, revision: 1, comment: "" },
    after: { ...RESULT, revision: 2, comment: "ta note" },
  },
];

const COMMENTS = [
  {
    id: 9,
    text: "Show your work.",
    usage_count: 4,
    last_used_at: "2026-01-02T00:00:00Z",
  },
];

const GRADING_GROUP = {
  run_id: 3,
  run_status: "succeeded",
  run_stale: false,
  run_stale_reason: "",
  group: {
    id: 9,
    label: "Same work",
    origin: "manual",
    position: 0,
    finalized: true,
    revision: 2,
  },
  member_count: 2,
  members: [
    {
      submission_version_id: 11,
      submission_id: 5,
      student_name: "Sam Student",
      result: RESULT,
    },
    {
      submission_version_id: 12,
      submission_id: 6,
      student_name: "Other Student",
      result: null,
    },
  ],
};

const GROUP_GRADE_RESPONSE = {
  group: GRADING_GROUP.group,
  member_count: 2,
  results: [
    { ...RESULT, id: 90, revision: 4, score: "3.00" },
    {
      ...RESULT,
      id: 91,
      submission_version_id: 12,
      submission_id: 6,
      revision: 1,
      score: "3.00",
    },
  ],
};

interface RecordedCall {
  method: string;
  url: string;
  body: unknown;
}

function stubApi(
  opts: {
    result?: unknown;
    conflictResult?: unknown;
    deferConflictResult?: boolean;
    conflict?: boolean;
    saveStatus?: number;
    saveStatuses?: number[];
    history?: unknown[] | null;
    gradingGroups?: unknown;
    groupPreview?: unknown;
    groupPreviewStatus?: number;
    groupGrade?: { status?: number; body?: unknown };
  } = {},
) {
  const calls: RecordedCall[] = [];
  const base = "/api/v1/courses/c1/assignments/7";
  // After a save returns 409, the conflict-resolution fetch should see
  // the *newer* server doc, distinct from the initially loaded one.
  let conflicted = false;
  // After a successful group apply, grading-groups/ reflects the
  // written member results — the panel refetches it post-apply.
  let appliedGroupResults: { submission_version_id: number }[] | null = null;
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    const nextSaveStatus = () =>
      opts.saveStatuses?.length ? opts.saveStatuses.shift() : opts.saveStatus;

    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "t" }));
    }
    if (url === `${base}/outline/questions/2/rubric/`) {
      return Promise.resolve(jsonResponse(RUBRIC));
    }
    if (url.startsWith(`${base}/grading/versions/11/results/`)) {
      if (opts.result === null) {
        return Promise.resolve(
          jsonResponse({ detail: "none", code: "not_found", request_id: "t" }, 404),
        );
      }
      if (conflicted && opts.conflictResult === null) {
        return Promise.resolve(
          jsonResponse({ detail: "gone", code: "not_found", request_id: "t" }, 404),
        );
      }
      if (conflicted && opts.deferConflictResult) {
        return new Promise<Response>(() => {});
      }
      const doc =
        conflicted && opts.conflictResult !== undefined
          ? opts.conflictResult
          : (opts.result ?? RESULT);
      return Promise.resolve(jsonResponse(doc));
    }
    if (url === `${base}/grading/questions/2/comments/`) {
      return Promise.resolve(jsonResponse(COMMENTS));
    }
    if (url === `${base}/grading/score-preview/`) {
      return Promise.resolve(
        jsonResponse({ score: "3.00", max_points: "5.00", scoring_mode: "additive" }),
      );
    }
    if (url === `${base}/grading/results/` && method === "POST") {
      calls.push({ method, url, body });
      const failStatus = nextSaveStatus();
      if (failStatus) {
        if (failStatus === 409) conflicted = true;
        return Promise.resolve(
          jsonResponse(
            { detail: "nope", code: "error", request_id: "t" },
            failStatus,
          ),
        );
      }
      if (opts.conflict) {
        conflicted = true;
        return Promise.resolve(
          jsonResponse(
            {
              code: "conflict",
              detail: "stale",
              request_id: "t",
              result: RESULT,
            },
            409,
          ),
        );
      }
      return Promise.resolve(jsonResponse({ ...RESULT, id: 78, revision: 1 }));
    }
    if (url === `${base}/grading/results/77/history/` && method === "GET") {
      if (opts.history === null) {
        return Promise.resolve(
          jsonResponse({ detail: "gone", code: "not_found", request_id: "t" }, 404),
        );
      }
      return Promise.resolve(jsonResponse(opts.history ?? HISTORY));
    }
    if (url.startsWith(`${base}/answer-questions/2/grading-groups/`)) {
      const payload = (opts.gradingGroups ?? { results: [] }) as {
        results?: {
          members?: { submission_version_id: number; result: unknown }[];
        }[];
      };
      if (appliedGroupResults !== null && payload.results !== undefined) {
        const byVersion = new Map(
          appliedGroupResults.map((r) => [r.submission_version_id, r]),
        );
        return Promise.resolve(
          jsonResponse({
            results: payload.results.map((g) => ({
              ...g,
              members: (g.members ?? []).map((m) => ({
                ...m,
                result: byVersion.get(m.submission_version_id) ?? m.result,
              })),
            })),
          }),
        );
      }
      return Promise.resolve(jsonResponse(payload));
    }
    if (url.endsWith("/grade-preview/") && method === "GET") {
      if (opts.groupPreviewStatus) {
        return Promise.resolve(
          jsonResponse(
            { detail: "gone", code: "not_found", request_id: "t" },
            opts.groupPreviewStatus,
          ),
        );
      }
      return Promise.resolve(jsonResponse(opts.groupPreview ?? GRADING_GROUP));
    }
    if (url.endsWith("/grade/") && method === "POST") {
      calls.push({ method, url, body });
      const failStatus = opts.groupGrade?.status;
      if (failStatus) {
        return Promise.resolve(
          jsonResponse(
            { detail: "conflict", code: "conflict", request_id: "t" },
            failStatus,
          ),
        );
      }
      const gradeResponse = (opts.groupGrade?.body ?? GROUP_GRADE_RESPONSE) as {
        results?: { submission_version_id: number }[];
      };
      appliedGroupResults = gradeResponse.results ?? null;
      return Promise.resolve(jsonResponse(gradeResponse));
    }
    if (url.startsWith(`${base}/grading/results/`) && method === "PATCH") {
      calls.push({ method, url, body });
      const failStatus = nextSaveStatus();
      if (failStatus) {
        if (failStatus === 409) conflicted = true;
        return Promise.resolve(
          jsonResponse(
            { detail: "nope", code: "error", request_id: "t" },
            failStatus,
          ),
        );
      }
      if (opts.conflict) {
        conflicted = true;
        return Promise.resolve(
          jsonResponse(
            { code: "conflict", detail: "stale", request_id: "t", result: RESULT },
            409,
          ),
        );
      }
      return Promise.resolve(jsonResponse({ ...RESULT, revision: RESULT.revision + 1 }));
    }
    return Promise.resolve(
      jsonResponse({ detail: "not found", code: "not_found", request_id: "t" }, 404),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls };
}

function renderControls(extra: Record<string, unknown> = {}) {
  return render(
    <GradingControls
      courseId="c1"
      assignmentId={7}
      versionId={11}
      questionId={2}
      maxPoints="5.00"
      {...extra}
    />,
  );
}

beforeEach(() => {
  stubApi();
});

describe("GradingControls", () => {
  it("loads rubric, existing result, and comment suggestions", async () => {
    renderControls();
    expect(await screen.findByText("Method")).toBeInTheDocument();
    expect(screen.getByText("Correct setup")).toBeInTheDocument();
    expect(screen.getByLabelText("Comment")).toHaveValue("prior note");
    expect(screen.getByText("Graded last by instructor@example.com")).toBeInTheDocument();
    expect(screen.getByText("Show your work.")).toBeInTheDocument();
    // Existing selection is reflected in the checkbox.
    expect(screen.getByRole("checkbox", { name: /Correct setup/ })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: /Final answer/ })).not.toBeChecked();
  });

  it("toggles rubric items and saves via PATCH with CAS revision", async () => {
    const { calls } = stubApi();
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");

    await user.click(screen.getByRole("checkbox", { name: /Final answer/ }));

    await waitFor(
      () => expect(calls.some((c) => c.method === "PATCH")).toBe(true),
      { timeout: 4000 },
    );
    await waitFor(() =>
      expect(screen.getByTestId("save-state")).toHaveAttribute("data-state", "saved"),
    );
    const patch = calls.find((c) => c.method === "PATCH");
    expect(patch).toBeDefined();
    expect(patch!.url).toContain("/grading/results/77/");
    expect(patch!.body).toMatchObject({
      expected_revision: 3,
      selected_item_ids: expect.arrayContaining([502, 503]),
      comment: "prior note",
      adjustment: "0.00",
    });
  });

  it("creates a result via POST when none exists", async () => {
    const { calls } = stubApi({ result: null });
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");

    // No Save button: an edit triggers the debounced autosave POST.
    await user.click(screen.getByRole("checkbox", { name: /Final answer/ }));
    await waitFor(
      () => expect(calls.some((c) => c.method === "POST")).toBe(true),
      { timeout: 4000 },
    );
    await waitFor(() =>
      expect(screen.getByTestId("save-state")).toHaveAttribute("data-state", "saved"),
    );
    const post = calls.find((c) => c.method === "POST");
    expect(post!.body).toMatchObject({
      expected_revision: 0,
      submission_version_id: 11,
      question_id: 2,
    });
  });

  it("appends a saved comment suggestion without replacing the current comment", async () => {
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");
    expect(screen.getByText(/append it without replacing the current comment/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Show your work/ }));
    expect(screen.getByLabelText("Comment")).toHaveValue("prior note\nShow your work.");
  });

  it("explains adjustment sign, units, and score bounds", async () => {
    renderControls();
    await screen.findByText("Method");
    const input = screen.getByLabelText("Adjustment");
    expect(input).toHaveAccessibleDescription(/Signed adjustment in points/);
    expect(input).toHaveAccessibleDescription(/positive values add points; negative values subtract them/);
    expect(input).toHaveAccessibleDescription(/stay at or above 0 and stay at or below 5\.00 pts/);
  });

  it("keeps inputs and shows an error on save conflict", async () => {
    stubApi({ conflict: true });
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");
    const commentBox = screen.getByLabelText("Comment");
    await user.clear(commentBox);
    await user.type(commentBox, "edited note");

    // Autosave fires after the debounce and hits the 409.
    await waitFor(
      () =>
        expect(screen.getByTestId("save-state")).toHaveAttribute(
          "data-state",
          "conflict",
        ),
      { timeout: 4000 },
    );
    expect(screen.getByRole("alert")).toHaveTextContent(/conflict/i);
    expect(commentBox).toHaveValue("edited note");
    expect(screen.getByTestId("save-state")).not.toHaveAttribute("data-state", "saved");
  });

  it("announces conflict-resolution loading with one polite status", async () => {
    stubApi({ conflict: true, deferConflictResult: true });
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");
    const commentBox = screen.getByLabelText("Comment");
    await user.clear(commentBox);
    await user.type(commentBox, "edited note");

    const panel = await screen.findByTestId("conflict-panel", undefined, {
      timeout: 4000,
    });
    const loading = within(panel).getByRole("status");
    expect(loading).toHaveTextContent("Loading the current server version…");
    expect(loading.tagName).toBe("P");
    expect(within(panel).getAllByRole("status")).toHaveLength(1);
  });

  it("compares preserved edits with the server result and adopts it on reload", async () => {
    const serverDoc = {
      ...RESULT,
      revision: 5,
      comment: "server note",
      selected_item_ids: [503],
      last_grader_email: "ta@example.com",
    };
    stubApi({ conflict: true, conflictResult: serverDoc });
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");
    const commentBox = screen.getByLabelText("Comment");
    await user.clear(commentBox);
    await user.type(commentBox, "my edited note");

    const panel = await screen.findByTestId("conflict-panel", undefined, {
      timeout: 4000,
    });
    // Side-by-side comparison: local edits vs the fetched server doc.
    expect(panel).toHaveTextContent("Server rev 5");
    expect(panel).toHaveTextContent("ta@example.com");
    expect(panel).toHaveTextContent("my edited note");
    expect(panel).toHaveTextContent("server note");
    expect(panel).toHaveTextContent("Final answer"); // server's item 503

    await user.click(
      screen.getByRole("button", { name: "Use server version" }),
    );
    // Local state now mirrors the server; nothing is dirty.
    await waitFor(() =>
      expect(commentBox).toHaveValue("server note"),
    );
    expect(
      screen.getByRole("checkbox", { name: /Correct setup/ }),
    ).not.toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: /Final answer/ }),
    ).toBeChecked();
    expect(screen.getByTestId("save-state")).toHaveAttribute(
      "data-state",
      "clean",
    );
    expect(screen.queryByTestId("conflict-panel")).not.toBeInTheDocument();
  });

  it("reapplies preserved edits against the latest server revision", async () => {
    const serverDoc = {
      ...RESULT,
      revision: 5,
      comment: "server note",
      last_grader_email: "ta@example.com",
    };
    const { calls } = stubApi({
      saveStatuses: [409],
      conflictResult: serverDoc,
    });
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");
    const commentBox = screen.getByLabelText("Comment");
    await user.clear(commentBox);
    await user.type(commentBox, "my edited note");

    await screen.findByTestId("conflict-panel", undefined, { timeout: 4000 });
    await user.click(screen.getByRole("button", { name: "Reapply my edits" }));

    await waitFor(() =>
      expect(screen.getByTestId("save-state")).toHaveAttribute(
        "data-state",
        "saved",
      ),
    );
    const patches = calls.filter((c) => c.method === "PATCH");
    expect(patches).toHaveLength(2);
    // First attempt used the stale revision; reapply used the fetched one.
    expect(patches[0].body).toMatchObject({ expected_revision: 3 });
    expect(patches[1].body).toMatchObject({
      expected_revision: 5,
      comment: "my edited note",
    });
    // Local inputs were never overwritten by the server doc.
    expect(commentBox).toHaveValue("my edited note");
  });

  it("shows an explicit unavailable state when the conflict refresh 404s", async () => {
    stubApi({ saveStatuses: [409], conflictResult: null });
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");
    const commentBox = screen.getByLabelText("Comment");
    await user.clear(commentBox);
    await user.type(commentBox, "still mine");

    const panel = await screen.findByTestId("conflict-panel", undefined, {
      timeout: 4000,
    });
    // Explicit unavailable state — not an endless "Loading…".
    await waitFor(() =>
      expect(panel).toHaveTextContent("current server result is unavailable"),
    );
    expect(panel).not.toHaveTextContent("Loading the current server version");
    // Recovery paths: retry the lookup or keep editing (edits preserved).
    await user.click(
      screen.getByRole("button", { name: "Keep editing" }),
    );
    expect(screen.queryByTestId("conflict-panel")).not.toBeInTheDocument();
    expect(commentBox).toHaveValue("still mine");
    expect(screen.getByTestId("save-state")).toHaveAttribute(
      "data-state",
      "dirty",
    );
  });

  it("keeps local edits dirty when the grader chooses to keep editing", async () => {
    stubApi({ conflict: true, conflictResult: { ...RESULT, revision: 5 } });
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");
    const commentBox = screen.getByLabelText("Comment");
    await user.clear(commentBox);
    await user.type(commentBox, "still mine");
    await screen.findByTestId("conflict-panel", undefined, { timeout: 4000 });

    await user.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.queryByTestId("conflict-panel")).not.toBeInTheDocument();
    expect(commentBox).toHaveValue("still mine");
    // Autosave retries against the still-conflicting server and the
    // comparison panel returns with fresh data.
    await waitFor(
      () => expect(screen.getByTestId("conflict-panel")).toBeInTheDocument(),
      { timeout: 4000 },
    );
  });

  it("ignores a stale preview response that resolves after a newer one", async () => {
    // Deferred preview responses resolved out of order.
    const pending: ((score: string) => void)[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        if (url === "/api/v1/auth/csrf/") {
          return Promise.resolve(jsonResponse({ csrf_token: "t" }));
        }
        if (url.endsWith("/rubric/")) return Promise.resolve(jsonResponse(RUBRIC));
        if (url.includes("/grading/versions/11/results/")) {
          return Promise.resolve(jsonResponse(RESULT));
        }
        if (url.endsWith("/comments/")) return Promise.resolve(jsonResponse([]));
        if (url.endsWith("/grading/score-preview/") && method === "POST") {
          return new Promise<Response>((resolve) => {
            pending.push((score: string) =>
              resolve(
                jsonResponse({
                  score,
                  max_points: "5.00",
                  scoring_mode: "additive",
                }),
              ),
            );
          });
        }
        return Promise.resolve(
          jsonResponse({ detail: "nf", code: "not_found", request_id: "t" }, 404),
        );
      }),
    );

    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      renderControls();
      await screen.findByText("Method");
      // Initial preview request fires after the debounce.
      await vi.advanceTimersByTimeAsync(500);
      expect(pending.length).toBe(1);

      // Change inputs twice; each schedules a newer preview request.
      await user.click(screen.getByRole("checkbox", { name: /Final answer/ }));
      await vi.advanceTimersByTimeAsync(500);
      expect(pending.length).toBe(2);
      await user.click(screen.getByRole("checkbox", { name: /Correct setup/ }));
      await vi.advanceTimersByTimeAsync(500);
      expect(pending.length).toBe(3);

      // Newest resolves first with "9.00", then the stale middle one with "1.00".
      await act(async () => {
        pending[2]("9.00");
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(screen.getByText("9.00", { exact: false })).toBeInTheDocument();
      await act(async () => {
        pending[1]("1.00");
        await vi.advanceTimersByTimeAsync(0);
      });
      // Stale response must not overwrite the newer score.
      expect(screen.getByText("9.00", { exact: false })).toBeInTheDocument();
      expect(screen.queryByText("1.00", { exact: false })).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows the manual score input only in manual mode", async () => {
    const manualRubric = {
      ...RUBRIC,
      scoring_mode: "manual",
      manual_base: "5.00",
      entries: [],
    };
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/v1/auth/csrf/") {
          return Promise.resolve(jsonResponse({ csrf_token: "t" }));
        }
        if (url.endsWith("/rubric/")) return Promise.resolve(jsonResponse(manualRubric));
        if (url.includes("/grading/versions/11/results/")) {
          return Promise.resolve(
            jsonResponse({ detail: "none", code: "not_found", request_id: "t" }, 404),
          );
        }
        if (url.endsWith("/comments/")) return Promise.resolve(jsonResponse([]));
        if (url.endsWith("/grading/score-preview/")) {
          return Promise.resolve(
            jsonResponse({ score: "4.00", max_points: "5.00", scoring_mode: "manual" }),
          );
        }
        return Promise.resolve(
          jsonResponse({ detail: "nf", code: "not_found", request_id: "t" }, 404),
        );
      }),
    );
    renderControls();
    expect(await screen.findByLabelText("Manual score")).toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  });

  it("autosaves dirty edits after the debounce and reports saved", async () => {
    const { calls } = stubApi();
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");

    await user.type(screen.getByLabelText("Comment"), "x");
    expect(screen.getByTestId("save-state")).toHaveAttribute("data-state", "dirty");

    await waitFor(
      () =>
        expect(calls.some((c) => c.method === "PATCH")).toBe(true),
      { timeout: 4000 },
    );
    await waitFor(() =>
      expect(screen.getByTestId("save-state")).toHaveAttribute("data-state", "saved"),
    );
  });

  it("keeps inputs and shows retry after a failed save", async () => {
    stubApi({ saveStatus: 500 });
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");

    await user.type(screen.getByLabelText("Comment"), "x");
    expect(await screen.findByRole("alert", undefined, { timeout: 4000 }))
      .toHaveTextContent("nope");
    expect(screen.getByTestId("save-state")).toHaveAttribute("data-state", "failed");
    expect(screen.getByLabelText("Comment")).toHaveValue("prior notex");
    expect(screen.getByRole("button", { name: "Retry save" })).toBeInTheDocument();
  });

  it("keeps inputs and explains session expiry on 401", async () => {
    stubApi({ saveStatus: 401 });
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");

    await user.type(screen.getByLabelText("Comment"), "x");
    expect(await screen.findByRole("alert", undefined, { timeout: 4000 }))
      .toHaveTextContent(/session expired/i);
    expect(screen.getByLabelText("Comment")).toHaveValue("prior notex");
    expect(screen.getByTestId("save-state")).toHaveAttribute("data-state", "failed");
  });

  it("never sends a status field — results are graded on save", async () => {
    const { calls } = stubApi();
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");

    await user.click(screen.getByRole("checkbox", { name: /Final answer/ }));
    await waitFor(
      () => expect(calls.some((c) => c.method === "PATCH")).toBe(true),
      { timeout: 4000 },
    );
    const patch = calls.find((c) => c.method === "PATCH")!;
    expect(patch.body).not.toHaveProperty("status");
    // No draft/finalise controls remain.
    expect(screen.queryByRole("button", { name: "Mark graded" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reopen" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
  });

  it("keeps edits made during an in-flight save dirty and resaves", async () => {
    const base = "/api/v1/courses/c1/assignments/7";
    const patchResolvers: Array<(r: Response) => void> = [];
    const patchBodies: unknown[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        if (url === "/api/v1/auth/csrf/") {
          return Promise.resolve(jsonResponse({ csrf_token: "t" }));
        }
        if (url === `${base}/outline/questions/2/rubric/`) {
          return Promise.resolve(jsonResponse(RUBRIC));
        }
        if (url.startsWith(`${base}/grading/versions/11/results/`)) {
          return Promise.resolve(jsonResponse(RESULT));
        }
        if (url === `${base}/grading/questions/2/comments/`) {
          return Promise.resolve(jsonResponse(COMMENTS));
        }
        if (url === `${base}/grading/score-preview/`) {
          return Promise.resolve(
            jsonResponse({ score: "3.00", max_points: "5.00", scoring_mode: "additive" }),
          );
        }
        if (url.startsWith(`${base}/grading/results/`) && method === "PATCH") {
          patchBodies.push(JSON.parse(String(init?.body)));
          return new Promise<Response>((resolve) => patchResolvers.push(resolve));
        }
        return Promise.resolve(
          jsonResponse({ detail: "nf", code: "not_found", request_id: "t" }, 404),
        );
      }),
    );
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");

    const comment = screen.getByLabelText("Comment");
    await user.clear(comment);
    await user.type(comment, "first");
    // Autosave fires after the debounce; the PATCH stays in flight.
    await waitFor(() => expect(patchResolvers).toHaveLength(1), { timeout: 4000 });

    // Edit again while the first PATCH is still in flight.
    await user.type(comment, "-more");
    await act(async () => {
      patchResolvers[0](jsonResponse({ ...RESULT, revision: 4 }));
    });

    // The stale response must not report saved — the newer edit stays
    // dirty and a follow-up save is scheduled for it. (Autosave may
    // already show "saving" for that follow-up by the time we poll, so
    // assert the resave itself rather than the transient dirty label.)
    await waitFor(() => expect(patchResolvers).toHaveLength(2), { timeout: 4000 });
    expect(screen.getByTestId("save-state")).not.toHaveAttribute("data-state", "saved");
    await act(async () => {
      patchResolvers[1](jsonResponse({ ...RESULT, revision: 5 }));
    });
    await waitFor(() =>
      expect(screen.getByTestId("save-state")).toHaveAttribute("data-state", "saved"),
    );
    expect((patchBodies[1] as { comment: string }).comment).toBe("first-more");
  });

  it("retries a failed autosave with the retry button", async () => {
    const { calls } = stubApi({ result: null, saveStatuses: [500] });
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");

    await user.click(screen.getByRole("checkbox", { name: /Final answer/ }));
    await waitFor(
      () => expect(screen.getByTestId("save-state")).toHaveAttribute("data-state", "failed"),
      { timeout: 4000 },
    );
    await user.click(screen.getByRole("button", { name: "Retry save" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(2), {
      timeout: 4000,
    });
    for (const post of calls.filter((c) => c.method === "POST")) {
      expect(post.body).not.toHaveProperty("status");
    }
  });

  it("flush awaits an in-flight save instead of reporting failure", async () => {
    const base = "/api/v1/courses/c1/assignments/7";
    const patchResolvers: Array<(r: Response) => void> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        if (url === "/api/v1/auth/csrf/") {
          return Promise.resolve(jsonResponse({ csrf_token: "t" }));
        }
        if (url === `${base}/outline/questions/2/rubric/`) {
          return Promise.resolve(jsonResponse(RUBRIC));
        }
        if (url.startsWith(`${base}/grading/versions/11/results/`)) {
          return Promise.resolve(jsonResponse(RESULT));
        }
        if (url === `${base}/grading/questions/2/comments/`) {
          return Promise.resolve(jsonResponse(COMMENTS));
        }
        if (url === `${base}/grading/score-preview/`) {
          return Promise.resolve(
            jsonResponse({ score: "3.00", max_points: "5.00", scoring_mode: "additive" }),
          );
        }
        if (url.startsWith(`${base}/grading/results/`) && method === "PATCH") {
          return new Promise<Response>((resolve) => patchResolvers.push(resolve));
        }
        return Promise.resolve(
          jsonResponse({ detail: "nf", code: "not_found", request_id: "t" }, 404),
        );
      }),
    );
    let flushFn: (() => Promise<boolean>) | null = null;
    const user = userEvent.setup();
    renderControls({ registerFlush: (fn: (() => Promise<boolean>) | null) => { flushFn = fn; } });
    await screen.findByText("Method");

    await user.type(screen.getByLabelText("Comment"), "x");
    // Autosave debounce starts the PATCH; it stays in flight.
    await waitFor(() => expect(patchResolvers).toHaveLength(1), { timeout: 4000 });

    // Flush while the PATCH is still in flight: it must await the same
    // request and resolve true — not fail because a save is running.
    const flushPromise = flushFn!();
    let resolved: boolean | null = null;
    void flushPromise.then((v) => { resolved = v; });
    await act(async () => {
      patchResolvers[0](jsonResponse({ ...RESULT, revision: 4 }));
    });
    await expect(flushPromise).resolves.toBe(true);
    expect(resolved).toBe(true);
    expect(patchResolvers).toHaveLength(1);
    await waitFor(() =>
      expect(screen.getByTestId("save-state")).toHaveAttribute("data-state", "saved"),
    );
  });

  it("arms the navigation guard after a failed autosave", async () => {
    const dirtyCalls: boolean[] = [];
    const { calls } = stubApi({ saveStatuses: [500] });
    let flushFn: (() => Promise<boolean>) | null = null;
    const user = userEvent.setup();
    renderControls({
      onDirtyChange: (d: boolean) => dirtyCalls.push(d),
      registerFlush: (fn: (() => Promise<boolean>) | null) => { flushFn = fn; },
    });
    await screen.findByText("Method");

    await user.type(screen.getByLabelText("Comment"), "x");
    await waitFor(
      () => expect(screen.getByTestId("save-state")).toHaveAttribute("data-state", "failed"),
      { timeout: 4000 },
    );
    // The failed save keeps the edits dirty for the nav guard.
    expect(dirtyCalls).toContain(true);

    // Flush retries the pending save; second attempt succeeds.
    await expect(flushFn!()).resolves.toBe(true);
    const patches = calls.filter((c) => c.method === "PATCH");
    expect(patches).toHaveLength(2);
    for (const patch of patches) {
      expect(patch.body).not.toHaveProperty("status");
    }
    expect(dirtyCalls[dirtyCalls.length - 1]).toBe(false);
  });

  it("arms the navigation guard during a delayed failing save", async () => {
    const base = "/api/v1/courses/c1/assignments/7";
    const patchResolvers: Array<(r: Response) => void> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        if (url === "/api/v1/auth/csrf/") {
          return Promise.resolve(jsonResponse({ csrf_token: "t" }));
        }
        if (url === `${base}/outline/questions/2/rubric/`) {
          return Promise.resolve(jsonResponse(RUBRIC));
        }
        if (url.startsWith(`${base}/grading/versions/11/results/`)) {
          return Promise.resolve(jsonResponse(RESULT));
        }
        if (url === `${base}/grading/questions/2/comments/`) {
          return Promise.resolve(jsonResponse(COMMENTS));
        }
        if (url === `${base}/grading/score-preview/`) {
          return Promise.resolve(
            jsonResponse({ score: "3.00", max_points: "5.00", scoring_mode: "additive" }),
          );
        }
        if (url.startsWith(`${base}/grading/results/`) && method === "PATCH") {
          return new Promise<Response>((resolve) => patchResolvers.push(resolve));
        }
        return Promise.resolve(
          jsonResponse({ detail: "nf", code: "not_found", request_id: "t" }, 404),
        );
      }),
    );
    const dirtyCalls: boolean[] = [];
    let flushFn: (() => Promise<boolean>) | null = null;
    const user = userEvent.setup();
    renderControls({
      onDirtyChange: (d: boolean) => dirtyCalls.push(d),
      registerFlush: (fn: (() => Promise<boolean>) | null) => { flushFn = fn; },
    });
    await screen.findByText("Method");

    // An edit schedules an autosave PATCH that stays in flight. The
    // guard must stay armed before the request resolves, not after it
    // fails.
    await user.type(screen.getByLabelText("Comment"), "x");
    await waitFor(() => expect(patchResolvers).toHaveLength(1), { timeout: 4000 });
    expect(dirtyCalls).toContain(true);

    // A navigation flush during the flight awaits it; the delayed 500
    // then surfaces as a failed flush — the override stays pending.
    const flushPromise = flushFn!();
    await act(async () => {
      patchResolvers[0](
        jsonResponse({ detail: "nope", code: "error", request_id: "t" }, 500),
      );
    });
    await expect(flushPromise).resolves.toBe(false);
    expect(screen.getByTestId("save-state")).toHaveAttribute("data-state", "failed");
    expect(dirtyCalls[dirtyCalls.length - 1]).toBe(true);
  });

  it("toggles the first rubric item with key 1 and announces it", async () => {
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");
    await act(async () => {});
    const box = screen.getByRole("checkbox", { name: /Correct setup/ });
    expect(box).toBeChecked(); // loaded selection includes 502

    fireEvent.keyDown(window, { key: "1" });
    await waitFor(() => expect(box).not.toBeChecked());
    expect(screen.getByText(/Rubric item 1 deselected: Correct setup/)).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "2" });
    await waitFor(() =>
      expect(screen.getByRole("checkbox", { name: /Final answer/ })).toBeChecked(),
    );
    void user;
  });

  it("ignores digit shortcuts while typing in the comment", async () => {
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");
    const comment = screen.getByLabelText("Comment");
    await user.click(comment);
    fireEvent.keyDown(comment, { key: "1" });
    expect(screen.getByRole("checkbox", { name: /Correct setup/ })).toBeChecked();
  });

  it("ignores Shift-modified digit shortcuts", async () => {
    renderControls();
    await screen.findByText("Method");
    fireEvent.keyDown(window, { key: "1", shiftKey: true });
    expect(screen.getByRole("checkbox", { name: /Correct setup/ })).toBeChecked();
  });

  it("suppresses item shortcuts when suppressShortcuts is set", async () => {
    renderControls({ suppressShortcuts: true });
    await screen.findByText("Method");
    fireEvent.keyDown(window, { key: "1" });
    expect(screen.getByRole("checkbox", { name: /Correct setup/ })).toBeChecked();
  });

  it("shows last grader and expandable append-only history", async () => {
    const user = userEvent.setup();
    stubApi({
      result: {
        ...RESULT,
        first_grader_email: "instructor@example.com",
        last_grader_email: "ta@example.com",
      },
    });
    renderControls();
    await screen.findByText("Method");
    expect(screen.getByText("Graded last by ta@example.com")).toBeInTheDocument();
    expect(screen.queryByText(/first:/)).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Grading history/ }));
    // Newest entry first; each line carries revision, actor, and time.
    expect(await screen.findByText(/rev 2/)).toBeInTheDocument();
    expect(screen.getAllByText(/ta@example\.com/).length).toBeGreaterThan(0);
    expect(screen.getByText(/rev 1/)).toBeInTheDocument();
  });

  it("shows an error when the history fetch fails", async () => {
    const user = userEvent.setup();
    stubApi({ history: null });
    renderControls();
    await screen.findByText("Method");
    await user.click(screen.getByRole("button", { name: /Grading history/ }));
    expect(
      await screen.findByText("Could not load grading history."),
    ).toBeInTheDocument();
  });

  // --- Group grading (P13-02) -------------------------------------------------

  it("hides the group panel when the answer is in no finalized group", async () => {
    renderControls();
    await screen.findByText("Method");
    await waitFor(() =>
      expect(screen.queryByTestId("group-grade-panel")).not.toBeInTheDocument(),
    );
  });

  it("previews affected members then applies the grade to the whole group", async () => {
    const { calls } = stubApi({ gradingGroups: { results: [GRADING_GROUP] } });
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");

    const panel = await screen.findByTestId("group-grade-panel");
    expect(panel).toHaveTextContent("one of 2 in a finalized group");
    expect(panel).toHaveTextContent("Sam Student (this answer)");
    expect(panel).toHaveTextContent("Other Student");

    await user.click(screen.getByRole("button", { name: /Grade whole group/ }));
    // Fresh affected-answers preview before applying.
    expect(
      await screen.findByText(/Apply this grade to all 2 answers/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/exact matches do not add another history entry/),
    ).toBeInTheDocument();
    // The confirm does not re-list members — each name appears once,
    // in the panel's member list above.
    expect(screen.queryByText(/was /)).not.toBeInTheDocument();
    expect(screen.getAllByText("Other Student")).toHaveLength(1);
    expect(screen.getAllByText(/Sam Student/)).toHaveLength(1);

    await user.click(screen.getByRole("button", { name: "Apply to group" }));
    await waitFor(() =>
      expect(screen.getByText(/Applied to 2 answers/)).toBeInTheDocument(),
    );
    const gradeCall = calls.find((c) => c.url.endsWith("/grade/"));
    expect(gradeCall).toBeDefined();
    expect(gradeCall!.url).toContain("/answer-group-runs/3/groups/9/grade/");
    // The group grade carries the current form inputs — never a score.
    expect(gradeCall!.body).toMatchObject({
      selected_item_ids: [502],
      adjustment: "0.00",
      comment: "prior note",
      manual_score: null,
    });
    expect(gradeCall!.body).not.toHaveProperty("score");
    expect(gradeCall!.body).not.toHaveProperty("expected_revision");
    // This member's result was refreshed from the apply response.
    expect(screen.getByTestId("save-state")).toHaveAttribute("data-state", "saved");
    // Every member's row reflects its new result — no stale "ungraded".
    await waitFor(() =>
      expect(screen.queryByText("ungraded")).not.toBeInTheDocument(),
    );
    const otherRow = screen.getByText("Other Student").closest("li");
    expect(otherRow).toHaveTextContent("3.00");
  });

  it("keeps the confirm open and reports nothing was written on a group 409", async () => {
    stubApi({
      gradingGroups: { results: [GRADING_GROUP] },
      groupGrade: { status: 409 },
    });
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");
    await user.click(await screen.findByRole("button", { name: /Grade whole group/ }));
    await screen.findByText(/Apply this grade to all 2 answers/);
    await user.click(screen.getByRole("button", { name: "Apply to group" }));

    expect(
      await screen.findByText(/Group grade conflict.*nothing was written/),
    ).toBeInTheDocument();
    // Confirm stays open for explicit retry/cancel.
    expect(
      screen.getByRole("button", { name: "Apply to group" }),
    ).toBeInTheDocument();
  });

  it("surfaces a preview failure without opening the confirm", async () => {
    const { calls } = stubApi({
      gradingGroups: { results: [GRADING_GROUP] },
      groupPreviewStatus: 404,
    });
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");
    await user.click(await screen.findByRole("button", { name: /Grade whole group/ }));

    // The API detail surfaces in the panel status line; the confirm
    // never opens and no grade request is sent.
    expect(await screen.findByText("gone")).toBeInTheDocument();
    expect(
      screen.queryByText(/Apply this grade to all/),
    ).not.toBeInTheDocument();
    expect(calls.some((c) => c.url.endsWith("/grade/"))).toBe(false);
  });

  it("warns when the finalized group comes from a stale run", async () => {
    stubApi({
      gradingGroups: {
        results: [
          {
            ...GRADING_GROUP,
            run_stale: true,
            run_stale_reason: "template_revision",
          },
        ],
      },
    });
    renderControls();
    await screen.findByText("Method");

    const panel = await screen.findByTestId("group-grade-panel");
    expect(panel).toHaveTextContent(/may be stale/);
    expect(panel).toHaveTextContent(/Answer groups page/);
    // Grading is still offered — the warning is advisory, not a block.
    expect(
      screen.getByRole("button", { name: /Grade whole group/ }),
    ).toBeInTheDocument();
  });

  it("group grade panel is operable by keyboard alone", async () => {
    const { calls } = stubApi({ gradingGroups: { results: [GRADING_GROUP] } });
    const user = userEvent.setup();
    renderControls();
    await screen.findByText("Method");

    // Tab until the group's action button holds focus, then open the
    // preview with Space (native button activation).
    const openButton = await screen.findByRole("button", {
      name: /Grade whole group/,
    });
    for (let i = 0; i < 200 && document.activeElement !== openButton; i += 1) {
      await user.tab();
    }
    expect(openButton).toHaveFocus();
    await user.keyboard(" ");
    expect(
      await screen.findByText(/Apply this grade to all 2 answers/),
    ).toBeInTheDocument();

    // Tab to "Apply to group" and activate it with Enter.
    const applyButton = screen.getByRole("button", { name: "Apply to group" });
    for (let i = 0; i < 200 && document.activeElement !== applyButton; i += 1) {
      await user.tab();
    }
    expect(applyButton).toHaveFocus();
    await user.keyboard("{Enter}");

    await waitFor(() =>
      expect(screen.getByText(/Applied to 2 answers/)).toBeInTheDocument(),
    );
    expect(calls.some((c) => c.url.endsWith("/grade/"))).toBe(true);
  });
});
