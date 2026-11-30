import { MemoryRouter } from "react-router";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ExamRegradeRequestsPanel } from "./ExamRegradeRequestsPanel";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const LIST = [
  {
    id: 11,
    status: "pending",
    reason: "Rubric item 2 should have applied here.",
    resolution_note: "",
    student_label: "Amy First",
    question: { id: 31, title: "Question 1", scoring_mode: "additive" },
    version: { id: 7, attempt: 1 },
    previous_request_id: null,
    resolved_by_email: null,
    resolved_at: null,
    created_at: "2026-11-20T10:00:00Z",
    updated_at: "2026-11-20T10:00:00Z",
  },
  {
    id: 10,
    status: "denied",
    reason: "I think the rubric was misapplied.",
    resolution_note: "Rubric applied as written.",
    student_label: "Bob Second",
    question: { id: 32, title: "Question 2", scoring_mode: "manual" },
    version: { id: 8, attempt: 1 },
    previous_request_id: null,
    resolved_by_email: "instructor@example.com",
    resolved_at: "2026-11-19T10:00:00Z",
    created_at: "2026-11-18T10:00:00Z",
    updated_at: "2026-11-19T10:00:00Z",
  },
];

const DETAIL = {
  ...LIST[0],
  superseded: false,
  target: {
    version_id: 7,
    version_attempt: 1,
    result_id: 55,
    score: "8.00",
    revision: 3,
    last_grader_email: "ta@example.com",
    rubric_items: [
      { id: 101, title: "Setup", points: "4.00", group: null, selected: true },
      { id: 102, title: "Method", points: "4.00", group: null, selected: false },
    ],
  },
  events: [
    {
      id: 1,
      kind: "filed",
      payload: { reason: "Rubric item 2 should have applied here." },
      created_at: "2026-11-20T10:00:00Z",
    },
  ],
};

function stubFetch() {
  const requests: { url: string; method: string; body: unknown }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    requests.push({ url, method, body: init?.body });
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "t" }));
    }
    if (url === "/api/v1/courses/c1/assignments/7/grading/regrade-requests/") {
      return Promise.resolve(jsonResponse(LIST));
    }
    if (url === "/api/v1/courses/c1/assignments/7/grading/regrade-requests/11/") {
      return Promise.resolve(jsonResponse(DETAIL));
    }
    if (
      url ===
        "/api/v1/courses/c1/assignments/7/grading/regrade-requests/11/resolve/" &&
      method === "POST"
    ) {
      return Promise.resolve(
        jsonResponse({
          ...DETAIL,
          status: "adjusted",
          resolution_note: "Applied the missing rubric item.",
          resolved_by_email: "instructor@example.com",
          resolved_at: "2026-11-21T00:00:00Z",
          events: [
            ...DETAIL.events,
            {
              id: 2,
              kind: "resolved",
              payload: { outcome: "adjusted", note: "Applied the missing rubric item." },
              created_at: "2026-11-21T00:00:00Z",
            },
          ],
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

describe("ExamRegradeRequestsPanel", () => {
  it("lists requests pending-first and expands detail with resolve controls", async () => {
    stubFetch();
    render(
      <MemoryRouter>
        <ExamRegradeRequestsPanel courseId="c1" assignmentId={7} />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Amy First")).toBeInTheDocument();
    expect(screen.getByText("Bob Second")).toBeInTheDocument();
    expect(screen.getAllByText("Pending").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Denied").length).toBeGreaterThan(0);
    expect(
      screen.getAllByRole("link", { name: "Open grading view" })[0],
    ).toHaveAttribute(
      "href",
      "/courses/c1/assignments/7/grading/7?question=31&regrade_request=11",
    );

    await userEvent.click(screen.getByRole("button", { name: /Amy First/ }));
    expect(
      await screen.findByText("Rubric item 2 should have applied here."),
    ).toBeInTheDocument();
    expect(screen.getByText(/result revision 3/)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Resolve" }),
    ).toBeInTheDocument();
  });

  it("resolves adjusted with the CAS revision and grading fields", async () => {
    const requests = stubFetch();
    render(
      <MemoryRouter>
        <ExamRegradeRequestsPanel courseId="c1" assignmentId={7} />
      </MemoryRouter>,
    );

    await userEvent.click(
      await screen.findByRole("button", { name: /Amy First/ }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Resolve" }),
    );
    await userEvent.selectOptions(
      screen.getByLabelText(/Outcome/),
      "adjusted",
    );
    await userEvent.type(
      screen.getByLabelText(/Point adjustment/),
      "1.00",
    );
    await userEvent.type(
      screen.getByLabelText(/Resolution note/),
      "Applied the missing rubric item.",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Resolve request" }),
    );

    await waitFor(() => {
      const call = requests.find(
        (r) => r.method === "POST" && r.url.endsWith("/resolve/"),
      );
      expect(call).toBeTruthy();
      expect(JSON.parse(String(call!.body))).toEqual({
        outcome: "adjusted",
        note: "Applied the missing rubric item.",
        expected_revision: 3,
        selected_item_ids: [101],
        adjustment: "1.00",
      });
    });
    // After resolution the detail shows the note and no resolve button.
    expect(
      await screen.findByText(/Resolution note:/),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Resolve request" }),
    ).not.toBeInTheDocument();
  });

  it("blocks adjusted with no grading input and toggles rubric items", async () => {
    const requests = stubFetch();
    render(
      <MemoryRouter>
        <ExamRegradeRequestsPanel courseId="c1" assignmentId={7} />
      </MemoryRouter>,
    );

    await userEvent.click(
      await screen.findByRole("button", { name: /Amy First/ }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Resolve" }),
    );
    await userEvent.selectOptions(screen.getByLabelText(/Outcome/), "adjusted");
    await userEvent.type(
      screen.getByLabelText(/Resolution note/),
      "Trying to adjust",
    );

    // Note alone is not a grading change — submit stays disabled.
    expect(
      screen.getByRole("button", { name: "Resolve request" }),
    ).toBeDisabled();
    expect(screen.getByText(/Add at least one grading change/)).toBeInTheDocument();

    // Toggling a rubric item is a grading change and is submitted.
    await userEvent.click(screen.getByRole("checkbox", { name: /Method/ }));
    const submit = screen.getByRole("button", { name: "Resolve request" });
    expect(submit).toBeEnabled();
    await userEvent.click(submit);

    await waitFor(() => {
      const call = requests.find(
        (r) => r.method === "POST" && r.url.endsWith("/resolve/"),
      );
      expect(call).toBeTruthy();
      expect(JSON.parse(String(call!.body))).toEqual({
        outcome: "adjusted",
        note: "Trying to adjust",
        expected_revision: 3,
        selected_item_ids: [101, 102],
      });
    });
  });

  it("resolves upheld/denied with note only", async () => {
    const requests = stubFetch();
    render(
      <MemoryRouter>
        <ExamRegradeRequestsPanel courseId="c1" assignmentId={7} />
      </MemoryRouter>,
    );

    await userEvent.click(
      await screen.findByRole("button", { name: /Amy First/ }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Resolve" }),
    );
    await userEvent.selectOptions(screen.getByLabelText(/Outcome/), "upheld");
    await userEvent.type(
      screen.getByLabelText(/Resolution note/),
      "Grade stands as graded.",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Resolve request" }),
    );

    await waitFor(() => {
      const call = requests.find(
        (r) => r.method === "POST" && r.url.endsWith("/resolve/"),
      );
      expect(call).toBeTruthy();
      expect(JSON.parse(String(call!.body))).toEqual({
        outcome: "upheld",
        note: "Grade stands as graded.",
      });
    });
  });
});
