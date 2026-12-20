import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { QuizPreviewPage } from "./QuizPreviewPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const COURSE = {
  id: "1",
  name: "Bio 101",
  role: "instructor",
  has_lms: true,
  lms_connection: null,
  lms_time_zone: "America/Denver",
  last_sync_at: null,
  last_sync_error: "",
  last_roster_sync_at: null,
  sync_stale: false,
};

const SHORT_ANSWER = {
  id: 11,
  parent_id: null,
  position: 0,
  title: "Define osmosis",
  body: "",
  kind: "leaf",
  depth: 0,
  question_type: "short_answer",
  selection_mode: null,
  randomize_options: false,
  allowed_file_types: null,
  options: [],
  match_lefts: [],
  match_rights: [],
};

const FILE_UPLOAD = {
  ...SHORT_ANSWER,
  id: 12,
  position: 1,
  title: "Upload your diagram",
  question_type: "file_upload",
};

const PREVIEW = {
  id: 7,
  title: "Chapter 3 quiz",
  description: "Answer all questions.",
  state: "draft",
  points_possible: "20.00",
  opens_at: null,
  due_at: "2026-03-01T06:59:00Z",
  time_zone: "America/Denver",
  time_limit_minutes: null,
  questions: [SHORT_ANSWER, FILE_UPLOAD],
};

const GROUP = {
  ...SHORT_ANSWER,
  id: 20,
  position: 1,
  title: "Section A",
  kind: "group",
  question_type: null,
};

const IN_GROUP = {
  ...SHORT_ANSWER,
  id: 21,
  parent_id: 20,
  position: 0,
  title: "Question in A",
  depth: 1,
};

const TRAILING = {
  ...SHORT_ANSWER,
  id: 22,
  position: 2,
  title: "Trailing question",
};

// Leading ungrouped Q, then group A (Q) + trailing ungrouped Q →
// two pages: "Start" and "Section A" (which carries the tail).
const PAGINATED_PREVIEW = {
  ...PREVIEW,
  paginate_by_group: true,
  questions: [SHORT_ANSWER, GROUP, IN_GROUP, TRAILING],
};

function stubFetch(preview: unknown = PREVIEW) {
  const calls: { method: string; url: string }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url });
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/courses/1/" && method === "GET") {
      return Promise.resolve(jsonResponse(COURSE));
    }
    if (url === "/api/v1/courses/1/quizzes/7/preview/" && method === "GET") {
      return Promise.resolve(jsonResponse(preview));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/courses/1/quizzes/7/preview"]}>
      <Routes>
        <Route
          path="/courses/:courseId/quizzes/:quizId/preview"
          element={<QuizPreviewPage />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("QuizPreviewPage", () => {
  it("renders the learner-safe quiz document without saving answers", async () => {
    const calls = stubFetch();
    renderPage();

    expect(await screen.findByRole("heading", { name: "Student preview" })).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: the learner quiz experience/ }),
    ).toHaveAttribute("href", "/help/quizzes-staff#taking-the-quiz-what-learners-do");
    expect(screen.getByText(/learner-safe quiz document/)).toBeInTheDocument();
    expect(screen.getByText(/Students cannot open this quiz until it is published/)).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Define osmosis" })).toBeInTheDocument();

    await userEvent.type(screen.getByRole("textbox", { name: "Define osmosis" }), "water");
    expect(screen.getByRole("textbox", { name: "Define osmosis" })).toHaveValue("water");

    await waitFor(() => {
      expect(calls.some((c) => c.url === "/api/v1/courses/1/quizzes/7/preview/")).toBe(true);
    });
    expect(calls.some((c) => c.url.includes("/attempt"))).toBe(false);
    expect(calls.every((c) => c.method === "GET" || c.url === "/api/v1/auth/csrf/")).toBe(true);
  });

  it("renders availability in the course timezone", async () => {
    stubFetch();
    renderPage();

    expect(await screen.findByRole("heading", { name: "Student preview" })).toBeInTheDocument();
    expect(screen.getByText(/Due Feb 28, 2026, 11:59 PM/)).toBeInTheDocument();
  });

  it("links back to the quiz outline", async () => {
    stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Student preview" });
    expect(screen.getByRole("link", { name: "Back" })).toHaveAttribute(
      "href",
      "/courses/1/quizzes/7/outline",
    );
  });

  it("paginates by group with ungrouped runs attached to the preceding group", async () => {
    stubFetch(PAGINATED_PREVIEW);
    renderPage();

    // Page 1 is the leading ungrouped run, labeled "Start".
    expect(await screen.findByRole("textbox", { name: "Define osmosis" })).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Question in A" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start" })).toHaveAttribute("aria-current", "page");

    // Group A's page carries its own question plus the trailing
    // ungrouped question inline (no subheading).
    await userEvent.click(screen.getByRole("button", { name: "Section A" }));
    expect(await screen.findByRole("textbox", { name: "Question in A" })).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Ungrouped questions" }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Trailing question" })).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Define osmosis" })).not.toBeInTheDocument();
  });

  it("lets staff pick a file locally without uploading it", async () => {
    const calls = stubFetch();
    renderPage();

    const input = await screen.findByLabelText("Choose file for Upload your diagram");
    await userEvent.upload(input, new File(["png"], "diagram.png", { type: "image/png" }));

    expect(await screen.findByText(/Uploaded: diagram\.png/)).toBeInTheDocument();
    expect(screen.getByText(/preview only/)).toBeInTheDocument();
    expect(screen.getByText("Preview only — files are not uploaded.")).toBeInTheDocument();
    expect(screen.getByText("Replace file")).toBeInTheDocument();
    expect(calls.some((c) => c.method !== "GET" && c.url !== "/api/v1/auth/csrf/")).toBe(false);

    await userEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(screen.queryByText(/Uploaded: diagram\.png/)).not.toBeInTheDocument();
    expect(screen.getByText("Choose file")).toBeInTheDocument();
  });
});
