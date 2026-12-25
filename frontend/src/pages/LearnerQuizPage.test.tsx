import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ObserverContext } from "../lib/observer";
import { LearnerQuizPage } from "./LearnerQuizPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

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
  options: [],
  match_lefts: [],
  match_rights: [],
};

const ESSAY = {
  ...SHORT_ANSWER,
  id: 12,
  position: 1,
  title: "Explain diffusion",
  question_type: "essay",
};

const FILE_UPLOAD = {
  ...SHORT_ANSWER,
  id: 13,
  position: 2,
  title: "Upload your diagram",
  question_type: "file_upload",
};

const ORDERING = {
  ...SHORT_ANSWER,
  id: 15,
  position: 4,
  title: "Order the steps",
  question_type: "ordering",
  options: [
    { id: "11111111-1111-4111-8111-111111111111", text: "First" },
    { id: "22222222-2222-4222-8222-222222222222", text: "Second" },
  ],
};

const NUMERIC = {
  ...SHORT_ANSWER,
  id: 16,
  position: 5,
  title: "How many grams?",
  question_type: "numeric",
};

const MATCHING = {
  ...SHORT_ANSWER,
  id: 14,
  position: 3,
  title: "Match the terms",
  question_type: "matching",
  match_lefts: [
    { id: 21, text: "Mitochondria" },
    { id: 22, text: "Nucleus" },
  ],
  match_rights: ["Powerhouse", "Control center"],
};

const GROUP_A = {
  ...SHORT_ANSWER,
  id: 20,
  parent_id: null,
  position: 1,
  title: "Section A",
  kind: "group",
  question_type: null,
};

const Q_IN_A = {
  ...SHORT_ANSWER,
  id: 21,
  parent_id: 20,
  position: 0,
  title: "Question in A",
  depth: 1,
};

const NESTED_GROUP = {
  ...GROUP_A,
  id: 22,
  parent_id: 20,
  position: 1,
  title: "Nested group",
  depth: 1,
};

const Q_IN_NESTED = {
  ...SHORT_ANSWER,
  id: 23,
  parent_id: 22,
  position: 0,
  title: "Nested question",
  depth: 2,
};

const GROUP_B = {
  ...GROUP_A,
  id: 24,
  parent_id: null,
  position: 3,
  title: "Section B",
  depth: 0,
};

const Q_IN_B = {
  ...SHORT_ANSWER,
  id: 25,
  parent_id: 24,
  position: 0,
  title: "Question in B",
  depth: 1,
};

// Outline: ungrouped Q, group A (Q + nested group + Q), ungrouped Q,
// group B (Q) → three pages when paginate_by_group is on: the middle
// ungrouped question rides on group A's page and group B has no tail.
const PAGINATED_QUESTIONS = [
  SHORT_ANSWER,
  GROUP_A,
  Q_IN_A,
  NESTED_GROUP,
  Q_IN_NESTED,
  { ...ESSAY, position: 2 },
  GROUP_B,
  Q_IN_B,
];

const QUIZ = {
  id: 5,
  title: "Quiz 1",
  description: "",
  state: "published",
  points_possible: "10.00",
  opens_at: null,
  due_at: "2099-01-01T00:00:00Z",
  time_limit_minutes: null,
  extra_time_minutes: 0,
  max_file_upload_bytes: 10 * 1024 * 1024,
  time_zone: "America/Chicago",
  questions: [SHORT_ANSWER, ESSAY],
};

const PAGINATED_QUIZ = {
  ...QUIZ,
  paginate_by_group: true,
  questions: PAGINATED_QUESTIONS,
};

function attemptDoc(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    state: "in_progress",
    submitted_at: null,
    created_at: "2026-01-01T00:00:00Z",
    writable: true,
    opens_at: null,
    due_at: "2099-01-01T00:00:00Z",
    started_at: "2026-01-01T00:00:00Z",
    auto_submit_at: null,
    regrade_requests_enabled: true,
    regrade_request_deadline: "2099-06-01T05:59:59Z",
    time_zone: "America/Chicago",
    responses: {},
    correct_answers: {},
    ...overrides,
  };
}

interface StubOptions {
  attempt?: unknown;
  conflictAttempt?: unknown;
  putStatus?: number;
  putStatusByQuestion?: Record<number, number[]>;
  submitStatus?: number;
  quiz?: unknown;
  fileUploadResponse?: Promise<Response>;
}

function stubFetch({
  attempt = null,
  conflictAttempt,
  putStatus = 200,
  putStatusByQuestion = {},
  submitStatus = 200,
  quiz = QUIZ,
  fileUploadResponse,
}: StubOptions = {}) {
  const calls: { method: string; url: string; body?: unknown }[] = [];
  let attemptGetCount = 0;
  const putCounts: Record<number, number> = {};
  const fetchMock = vi.fn().mockImplementation((fullUrl: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const url = fullUrl.split("?")[0];
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    calls.push({
      method,
      url,
      body: typeof init?.body === "string" ? JSON.parse(init.body) : undefined,
    });
    if (url === "/api/v1/learner/courses/1/quizzes/5/" && method === "GET") {
      return Promise.resolve(jsonResponse(quiz));
    }
    if (url === "/api/v1/learner/courses/1/quizzes/5/attempt/" && method === "GET") {
      attemptGetCount += 1;
      return Promise.resolve(
        jsonResponse({
          attempt:
            attemptGetCount > 1 && conflictAttempt !== undefined
              ? conflictAttempt
              : attempt,
        }),
      );
    }
    if (url === "/api/v1/learner/courses/1/quizzes/5/attempt/" && method === "POST") {
      return Promise.resolve(jsonResponse({ attempt: attemptDoc() }));
    }
    if (url.endsWith("/attempt/submit/") && method === "POST") {
      if (submitStatus !== 200) {
        return Promise.resolve(jsonResponse({ detail: "nope" }, submitStatus));
      }
      return Promise.resolve(
        jsonResponse({ attempt: attemptDoc({ state: "submitted", submitted_at: "2026-01-02T00:00:00Z", writable: false }) }),
      );
    }
    if (url === "/api/v1/learner/courses/1/quizzes/5/regrade-requests/" && method === "POST") {
      const body = JSON.parse(String(init?.body ?? "{}")) as { reason?: string };
      return Promise.resolve(
        jsonResponse({
          id: 9,
          reason: body.reason ?? "",
          status: "pending",
          resolution_note: "",
          created_at: "2026-01-03T00:00:00Z",
          resolved_at: null,
        }),
      );
    }
    if (url.includes("/attempt/responses/") && url.endsWith("/file/")) {
      if (method === "DELETE") {
        return Promise.resolve(
          jsonResponse({ question_id: 13, revision: 1, has_file: false, file_filename: null }),
        );
      }
      if (method === "POST") {
        if (fileUploadResponse) return fileUploadResponse;
        return Promise.resolve(
          jsonResponse({ question_id: 13, revision: 1, has_file: true, file_filename: "diagram.png" }),
        );
      }
    }
    if (url.includes("/attempt/responses/") && method === "PUT") {
      const qid = Number(url.match(/responses\/(\d+)\//)?.[1]);
      putCounts[qid] = (putCounts[qid] ?? 0) + 1;
      const status =
        putStatusByQuestion[qid]?.[putCounts[qid] - 1] ?? putStatus;
      if (status !== 200) {
        return Promise.resolve(jsonResponse({ detail: "save failed" }, status));
      }
      const request = JSON.parse(String(init?.body)) as {
        expected_revision?: number;
        payload: Record<string, unknown>;
      };
      return Promise.resolve(
        jsonResponse({
          attempt: attemptDoc({
            responses: {
              [String(qid)]: {
                question_id: qid,
                revision:
                  request.expected_revision === undefined
                    ? 0
                    : request.expected_revision + 1,
                payload: request.payload,
                has_file: false,
                file_filename: null,
              },
            },
          }),
        }),
      );
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/learner/courses/1/quizzes/5"]}>
      <Routes>
        <Route
          path="/learner/courses/:courseId/quizzes/:quizId"
          element={<LearnerQuizPage />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("LearnerQuizPage", () => {
  it("starts an attempt and autosaves a typed answer", async () => {
    const calls = stubFetch({ attempt: null });
    renderPage();

    const start = await screen.findByRole("button", { name: "Start quiz" });
    await userEvent.click(start);

    // Focus moves into the quiz content when the start button unmounts (LA-07).
    const box = await screen.findByRole("textbox", { name: "Define osmosis" });
    expect(document.activeElement?.tagName).toBe("P");
    expect(document.activeElement?.textContent).toContain("In progress");
    await userEvent.type(box, "water");
    expect(screen.getByText("Not saved — autosave pending")).toBeInTheDocument();
    const progress = screen.getByRole("region", { name: "Quiz progress and save status" });
    expect(progress).toHaveTextContent("Answers: 1 of 2 answered · 1 unanswered or incomplete.");
    expect(progress).toHaveTextContent("Save status: 1 question waiting or saving.");

    await waitFor(
      () => {
        const put = calls.find(
          (c) =>
            c.method === "PUT" &&
            c.url.includes("/responses/11/") &&
            (c.body as { payload?: { text?: string } } | undefined)?.payload?.text ===
              "water",
        );
        expect(put).toBeDefined();
        expect(
          (put?.body as { expected_revision?: number } | undefined)?.expected_revision,
        ).toBe(0);
      },
      { timeout: 4000 },
    );
    expect(await screen.findByText("Saved")).toBeInTheDocument();
    expect(progress).toHaveTextContent("Save status: All entered answers are saved.");
  });

  it("titles the document with the quiz name", async () => {
    stubFetch({ attempt: null });
    renderPage();

    expect(await screen.findByRole("heading", { name: "Quiz 1" })).toBeInTheDocument();
    await waitFor(() =>
      expect(document.title).toBe("CornMark — Quiz 1 — Quiz")
    );
  });

  it("formats quiz dates in the course timezone", async () => {
    stubFetch({ attempt: null });
    renderPage();

    expect(
      await screen.findByText(/Due Dec 31, 2098, 6:00 PM/),
    ).toBeInTheDocument();
  });

  it("explains that a not-yet-open quiz cannot be started", async () => {
    stubFetch({
      quiz: { ...QUIZ, opens_at: "2099-01-01T00:00:00Z" },
      attempt: null,
    });
    renderPage();
    expect(await screen.findByText(/^This quiz opens /)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start quiz" })).not.toBeInTheDocument();
  });

  it("uses the late acceptance deadline when deciding whether a quiz can start", async () => {
    stubFetch({
      quiz: {
        ...QUIZ,
        due_at: "2020-01-01T00:00:00Z",
        late_acceptance_deadline: "2099-01-01T00:00:00Z",
      },
      attempt: null,
    });
    renderPage();
    expect(await screen.findByRole("button", { name: "Start quiz" })).toBeInTheDocument();
  });

  it("explains that a released quiz cannot be started", async () => {
    stubFetch({ quiz: { ...QUIZ, grade_released: true }, attempt: null });
    renderPage();
    expect(
      await screen.findByText("Grades have been released; this quiz can no longer be started."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Start quiz" })).not.toBeInTheDocument();
  });

  it("explains release closure on a locked in-progress attempt", async () => {
    stubFetch({
      quiz: { ...QUIZ, grade_released: true },
      attempt: attemptDoc({ writable: false }),
    });
    renderPage();
    expect(
      await screen.findByText("In progress — grades have been released; answers are locked."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Submit quiz" })).not.toBeInTheDocument();
  });

  it("preserves input when autosave fails", async () => {
    stubFetch({ attempt: attemptDoc(), putStatus: 500 });
    renderPage();

    const box = await screen.findByRole("textbox", { name: "Define osmosis" });
    await userEvent.type(box, "mitochondria");

    await waitFor(
      () => expect(screen.getAllByText("Save failed — edit the answer to retry").length).toBeGreaterThan(0),
      { timeout: 4000 },
    );
    expect(box).toHaveValue("mitochondria");
  });

  it("renders a submitted attempt read-only", async () => {
    stubFetch({
      attempt: attemptDoc({
        state: "submitted",
        submitted_at: "2026-01-02T00:00:00Z",
        writable: false,
        responses: {
          "11": {
            question_id: 11,
            revision: 0,
            payload: { text: "water" },
            has_file: false,
            file_filename: null,
          },
        },
      }),
    });
    renderPage();

    expect(await screen.findByText(/Submitted/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Submit quiz" })).not.toBeInTheDocument();
    expect(screen.getByText("water")).toBeInTheDocument();
    expect(screen.queryByText("Incorrect")).not.toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Define osmosis" })).not.toBeInTheDocument();
  });

  it("submits after confirmation and locks editing", async () => {
    const calls = stubFetch({ attempt: attemptDoc() });
    renderPage();

    await userEvent.click(await screen.findByRole("button", { name: "Submit quiz" }));
    expect(screen.getByText("2 of 2 questions are unanswered or incomplete.")).toBeInTheDocument();
    expect(screen.getAllByText("All entered answers are saved.").length).toBeGreaterThan(0);
    await userEvent.click(await screen.findByRole("button", { name: "Yes, submit" }));

    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/attempt/submit/"))).toBe(true);
    });
    expect(await screen.findByText(/Submitted/)).toBeInTheDocument();
  });

  it("does not submit when flushing a pending autosave fails", async () => {
    const calls = stubFetch({ attempt: attemptDoc(), putStatus: 500 });
    renderPage();

    const box = await screen.findByRole("textbox", { name: "Define osmosis" });
    await userEvent.type(box, "salt");
    await userEvent.click(await screen.findByRole("button", { name: "Submit quiz" }));
    await userEvent.click(await screen.findByRole("button", { name: "Yes, submit" }));

    expect(
      await screen.findByText("Some answers or files could not be saved; the quiz was not submitted."),
    ).toBeInTheDocument();
    expect(calls.some((c) => c.method === "PUT" && c.url.includes("/responses/11/"))).toBe(true);
    expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/attempt/submit/"))).toBe(false);
  });

  it("counts an untouched ordering question as unanswered despite its complete default draft", async () => {
    stubFetch({
      attempt: attemptDoc(),
      quiz: { ...QUIZ, questions: [ORDERING] },
    });
    renderPage();

    await userEvent.click(await screen.findByRole("button", { name: "Submit quiz" }));

    expect(screen.getByText("1 of 1 questions are unanswered or incomplete.")).toBeInTheDocument();
  });

  it("allows intentional submission after an edited numeric answer is cleared", async () => {
    const calls = stubFetch({
      attempt: attemptDoc(),
      quiz: { ...QUIZ, questions: [NUMERIC] },
    });
    renderPage();

    const box = await screen.findByRole("textbox", { name: "How many grams?" });
    await userEvent.type(box, "5");
    await userEvent.clear(box);
    await userEvent.click(await screen.findByRole("button", { name: "Submit quiz" }));
    await userEvent.click(await screen.findByRole("button", { name: "Yes, submit" }));

    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/attempt/submit/"))).toBe(true);
    });
  });

  it("resolves a conflict without discarding drafts for other questions", async () => {
    const savedElsewhere = attemptDoc({
      responses: {
        "11": {
          question_id: 11,
          revision: 4,
          payload: { text: "answer from another tab" },
          has_file: false,
          file_filename: null,
        },
        "12": {
          question_id: 12,
          revision: 2,
          payload: { text: "another saved essay" },
          has_file: false,
          file_filename: null,
        },
      },
    });
    const calls = stubFetch({
      attempt: attemptDoc(),
      conflictAttempt: savedElsewhere,
      putStatusByQuestion: { 11: [409], 12: [500] },
    });
    renderPage();

    const firstDraft = await screen.findByRole("textbox", { name: "Define osmosis" });
    const secondDraft = screen.getByRole("textbox", { name: "Explain diffusion" });
    await userEvent.type(firstDraft, "my local answer");
    await userEvent.type(secondDraft, "unrelated local draft");

    expect(await screen.findByText("answer from another tab")).toBeInTheDocument();
    expect(screen.getAllByText("my local answer").length).toBeGreaterThan(0);
    await userEvent.click(screen.getByRole("button", { name: "Use saved answer" }));

    expect(firstDraft).toHaveValue("answer from another tab");
    expect(secondDraft).toHaveValue("unrelated local draft");
    expect(screen.queryByRole("button", { name: "reload" })).not.toBeInTheDocument();
    expect(calls.some((call) => call.method === "GET" && call.url.endsWith("/attempt/"))).toBe(true);
  });

  it("replaces the saved version only by explicit choice and uses its latest CAS revision", async () => {
    const calls = stubFetch({
      attempt: attemptDoc({
        responses: {
          "11": {
            question_id: 11,
            revision: 1,
            payload: { text: "old saved answer" },
            has_file: false,
            file_filename: null,
          },
        },
      }),
      conflictAttempt: attemptDoc({
        responses: {
          "11": {
            question_id: 11,
            revision: 3,
            payload: { text: "new saved answer" },
            has_file: false,
            file_filename: null,
          },
        },
      }),
      putStatusByQuestion: { 11: [409, 200] },
    });
    renderPage();

    const answer = await screen.findByRole("textbox", { name: "Define osmosis" });
    await userEvent.clear(answer);
    await userEvent.type(answer, "keep my version");
    await screen.findByText("new saved answer");
    await userEvent.click(
      screen.getByRole("button", { name: "Save my local answer instead" }),
    );

    await waitFor(() => {
      const puts = calls.filter(
        (call) => call.method === "PUT" && call.url.includes("/responses/11/"),
      );
      expect(puts).toHaveLength(2);
      expect(puts[0].body).toMatchObject({ expected_revision: 1 });
      expect(puts[1].body).toMatchObject({
        expected_revision: 3,
        payload: { text: "keep my version" },
      });
    });
    expect(answer).toHaveValue("keep my version");
  });

  it("blocks manual submission while a conflict is unresolved", async () => {
    const calls = stubFetch({
      attempt: attemptDoc(),
      conflictAttempt: attemptDoc({
        responses: {
          "11": {
            question_id: 11,
            revision: 3,
            payload: { text: "answer from another tab" },
            has_file: false,
            file_filename: null,
          },
        },
      }),
      putStatusByQuestion: { 11: [409] },
    });
    renderPage();

    const answer = await screen.findByRole("textbox", { name: "Define osmosis" });
    await userEvent.type(answer, "local answer");
    await screen.findByText("answer from another tab");

    await userEvent.click(screen.getByRole("button", { name: "Submit quiz" }));
    expect(screen.getByText(/1 answer changed elsewhere/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Yes, submit" }));

    expect(
      await screen.findByText(
        "Resolve each answer that changed elsewhere before submitting; the quiz was not submitted.",
      ),
    ).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/attempt/submit/"))).toBe(false);
  });

  it("can submit after explicitly adopting the saved conflict answer", async () => {
    const calls = stubFetch({
      attempt: attemptDoc(),
      conflictAttempt: attemptDoc({
        responses: {
          "11": {
            question_id: 11,
            revision: 3,
            payload: { text: "answer from another tab" },
            has_file: false,
            file_filename: null,
          },
        },
      }),
      putStatusByQuestion: { 11: [409] },
    });
    renderPage();

    const answer = await screen.findByRole("textbox", { name: "Define osmosis" });
    await userEvent.type(answer, "local answer");
    await screen.findByText("answer from another tab");
    await userEvent.click(screen.getByRole("button", { name: "Use saved answer" }));

    await userEvent.click(screen.getByRole("button", { name: "Submit quiz" }));
    await userEvent.click(screen.getByRole("button", { name: "Yes, submit" }));

    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/attempt/submit/"))).toBe(true);
    });
  });

  it("flushes a pending autosave before submitting", async () => {
    const calls = stubFetch({ attempt: attemptDoc() });
    renderPage();

    const box = await screen.findByRole("textbox", { name: "Define osmosis" });
    await userEvent.type(box, "salt");
    await userEvent.click(await screen.findByRole("button", { name: "Submit quiz" }));
    await userEvent.click(await screen.findByRole("button", { name: "Yes, submit" }));

    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/attempt/submit/"))).toBe(true);
    });
    const putIdx = calls.findIndex(
      (c) => c.method === "PUT" && c.url.includes("/responses/11/"),
    );
    const submitIdx = calls.findIndex(
      (c) => c.method === "POST" && c.url.endsWith("/attempt/submit/"),
    );
    expect(putIdx).toBeGreaterThanOrEqual(0);
    expect(submitIdx).toBeGreaterThan(putIdx);
  });

  it("shows released per-question scores and totals", async () => {
    stubFetch({
      attempt: attemptDoc({
        state: "submitted",
        submitted_at: "2026-01-02T00:00:00Z",
        writable: false,
        released: true,
        grades: {
          "11": { state: "graded", points: "10.00", max_points: "10.00", comment: "Nice" },
          "12": { state: "ungraded", points: null, max_points: "10.00", comment: "" },
        },
        grade_totals: { earned: "10.00", possible: "20.00", ungraded: 1, complete: false },
        responses: {
          "11": {
            question_id: 11,
            revision: 0,
            payload: { text: "water" },
            has_file: false,
            file_filename: null,
          },
        },
      }),
    });
    renderPage();

    expect(await screen.findByText(/Score 10.00 \/ 20.00/)).toBeInTheDocument();
    expect(screen.getByText(/some questions not yet graded/)).toBeInTheDocument();
    const autoScoreLine = screen
      .getByText(
        (_, el) => el?.tagName === "P" && el.textContent?.startsWith("10.00 / 10.00 pts") === true,
      )
      .closest("p");
    expect(autoScoreLine).not.toBeNull();
    expect(
      within(autoScoreLine as HTMLElement).getByRole("link", {
        name: "Help: How quiz questions are auto-graded",
      }),
    ).toBeInTheDocument();
    // Total score + the one auto-graded question each get a help link.
    expect(
      screen.getAllByRole("link", { name: "Help: How quiz questions are auto-graded" }),
    ).toHaveLength(2);
    expect(screen.getByText(/Nice/)).toBeInTheDocument();
    expect(screen.getByText("Not yet graded.")).toBeInTheDocument();
  });

  it("does not link auto-grading help next to manually graded scores", async () => {
    stubFetch({
      attempt: attemptDoc({
        state: "submitted",
        submitted_at: "2026-01-02T00:00:00Z",
        writable: false,
        released: true,
        grades: {
          "11": { state: "graded", points: "10.00", max_points: "10.00", comment: "" },
          "12": { state: "graded", points: "8.00", max_points: "10.00", comment: "" },
        },
        grade_totals: { earned: "18.00", possible: "20.00", ungraded: 0, complete: true },
      }),
    });
    renderPage();

    const essayScoreLine = (
      await screen.findByText(
        (_, el) => el?.tagName === "P" && el.textContent?.startsWith("8.00 / 10.00 pts") === true,
      )
    ).closest("p");
    expect(essayScoreLine).not.toBeNull();
    expect(
      within(essayScoreLine as HTMLElement).queryByRole("link"),
    ).not.toBeInTheDocument();
    // Total score + the auto-graded question's score link to the article;
    // the manually graded essay score does not.
    expect(
      screen.getAllByRole("link", { name: "Help: How quiz questions are auto-graded" }),
    ).toHaveLength(2);
  });

  it("shows released answer keys only for auto-gradable questions", async () => {
    stubFetch({
      attempt: attemptDoc({
        state: "submitted",
        submitted_at: "2026-01-02T00:00:00Z",
        writable: false,
        released: true,
        grades: {
          "11": { state: "graded", points: "10.00", max_points: "10.00", comment: "" },
          "12": { state: "ungraded", points: null, max_points: "10.00", comment: "" },
        },
        correct_answers: {
          "11": {
            question_type: "short_answer",
            accepted: ["water"],
            strip_spaces: false,
            lowercase: false,
            regex_enabled: false,
          },
        },
        grade_totals: { earned: "10.00", possible: "20.00", ungraded: 1, complete: false },
        responses: {},
      }),
    });
    renderPage();

    expect(await screen.findByText("Correct answer")).toBeInTheDocument();
    expect(screen.getByText("Accepted answers: water")).toBeInTheDocument();
    expect(screen.getAllByText("Correct answer")).toHaveLength(1);
  });

  it("marks a released auto-graded answer right or wrong", async () => {
    stubFetch({
      attempt: attemptDoc({
        state: "submitted",
        submitted_at: "2026-01-02T00:00:00Z",
        writable: false,
        released: true,
        grades: {
          "11": { state: "graded", points: "0.00", max_points: "10.00", comment: "" },
          "12": { state: "ungraded", points: null, max_points: "10.00", comment: "" },
        },
        correct_answers: {
          "11": {
            question_type: "short_answer",
            accepted: ["water"],
            strip_spaces: false,
            lowercase: false,
            regex_enabled: false,
          },
        },
        answer_feedback: {
          "11": {
            question_type: "short_answer",
            status: "incorrect",
            answered: true,
            details: {
              accepted: ["water"],
              regex_enabled: false,
              strip_spaces: false,
              lowercase: false,
            },
          },
        },
        grade_totals: { earned: "0.00", possible: "20.00", ungraded: 1, complete: false },
        responses: {
          "11": {
            question_id: 11,
            revision: 0,
            payload: { text: "salt" },
            has_file: false,
            file_filename: null,
          },
        },
      }),
    });
    renderPage();

    expect(await screen.findByText("Incorrect")).toBeInTheDocument();
    expect(screen.getByText("salt")).toBeInTheDocument();
    // The answer key still renders once via QuizCorrectAnswer.
    expect(screen.getAllByText("Correct answer")).toHaveLength(1);
    expect(screen.queryByRole("textbox", { name: "Define osmosis" })).not.toBeInTheDocument();
  });

  it("lets the learner dispute a released grade and shows the request status", async () => {
    const calls = stubFetch({
      attempt: attemptDoc({
        state: "submitted",
        submitted_at: "2026-01-02T00:00:00Z",
        writable: false,
        released: true,
        grades: {
          "11": { state: "graded", points: "0.00", max_points: "10.00", comment: "" },
          "12": { state: "ungraded", points: null, max_points: "10.00", comment: "" },
        },
        grade_totals: { earned: "0.00", possible: "20.00", ungraded: 1, complete: false },
        responses: {},
      }),
    });
    renderPage();

    // Only the decided grade (11) offers a dispute; the ungraded item (12) does not.
    const disputeButtons = await screen.findAllByRole("button", {
      name: "Request a regrade",
    });
    expect(disputeButtons).toHaveLength(1);

    await userEvent.click(disputeButtons[0]);
    await userEvent.type(
      screen.getByLabelText(/Why should this grade be reviewed/),
      "I think this was graded incorrectly.",
    );
    await userEvent.click(screen.getByRole("button", { name: "Submit request" }));

    await waitFor(() => {
      const post = calls.find(
        (c) =>
          c.method === "POST" &&
          c.url === "/api/v1/learner/courses/1/quizzes/5/regrade-requests/",
      );
      expect(post).toBeDefined();
      expect(post!.body).toEqual({
        question_id: 11,
        reason: "I think this was graded incorrectly.",
      });
    });
    expect(
      await screen.findByText("Pending"),
    ).toBeInTheDocument();
    // The filed request's own text shows in the history entry.
    expect(
      await screen.findByText(/I think this was graded incorrectly/),
    ).toBeInTheDocument();
  });

  it("shows an existing regrade status and allows re-dispute after any resolution", async () => {
    stubFetch({
      attempt: attemptDoc({
        state: "submitted",
        submitted_at: "2026-01-02T00:00:00Z",
        writable: false,
        released: true,
        grades: {
          "11": { state: "graded", points: "5.00", max_points: "10.00", comment: "" },
          "12": { state: "graded", points: "5.00", max_points: "10.00", comment: "" },
        },
        grade_totals: { earned: "10.00", possible: "20.00", ungraded: 0, complete: true },
        regrade_requests: {
          "11": [
            {
              id: 9,
              reason: "I think this was graded too harshly.",
              status: "upheld",
              resolution_note: "Applied as written.",
              created_at: "2026-01-03T00:00:00Z",
              resolved_at: "2026-01-04T00:00:00Z",
            },
          ],
          "12": [
            {
              id: 10,
              reason: "Please re-check the ordering.",
              status: "pending",
              resolution_note: "",
              created_at: "2026-01-03T00:00:00Z",
              resolved_at: null,
            },
          ],
        },
        responses: {},
      }),
    });
    renderPage();

    expect(await screen.findByText("Upheld")).toBeInTheDocument();
    expect(screen.getByText("Pending")).toBeInTheDocument();
    // Resolved → re-dispute offered; pending → no dispute action.
    expect(
      screen.queryAllByRole("button", { name: "Request a regrade" }),
    ).toHaveLength(0);
    expect(
      screen.getAllByRole("button", { name: "Request another regrade" }),
    ).toHaveLength(1);
  });

  it("locks an in-progress attempt read-only past the deadline", async () => {
    stubFetch({
      attempt: attemptDoc({
        writable: false,
        due_at: "2000-01-01T00:00:00Z",
        responses: {
          "11": {
            question_id: 11,
            revision: 0,
            payload: { text: "water" },
            has_file: false,
            file_filename: null,
          },
        },
      }),
    });
    renderPage();

    expect(await screen.findByText(/deadline has passed/)).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Define osmosis" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Submit quiz" })).not.toBeInTheDocument();
  });

  it("gives essay answers a markdown editor with preview", async () => {
    stubFetch({ attempt: attemptDoc() });
    renderPage();

    const box = await screen.findByRole("textbox", { name: "Explain diffusion" });
    expect(box).toHaveAttribute("aria-describedby", "essay-12-markdown-hint");
    // MarkdownField toolbar + Write/Preview toggle, like other editors.
    expect(screen.getByRole("button", { name: "Bulleted list" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Preview" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Write" })).toBeInTheDocument();
    expect(
      screen.getByText("Press Enter for a new line. Answers save automatically as you type."),
    ).toBeInTheDocument();

    await userEvent.type(box, "**bold** claim");
    await userEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(await screen.findByText("bold")).toBeInTheDocument();
  });

  it("renders essay answers as markdown when read-only", async () => {
    stubFetch({
      attempt: attemptDoc({
        state: "submitted",
        submitted_at: "2026-01-02T00:00:00Z",
        writable: false,
        responses: {
          "12": {
            question_id: 12,
            revision: 0,
            payload: { text: "**bold** claim" },
            has_file: false,
            file_filename: null,
          },
        },
      }),
    });
    renderPage();

    expect(await screen.findByText("bold")).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Explain diffusion" })).not.toBeInTheDocument();
  });

  it("shows file upload with Download and Remove together", async () => {
    const calls = stubFetch({
      quiz: { ...QUIZ, questions: [FILE_UPLOAD] },
      attempt: attemptDoc({
        responses: {
          "13": {
            question_id: 13,
            revision: 0,
            payload: {},
            has_file: true,
            file_filename: "diagram.png",
          },
        },
      }),
    });
    renderPage();

    expect(await screen.findByText(/Uploaded: diagram\.png/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Download" })).toBeInTheDocument();
    const remove = screen.getByRole("button", { name: "Remove" });
    expect(remove).toBeInTheDocument();
    expect(screen.getByText("Replace file")).toBeInTheDocument();

    // Removal is reversible-before-submit but destructive of uploaded
    // work, so it asks for a lightweight inline confirmation first.
    await userEvent.click(remove);
    expect(
      calls.some((c) => c.method === "DELETE"),
    ).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => {
      expect(
        calls.some((c) => c.method === "DELETE" && c.url.includes("/responses/13/file/")),
      ).toBe(true);
    });
  });

  it("enforces the question's allowed file types before upload", async () => {
    const restricted = { ...FILE_UPLOAD, allowed_file_types: ["pdf"] };
    const calls = stubFetch({
      quiz: { ...QUIZ, questions: [restricted] },
      attempt: attemptDoc(),
    });
    renderPage();

    const input = await screen.findByLabelText("Choose file for Upload your diagram");
    expect(input).toHaveAttribute("accept", ".pdf");
    expect(screen.getByText(/Accepted files: PDF \(\.pdf\)/)).toBeInTheDocument();
    expect(screen.getByText(/Uploads immediately when selected/)).toBeInTheDocument();

    // A disallowed type is rejected client-side — no upload request fires.
    fireEvent.change(input, {
      target: { files: [new File(["x"], "diagram.png", { type: "image/png" })] },
    });
    expect(
      await screen.findByText(/diagram\.png is not an accepted file type/),
    ).toBeInTheDocument();
    expect(
      calls.some((c) => c.method === "POST" && c.url.includes("/responses/13/file/")),
    ).toBe(false);

    // An allowed type uploads normally.
    fireEvent.change(input, {
      target: { files: [new File(["%PDF"], "answers.pdf", { type: "application/pdf" })] },
    });
    await waitFor(() => {
      expect(
        calls.some((c) => c.method === "POST" && c.url.includes("/responses/13/file/")),
      ).toBe(true);
    });
  });

  it("waits for an in-progress file upload and locks editing before final submission", async () => {
    let resolveUpload!: (response: Response) => void;
    const uploadResponse = new Promise<Response>((resolve) => {
      resolveUpload = resolve;
    });
    const calls = stubFetch({
      quiz: { ...QUIZ, questions: [FILE_UPLOAD] },
      attempt: attemptDoc(),
      fileUploadResponse: uploadResponse,
    });
    renderPage();

    const input = await screen.findByLabelText("Choose file for Upload your diagram");
    fireEvent.change(input, {
      target: { files: [new File(["x"], "diagram.png", { type: "image/png" })] },
    });
    await waitFor(() => {
      expect(
        calls.some((c) => c.method === "POST" && c.url.includes("/responses/13/file/")),
      ).toBe(true);
    });

    await userEvent.click(await screen.findByRole("button", { name: "Submit quiz" }));
    await userEvent.click(await screen.findByRole("button", { name: "Yes, submit" }));

    expect(await screen.findByRole("button", { name: "Submitting…" })).toBeDisabled();
    expect(input).toBeDisabled();
    expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/attempt/submit/"))).toBe(false);

    resolveUpload(
      jsonResponse({ question_id: 13, revision: 1, has_file: true, file_filename: "diagram.png" }),
    );
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/attempt/submit/"))).toBe(true);
    });
  });

  it("disables already-picked matching choices in other dropdowns", async () => {
    stubFetch({
      quiz: { ...QUIZ, questions: [MATCHING] },
      attempt: attemptDoc({
        responses: {
          "14": {
            question_id: 14,
            revision: 0,
            payload: { matches: { "21": "Powerhouse" } },
            has_file: false,
            file_filename: null,
          },
        },
      }),
    });
    renderPage();

    const first = await screen.findByRole("combobox", { name: "Match for Mitochondria" });
    const second = screen.getByRole("combobox", { name: "Match for Nucleus" });
    expect(within(first).getByRole("option", { name: "Powerhouse" })).toBeEnabled();
    expect(within(second).getByRole("option", { name: "Powerhouse" })).toBeDisabled();
    expect(within(second).getByRole("option", { name: "Control center" })).toBeEnabled();
  });

  it("paginates by outline group when the quiz enables it", async () => {
    stubFetch({ quiz: PAGINATED_QUIZ, attempt: attemptDoc() });
    renderPage();

    // Page 1: the leading run of ungrouped questions only.
    expect(await screen.findByRole("textbox", { name: "Define osmosis" })).toBeInTheDocument();
    const progress = screen.getByRole("region", { name: "Quiz progress and save status" });
    expect(progress).toHaveTextContent("Answers: 0 of 5 answered · 5 unanswered or incomplete.");
    expect(progress).toHaveTextContent("Save status: All entered answers are saved.");
    expect(progress.querySelector('[role="status"]')).toBeNull();
    expect(screen.getByText(/This section: 0 of 1 answered; 1 unanswered or incomplete; all entered answers saved\./)).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Question in A" })).not.toBeInTheDocument();
    expect(screen.getByText(/Page 1 of 3/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("button", { name: "Start" })).toHaveAccessibleDescription(
      "0 of 1 answered · no unsaved edits",
    );
    expect(screen.getByRole("button", { name: "Section A" })).toHaveAccessibleDescription(
      "0 of 3 answered · no unsaved edits",
    );

    // Jump straight to group A's page via the section list. The
    // ungrouped essay that follows group A renders on the same page.
    await userEvent.click(screen.getByRole("button", { name: "Section A" }));
    expect(await screen.findByRole("textbox", { name: "Question in A" })).toBeInTheDocument();
    expect(screen.getByText(/This section: 0 of 3 answered; 3 unanswered or incomplete; all entered answers saved\./)).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Ungrouped questions" }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Nested group" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Nested question" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Explain diffusion" })).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Define osmosis" })).not.toBeInTheDocument();

    // Next walks to the last group.
    await userEvent.click(screen.getByRole("button", { name: "Next →" }));
    expect(await screen.findByRole("textbox", { name: "Question in B" })).toBeInTheDocument();
    expect(screen.getByText(/Page 3 of 3/)).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Explain diffusion" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next →" })).toBeDisabled();

    // Previous returns to group A's page.
    await userEvent.click(screen.getByRole("button", { name: "← Previous" }));
    expect(await screen.findByRole("textbox", { name: "Question in A" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Explain diffusion" })).toBeInTheDocument();
  });

  it("keeps focus on step controls but moves it to the heading for direct jumps", async () => {
    stubFetch({ quiz: PAGINATED_QUIZ, attempt: attemptDoc() });
    renderPage();
    expect(await screen.findByRole("textbox", { name: "Define osmosis" })).toBeInTheDocument();

    // Repeated step navigation: focus stays on Next so it can be
    // activated again without re-tabbing.
    const next = screen.getByRole("button", { name: "Next →" });
    await userEvent.click(next);
    expect(await screen.findByRole("textbox", { name: "Question in A" })).toBeInTheDocument();
    expect(document.activeElement).toBe(next);

    // The visible page indicator is a polite status region announcing
    // the new page.
    expect(screen.getByRole("status")).toHaveTextContent(/Page 2 of 3/);

    // Direct jump: focus moves to the new section heading so
    // screen-reader users land at the start of the content.
    await userEvent.click(screen.getByRole("button", { name: "Section B" }));
    expect(await screen.findByRole("textbox", { name: "Question in B" })).toBeInTheDocument();
    const heading = screen.getByRole("heading", { name: "Section B" });
    expect(document.activeElement).toBe(heading);
    expect(heading).toHaveAttribute("tabindex", "-1");

    // aria-current tracks the new page.
    expect(screen.getByRole("button", { name: "Section B" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("does not steal focus on step navigation after re-selecting the current page", async () => {
    stubFetch({ quiz: PAGINATED_QUIZ, attempt: attemptDoc() });
    renderPage();
    expect(await screen.findByRole("textbox", { name: "Define osmosis" })).toBeInTheDocument();

    // Clicking the already-current page chip focuses its heading
    // immediately (no section change occurs).
    await userEvent.click(screen.getByRole("button", { name: "Start" }));
    const startHeading = screen.getByRole("heading", { name: "Ungrouped questions" });
    expect(document.activeElement).toBe(startHeading);

    // A following step navigation must NOT move focus to the heading:
    // focus stays on the step control for repeated navigation.
    const next = screen.getByRole("button", { name: "Next →" });
    await userEvent.click(next);
    expect(await screen.findByRole("textbox", { name: "Question in A" })).toBeInTheDocument();
    expect(document.activeElement).toBe(next);
  });

  it("autosaves answers typed on later quiz pages", async () => {
    const calls = stubFetch({ quiz: PAGINATED_QUIZ, attempt: attemptDoc() });
    renderPage();

    await userEvent.click(await screen.findByRole("button", { name: "Section B" }));
    const box = await screen.findByRole("textbox", { name: "Question in B" });
    await userEvent.type(box, "answer");

    await waitFor(
      () => {
        expect(
          calls.some(
            (c) =>
              c.method === "PUT" &&
              c.url.includes("/responses/25/") &&
              (c.body as { payload?: { text?: string } } | undefined)?.payload?.text ===
                "answer",
          ),
        ).toBe(true);
      },
      { timeout: 4000 },
    );
  });

  it("keeps the whole outline on one page when pagination is off", async () => {
    stubFetch({ attempt: attemptDoc() });
    renderPage();

    expect(await screen.findByRole("textbox", { name: "Define osmosis" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Explain diffusion" })).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Quiz pages" })).not.toBeInTheDocument();
  });

  it("discloses the time limit and accommodation path before starting", async () => {
    stubFetch({ quiz: { ...QUIZ, time_limit_minutes: 30 }, attempt: null });
    renderPage();

    // Plain visible text in the main reading flow — not behind a
    // tooltip, icon, or color-only treatment (A11Y-27).
    const limit = await screen.findByText(/Time limit: 30 minutes once you start/);
    expect(limit).toHaveTextContent(/submits itself when time runs out/);
    const accommodation = screen.getByText(/contact your instructor before you start/);
    expect(accommodation).toHaveTextContent(/disability accommodation or need extra time/);
    const start = screen.getByRole("button", { name: "Start quiz" });

    // Both disclosures precede the committing Start button in DOM order,
    // so a screen-reader user encounters them before the control.
    for (const disclosure of [limit, accommodation]) {
      expect(
        disclosure.compareDocumentPosition(start) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
    }
  });

  it("does not show timed-quiz accommodation copy for an untimed quiz", async () => {
    stubFetch({ quiz: QUIZ, attempt: null });
    renderPage();

    expect(await screen.findByRole("button", { name: "Start quiz" })).toBeInTheDocument();
    expect(screen.queryByText(/Time limit:/)).not.toBeInTheDocument();
    expect(
      screen.queryByText(/contact your instructor before you start/),
    ).not.toBeInTheDocument();
  });

  it("shows granted extra time on the start screen before the attempt begins", async () => {
    stubFetch({
      quiz: { ...QUIZ, time_limit_minutes: 30, extra_time_minutes: 15 },
      attempt: null,
    });
    renderPage();

    const grant = await screen.findByText(/granted you 15 minutes of extra time/);
    expect(grant).toHaveTextContent(/time limit is up to 45 minutes/);
    const start = screen.getByRole("button", { name: "Start quiz" });
    expect(
      grant.compareDocumentPosition(start) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("does not show a grant line when no extra time has been granted", async () => {
    stubFetch({ quiz: { ...QUIZ, time_limit_minutes: 30 }, attempt: null });
    renderPage();

    expect(await screen.findByText(/Time limit: 30 minutes/)).toBeInTheDocument();
    expect(screen.queryByText(/extra time — your time limit/)).not.toBeInTheDocument();
  });

  it("shows a countdown while a timed attempt is in progress", async () => {
    stubFetch({
      quiz: { ...QUIZ, time_limit_minutes: 30 },
      attempt: attemptDoc({
        auto_submit_at: new Date(Date.now() + 90_000).toISOString(),
      }),
    });
    renderPage();

    const timer = await screen.findByRole("timer");
    expect(timer).toHaveTextContent(/Time remaining: \d+:\d\d/);
    expect(timer).toHaveTextContent(/submits automatically/);
  });

  it("auto-submits when the reported deadline has passed", async () => {
    const calls = stubFetch({
      quiz: { ...QUIZ, time_limit_minutes: 1 },
      attempt: attemptDoc({
        auto_submit_at: new Date(Date.now() - 1000).toISOString(),
      }),
    });
    renderPage();

    await waitFor(() => {
      expect(
        calls.some((c) => c.method === "POST" && c.url.endsWith("/attempt/submit/")),
      ).toBe(true);
    });
    expect(await screen.findByText(/Submitted/)).toBeInTheDocument();
  });

  it("does not let an unresolved conflict block deadline auto-submit", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const deadline = new Date(Date.now() + 2_000).toISOString();
      const calls = stubFetch({
        quiz: { ...QUIZ, time_limit_minutes: 1 },
        attempt: attemptDoc({
          auto_submit_at: deadline,
        }),
        conflictAttempt: attemptDoc({
          auto_submit_at: deadline,
          responses: {
            "11": {
              question_id: 11,
              revision: 3,
              payload: { text: "answer from another tab" },
              has_file: false,
              file_filename: null,
            },
          },
        }),
        putStatusByQuestion: { 11: [409] },
      });
      renderPage();

      const answer = await screen.findByRole("textbox", { name: "Define osmosis" });
      fireEvent.change(answer, { target: { value: "local answer" } });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(900);
      });
      expect(screen.getByText("answer from another tab")).toBeInTheDocument();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(1_200);
      });
      await waitFor(() => {
        expect(
          calls.some((c) => c.method === "POST" && c.url.endsWith("/attempt/submit/")),
        ).toBe(true);
      });
    } finally {
      vi.useRealTimers();
    }
  }, 10_000);

  it("announces automatic submission and moves focus to the status", async () => {
    stubFetch({
      quiz: { ...QUIZ, time_limit_minutes: 1 },
      attempt: attemptDoc({
        auto_submit_at: new Date(Date.now() - 1000).toISOString(),
      }),
    });
    renderPage();

    const notice = await screen.findByText(
      /Time expired — the quiz was submitted automatically/,
    );
    // The announcement must be inside the polite live region, not merely present.
    expect(notice.closest('[aria-live="polite"]')).not.toBeNull();
    await waitFor(() => {
      expect(document.activeElement).toHaveTextContent(/Submitted/);
    });
  });

  it("politely announces the one-minute milestone once", async () => {
    stubFetch({
      quiz: { ...QUIZ, time_limit_minutes: 30 },
      attempt: attemptDoc({
        auto_submit_at: new Date(Date.now() + 61_500).toISOString(),
      }),
    });
    renderPage();
    await screen.findByRole("timer");

    const region = document.querySelector('[aria-live="polite"]')!;
    expect(region).not.toBeNull();
    let emissions = 0;
    const observer = new MutationObserver((mutations) => {
      for (const m of mutations) {
        for (const node of Array.from(m.addedNodes)) {
          if (
            node.textContent?.includes(
              "1 minute remaining — the quiz submits automatically",
            )
          )
            emissions += 1;
        }
      }
    });
    observer.observe(region, { childList: true, subtree: true });
    try {
      await screen.findByText(
        /1 minute remaining — the quiz submits automatically/,
        undefined,
        { timeout: 5000 },
      );
      // Let several more countdown ticks elapse: the milestone must not repeat.
      await new Promise((resolve) => setTimeout(resolve, 3000));
      expect(emissions).toBe(1);
    } finally {
      observer.disconnect();
    }
  }, 10_000);

  it("does not announce milestones already passed when the timer appears", async () => {
    stubFetch({
      quiz: { ...QUIZ, time_limit_minutes: 30 },
      attempt: attemptDoc({
        auto_submit_at: new Date(Date.now() + 45_000).toISOString(),
      }),
    });
    renderPage();
    await screen.findByRole("timer");
    // Let several countdown ticks elapse.
    await new Promise((resolve) => setTimeout(resolve, 2500));

    expect(
      screen.queryByText(/remaining — the quiz submits automatically/),
    ).not.toBeInTheDocument();
  }, 10_000);

  it("announces staff-granted extra time when the resync extends the deadline", async () => {
    // Fake timers must be installed before render so the countdown
    // interval is fake-controlled; shouldAdvanceTime keeps testing-
    // library's waitFor working in real time.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const attempt = attemptDoc({
        auto_submit_at: new Date(Date.now() + 20 * 60_000).toISOString(),
      }) as Record<string, unknown>;
      stubFetch({ quiz: { ...QUIZ, time_limit_minutes: 30 }, attempt });
      renderPage();
      await screen.findByRole("timer");

      attempt.auto_submit_at = new Date(Date.now() + 35 * 60_000).toISOString();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });

      const notice = await screen.findByText(/Additional time has been granted/);
      expect(notice.closest('[aria-live="polite"]')).not.toBeNull();
    } finally {
      vi.useRealTimers();
    }
  }, 10_000);
  it("picks up a submission that appears after the page loads closed", async () => {
    // Regression: a learner whose attempt is created/submitted outside this
    // page session (another tab or device) must not be stranded behind the
    // closed-deadline start message — the page re-fetches while no attempt
    // is loaded, so the submitted view replaces the message on its own.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let attempt: unknown = null;
      const fetchMock = vi.fn().mockImplementation((fullUrl: string, init?: RequestInit) => {
        const method = init?.method ?? "GET";
        const url = fullUrl.split("?")[0];
        if (url === "/api/v1/auth/csrf/") {
          return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
        }
        if (url === "/api/v1/learner/courses/1/quizzes/5/" && method === "GET") {
          return Promise.resolve(jsonResponse({
            ...QUIZ,
            due_at: "2020-01-01T00:00:00Z",
            late_acceptance_deadline: "2020-01-01T00:00:00Z",
          }));
        }
        if (url === "/api/v1/learner/courses/1/quizzes/5/attempt/" && method === "GET") {
          return Promise.resolve(jsonResponse({ attempt }));
        }
        return Promise.resolve(jsonResponse({ detail: "nf" }, 404));
      });
      vi.stubGlobal("fetch", fetchMock);
      renderPage();

      expect(
        await screen.findByText(/can no longer be started/),
      ).toBeInTheDocument();

      // The student submits in another tab/device; this tab has not reloaded.
      attempt = attemptDoc({
        state: "submitted",
        submitted_at: "2020-01-01T00:00:00Z",
        writable: false,
        responses: {
          "11": {
            question_id: 11,
            revision: 0,
            payload: { text: "water" },
            has_file: false,
            file_filename: null,
          },
        },
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });

      expect(await screen.findByText(/Submitted/)).toBeInTheDocument();
      expect(screen.queryByText(/can no longer be started/)).not.toBeInTheDocument();
      // Draft initialization from the discovered attempt's saved responses.
      expect(screen.getByText("water")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  }, 10_000);

  function closedQuizFetch(getAttempt: () => unknown, quizOverrides: Record<string, unknown> = {}) {
    const attemptGets: number[] = [];
    const fetchMock = vi.fn().mockImplementation((fullUrl: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      const url = fullUrl.split("?")[0];
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
      }
      if (url === "/api/v1/learner/courses/1/quizzes/5/" && method === "GET") {
        return Promise.resolve(jsonResponse({
          ...QUIZ,
          due_at: "2020-01-01T00:00:00Z",
          late_acceptance_deadline: "2020-01-01T00:00:00Z",
          ...quizOverrides,
        }));
      }
      if (url === "/api/v1/learner/courses/1/quizzes/5/attempt/" && method === "GET") {
        attemptGets.push(Date.now());
        return Promise.resolve(jsonResponse({ attempt: getAttempt() }));
      }
      if (url === "/api/v1/learner/courses/1/quizzes/5/attempt/" && method === "POST") {
        return Promise.resolve(jsonResponse({ attempt: attemptDoc() }));
      }
      return Promise.resolve(jsonResponse({ detail: "nf" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);
    return attemptGets;
  }

  it("backs off polling in the closed state but never stops permanently", async () => {
    // Staff can extend a deadline or grant a per-learner extension after
    // this page loaded, reopening the quiz server-side while the client's
    // copy of the quiz detail still says closed — so polling must never
    // latch permanently, only back off.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const attemptGets = closedQuizFetch(() => null);
      renderPage();
      expect(await screen.findByText(/can no longer be started/)).toBeInTheDocument();
      expect(attemptGets.length).toBe(1);

      // First poll after 30 s (t=30).
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });
      expect(attemptGets.length).toBe(2);

      // Backoff doubled to 60 s: no poll within the next 31 s (t=62).
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });
      expect(attemptGets.length).toBe(2);

      // The backed-off poll fires at t=90.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });
      expect(attemptGets.length).toBe(3);

      // Never a permanent latch: polling continues (with growing
      // backoff) no matter how many terminal nulls come back.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(600_000);
      });
      expect(attemptGets.length).toBeGreaterThan(3);
    } finally {
      vi.useRealTimers();
    }
  }, 10_000);

  it("wakes at the open instant so an attempt starting right then is discovered promptly", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let attempt: unknown = null;
      const attemptGets: number[] = [];
      const fetchMock = vi.fn().mockImplementation((fullUrl: string, init?: RequestInit) => {
        const method = init?.method ?? "GET";
        const url = fullUrl.split("?")[0];
        if (url === "/api/v1/auth/csrf/") {
          return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
        }
        if (url === "/api/v1/learner/courses/1/quizzes/5/" && method === "GET") {
          return Promise.resolve(jsonResponse({
            ...QUIZ,
            opens_at: new Date(Date.now() + 65_000).toISOString(),
          }));
        }
        if (url === "/api/v1/learner/courses/1/quizzes/5/attempt/" && method === "GET") {
          attemptGets.push(Date.now());
          return Promise.resolve(jsonResponse({ attempt }));
        }
        return Promise.resolve(jsonResponse({ detail: "nf" }, 404));
      });
      vi.stubGlobal("fetch", fetchMock);
      renderPage();
      expect(await screen.findByText(/^This quiz opens /)).toBeInTheDocument();
      expect(attemptGets.length).toBe(1);

      // First poll at t=30 while still upcoming (null); backoff would
      // push the next poll to t=90 — 25 s past the open instant.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });
      expect(attemptGets.length).toBe(2);

      // The student starts in another tab the moment the quiz opens.
      attempt = attemptDoc();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });
      expect(attemptGets.length).toBe(2);

      // The scheduler wakes at the open instant instead: the poll lands
      // at ~t=66 and discovers the attempt right away.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(10_000);
      });
      expect(await screen.findByText(/In progress/)).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  }, 10_000);

  it("refetches immediately on window focus even deep in the backoff", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const attemptGets = closedQuizFetch(() => null);
      renderPage();
      expect(await screen.findByText(/can no longer be started/)).toBeInTheDocument();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });
      expect(attemptGets.length).toBe(2);
      // Backoff doubled to 60 s — the next scheduled poll is far out.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });
      expect(attemptGets.length).toBe(2);
      // A user-driven focus refetch fires immediately anyway.
      await act(async () => {
        window.dispatchEvent(new Event("focus"));
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(attemptGets.length).toBe(3);
    } finally {
      vi.useRealTimers();
    }
  }, 10_000);

  it("announces and focuses the status when a submitted attempt is discovered", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let attempt: unknown = null;
      closedQuizFetch(() => attempt);
      renderPage();
      expect(await screen.findByText(/can no longer be started/)).toBeInTheDocument();

      attempt = attemptDoc({
        state: "submitted",
        submitted_at: "2020-01-01T00:00:00Z",
        writable: false,
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });

      const status = await screen.findByText(/^Submitted/);
      expect(document.activeElement).toBe(status);
      const notice = screen.getByText("The quiz was submitted and answers are now locked.");
      expect(notice.closest('[aria-live="polite"]')).not.toBeNull();
    } finally {
      vi.useRealTimers();
    }
  }, 10_000);

  it("moves focus into the content when an in-progress attempt is discovered", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let attempt: unknown = null;
      closedQuizFetch(() => attempt);
      renderPage();
      expect(await screen.findByText(/can no longer be started/)).toBeInTheDocument();

      attempt = attemptDoc({ state: "in_progress", writable: false });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });

      const status = await screen.findByText(/In progress/);
      expect(document.activeElement).toBe(status);
      // The attempt is past its deadline and locked — the announcement
      // must mirror the visible status line, not falsely claim autosave.
      const notice = screen.getByText(
        "Your quiz attempt is open — the deadline has passed; answers are locked.",
      );
      expect(notice.closest('[aria-live="polite"]')).not.toBeNull();
      expect(
        screen.queryByText("Your quiz attempt is open — answers save automatically."),
      ).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  }, 10_000);

  it("announces autosave when a writable in-progress attempt is discovered", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let attempt: unknown = null;
      // Open quiz (deadline in the future): a discovered attempt is
      // genuinely writable, so the autosave announcement is true.
      closedQuizFetch(() => attempt, {
        due_at: "2099-01-01T00:00:00Z",
        late_acceptance_deadline: null,
      });
      renderPage();
      expect(await screen.findByRole("button", { name: "Start quiz" })).toBeInTheDocument();

      attempt = attemptDoc({ state: "in_progress", writable: true });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });

      expect(await screen.findByText(/In progress/)).toBeInTheDocument();
      const notice = screen.getByText(
        "Your quiz attempt is open — answers save automatically.",
      );
      expect(notice.closest('[aria-live="polite"]')).not.toBeNull();
    } finally {
      vi.useRealTimers();
    }
  }, 10_000);

  it("uses observer-neutral wording when an attempt is discovered in observer mode", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let attempt: unknown = null;
      closedQuizFetch(() => attempt);
      render(
        <MemoryRouter initialEntries={["/observer/courses/1/students/3/quizzes/5"]}>
          <ObserverContext.Provider
            value={{
              courseId: "1",
              enrollmentId: 3,
              studentName: "Alex Doe",
              targets: [],
              readOnly: true,
            }}
          >
            <Routes>
              <Route
                path="/observer/courses/:courseId/students/:enrollmentId/quizzes/:quizId"
                element={<LearnerQuizPage />}
              />
            </Routes>
          </ObserverContext.Provider>
        </MemoryRouter>,
      );
      expect(await screen.findByText(/has not started the quiz/)).toBeInTheDocument();

      attempt = attemptDoc({
        state: "in_progress",
        writable: false,
        student_writable: false,
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });

      expect(await screen.findByText(/In progress/)).toBeInTheDocument();
      // The observer is not the student — no "Your quiz attempt" copy.
      const notice = screen.getByText(
        "The quiz attempt is open — the deadline has passed; answers are locked.",
      );
      expect(notice.closest('[aria-live="polite"]')).not.toBeNull();
      expect(screen.queryByText(/Your quiz attempt is open/)).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  }, 10_000);

  it("does not move focus on discovery when focus is outside the replaced panel", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let attempt: unknown = null;
      closedQuizFetch(() => attempt);
      renderPage();
      expect(await screen.findByText(/can no longer be started/)).toBeInTheDocument();

      // The user is interacting with something that survives the
      // transition — the help link next to the page title.
      const helpLink = screen.getByRole("link", { name: /^Help:/ });
      helpLink.focus();
      expect(document.activeElement).toBe(helpLink);

      attempt = attemptDoc({
        state: "submitted",
        submitted_at: "2020-01-01T00:00:00Z",
        writable: false,
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });

      expect(await screen.findByText(/^Submitted/)).toBeInTheDocument();
      // Focus is not yanked away — the live region carries the change.
      expect(document.activeElement).toBe(helpLink);
      expect(
        screen.getByText("The quiz was submitted and answers are now locked."),
      ).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  }, 10_000);

  it("discards a poll response that resolves after a manual start began", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let resolveSlow: ((r: Response) => void) | null = null;
      let attemptGets = 0;
      const fetchMock = vi.fn().mockImplementation((fullUrl: string, init?: RequestInit) => {
        const method = init?.method ?? "GET";
        const url = fullUrl.split("?")[0];
        if (url === "/api/v1/auth/csrf/") {
          return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
        }
        if (url === "/api/v1/learner/courses/1/quizzes/5/" && method === "GET") {
          return Promise.resolve(jsonResponse(QUIZ));
        }
        if (url === "/api/v1/learner/courses/1/quizzes/5/attempt/" && method === "GET") {
          attemptGets += 1;
          if (attemptGets === 2) {
            return new Promise((resolve) => {
              resolveSlow = resolve;
            });
          }
          return Promise.resolve(jsonResponse({ attempt: null }));
        }
        if (url === "/api/v1/learner/courses/1/quizzes/5/attempt/" && method === "POST") {
          return Promise.resolve(jsonResponse({ attempt: attemptDoc() }));
        }
        return Promise.resolve(jsonResponse({ detail: "nf" }, 404));
      });
      vi.stubGlobal("fetch", fetchMock);
      renderPage();
      const startButton = await screen.findByRole("button", { name: "Start quiz" });

      // The first poll is in flight (slow) when the learner starts.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });
      expect(attemptGets).toBe(2);
      await act(async () => {
        fireEvent.click(startButton);
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(await screen.findByText(/In progress/)).toBeInTheDocument();

      // The stale poll finally resolves with a conflicting attempt
      // carrying a saved answer — it must be discarded entirely.
      await act(async () => {
        resolveSlow?.(jsonResponse({
          attempt: attemptDoc({
            id: 999,
            responses: {
              "11": {
                question_id: 11,
                revision: 0,
                payload: { text: "stale-poll-answer" },
                has_file: false,
                file_filename: null,
              },
            },
          }),
        }));
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(screen.queryByDisplayValue("stale-poll-answer")).not.toBeInTheDocument();
      // And no discovery announcement/focus pass fired for it.
      expect(screen.queryByText(/quiz attempt is open/)).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  }, 10_000);

  it("ignores out-of-order overlapping resync responses", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      // First resync response is slow; a later one resolves first with
      // null. The stale slow response must not apply afterwards.
      let resolveSlow: ((r: Response) => void) | null = null;
      let attemptGets = 0;
      const fetchMock = vi.fn().mockImplementation((fullUrl: string, init?: RequestInit) => {
        const method = init?.method ?? "GET";
        const url = fullUrl.split("?")[0];
        if (url === "/api/v1/auth/csrf/") {
          return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
        }
        if (url === "/api/v1/learner/courses/1/quizzes/5/" && method === "GET") {
          return Promise.resolve(jsonResponse(QUIZ));
        }
        if (url === "/api/v1/learner/courses/1/quizzes/5/attempt/" && method === "GET") {
          attemptGets += 1;
          if (attemptGets === 2) {
            // The first resync: slow — resolves only when the test says so.
            return new Promise((resolve) => {
              resolveSlow = resolve;
            });
          }
          return Promise.resolve(jsonResponse({ attempt: null }));
        }
        return Promise.resolve(jsonResponse({ detail: "nf" }, 404));
      });
      vi.stubGlobal("fetch", fetchMock);
      renderPage();
      expect(await screen.findByRole("button", { name: "Start quiz" })).toBeInTheDocument();

      // Tick 1 issues the slow resync; tick 2 issues a fast one that wins.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });
      expect(attemptGets).toBe(2);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(31_000);
      });
      expect(attemptGets).toBe(3);

      // The slow older response finally resolves with an attempt — it must
      // be discarded because a newer request was already issued.
      await act(async () => {
        resolveSlow?.(jsonResponse({ attempt: attemptDoc() }));
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(screen.queryByText(/In progress/)).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Start quiz" })).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  }, 10_000);

  it("mirrors the backing student's in-progress status in observer mode", async () => {
    stubFetch({
      attempt: attemptDoc({
        writable: false,
        student_writable: true,
        auto_submit_at: "2099-01-01T00:05:00Z",
      }),
    });
    render(
      <MemoryRouter initialEntries={["/observer/courses/1/students/3/quizzes/5"]}>
        <ObserverContext.Provider
          value={{
            courseId: "1",
            enrollmentId: 3,
            studentName: "Alex Doe",
            targets: [],
            readOnly: true,
          }}
        >
          <Routes>
            <Route
              path="/observer/courses/:courseId/students/:enrollmentId/quizzes/:quizId"
              element={<LearnerQuizPage />}
            />
          </Routes>
        </ObserverContext.Provider>
      </MemoryRouter>,
    );

    // The backing student's attempt is still writable, so the observer sees
    // the student's true in-progress status — not a false deadline expiry.
    expect(
      await screen.findByText(/In progress — answers save automatically/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/deadline has passed/)).not.toBeInTheDocument();
  });

  it("shows the deadline message in observer mode when the student is locked", async () => {
    stubFetch({
      attempt: attemptDoc({
        writable: false,
        student_writable: false,
        auto_submit_at: "2020-01-01T00:05:00Z",
      }),
    });
    render(
      <MemoryRouter initialEntries={["/observer/courses/1/students/3/quizzes/5"]}>
        <ObserverContext.Provider
          value={{
            courseId: "1",
            enrollmentId: 3,
            studentName: "Alex Doe",
            targets: [],
            readOnly: true,
          }}
        >
          <Routes>
            <Route
              path="/observer/courses/:courseId/students/:enrollmentId/quizzes/:quizId"
              element={<LearnerQuizPage />}
            />
          </Routes>
        </ObserverContext.Provider>
      </MemoryRouter>,
    );

    expect(
      await screen.findByText(/the deadline has passed; answers are locked/),
    ).toBeInTheDocument();
  });

});
