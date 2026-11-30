import { MemoryRouter } from "react-router";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ProjectRegradeRequestsPanel } from "./ProjectRegradeRequestsPanel";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const LIST = [
  {
    id: 21,
    status: "pending",
    reason: "This test should pass — the harness missed my fixture.",
    resolution_note: "",
    target_kind: "test",
    target_ref: "t-ref-9",
    target_label: "Hidden 2",
    student_label: "Amy First",
    attempt: { id: 42, attempt_number: 2 },
    group: {
      id: 5,
      members: [
        { enrollment_id: 9, name: "Amy First" },
        { enrollment_id: 10, name: "Ben Second" },
      ],
    },
    version: { id: 3, version: 2 },
    previous_request_id: null,
    rerun_item_status: null,
    resolved_by_email: null,
    resolved_at: null,
    created_at: "2026-11-20T10:00:00Z",
    updated_at: "2026-11-20T10:00:00Z",
  },
  {
    id: 20,
    status: "pending",
    reason: "Style should be worth more here.",
    resolution_note: "",
    target_kind: "criterion",
    target_ref: "11111111-1111-1111-1111-111111111111",
    target_label: "style",
    student_label: "Cid Third",
    attempt: { id: 55, attempt_number: 1 },
    group: null,
    version: { id: 3, version: 2 },
    previous_request_id: null,
    rerun_item_status: null,
    resolved_by_email: null,
    resolved_at: null,
    created_at: "2026-11-19T10:00:00Z",
    updated_at: "2026-11-19T10:00:00Z",
  },
];

const TEST_DETAIL = {
  ...LIST[0],
  target: {
    superseded: false,
    version_id: 3,
    version: 2,
    test_present: true,
    run: { id: 77, status: "failed", score: "8.00", points: "10.00" },
  },
  events: [
    {
      id: 1,
      kind: "filed",
      payload: { reason: "This test should pass" },
      created_at: "2026-11-20T10:00:00Z",
    },
  ],
};

const CRITERION_DETAIL = {
  ...LIST[1],
  target: {
    superseded: false,
    version_id: 3,
    version: 2,
    criterion_present: true,
    score: {
      id: 88,
      score: "6.00",
      comment: "Minor issues",
      revision: 2,
      last_grader_email: "ta@example.com",
    },
  },
  events: [],
};

function stubFetch() {
  const requests: { url: string; method: string; body: unknown }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    requests.push({ url, method, body: init?.body });
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "t" }));
    }
    if (url === "/api/v1/courses/c1/code-projects/7/regrade-requests/") {
      return Promise.resolve(jsonResponse(LIST));
    }
    if (url === "/api/v1/courses/c1/code-projects/7/regrade-requests/21/") {
      return Promise.resolve(jsonResponse(TEST_DETAIL));
    }
    if (url === "/api/v1/courses/c1/code-projects/7/regrade-requests/20/") {
      return Promise.resolve(jsonResponse(CRITERION_DETAIL));
    }
    if (
      url === "/api/v1/courses/c1/code-projects/7/regrade-requests/21/resolve/" &&
      method === "POST"
    ) {
      return Promise.resolve(
        jsonResponse({
          ...TEST_DETAIL,
          rerun_item_status: "queued",
        }),
      );
    }
    if (
      url === "/api/v1/courses/c1/code-projects/7/regrade-requests/20/resolve/" &&
      method === "POST"
    ) {
      return Promise.resolve(
        jsonResponse({
          ...CRITERION_DETAIL,
          status: "adjusted",
          resolution_note: "Score updated.",
          resolved_by_email: "instructor@example.com",
          resolved_at: "2026-11-21T00:00:00Z",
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

describe("ProjectRegradeRequestsPanel", () => {
  it("lists disputes with target labels, group context, and attempt info", async () => {
    stubFetch();
    render(
      <MemoryRouter>
        <ProjectRegradeRequestsPanel courseId="c1" projectId={7} />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Amy First")).toBeInTheDocument();
    expect(screen.getByText("Cid Third")).toBeInTheDocument();
    expect(screen.getByText(/Test: Hidden 2/)).toBeInTheDocument();
    expect(screen.getByText(/Criterion: style/)).toBeInTheDocument();
    expect(screen.getByText("group")).toBeInTheDocument();
    expect(
      screen.getAllByRole("link", { name: "Open grading view" })[0],
    ).toHaveAttribute(
      "href",
      "/courses/c1/code-projects/7/submissions/42?regrade_request=21",
    );

    await userEvent.click(screen.getByRole("button", { name: /Amy First/ }));
    expect(
      await screen.findByText(/This test should pass — the harness missed my fixture/),
    ).toBeInTheDocument();
    expect(screen.getByText(/members: Amy First, Ben Second/)).toBeInTheDocument();
    expect(screen.getByText(/Test run failed · score 8\.00 \/ 10\.00/)).toBeInTheDocument();
  });

  it("triggers a forced re-execution for a test dispute", async () => {
    const requests = stubFetch();
    render(
      <MemoryRouter>
        <ProjectRegradeRequestsPanel courseId="c1" projectId={7} />
      </MemoryRouter>,
    );

    await userEvent.click(
      await screen.findByRole("button", { name: /Amy First/ }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Resolve" }),
    );
    // Test disputes offer reexecute/denied only.
    const outcome = screen.getByLabelText(/Outcome/);
    expect(outcome).toHaveValue("reexecute");
    await userEvent.type(
      screen.getByLabelText(/Resolution note/),
      "Re-running with the corrected fixture.",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Resolve request" }),
    );

    await waitFor(() => {
      const call = requests.find(
        (r) => r.method === "POST" && r.url.endsWith("/21/resolve/"),
      );
      expect(call).toBeTruthy();
      expect(JSON.parse(String(call!.body))).toEqual({
        outcome: "reexecute",
        note: "Re-running with the corrected fixture.",
      });
    });
  });

  it("adjusts a criterion dispute with score and CAS revision", async () => {
    const requests = stubFetch();
    render(
      <MemoryRouter>
        <ProjectRegradeRequestsPanel courseId="c1" projectId={7} />
      </MemoryRouter>,
    );

    await userEvent.click(
      await screen.findByRole("button", { name: /Cid Third/ }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Resolve" }),
    );
    await userEvent.selectOptions(screen.getByLabelText(/Outcome/), "adjusted");
    await userEvent.type(screen.getByLabelText(/Score/), "7.50");
    await userEvent.type(
      screen.getByLabelText(/Resolution note/),
      "Partial credit for structure.",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Resolve request" }),
    );

    await waitFor(() => {
      const call = requests.find(
        (r) => r.method === "POST" && r.url.endsWith("/20/resolve/"),
      );
      expect(call).toBeTruthy();
      expect(JSON.parse(String(call!.body))).toEqual({
        outcome: "adjusted",
        note: "Partial credit for structure.",
        expected_revision: 2,
        score: "7.50",
      });
    });
  });
});
