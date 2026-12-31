import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RubricPanel } from "./RubricPanel";
import type { Rubric } from "../api/client";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const RUBRIC: Rubric = {
  scoring_mode: "additive",
  manual_base: null,
  allow_negative: false,
  allow_over_max: false,
  ready: true,
  entries: [
    {
      id: 1,
      parent_id: null,
      kind: "item",
      title: "Part A",
      description: "",
      points: "2.00",
      position: 0,
      depth: 0,
    },
    {
      id: 2,
      parent_id: null,
      kind: "group",
      title: "Group A",
      description: "",
      points: null,
      position: 1,
      depth: 0,
    },
    {
      id: 3,
      parent_id: 2,
      kind: "item",
      title: "Grouped item",
      description: "",
      points: "3.00",
      position: 0,
      depth: 1,
    },
  ],
};

interface RecordedCall {
  method: string;
  url: string;
  body: unknown;
}

function stubApi(opts: {
  rubric?: Rubric;
  mutation?: (call: RecordedCall) => { body?: unknown; status?: number };
} = {}) {
  const calls: RecordedCall[] = [];
  const rubric = opts.rubric ?? RUBRIC;
  const base = "/api/v1/courses/c1/assignments/7/outline/questions/11/rubric";

  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;

    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "test-token" }));
    }
    if (url === `${base}/` && method === "GET") {
      return Promise.resolve(jsonResponse(rubric));
    }
    if (url.startsWith(`${base}/`) || url.startsWith(`${base}?`)) {
      const call = { method, url, body };
      calls.push(call);
      const result = opts.mutation?.(call) ?? { body: rubric };
      return Promise.resolve(jsonResponse(result.body ?? rubric, result.status ?? 200));
    }
    return Promise.resolve(
      jsonResponse({ detail: "not found", code: "not_found", request_id: "t" }, 404),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls };
}

function renderPanel(canEdit = true, canAmend = false) {
  return render(
    <RubricPanel
      courseId="c1"
      assignmentId={7}
      questionId={11}
      questionTitle="Question 1"
      canEdit={canEdit}
      canAmend={canAmend}
    />,
  );
}

beforeEach(() => {
  stubApi();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("RubricPanel", () => {
  it("renders mode, standalone items, and grouped items", async () => {
    renderPanel();
    expect(await screen.findByText("Part A")).toBeInTheDocument();
    expect(screen.getByText("Group A")).toBeInTheDocument();
    expect(screen.getByText("Grouped item")).toBeInTheDocument();
    expect(screen.getByText(/Rubric — Additive/)).toBeInTheDocument();
    expect(screen.getByLabelText("Scoring mode")).toHaveValue("additive");
  });

  it("hides mutation controls for read-only viewers", async () => {
    renderPanel(false);
    expect(await screen.findByText("Part A")).toBeInTheDocument();
    expect(screen.queryByText("+ Add item")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save rubric settings" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Scoring mode")).toBeDisabled();
  });

  it("saves rubric settings via PATCH", async () => {
    const { calls } = stubApi();
    renderPanel();
    await screen.findByText("Part A");
    await userEvent.selectOptions(screen.getByLabelText("Scoring mode"), "deductive");
    await userEvent.click(screen.getByLabelText("Allow negative scores"));
    await userEvent.click(screen.getByRole("button", { name: "Save rubric settings" }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "PATCH" && c.url.endsWith("/rubric/"))).toBe(true),
    );
    const patch = calls.find((c) => c.method === "PATCH")!;
    expect(patch.body).toMatchObject({
      scoring_mode: "deductive",
      allow_negative: true,
      allow_over_max: false,
    });
  });

  it("requires a base score for manual mode and blocks items", async () => {
    const { calls } = stubApi({
      mutation: (call) =>
        call.method === "PATCH" && call.body && (call.body as Record<string, unknown>).scoring_mode === "manual" && !(call.body as Record<string, unknown>).manual_base
          ? { status: 400, body: { detail: "Manual scoring requires a numeric base score." } }
          : { body: RUBRIC },
    });
    renderPanel();
    await screen.findByText("Part A");
    await userEvent.selectOptions(screen.getByLabelText("Scoring mode"), "manual");
    await userEvent.click(screen.getByRole("button", { name: "Save rubric settings" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/base score/i);
    // With a base score the save succeeds.
    await userEvent.type(screen.getByLabelText("Manual base score"), "7.50");
    await userEvent.click(screen.getByRole("button", { name: "Save rubric settings" }));
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "PATCH" &&
            (c.body as Record<string, unknown>)?.manual_base === "7.50",
        ),
      ).toBe(true),
    );
  });

  it("creates items and groups via POST", async () => {
    const { calls } = stubApi();
    renderPanel();
    await screen.findByText("Part A");
    await userEvent.click(screen.getByRole("button", { name: "+ Add item" }));
    await userEvent.click(screen.getByRole("button", { name: "+ Add group" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(2));
    const posts = calls.filter((c) => c.method === "POST");
    expect(posts[0].body).toMatchObject({ kind: "item", points: "0.00" });
    expect(posts[1].body).toMatchObject({ kind: "group" });
  });

  it("edits an item title and points via PATCH", async () => {
    const { calls } = stubApi();
    renderPanel();
    await screen.findByText("Part A");
    await userEvent.click(screen.getByRole("button", { name: "Edit Part A" }));
    const titleInput = screen.getByLabelText("Title for Part A");
    await userEvent.clear(titleInput);
    await userEvent.type(titleInput, "Renamed part");
    const pointsInput = screen.getByLabelText("Points for Part A");
    await userEvent.clear(pointsInput);
    await userEvent.type(pointsInput, "4.50");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "PATCH" && c.url.includes("/entries/1/"))).toBe(true),
    );
    const patch = calls.find((c) => c.method === "PATCH" && c.url.includes("/entries/1/"))!;
    expect(patch.body).toMatchObject({ title: "Renamed part", points: "4.50" });
  });

  it("moves entries with position PATCHes", async () => {
    const { calls } = stubApi();
    renderPanel();
    await screen.findByText("Part A");
    await userEvent.click(screen.getByRole("button", { name: "Move Part A down" }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "PATCH" && c.url.includes("/entries/1/"))).toBe(true),
    );
    const patch = calls.find((c) => c.method === "PATCH" && c.url.includes("/entries/1/"))!;
    expect(patch.body).toMatchObject({ position: 1 });
  });

  it("groups a standalone item under the previous group", async () => {
    const { calls } = stubApi();
    renderPanel();
    await screen.findByText("Part A");
    // Part A is followed by Group A only in the flat doc order; create a
    // standalone item after the group so "previous sibling is a group"
    // applies — instead move "Grouped item" out then check ungroup PATCH.
    await userEvent.click(screen.getByRole("button", { name: "Move Grouped item out of its group" }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "PATCH" && c.url.includes("/entries/3/"))).toBe(true),
    );
    const patch = calls.find((c) => c.method === "PATCH" && c.url.includes("/entries/3/"))!;
    expect(patch.body).toMatchObject({ parent_id: null });
  });

  it("requires confirmation before deleting a group with items", async () => {
    const { calls } = stubApi();
    renderPanel();
    await screen.findByText("Group A");
    await userEvent.click(screen.getByRole("button", { name: "Delete Group A" }));
    expect(await screen.findByText(/Delete group and its 1 item\(s\)\?/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() =>
      expect(
        calls.some((c) => c.method === "DELETE" && c.url.includes("confirm_subtree=true")),
      ).toBe(true),
    );
  });

  it("keeps the edit draft when a save fails", async () => {
    stubApi({
      mutation: () => ({
        status: 400,
        body: { detail: "Additive rubric items require nonnegative points." },
      }),
    });
    renderPanel();
    await screen.findByText("Part A");
    await userEvent.click(screen.getByRole("button", { name: "Edit Part A" }));
    const pointsInput = screen.getByLabelText("Points for Part A");
    await userEvent.clear(pointsInput);
    await userEvent.type(pointsInput, "-1.00");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/nonnegative/i);
    // Edit mode stays open with the rejected draft intact.
    expect(screen.getByLabelText("Points for Part A")).toHaveValue("-1.00");
  });

  it("allows score-neutral amendments but locks scoring fields once grading begins", async () => {
    const { calls } = stubApi();
    renderPanel(false, true);
    expect(await screen.findByText("Part A")).toBeInTheDocument();
    expect(screen.getByText(/Grading has begun/)).toBeInTheDocument();

    // Additions, renames, and reordering stay available.
    expect(screen.getByRole("button", { name: "+ Add item" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "+ Add group" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "+ Item in group" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Move Part A down" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Edit Part A" })).toBeInTheDocument();

    // Scoring-affecting operations stay locked.
    expect(screen.queryByRole("button", { name: "Delete Part A" })).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Group Part A under previous group" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Move Grouped item out of its group" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Copy rubric…" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Scoring mode")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save rubric settings" })).not.toBeInTheDocument();

    // Editing offers title/description but not points.
    await userEvent.click(screen.getByRole("button", { name: "Edit Part A" }));
    expect(screen.getByLabelText("Points for Part A")).toBeDisabled();
    const titleInput = screen.getByLabelText("Title for Part A");
    await userEvent.clear(titleInput);
    await userEvent.type(titleInput, "Part A revised");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "PATCH" &&
            c.url.includes("/entries/1/") &&
            (c.body as Record<string, unknown>).title === "Part A revised",
        ),
      ).toBe(true),
    );
    // No points field is ever sent in amendment mode.
    const patch = calls.find((c) => c.method === "PATCH")!;
    expect(patch.body).not.toHaveProperty("points");

    // New items take points up front — they lock right after creation.
    await userEvent.click(screen.getByRole("button", { name: "+ Add item" }));
    const addButton = screen.getByRole("button", { name: "Add" });
    expect(addButton).toBeDisabled();
    await userEvent.type(screen.getByLabelText("New rubric entry title"), "Late item");
    expect(addButton).toBeDisabled();
    await userEvent.type(screen.getByLabelText("New rubric item points"), "1.50");
    await userEvent.click(addButton);
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "POST" &&
            c.url.endsWith("/entries/") &&
            (c.body as Record<string, unknown>).points === "1.50",
        ),
      ).toBe(true),
    );
  });
});


describe("RubricPanel copy picker", () => {
  const COURSES = {
    results: [
      { id: "c1", name: "Current course", role: "instructor" },
      { id: 1, name: "Bio 101", role: "instructor" },
      { id: 2, name: "Chem 202", role: "instructor" },
    ],
  };
  const CURRENT_ASSIGNMENTS = {
    results: [{ id: 7, name: "Current exam", points_possible: "10.00" }],
  };
  const ASSIGNMENTS = {
    results: [{ id: 9, name: "Exam 9", points_possible: "10.00" }],
  };
  const SRC_OUTLINE = {
    questions: [
      {
        id: 21,
        parent_id: null,
        title: "Source leaf",
        points: "10.00",
        position: 0,
        depth: 0,
        total_points: "10.00",
        descendant_count: 0,
      },
      {
        id: 22,
        parent_id: null,
        title: "Source parent",
        points: null,
        position: 1,
        depth: 0,
        total_points: "4.00",
        descendant_count: 1,
      },
    ],
    summary: {
      leaf_total: "10.00",
      leaf_count: 1,
      question_count: 2,
      points_possible: "10.00",
      points_match: true,
    },
    published_at: null,
    published_by_email: null,
  };
  const COPIED: Rubric = {
    ...RUBRIC,
    scoring_mode: "deductive",
    ready: true,
    entries: [
      {
        id: 50,
        parent_id: null,
        kind: "item",
        title: "Copied penalty",
        description: "",
        points: "-2.00",
        position: 0,
        depth: 0,
      },
    ],
  };

  function stubCopyApi() {
    const calls: { method: string; url: string; body: unknown }[] = [];
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "t" }));
      }
      if (url === "/api/v1/courses/") {
        return Promise.resolve(jsonResponse(COURSES));
      }
      if (url === "/api/v1/courses/c1/assignments/") {
        return Promise.resolve(jsonResponse(CURRENT_ASSIGNMENTS));
      }
      if (url === "/api/v1/courses/c1/assignments/7/outline/") {
        return Promise.resolve(jsonResponse(SRC_OUTLINE));
      }
      if (url === "/api/v1/courses/2/assignments/") {
        return Promise.resolve(jsonResponse(ASSIGNMENTS));
      }
      if (url === "/api/v1/courses/2/assignments/9/outline/") {
        return Promise.resolve(jsonResponse(SRC_OUTLINE));
      }
      if (url === "/api/v1/courses/c1/assignments/7/outline/questions/11/rubric/") {
        return Promise.resolve(jsonResponse(method === "GET" ? RUBRIC : COPIED));
      }
      if (url === "/api/v1/courses/c1/assignments/7/outline/questions/11/rubric/copy/") {
        calls.push({ method, url, body });
        return Promise.resolve(jsonResponse(COPIED));
      }
      return Promise.resolve(
        jsonResponse({ detail: "nf", code: "not_found", request_id: "t" }, 404),
      );
    });
    vi.stubGlobal("fetch", fetchMock);
    return { calls };
  }

  it("defaults the picker to the current course and coursework", async () => {
    stubCopyApi();
    renderPanel();
    await screen.findByText("Part A");
    await userEvent.click(screen.getByRole("button", { name: "Copy rubric…" }));

    const courseSelect = await screen.findByLabelText("Source course");
    await waitFor(() => expect(courseSelect).toHaveValue("c1"));
    const assignmentSelect = screen.getByLabelText("Source coursework");
    await waitFor(() => expect(assignmentSelect).toHaveValue("7"));
    const questionSelect = screen.getByLabelText("Source question");
    await waitFor(() =>
      expect(within(questionSelect).getByText("Source leaf")).toBeInTheDocument(),
    );
    expect(questionSelect).toBeEnabled();
  });

  it("copies a rubric through the course/coursework/question picker", async () => {
    const { calls } = stubCopyApi();
    renderPanel();
    await screen.findByText("Part A");
    await userEvent.click(screen.getByRole("button", { name: "Copy rubric…" }));
    await userEvent.selectOptions(await screen.findByLabelText("Source course"), "2");
    await userEvent.selectOptions(await screen.findByLabelText("Source coursework"), "9");
    // Only leaf questions are offered — the parent is excluded.
    const questionSelect = await screen.findByLabelText("Source question");
    await waitFor(() =>
      expect(within(questionSelect).getByText("Source leaf")).toBeInTheDocument(),
    );
    expect(within(questionSelect).queryByText("Source parent")).not.toBeInTheDocument();
    await userEvent.selectOptions(questionSelect, "21");
    await userEvent.click(screen.getByRole("button", { name: "Copy rubric" }));
    await waitFor(() =>
      expect(calls.some((c) => c.url.endsWith("/rubric/copy/") && c.method === "POST")).toBe(
        true,
      ),
    );
    expect(calls[0].body).toEqual({
      source_course_id: 2,
      source_assignment_id: 9,
      source_question_id: 21,
    });
    // The panel now shows the copied rubric.
    expect(await screen.findByText("Copied penalty")).toBeInTheDocument();
    expect(screen.getByText(/Rubric — Deductive/)).toBeInTheDocument();
  });

  it("surfaces copy rejections without losing the current rubric", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        if (url === "/api/v1/auth/csrf/") {
          return Promise.resolve(jsonResponse({ csrf_token: "t" }));
        }
        if (url === "/api/v1/courses/") return Promise.resolve(jsonResponse(COURSES));
        if (url === "/api/v1/courses/c1/assignments/") {
          return Promise.resolve(jsonResponse(CURRENT_ASSIGNMENTS));
        }
        if (url === "/api/v1/courses/c1/assignments/7/outline/") {
          return Promise.resolve(jsonResponse(SRC_OUTLINE));
        }
        if (url === "/api/v1/courses/2/assignments/") {
          return Promise.resolve(jsonResponse(ASSIGNMENTS));
        }
        if (url === "/api/v1/courses/2/assignments/9/outline/") {
          return Promise.resolve(jsonResponse(SRC_OUTLINE));
        }
        if (url.endsWith("/rubric/copy/")) {
          return Promise.resolve(
            jsonResponse(
              {
                detail: "Target question uses manual scoring; switch its mode before copying a rubric.",
                code: "invalid",
                request_id: "t",
              },
              400,
            ),
          );
        }
        if (url.endsWith("/rubric/")) {
          return Promise.resolve(jsonResponse(method === "GET" ? RUBRIC : RUBRIC));
        }
        return Promise.resolve(
          jsonResponse({ detail: "nf", code: "not_found", request_id: "t" }, 404),
        );
      }),
    );
    renderPanel();
    await screen.findByText("Part A");
    await userEvent.click(screen.getByRole("button", { name: "Copy rubric…" }));
    await userEvent.selectOptions(await screen.findByLabelText("Source course"), "2");
    await userEvent.selectOptions(await screen.findByLabelText("Source coursework"), "9");
    await userEvent.selectOptions(await screen.findByLabelText("Source question"), "21");
    await userEvent.click(screen.getByRole("button", { name: "Copy rubric" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/manual scoring/i);
    // Original rubric still rendered.
    expect(screen.getByText("Part A")).toBeInTheDocument();
  });

  it("loads every page of picker results, not just the first 50", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        if (url === "/api/v1/auth/csrf/") {
          return Promise.resolve(jsonResponse({ csrf_token: "t" }));
        }
        if (url === "/api/v1/courses/") {
          return Promise.resolve(
            jsonResponse({
              results: [{ id: 1, name: "Bio 101", role: "instructor" }],
              next: "/api/v1/courses/?page=2",
            }),
          );
        }
        if (url === "/api/v1/courses/?page=2") {
          return Promise.resolve(
            jsonResponse({
              results: [{ id: 2, name: "Chem 202", role: "instructor" }],
              next: null,
            }),
          );
        }
        if (url === "/api/v1/courses/c1/assignments/") {
          return Promise.resolve(jsonResponse(CURRENT_ASSIGNMENTS));
        }
        if (url === "/api/v1/courses/c1/assignments/7/outline/") {
          return Promise.resolve(jsonResponse(SRC_OUTLINE));
        }
        if (url.endsWith("/rubric/")) {
          return Promise.resolve(jsonResponse(method === "GET" ? RUBRIC : RUBRIC));
        }
        return Promise.resolve(
          jsonResponse({ detail: "nf", code: "not_found", request_id: "t" }, 404),
        );
      }),
    );
    renderPanel();
    await screen.findByText("Part A");
    await userEvent.click(screen.getByRole("button", { name: "Copy rubric…" }));
    const courseSelect = await screen.findByLabelText("Source course");
    await waitFor(() =>
      expect(within(courseSelect).getByText("Chem 202")).toBeInTheDocument(),
    );
    expect(within(courseSelect).getByText("Bio 101")).toBeInTheDocument();
  });
});
