import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "../App";
import { PdfAssignmentOutlinePage } from "./PdfAssignmentOutlinePage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const COURSE = {
  id: "c1",
  name: "Bio 101",
  role: "instructor",
  has_lms: true,
  last_sync_at: null,
  last_sync_error: "",
  last_roster_sync_at: "2026-01-01T00:00:00Z",
  sync_stale: false,
};

const TA_COURSE = { ...COURSE, role: "ta" };

function q(
  id: number,
  parent_id: number | null,
  title: string,
  points: string | null,
  position: number,
  depth: number,
  descendant_count: number,
) {
  return {
    id,
    parent_id,
    title,
    points,
    position,
    depth,
    total_points: points ?? "0.00",
    descendant_count,
  };
}

const OUTLINE = {
  lms_linked: true,
  questions: [
    q(1, null, "Section A", null, 0, 0, 2),
    q(2, 1, "Question 1", "5.00", 0, 1, 0),
    q(3, 1, "Question 2", "5.00", 1, 1, 0),
  ],
  summary: {
    leaf_total: "10.00",
    leaf_count: 2,
    question_count: 3,
    points_possible: "10.00",
    points_match: true,
  },
};

const MISMATCHED = {
  ...OUTLINE,
  summary: { ...OUTLINE.summary, leaf_total: "8.00", points_match: false },
};

interface RecordedCall {
  method: string;
  url: string;
  body: unknown;
}

function stubApi(opts: {
  outline?: unknown;
  course?: unknown;
  policy?: unknown;
  mutationResponse?: (call: RecordedCall) => unknown;
  rubric?: unknown;
  rubricMutationResponse?: (call: RecordedCall) => unknown;
} = {}) {
  const calls: RecordedCall[] = [];
  const outline = opts.outline ?? OUTLINE;
  const course = opts.course ?? COURSE;
  const base = "/api/v1/courses/c1/assignments/7/outline";

  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;

    if (url === "/api/v1/auth/me/") {
      return Promise.resolve(
        jsonResponse({ detail: "unauthenticated", code: "unauthenticated", request_id: "t" }, 401),
      );
    }
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "test-token" }));
    }
    if (url === "/api/v1/courses/c1/") {
      return Promise.resolve(jsonResponse(course));
    }
    if (url === "/api/v1/courses/c1/assignments/7/") {
      return Promise.resolve(jsonResponse({ id: "7" }));
    }
    if (url === "/api/v1/courses/c1/pdf-assignments/" && method === "GET") {
      return Promise.resolve(jsonResponse([{ id: 8, assignment_id: 7 }]));
    }
    if (url === "/api/v1/courses/c1/pdf-assignments/8/") {
      return Promise.resolve(
        jsonResponse({ id: 8, assignment_id: 7, assignment_name: "Lab report" }),
      );
    }
    if (url === "/api/v1/courses/c1/assignments/7/grading-setup-edit-policy/") {
      return Promise.resolve(
        jsonResponse(
          opts.policy ?? {
            grading_setup_edit_policy: null,
            course_grading_setup_edit_policy: "instructors_only",
            effective_grading_setup_edit_policy: "instructors_only",
            can_edit_grading_setup:
              (course as { role?: string }).role === "instructor",
          },
        ),
      );
    }
    if (url === `${base}/` && method === "GET") {
      return Promise.resolve(jsonResponse(outline));
    }
    if (/^\/api\/v1\/courses\/c1\/assignments\/7\/outline\/questions\/\d+\/rubric/.test(url)) {
      calls.push({ method, url, body });
      if (method !== "GET" && opts.rubricMutationResponse) {
        return Promise.resolve(jsonResponse(opts.rubricMutationResponse(calls[calls.length - 1])));
      }
      return Promise.resolve(jsonResponse(opts.rubric ?? {}));
    }
    if (url.startsWith(`${base}/questions/`)) {
      calls.push({ method, url, body });
      if (opts.mutationResponse) {
        return Promise.resolve(jsonResponse(opts.mutationResponse(calls[calls.length - 1])));
      }
      return Promise.resolve(jsonResponse(outline));
    }
    return Promise.resolve(
      jsonResponse({ detail: "not found", code: "not_found", request_id: "t" }, 404),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls };
}

function renderApp(path = "/courses/c1/exams/7/outline") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

function renderPdfOutline() {
  return render(
    <MemoryRouter initialEntries={["/courses/c1/assignments/7/outline"]}>
      <Routes>
        <Route
          path="/courses/:courseId/assignments/:assignmentId/outline"
          element={<PdfAssignmentOutlinePage />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  stubApi();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("OutlinePage", () => {
  it("uses assignment-specific help on a PDF-assignment outline", async () => {
    renderPdfOutline();
    expect(
      await screen.findByRole("heading", { name: "Outline", level: 1 }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: assignment outlines and rubrics/ }),
    ).toHaveAttribute("href", "/help/pdf-template-outline#outline-and-rubric");
  });

  it("renders the hierarchy, running totals, and completion status", async () => {
    renderApp();
    expect(await screen.findByText("Section A")).toBeInTheDocument();
    expect(screen.getByText("Question 1")).toBeInTheDocument();
    expect(screen.getByText("Question 2")).toBeInTheDocument();
    expect(screen.getByText(/Outline complete/)).toBeInTheDocument();
    expect(screen.getByText(/Leaf total/)).toHaveTextContent("Leaf total 10.00 pts / LMS maximum 10.00 pts");
  });

  it("shows actionable mismatch state when totals differ", async () => {
    stubApi({ outline: MISMATCHED });
    renderApp();
    expect(await screen.findByText(/does not match the LMS maximum/)).toBeInTheDocument();
    expect(screen.queryByText(/Outline complete/)).not.toBeInTheDocument();
  });

  it("lets an instructor add a top-level question", async () => {
    const { calls } = stubApi();
    const user = userEvent.setup();
    renderApp();
    await screen.findByText("Section A");
    await user.click(screen.getByRole("button", { name: "+ Add question" }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/questions/"))).toBe(true),
    );
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.body).toEqual({ title: "New question" });
  });

  it("edits a leaf title and points via PATCH", async () => {
    const { calls } = stubApi();
    const user = userEvent.setup();
    renderApp();
    await screen.findByText("Question 1");
    await user.click(screen.getAllByRole("button", { name: "Edit" })[1]); // leaf row
    const titleInput = screen.getByLabelText("Title for Question 1");
    await user.clear(titleInput);
    await user.type(titleInput, "Question One");
    const pointsInput = screen.getByLabelText("Points for Question 1");
    await user.clear(pointsInput);
    await user.type(pointsInput, "7.50");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    const patch = calls.find((c) => c.method === "PATCH")!;
    expect(patch.url).toContain("/questions/2/");
    expect(patch.body).toEqual({ title: "Question One", points: "7.50" });
  });

  it("reorders siblings with the keyboard-accessible move buttons", async () => {
    const { calls } = stubApi();
    const user = userEvent.setup();
    renderApp();
    await screen.findByText("Question 2");
    await user.click(screen.getByRole("button", { name: "Move Question 2 up" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    const patch = calls.find((c) => c.method === "PATCH")!;
    expect(patch.url).toContain("/questions/3/");
    expect(patch.body).toEqual({ position: 0 });
  });

  it("reparents via indent and outdent buttons", async () => {
    const nested = {
      questions: [
        q(1, null, "A", null, 0, 0, 0),
        q(2, null, "B", null, 1, 0, 1),
        q(3, 2, "B child", "4.00", 0, 1, 0),
      ],
      summary: {
        leaf_total: "4.00",
        leaf_count: 1,
        question_count: 3,
        points_possible: "4.00",
        points_match: true,
      },
    };
    const { calls } = stubApi({ outline: nested });
    const user = userEvent.setup();
    renderApp();
    await screen.findByText("B child");
    await user.click(screen.getByRole("button", { name: "Outdent B child" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    const patch = calls.find((c) => c.method === "PATCH")!;
    expect(patch.body).toMatchObject({ parent_id: null });
  });

  it("requires confirmation before deleting a subtree", async () => {
    const { calls } = stubApi();
    const user = userEvent.setup();
    renderApp();
    await screen.findByText("Section A");
    await user.click(screen.getByRole("button", { name: "Delete Section A" }));
    expect(screen.getByText(/Delete and its 2 descendant\(s\)/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
    const del = calls.find((c) => c.method === "DELETE")!;
    expect(del.url).toContain("confirm_subtree=true");
    expect(del.url).toContain("/questions/1/");
  });

  it("renders read-only for TAs", async () => {
    stubApi({ course: TA_COURSE });
    renderApp();
    await screen.findByText("Section A");
    expect(screen.queryByRole("button", { name: "+ Add question" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Move .* up/ })).not.toBeInTheDocument();
    expect(screen.getByText(/read-only/)).toBeInTheDocument();
  });

  it("lets a TA edit when the effective policy allows all staff", async () => {
    stubApi({
      course: TA_COURSE,
      policy: {
        grading_setup_edit_policy: null,
        course_grading_setup_edit_policy: "all_staff",
        effective_grading_setup_edit_policy: "all_staff",
        can_edit_grading_setup: true,
      },
    });
    renderApp();
    await screen.findByText("Section A");
    expect(screen.getByRole("button", { name: "+ Add question" })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Edit" }).length).toBeGreaterThan(0);
    expect(screen.queryByText(/read-only/)).not.toBeInTheDocument();
  });

  it("surfaces API errors without losing the outline", async () => {
    const failing = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (method !== "GET" && url.includes("/outline/")) {
        return Promise.resolve(
          jsonResponse(
            { detail: "points must be <= 2 decimal places", code: "invalid", request_id: "t" },
            400,
          ),
        );
      }
      if (url === "/api/v1/auth/me/") {
        return Promise.resolve(
          jsonResponse({ detail: "unauthenticated", code: "unauthenticated", request_id: "t" }, 401),
        );
      }
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "test-token" }));
      }
      if (url === "/api/v1/courses/c1/") return Promise.resolve(jsonResponse(COURSE));
      if (url === "/api/v1/courses/c1/assignments/7/")
        return Promise.resolve(jsonResponse({ id: "7" }));
      if (url === "/api/v1/courses/c1/assignments/7/outline/")
        return Promise.resolve(jsonResponse(OUTLINE));
      if (url === "/api/v1/courses/c1/assignments/7/grading-setup-edit-policy/")
        return Promise.resolve(
          jsonResponse({
            grading_setup_edit_policy: null,
            course_grading_setup_edit_policy: "instructors_only",
            effective_grading_setup_edit_policy: "instructors_only",
            can_edit_grading_setup: true,
          }),
        );
      return Promise.resolve(
        jsonResponse({ detail: "not found", code: "not_found", request_id: "t" }, 404),
      );
    });
    vi.stubGlobal("fetch", failing);
    const user = userEvent.setup();
    renderApp();
    await screen.findByText("Section A");
    await user.click(screen.getAllByRole("button", { name: "Edit" })[1]);
    const pointsInput = screen.getByLabelText("Points for Question 1");
    await user.clear(pointsInput);
    await user.type(pointsInput, "5.555");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/2 decimal places|rejected/i);
    // Outline still rendered — local state not lost.
    expect(screen.getByText("Section A")).toBeInTheDocument();
    // Edit draft preserved: inputs remain open with the typed values.
    expect(screen.getByLabelText("Points for Question 1")).toHaveValue("5.555");
    expect(screen.getByLabelText("Title for Question 1")).toHaveValue("Question 1");
  });
  it("shows publish blockers and per-leaf rubric readiness (P05-03)", async () => {
    const blocked = {
      questions: [
        { ...q(1, null, "Section A", null, 0, 0, 2), rubric_ready: null },
        { ...q(2, 1, "Question 1", "5.00", 0, 1, 0), rubric_ready: false },
        { ...q(3, 1, "Question 2", "5.00", 1, 1, 0), rubric_ready: true },
      ],
      summary: {
        ...OUTLINE.summary,
        publish_blockers: [
          "1 leaf question(s) have no rubric items and are not manual-scored",
        ],
      },
      published_at: null,
      published_by_email: null,
      revision: null,
    };
    stubApi({ outline: blocked });
    renderApp();
    expect(await screen.findByText("Publishing is blocked until:")).toBeInTheDocument();
    expect(
      screen.getByText(/no rubric items and are not manual-scored/),
    ).toBeInTheDocument();
    // Only the unready leaf is badged.
    expect(screen.getAllByText("Rubric incomplete")).toHaveLength(1);
  });

  it("updates the rubric readiness badge after a successful rubric edit", async () => {
    const blocked = {
      questions: [
        { ...q(1, null, "Section A", null, 0, 0, 2), rubric_ready: null },
        { ...q(2, 1, "Question 1", "5.00", 0, 1, 0), rubric_ready: false },
        { ...q(3, 1, "Question 2", "5.00", 1, 1, 0), rubric_ready: true },
      ],
      summary: OUTLINE.summary,
      published_at: null,
      published_by_email: null,
      revision: null,
    };
    const incompleteRubric = {
      scoring_mode: "additive",
      manual_base: null,
      allow_negative: false,
      allow_over_max: false,
      ready: false,
      entries: [],
    };
    const readyRubric = {
      ...incompleteRubric,
      ready: true,
      entries: [
        {
          id: 1,
          parent_id: null,
          kind: "item",
          title: "New item",
          description: "",
          points: "0.00",
          position: 0,
          depth: 0,
        },
      ],
    };
    stubApi({
      outline: blocked,
      rubric: incompleteRubric,
      rubricMutationResponse: () => readyRubric,
    });
    const user = userEvent.setup();
    renderApp();

    expect(await screen.findByText("Rubric incomplete")).toBeInTheDocument();
    const questionRow = screen.getByText("Question 1").closest("li");
    expect(questionRow).not.toBeNull();
    await user.click(within(questionRow as HTMLElement).getByRole("button", { name: "Rubric" }));
    expect(await screen.findByText("No rubric items yet.")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "+ Add item" }));
    expect(await screen.findByText("New item")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByText("Rubric incomplete")).not.toBeInTheDocument();
    });
  });
});
