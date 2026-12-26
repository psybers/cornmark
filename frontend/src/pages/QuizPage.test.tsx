import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { QuizPage } from "./QuizPage";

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

const QUIZ = {
  id: 7,
  assignment_id: 5,
  assignment_name: "Chapter 3 quiz",
  external_assignment_id: "ext-5",
  points_possible: "20.00",
  lms_linked: true,
  lms_open_at: null,
  lms_due_at: "2026-03-01T06:59:00Z",
  open_at: null,
  due_at: null,
  effective_open_at: null,
  effective_due_at: "2026-03-01T06:59:00Z",
  description: "Answer all questions.",
  time_limit_minutes: null,
  paginate_by_group: false,
  shuffle_questions: false,
  regrade_request_window_days: null,
  regrade_request_window_unlimited: false,
  allow_late_submissions: false,
  late_cutoff_at: null,
  late_penalty: { preset: "none" },
  late_acceptance_deadline: null,
  state: "draft",
  revision: 2,
  export: { released: false, results_revision: 0, destination: null },
  can_delete: true,
};

function stubFetch(quiz = QUIZ) {
  const requests: { url: string; method: string; body: unknown }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const parsed =
      init?.body && typeof init.body === "string" ? JSON.parse(init.body) : undefined;
    requests.push({ url, method, body: parsed });
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/courses/1/" && method === "GET") {
      return Promise.resolve(jsonResponse(COURSE));
    }
    if (url === "/api/v1/courses/1/quizzes/7/" && method === "GET") {
      return Promise.resolve(jsonResponse(quiz));
    }
    if (url === "/api/v1/courses/1/quizzes/7/" && method === "PATCH") {
      return Promise.resolve(jsonResponse({ ...quiz, revision: 3, description: "New desc" }));
    }
    if (url === "/api/v1/courses/1/quizzes/7/publish/" && method === "POST") {
      return Promise.resolve(jsonResponse({ ...quiz, state: "published", revision: 3 }));
    }
    if (url === "/api/v1/courses/1/quizzes/7/unpublish/" && method === "POST") {
      return Promise.resolve(jsonResponse({ ...quiz, state: "draft", revision: 4 }));
    }
    if (url === "/api/v1/courses/1/quizzes/7/questions/" && method === "GET") {
      return Promise.resolve(jsonResponse({ questions: [], revision: 2 }));
    }
    if (url === "/api/v1/courses/1/quizzes/7/exports/" && method === "GET") {
      return Promise.resolve(jsonResponse([]));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/courses/1/quizzes/7"]}>
      <Routes>
        <Route path="/courses/:courseId/quizzes/:quizId" element={<QuizPage />} />
        <Route path="/courses/:courseId/quizzes" element={<div>Quizzes list</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("QuizPage", () => {
  it("renders the quiz document and settings form", async () => {
    stubFetch();
    renderPage();
    expect(
      await screen.findByRole("heading", { name: "Settings", level: 1 }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: creating and configuring quizzes/ }),
    ).toHaveAttribute("href", "/help/quizzes-staff#creating-and-settings");
    expect(screen.getByText("20.00 pts")).toBeInTheDocument();
    const openInput = screen.getByLabelText(/Opens at/);
    const dueInput = screen.getByLabelText(/Due at/);
    const maxInput = screen.getByLabelText("LMS max points");
    expect(openInput.compareDocumentPosition(dueInput)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(dueInput.compareDocumentPosition(maxInput)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    const description = screen.getByRole("textbox", {
      name: "Description (Markdown, shown to students)",
    });
    expect(description).toHaveAttribute(
      "aria-describedby",
      "quiz-settings-description-markdown-hint",
    );
    expect(screen.getByRole("button", { name: "Bold" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save settings" })).toBeInTheDocument();
  });

  it("saves settings with the current revision", async () => {
    const requests = stubFetch();
    renderPage();
    const desc = await screen.findByRole("textbox", {
      name: "Description (Markdown, shown to students)",
    });
    fireEvent.change(desc, { target: { value: "New desc" } });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => {
      const patch = requests.find(
        (r) => r.url === "/api/v1/courses/1/quizzes/7/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({
        description: "New desc",
        expected_revision: 2,
      });
    });
    expect(await screen.findByText("Settings saved.")).toBeInTheDocument();
    // Toolbar edits are programmatic (no DOM change event) but must still
    // clear stale success feedback through the shared fingerprint hook.
    fireEvent.click(screen.getByRole("button", { name: "Bold" }));
    expect(screen.queryByText("Settings saved.")).not.toBeInTheDocument();
  });

  it("publishes a draft quiz from settings with confirmation and CAS revision", async () => {
    const requests = stubFetch();
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Publish quiz" }));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm publish" }));
    await waitFor(() => {
      const publish = requests.find(
        (r) => r.url.endsWith("/publish/") && r.method === "POST",
      );
      expect(publish?.body).toEqual({ expected_revision: 2 });
    });
    expect(await screen.findByRole("button", { name: "Unpublish" })).toBeInTheDocument();
  });

  it("unpublishes a published quiz from settings with confirmation and CAS revision", async () => {
    const requests = stubFetch({ ...QUIZ, state: "published", revision: 3 });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Unpublish" }));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm unpublish" }));
    await waitFor(() => {
      const unpublish = requests.find(
        (r) => r.url.endsWith("/unpublish/") && r.method === "POST",
      );
      expect(unpublish?.body).toEqual({ expected_revision: 3 });
    });
    expect(await screen.findByRole("button", { name: "Publish quiz" })).toBeInTheDocument();
  });

  it("edits max points for an unlinked quiz", async () => {
    const requests = stubFetch({ ...QUIZ, lms_linked: false });
    renderPage();

    const input = await screen.findByLabelText("Max points");
    expect(input).not.toHaveAttribute("readonly");
    fireEvent.change(input, { target: { value: "24.50" } });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));

    await waitFor(() => {
      const patch = requests.find(
        (r) => r.url === "/api/v1/courses/1/quizzes/7/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({ points_possible: "24.50" });
    });
  });

  it("keeps max points read-only for a linked quiz", async () => {
    const requests = stubFetch();
    renderPage();

    const input = await screen.findByLabelText("LMS max points");
    expect(input).toHaveAttribute("readonly");
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));

    await waitFor(() => {
      const patch = requests.find(
        (r) => r.url === "/api/v1/courses/1/quizzes/7/" && r.method === "PATCH",
      );
      expect(patch?.body as Record<string, unknown>).not.toHaveProperty("points_possible");
    });
  });

  it("saves and clears the optional time limit", async () => {
    const requests = stubFetch();
    renderPage();
    const input = await screen.findByLabelText(/Time limit in minutes/);
    fireEvent.change(input, { target: { value: "45" } });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => {
      const patch = requests.find(
        (r) => r.url === "/api/v1/courses/1/quizzes/7/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({ time_limit_minutes: 45 });
    });
    // Clearing the field sends null (no time limit).
    fireEvent.change(input, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => {
      const patches = requests.filter(
        (r) => r.url === "/api/v1/courses/1/quizzes/7/" && r.method === "PATCH",
      );
      expect(patches.at(-1)?.body).toMatchObject({ time_limit_minutes: null });
    });
  });

  it("saves the paginate-by-group toggle", async () => {
    const requests = stubFetch();
    renderPage();
    const toggle = await screen.findByRole("checkbox", {
      name: /Paginate by outline group/,
    });
    expect(toggle).not.toBeChecked();
    fireEvent.click(toggle);
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => {
      const patch = requests.find(
        (r) => r.url === "/api/v1/courses/1/quizzes/7/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({ paginate_by_group: true });
    });
  });

  it("saves the shuffle-questions toggle", async () => {
    const requests = stubFetch();
    renderPage();
    const toggle = await screen.findByRole("checkbox", {
      name: /Shuffle top-level questions/,
    });
    expect(toggle).not.toBeChecked();
    fireEvent.click(toggle);
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => {
      const patch = requests.find(
        (r) => r.url === "/api/v1/courses/1/quizzes/7/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({ shuffle_questions: true });
    });
  });
});
