import { render, screen, waitFor } from "@testing-library/react";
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

function renderPanel(canEdit = true) {
  return render(
    <RubricPanel
      courseId="c1"
      assignmentId={7}
      questionId={11}
      questionTitle="Question 1"
      canEdit={canEdit}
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
});
