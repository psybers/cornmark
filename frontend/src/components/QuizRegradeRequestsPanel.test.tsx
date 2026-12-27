import { MemoryRouter } from "react-router";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { QuizRegradeRequestsPanel } from "./QuizRegradeRequestsPanel";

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
    reason: "I answered 42 but got zero credit.",
    resolution_note: "",
    student_label: "Amy First",
    question: { id: 31, title: "Question 1", question_type: "numeric" },
    attempt: { id: 5, state: "submitted", submitted_at: "2026-11-20T09:00:00Z" },
    previous_request_id: null,
    resolved_by_email: null,
    resolved_at: null,
    created_at: "2026-11-20T10:00:00Z",
    updated_at: "2026-11-20T10:00:00Z",
  },
  {
    id: 10,
    status: "denied",
    reason: "The rubric was misapplied.",
    resolution_note: "Applied as written.",
    student_label: "Bob Second",
    question: { id: 32, title: "Question 2", question_type: "essay" },
    attempt: { id: 6, state: "submitted", submitted_at: "2026-11-18T09:00:00Z" },
    previous_request_id: null,
    resolved_by_email: "instructor@example.com",
    resolved_at: "2026-11-19T10:00:00Z",
    created_at: "2026-11-18T10:00:00Z",
    updated_at: "2026-11-19T10:00:00Z",
  },
];

const DETAIL = {
  ...LIST[0],
  target: {
    attempt_id: 5,
    attempt_state: "submitted",
    grade: {
      id: 77,
      state: "graded",
      points: "0.00",
      max_points: "5.00",
      source: "manual",
      comment: "See rubric.",
      revision: 3,
      last_grader_email: "ta@example.com",
    },
  },
  events: [
    {
      id: 1,
      kind: "filed",
      payload: { reason: "I answered 42 but got zero credit." },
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
    if (url === "/api/v1/courses/c1/quizzes/7/regrade-requests/") {
      return Promise.resolve(jsonResponse(LIST));
    }
    if (url === "/api/v1/courses/c1/quizzes/7/regrade-requests/11/") {
      return Promise.resolve(jsonResponse(DETAIL));
    }
    if (
      url === "/api/v1/courses/c1/quizzes/7/regrade-requests/11/resolve/" &&
      method === "POST"
    ) {
      return Promise.resolve(
        jsonResponse({
          ...DETAIL,
          status: "adjusted",
          resolution_note: "Credit applied.",
          resolved_by_email: "instructor@example.com",
          resolved_at: "2026-11-21T00:00:00Z",
          events: [
            ...DETAIL.events,
            {
              id: 2,
              kind: "resolved",
              payload: { outcome: "adjusted", note: "Credit applied." },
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

describe("QuizRegradeRequestsPanel", () => {
  it("formats request workflow times in the supplied course timezone", async () => {
    stubFetch();
    render(
      <MemoryRouter>
        <QuizRegradeRequestsPanel courseId="c1" quizId={7} timeZone="America/Denver" />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Amy First")).toBeInTheDocument();
    expect(screen.getByText("Nov 20, 2026, 3:00 AM")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /Amy First/ }));
    expect(await screen.findByText(/filed/)).toBeInTheDocument();
    expect(screen.getAllByText(/Nov 20, 2026, 3:00 AM/).length).toBeGreaterThan(1);
  });

  it("lists requests and expands detail with grade context and resolve controls", async () => {
    stubFetch();
    render(
      <MemoryRouter>
        <QuizRegradeRequestsPanel courseId="c1" quizId={7} />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Amy First")).toBeInTheDocument();
    expect(screen.getByText("Bob Second")).toBeInTheDocument();
    expect(screen.getAllByText("Pending").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Denied").length).toBeGreaterThan(0);
    expect(screen.getByText(/Question 1/)).toBeInTheDocument();
    expect(
      screen.getAllByRole("link", { name: "Open grading view" })[0],
    ).toHaveAttribute(
      "href",
      "/courses/c1/quizzes/7/grading/31?attempt=5&regrade_request=11",
    );

    await userEvent.click(screen.getByRole("button", { name: /Amy First/ }));
    expect(
      await screen.findByText("I answered 42 but got zero credit."),
    ).toBeInTheDocument();
    expect(screen.getByText(/Score 0\.00 \/ 5\.00/)).toBeInTheDocument();
    expect(screen.getByText(/last graded by ta@example\.com/)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Resolve" }),
    ).toBeInTheDocument();
  });

  it("resolves adjusted with points/comment and the CAS revision", async () => {
    const requests = stubFetch();
    const onRequestResolved = vi.fn();
    render(
      <MemoryRouter>
        <QuizRegradeRequestsPanel
          courseId="c1"
          quizId={7}
          onRequestResolved={onRequestResolved}
        />
      </MemoryRouter>,
    );

    await userEvent.click(await screen.findByRole("button", { name: /Amy First/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Resolve" }));
    await userEvent.selectOptions(screen.getByLabelText(/Outcome/), "adjusted");
    await userEvent.type(screen.getByLabelText(/Points/), "5");
    const commentField = screen.getByLabelText(/Student comment/);
    await userEvent.clear(commentField);
    await userEvent.type(commentField, "Full credit applied.");
    await userEvent.type(
      screen.getByLabelText(/Resolution note/),
      "Credit applied.",
    );
    await userEvent.click(screen.getByRole("button", { name: "Resolve request" }));

    await waitFor(() => {
      const call = requests.find(
        (r) => r.method === "POST" && r.url.endsWith("/resolve/"),
      );
      expect(call).toBeTruthy();
      expect(JSON.parse(String(call!.body))).toEqual({
        outcome: "adjusted",
        note: "Credit applied.",
        expected_revision: 3,
        points: "5",
        comment: "Full credit applied.",
      });
    });
    expect(await screen.findByText(/Resolution note:/)).toBeInTheDocument();
    await waitFor(() => expect(onRequestResolved).toHaveBeenCalledTimes(1));
  });

  it("blocks adjusted with no grading input", async () => {
    stubFetch();
    render(
      <MemoryRouter>
        <QuizRegradeRequestsPanel courseId="c1" quizId={7} />
      </MemoryRouter>,
    );

    await userEvent.click(await screen.findByRole("button", { name: /Amy First/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Resolve" }));
    await userEvent.selectOptions(screen.getByLabelText(/Outcome/), "adjusted");
    await userEvent.type(screen.getByLabelText(/Resolution note/), "Trying to adjust");

    expect(screen.getByRole("button", { name: "Resolve request" })).toBeDisabled();
    expect(
      screen.getByText(/Add at least one grading change/),
    ).toBeInTheDocument();
  });

  it("resolves upheld with note only", async () => {
    const requests = stubFetch();
    render(
      <MemoryRouter>
        <QuizRegradeRequestsPanel courseId="c1" quizId={7} />
      </MemoryRouter>,
    );

    await userEvent.click(await screen.findByRole("button", { name: /Amy First/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Resolve" }));
    await userEvent.selectOptions(screen.getByLabelText(/Outcome/), "upheld");
    await userEvent.type(
      screen.getByLabelText(/Resolution note/),
      "Grade stands as graded.",
    );
    await userEvent.click(screen.getByRole("button", { name: "Resolve request" }));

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
