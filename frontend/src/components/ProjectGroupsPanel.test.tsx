import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ProjectGroupsPanel } from "./ProjectGroupsPanel";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const GROUPS_DOC = {
  groups: [
    {
      id: 2,
      members: [
        { enrollment_id: 11, name: "Amy First" },
        { enrollment_id: 12, name: "Ben Second" },
      ],
    },
    { id: 3, members: [{ enrollment_id: 13, name: "Cid Third" }] },
  ],
  students: [
    { enrollment_id: 11, name: "Amy First", group_id: 2 },
    { enrollment_id: 12, name: "Ben Second", group_id: 2 },
    { enrollment_id: 13, name: "Cid Third", group_id: 3 },
    { enrollment_id: 14, name: "Dana Fourth", group_id: null },
    { enrollment_id: 15, name: "Eli Fifth", group_id: null },
  ],
};

function stubFetch(overrides: Record<string, unknown> = {}) {
  const requests: { url: string; method: string; body: unknown }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    requests.push({ url, method, body: init?.body });
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "t" }));
    }
    if (url === "/api/v1/courses/c1/code-projects/7/groups/") {
      return Promise.resolve(jsonResponse(overrides.doc ?? GROUPS_DOC));
    }
    const membersMatch = url.match(/\/groups\/(\d+)\/members\/$/);
    if (membersMatch && method === "PUT") {
      const groupId = Number(membersMatch[1]);
      return Promise.resolve(
        jsonResponse({
          id: groupId,
          members: [],
        }),
      );
    }
    return Promise.resolve(
      jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ProjectGroupsPanel", () => {
  it("lists ungrouped students and adds one to a group in one action", async () => {
    const requests = stubFetch();
    const onChanged = vi.fn();
    render(
      <ProjectGroupsPanel courseId="c1" projectId={7} maxSize={3} onChanged={onChanged} />,
    );

    expect(await screen.findByText("Not in a group (2)")).toBeInTheDocument();
    expect(screen.getByText("Dana Fourth")).toBeInTheDocument();
    expect(screen.getByText("Eli Fifth")).toBeInTheDocument();

    await userEvent.selectOptions(
      screen.getByLabelText("Add Dana Fourth to a group"),
      "3",
    );

    await waitFor(() => {
      const call = requests.find(
        (r) => r.method === "PUT" && r.url === "/api/v1/courses/c1/code-projects/7/groups/3/members/",
      );
      expect(call).toBeTruthy();
      expect(JSON.parse(String(call!.body))).toEqual({
        member_enrollment_ids: [13, 14],
      });
    });
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });

  it("marks full groups as unavailable in the add-to-group picker", async () => {
    stubFetch({
      doc: {
        groups: [
          {
            id: 2,
            members: [
              { enrollment_id: 11, name: "Amy First" },
              { enrollment_id: 12, name: "Ben Second" },
              { enrollment_id: 13, name: "Cid Third" },
            ],
          },
        ],
        students: [
          { enrollment_id: 14, name: "Dana Fourth", group_id: null },
        ],
      },
    });
    render(
      <ProjectGroupsPanel courseId="c1" projectId={7} maxSize={3} onChanged={vi.fn()} />,
    );

    const select = await screen.findByLabelText("Add Dana Fourth to a group");
    expect(screen.getByRole("option", { name: /Group #2 .*full/ })).toBeDisabled();
    expect(select).toBeInTheDocument();
  });

  it("folds a quick-add into an open member editor instead of PUT-ing", async () => {
    const requests = stubFetch();
    render(
      <ProjectGroupsPanel courseId="c1" projectId={7} maxSize={3} onChanged={vi.fn()} />,
    );

    // Open the editor for group #3 (Cid's group), then quick-add Dana to it.
    const editButtons = await screen.findAllByRole("button", { name: "Edit members" });
    await userEvent.click(editButtons[1]);
    await userEvent.selectOptions(
      screen.getByLabelText("Add Dana Fourth to a group"),
      "3",
    );

    // No immediate PUT — the student joins the open draft roster.
    expect(
      requests.filter((r) => r.method === "PUT"),
    ).toHaveLength(0);
    expect(
      screen.getByRole("checkbox", { name: /Dana Fourth/ }),
    ).toBeChecked();
  });

  it("disables students locked in another group while editing members", async () => {
    stubFetch();
    render(
      <ProjectGroupsPanel courseId="c1" projectId={7} maxSize={3} onChanged={vi.fn()} />,
    );

    const editButtons = await screen.findAllByRole("button", { name: "Edit members" });
    await userEvent.click(editButtons[0]);

    // Amy is in group #2 (the group being edited) → selectable.
    const amy = screen.getByRole("checkbox", { name: /Amy First/ });
    expect(amy).toBeEnabled();
    // Cid is locked in group #3 → disabled with an explanation.
    const cid = screen.getByRole("checkbox", { name: /Cid Third/ });
    expect(cid).toBeDisabled();
    expect(screen.getByText(/group #3 — remove there first/)).toBeInTheDocument();
  });
});
