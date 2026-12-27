import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { QuizzesPage } from "./QuizzesPage";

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

const QUIZ_LIST_ITEM = {
  id: 7,
  assignment_id: 5,
  assignment_name: "Chapter 3 quiz",
  points_possible: "20.00",
  open_at: null,
  due_at: null,
  effective_open_at: null,
  effective_due_at: "2026-03-01T06:59:00Z",
  state: "published",
  revision: 2,
  submitted_count: 3,
  enrolled_count: 10,
};

const ASSIGNMENTS = {
  results: [
    {
      id: "5",
      name: "Chapter 3 quiz",
      points_possible: "20.00",
      published: true,
      external_assignment_id: "ext-5",
      ingestion_mode: "lms_submissions",
      has_template: false,
      has_code_project: false,
      has_pdf_assignment: false,
      has_quiz: true,
      has_batches: false,
      has_confirmed_matches: false,
      has_grades: true,
      has_submissions: true,
      unlock_at: "2026-02-01T10:00:00Z",
      due_at: "2026-02-10T23:59:00Z",
    },
    {
      id: "6",
      name: "Problem set",
      points_possible: "20.00",
      published: true,
      external_assignment_id: "ext-6",
      ingestion_mode: "lms_submissions",
      has_template: false,
      has_code_project: false,
      has_pdf_assignment: false,
      has_quiz: false,
      has_batches: false,
      has_confirmed_matches: false,
      has_grades: false,
      unlock_at: "2026-02-01T10:00:00Z",
      due_at: "2026-02-10T23:59:00Z",
    },
    {
      id: "7",
      name: "Midterm Exam",
      points_possible: "50.00",
      published: true,
      external_assignment_id: "ext-7",
      ingestion_mode: "uploaded_scans",
      has_template: true,
      has_code_project: false,
      has_pdf_assignment: false,
      has_quiz: false,
      has_batches: false,
      has_confirmed_matches: false,
      has_grades: false,
      unlock_at: null,
      due_at: null,
    },
    {
      id: "8",
      name: "Scan intake shell",
      points_possible: "10.00",
      published: true,
      external_assignment_id: "ext-8",
      ingestion_mode: "uploaded_scans",
      has_template: false,
      has_code_project: false,
      has_pdf_assignment: false,
      has_quiz: false,
      has_batches: false,
      has_confirmed_matches: false,
      has_grades: false,
      unlock_at: null,
      due_at: null,
    },
    {
      id: "9",
      name: "Student upload shell",
      points_possible: "10.00",
      published: true,
      external_assignment_id: "ext-9",
      ingestion_mode: "student_uploads",
      has_template: false,
      has_code_project: false,
      has_pdf_assignment: false,
      has_quiz: false,
      has_batches: false,
      has_confirmed_matches: false,
      has_grades: false,
      unlock_at: null,
      due_at: null,
    },
  ],
  next: null,
};

const COURSES = {
  results: [{ ...COURSE, id: "1", name: "Bio 101", role: "instructor" }],
  next: null,
};

const OTHER_COURSE_QUIZZES = [
  {
    ...QUIZ_LIST_ITEM,
    id: 70,
    assignment_id: 20,
    assignment_name: "Instructor quiz",
  },
];

const OTHER_COURSE_ASSIGNMENTS = {
  results: [
    {
      ...ASSIGNMENTS.results[0],
      id: "20",
      name: "Instructor quiz",
    },
  ],
  next: null,
};

const SYNC_PROMPT = {
  id: 3,
  quiz_id: 7,
  assignment_id: 5,
  assignment_name: "Chapter 3 quiz",
  field: "due_at",
  provider_value: "2026-03-08T12:00:00Z",
  previous_provider_value: "2026-03-01T12:00:00Z",
  quiz_value: "2026-03-01T12:00:00Z",
  created_at: "2026-03-02T00:00:00Z",
};

function stubFetch(
  onPost?: (body: unknown) => Response,
  quizzes: unknown[] = [QUIZ_LIST_ITEM],
  prompts: unknown[] = [],
  course: unknown = COURSE,
  courseRows: unknown = COURSES,
  assignments: unknown = ASSIGNMENTS,
) {
  const requests: { url: string; method: string; body: unknown }[] = [];
  const resolvedPromptIds = new Set<number>();
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const parsed =
      init?.body && typeof init.body === "string" ? JSON.parse(init.body) : undefined;
    requests.push({ url, method, body: parsed });
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/courses/" && method === "GET") {
      return Promise.resolve(jsonResponse(courseRows));
    }
    if (url === "/api/v1/courses/2/quizzes/" && method === "GET") {
      return Promise.resolve(jsonResponse(OTHER_COURSE_QUIZZES));
    }
    if (url === "/api/v1/courses/2/assignments/" && method === "GET") {
      return Promise.resolve(jsonResponse(OTHER_COURSE_ASSIGNMENTS));
    }
    if (url === "/api/v1/courses/1/quizzes/duplicate/" && method === "POST") {
      return Promise.resolve(jsonResponse({ id: 11 }, 201));
    }
    if (url === "/api/v1/courses/1/" && method === "GET") {
      return Promise.resolve(jsonResponse(course));
    }
    if (url === "/api/v1/courses/1/assignments/local/" && method === "POST") {
      return Promise.resolve(jsonResponse({ id: "42", name: "New quiz" }, 201));
    }
    if (url === "/api/v1/courses/1/quizzes/" && method === "GET") {
      return Promise.resolve(jsonResponse(quizzes));
    }
    if (url === "/api/v1/courses/1/quizzes/" && method === "POST") {
      return Promise.resolve(
        onPost ? onPost(parsed) : jsonResponse({ id: 9 }, 201),
      );
    }
    if (url === "/api/v1/courses/1/quiz-sync-prompts/" && method === "GET") {
      const pending = (prompts as { id: number }[]).filter(
        (p) => !resolvedPromptIds.has(p.id),
      );
      return Promise.resolve(jsonResponse(pending));
    }
    if (url.endsWith("/resolve/") && method === "POST") {
      const id = Number(url.match(/quiz-sync-prompts\/(\d+)\/resolve/)?.[1]);
      resolvedPromptIds.add(id);
      return Promise.resolve(jsonResponse(SYNC_PROMPT));
    }
    if (url === "/api/v1/courses/1/assignments/" && method === "GET") {
      return Promise.resolve(jsonResponse(assignments));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderPage(path = "/courses/1/quizzes") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/courses/:courseId/quizzes" element={<QuizzesPage />} />
        <Route
          path="/courses/:courseId/quizzes/:quizId"
          element={<div>Quiz detail</div>}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("QuizzesPage", () => {
  it("lists quizzes with the Quizzes tab active", async () => {
    stubFetch();
    renderPage();
    expect(await screen.findByText("Chapter 3 quiz")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Quizzes", level: 1 })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Quiz" })).toHaveClass("whitespace-nowrap");
    expect(screen.getByRole("columnheader", { name: "Points" })).toHaveClass("whitespace-nowrap");
    expect(screen.getByText("Chapter 3 quiz").closest("td")).toHaveClass("whitespace-nowrap");
    expect(screen.getByText("20.00 pts")).toBeInTheDocument();
    expect(screen.getByText("20.00 pts").closest("td")).toHaveClass("whitespace-nowrap");
    expect(screen.getByRole("columnheader", { name: "Actions" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Outline (completed)" })).toHaveAttribute(
      "href",
      "/courses/1/quizzes/7/outline",
    );
    expect(screen.getByRole("link", { name: "Submissions (completed)" })).toHaveAttribute(
      "href",
      "/courses/1/quizzes/7/submissions",
    );
    expect(screen.getByRole("link", { name: "Grading (completed)" })).toHaveAttribute(
      "href",
      "/courses/1/quizzes/7/grading",
    );
    expect(screen.getByRole("link", { name: "Review (current step)" })).toHaveAttribute(
      "href",
      "/courses/1/quizzes/7/review",
    );
    expect(screen.getByText("3 / 10")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Chapter 3 quiz" });
    expect(link).toHaveAttribute("href", "/courses/1/quizzes/7");
  });

  it("locks downstream steps for a draft quiz with no submissions", async () => {
    const quietAssignments = {
      results: (ASSIGNMENTS.results as Record<string, unknown>[]).map((a) => ({
        ...a,
        has_grades: false,
        has_submissions: false,
      })),
    };
    stubFetch(
      undefined,
      [{ ...QUIZ_LIST_ITEM, state: "draft", submitted_count: 0 }],
      [],
      COURSE,
      COURSES,
      quietAssignments,
    );
    renderPage();
    expect(await screen.findByText("Chapter 3 quiz")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Outline (current step)" })).toBeInTheDocument();
    const row = screen.getByText("Chapter 3 quiz").closest("tr");
    expect(row).not.toBeNull();
    for (const step of ["Submissions", "Grading", "Review"]) {
      expect(screen.queryByRole("link", { name: step })).not.toBeInTheDocument();
      expect(within(row as HTMLElement).getByText(step)).toBeInTheDocument();
    }
    // The first locked step names the remedy as persistent visible text.
    expect(screen.getByText("Publish the quiz")).toBeInTheDocument();
  });

  it("shows the empty state when no quizzes exist", async () => {
    stubFetch(undefined, []);
    renderPage();
    expect(await screen.findByText("No quizzes yet")).toBeInTheDocument();
  });

  it("exposes the clipped quiz table as a named scroll region (A11Y-20)", async () => {
    stubFetch();
    renderPage();
    expect(await screen.findByText("Chapter 3 quiz")).toBeInTheDocument();
    const region = screen.getByRole("region", { name: "Quizzes table" });
    // The region wraps the table so keyboard users can scroll clipped columns;
    // table semantics inside are preserved.
    expect(region).toContainElement(
      screen.getByRole("columnheader", { name: "Actions" }),
    );
    // jsdom reports zero layout dimensions, so nothing overflows here and the
    // region correctly stays out of the tab order.
    expect(region).not.toHaveAttribute("tabindex");
  });

  it("creates a quiz from an available LMS assignment", async () => {
    const requests = stubFetch();
    renderPage("/courses/1/quizzes?new=1&assignment=6");
    expect(await screen.findByRole("dialog", { name: "New quiz" })).toHaveAttribute(
      "aria-modal",
      "true",
    );
    expect(
      await screen.findByLabelText("LMS assignment"),
    ).toBeInTheDocument();
    // Mapped assignments are disabled with a reason.
    expect(screen.getByRole("option", { name: /Chapter 3 quiz/ })).toBeDisabled();
    expect(screen.getByRole("option", { name: /Midterm Exam/ })).toBeDisabled();
    // Scan/upload ingestion modes block even with no visible content rows.
    expect(screen.getByRole("option", { name: /Scan intake shell/ })).toBeDisabled();
    expect(screen.getByRole("option", { name: /Student upload shell/ })).toBeDisabled();
    // A plain lms_submissions assignment stays enabled: LMS submission
    // rows no longer block quiz linking (ADR 0139).
    expect(screen.getByRole("option", { name: /Problem set/ })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Create quiz" }));
    await waitFor(() => {
      const post = requests.find(
        (r) => r.url === "/api/v1/courses/1/quizzes/" && r.method === "POST",
      );
      expect(post).toBeDefined();
      expect(post?.body).toMatchObject({ assignment_id: 6 });
    });
  });

  it("closes quiz creation with Escape and restores opener focus", async () => {
    stubFetch();
    renderPage();
    await screen.findByText("Chapter 3 quiz");
    const opener = screen.getByRole("button", { name: "New quiz" });
    opener.focus();
    fireEvent.click(opener);
    expect(screen.getByLabelText("LMS assignment")).toHaveFocus();

    fireEvent.keyDown(document.activeElement as Element, { key: "Escape" });
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "New quiz" })).not.toBeInTheDocument(),
    );
    expect(opener).toHaveFocus();
  });

  it("creates a quiz with a new CornMark assignment on a disconnected course", async () => {
    const requests = stubFetch(undefined, [QUIZ_LIST_ITEM], [], {
      ...COURSE,
      has_lms: false,
      lms_provider: null,
    });
    renderPage("/courses/1/quizzes?new=1");
    // Disconnected courses default to a new CornMark assignment.
    expect(await screen.findByLabelText("Assignment")).toBeInTheDocument();
    expect(screen.getByLabelText("Assignment name")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Assignment name"), {
      target: { value: "Week 5 quiz" },
    });
    fireEvent.change(screen.getByLabelText("Points possible"), {
      target: { value: "15" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create quiz" }));
    await waitFor(() => {
      const localPost = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/assignments/local/" &&
          r.method === "POST",
      );
      expect(localPost?.body).toEqual({
        name: "Week 5 quiz",
        points_possible: "15",
      });
      const post = requests.find(
        (r) => r.url === "/api/v1/courses/1/quizzes/" && r.method === "POST",
      );
      expect(post?.body).toMatchObject({ assignment_id: 42 });
    });
  });

  it("surfaces quiz sync prompts with accept/dismiss", async () => {
    const requests = stubFetch(undefined, [QUIZ_LIST_ITEM], [SYNC_PROMPT]);
    renderPage();
    expect(await screen.findByText("LMS changes to review")).toBeInTheDocument();
    expect(screen.getByText(/Due date changed in the LMS/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Use LMS due date" }));
    await waitFor(() => {
      const post = requests.find(
        (r) => r.url === "/api/v1/courses/1/quiz-sync-prompts/3/resolve/",
      );
      expect(post?.body).toEqual({ action: "accept" });
    });
    await waitFor(() => {
      expect(screen.queryByText("LMS changes to review")).not.toBeInTheDocument();
    });
    // Accepting a date prompt clears the quiz override server-side — the
    // list must reload so Open/Due columns show the inherited values.
    await waitFor(() => {
      const quizGets = requests.filter(
        (r) => r.url === "/api/v1/courses/1/quizzes/" && r.method === "GET",
      );
      expect(quizGets.length).toBeGreaterThanOrEqual(2);
    });
  });

  it("dismisses a sync prompt", async () => {
    const requests = stubFetch(undefined, [QUIZ_LIST_ITEM], [SYNC_PROMPT]);
    renderPage();
    expect(await screen.findByText("LMS changes to review")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Keep override" }));
    await waitFor(() => {
      const post = requests.find(
        (r) => r.url === "/api/v1/courses/1/quiz-sync-prompts/3/resolve/",
      );
      expect(post?.body).toEqual({ action: "dismiss" });
    });
    await waitFor(() => {
      expect(screen.queryByText("LMS changes to review")).not.toBeInTheDocument();
    });
  });
  it("renders Duplicate left of New quiz and duplicates within the course", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Chapter 3 quiz");
    const duplicate = screen.getByRole("button", { name: "Duplicate / import" });
    const create = screen.getByRole("button", { name: "New quiz" });
    expect(duplicate.compareDocumentPosition(create) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    fireEvent.click(duplicate);
    expect(screen.getByRole("dialog", { name: "Duplicate a quiz" })).toBeInTheDocument();
    const sourceSelect = (await screen.findByLabelText(/Quiz to copy/)) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceSelect.options).some((o) => o.value === "7")).toBe(true),
    );
    fireEvent.change(sourceSelect, { target: { value: "7" } });
    const targetSelect = screen.getByLabelText("LMS assignment") as HTMLSelectElement;
    fireEvent.change(targetSelect, { target: { value: "6" } });
    fireEvent.click(screen.getByRole("button", { name: "Duplicate quiz" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) => r.url === "/api/v1/courses/1/quizzes/duplicate/" && r.method === "POST",
        ),
      ).toBe(true),
    );
    const post = requests.find((r) => r.url.endsWith("/duplicate/"));
    expect(post?.body).toEqual({ source_quiz_id: 7, assignment_id: 6 });
    expect(await screen.findByText("Quiz detail")).toBeInTheDocument();
  });

  it("keeps quiz package import available to a TA with no instructor roles", async () => {
    stubFetch(undefined, [QUIZ_LIST_ITEM], [], { ...COURSE, role: "ta" }, {
      results: [{ ...COURSE, id: "1", role: "ta" }],
      next: null,
    });
    renderPage();
    await screen.findByText("Chapter 3 quiz");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));
    expect(screen.getByText("Import from a CornMark package file instead")).toBeInTheDocument();
  });

  it("lets a TA duplicate from another course they instruct", async () => {
    const requests = stubFetch(undefined, [QUIZ_LIST_ITEM], [], { ...COURSE, role: "ta" }, {
      results: [
        { ...COURSE, id: "1", name: "Bio 101", role: "ta" },
        { ...COURSE, id: "2", name: "Bio 102", role: "instructor" },
      ],
      next: null,
    });
    renderPage();
    await screen.findByText("Chapter 3 quiz");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));

    const sourceCourse = screen.getByLabelText("Source course") as HTMLSelectElement;
    expect(sourceCourse.value).toBe("2");
    expect(Array.from(sourceCourse.options).map((o) => o.value)).toEqual(["2"]);
    const targetCourse = screen.getByLabelText("Target course") as HTMLSelectElement;
    expect(targetCourse.value).toBe("1");

    const sourceSelect = (await screen.findByLabelText(/Quiz to copy/)) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceSelect.options).some((o) => o.value === "70")).toBe(true),
    );
    fireEvent.change(sourceSelect, { target: { value: "70" } });
    const targetSelect = screen.getByLabelText("LMS assignment") as HTMLSelectElement;
    fireEvent.change(targetSelect, { target: { value: "6" } });
    fireEvent.click(screen.getByRole("button", { name: "Duplicate quiz" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/quizzes/duplicate/" &&
            r.method === "POST" &&
            (r.body as { source_quiz_id?: number }).source_quiz_id === 70,
        ),
      ).toBe(true),
    );
  });


  it("duplicates a quiz into a new CornMark assignment on a disconnected course", async () => {
    const disconnectedCourse = { ...COURSE, has_lms: false, lms_provider: null };
    const requests = stubFetch(undefined, [QUIZ_LIST_ITEM], [], disconnectedCourse, {
      results: [disconnectedCourse],
      next: null,
    });
    renderPage();
    await screen.findByText("Chapter 3 quiz");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));

    const sourceSelect = (await screen.findByLabelText(/Quiz to copy/)) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceSelect.options).some((o) => o.value === "7")).toBe(true),
    );
    fireEvent.change(sourceSelect, { target: { value: "7" } });

    const targetSelect = screen.getByLabelText("Assignment") as HTMLSelectElement;
    expect(screen.queryByLabelText("LMS assignment")).not.toBeInTheDocument();
    await waitFor(() =>
      expect(Array.from(targetSelect.options).some((o) => o.value === "6")).toBe(true),
    );
    expect(
      Array.from(targetSelect.options).some((o) => o.textContent === "+ New CornMark assignment…"),
    ).toBe(true);
    expect(targetSelect.value).not.toBe("");
    fireEvent.change(screen.getByLabelText("Assignment name"), {
      target: { value: "Copied chapter quiz" },
    });
    fireEvent.change(screen.getByLabelText("Points possible"), {
      target: { value: "30" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Duplicate quiz" }));

    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/assignments/local/" &&
            r.method === "POST" &&
            (r.body as { name?: string }).name === "Copied chapter quiz" &&
            (r.body as { points_possible?: string }).points_possible === "30",
        ),
      ).toBe(true),
    );
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/quizzes/duplicate/" &&
            r.method === "POST" &&
            (r.body as { assignment_id?: number }).assignment_id === 42,
        ),
      ).toBe(true),
    );
    expect(await screen.findByText("Quiz detail")).toBeInTheDocument();
  });

  it("does not offer inline assignment creation to a TA target on a disconnected course", async () => {
    const disconnectedTaCourse = {
      ...COURSE,
      role: "ta",
      has_lms: false,
      lms_provider: null,
    };
    stubFetch(undefined, [QUIZ_LIST_ITEM], [], disconnectedTaCourse, {
      results: [
        disconnectedTaCourse,
        { ...COURSE, id: "2", name: "Bio 102", role: "instructor" },
      ],
      next: null,
    });
    renderPage();
    await screen.findByText("Chapter 3 quiz");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));

    const targetSelect = (await screen.findByLabelText("Assignment")) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(targetSelect.options).some((o) => o.value === "6")).toBe(true),
    );
    expect(
      Array.from(targetSelect.options).some((o) => o.textContent === "+ New CornMark assignment…"),
    ).toBe(false);
    expect(screen.queryByLabelText("Assignment name")).not.toBeInTheDocument();
  });

  it("offers inline assignment creation when duplicating into an LTI-linked course", async () => {
    const ltiCourse = { ...COURSE, has_lms: true, lms_provider: "lti" };
    stubFetch(undefined, [QUIZ_LIST_ITEM], [], ltiCourse, {
      results: [ltiCourse],
      next: null,
    });
    renderPage();
    await screen.findByText("Chapter 3 quiz");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));

    const targetSelect = (await screen.findByLabelText("LMS assignment")) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(targetSelect.options).some((o) => o.value === "6")).toBe(true),
    );
    expect(
      Array.from(targetSelect.options).some((o) => o.textContent === "+ New CornMark assignment…"),
    ).toBe(true);
  });
});
