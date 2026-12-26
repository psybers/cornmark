import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PdfAssignmentSubmissionPage } from "./PdfAssignmentSubmissionPage";
import { PdfAssignmentSubmissionsPage } from "./PdfAssignmentSubmissionsPage";

// react-pdf/pdf.js cannot run in jsdom; mock Document/Page with simple
// elements (same convention as PdfPane/LearnerExamPage tests).
vi.mock("react-pdf", () => ({
  pdfjs: { GlobalWorkerOptions: { workerSrc: "" } },
  Document: ({
    children,
    file,
  }: {
    children: ReactNode;
    file?: unknown;
  }) => (
    <div
      data-testid="pdf-document"
      data-file={typeof file === "string" ? file : undefined}
    >
      {children}
    </div>
  ),
  Page: ({ pageNumber }: { pageNumber: number }) => (
    <div data-testid="pdf-page" data-page={pageNumber} />
  ),
}));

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

const PDF = {
  id: 7,
  assignment_id: 5,
  assignment_name: "Lab report",
  external_assignment_id: "ext-5",
  points_possible: "25.00",
  lms_open_at: null,
  lms_due_at: null,
  open_at: null,
  due_at: null,
  effective_open_at: null,
  effective_due_at: null,
  group_submissions: true,
  group_max_size: 3,
  description: "",
  revision: 2,
  can_delete: false,
};

const GROUPS_DOC = {
  groups: [
    {
      id: 11,
      members: [
        { enrollment_id: 21, name: "Alex Doe" },
        { enrollment_id: 22, name: "Sam Roe" },
      ],
    },
  ],
  students: [
    { enrollment_id: 21, name: "Alex Doe", group_id: 11 },
    { enrollment_id: 22, name: "Sam Roe", group_id: 11 },
    { enrollment_id: 23, name: "Pat Lee", group_id: null },
  ],
};

const SUBMISSIONS = [
  {
    id: 31,
    display_name: "Alex Doe",
    state: "graded",
    subject: { kind: "individual", enrollment_id: 21 },
    attempt_count: 2,
    last_attempt_at: "2026-02-05T12:00:00Z",
  },
  {
    id: 32,
    display_name: "Group 11",
    state: "submitted",
    subject: { kind: "group", group_id: 11 },
    attempt_count: 1,
    last_attempt_at: null,
  },
];

const SUBMISSION_DOC = {
  id: 31,
  state: "graded",
  display_name: "Alex Doe",
  subject: { kind: "individual", enrollment_id: 21 },
  attempt_count: 2,
  versions: [
    {
      id: 41,
      attempt: 2,
      submitted_at: "2026-02-05T12:00:00Z",
      page_count: 4,
      files: [
        { id: 51, filename: "report.pdf", size_bytes: 204800, page_count: 4 },
      ],
      selections: [
        { question_id: 21, title: "Problem 1", points: "10.00", pages: [] },
        { question_id: 22, title: "Problem 2", points: "15.00", pages: [2] },
      ],
    },
    {
      id: 42,
      attempt: 1,
      submitted_at: "2026-02-01T12:00:00Z",
      page_count: 3,
      files: [
        { id: 52, filename: "draft.pdf", size_bytes: 102400, page_count: 3 },
      ],
      selections: [
        { question_id: 21, title: "Problem 1", points: "10.00", pages: [1] },
        { question_id: 22, title: "Problem 2", points: "15.00", pages: [] },
      ],
    },
  ],
};

const RELEASE = {
  released: false,
  released_at: null,
  released_by_email: null,
  supported: true,
  pdf_id: 7,
};

const REGRADE_REQUESTS = [
  {
    id: 11,
    status: "pending",
    reason: "I think this was marked wrong",
    resolution_note: "",
    student_label: "Alex Doe",
    filed_by_label: "Alex Doe",
    question: { id: 21, title: "Problem 1", scoring_mode: "rubric" },
    version: { id: 41, attempt: 2 },
    previous_request_id: null,
    resolved_by_email: null,
    resolved_at: null,
    created_at: "2026-02-06T12:00:00Z",
    updated_at: "2026-02-06T12:00:00Z",
  },
];

const REGRADE_DETAIL = {
  ...REGRADE_REQUESTS[0],
  superseded: false,
  target: {
    version_id: 41,
    version_attempt: 2,
    result_id: 61,
    score: "8.00",
    revision: 1,
    last_grader_email: "ta@example.com",
    rubric_items: [
      { id: 91, title: "Core method", points: "8.00", group: null, selected: true },
    ],
  },
  events: [
    {
      id: 1,
      kind: "filed",
      payload: { reason: "I think this was marked wrong" },
      created_at: "2026-02-06T12:00:00Z",
    },
  ],
};

function stubFetch(
  detail: unknown = SUBMISSION_DOC,
  {
    pdf = PDF as unknown,
    groups = GROUPS_DOC as unknown,
    release = null as unknown,
    regradeRequests = [] as unknown[],
    regradeDetail = null as unknown,
    submissions = SUBMISSIONS as unknown,
  } = {},
) {
  const requests: { url: string; method: string; body: unknown }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    requests.push({
      url,
      method,
      body: typeof init?.body === "string" ? JSON.parse(init.body) : undefined,
    });
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/courses/1/") {
      return Promise.resolve(jsonResponse(COURSE));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/" && method === "GET") {
      return Promise.resolve(jsonResponse([{ id: 7, assignment_id: 5 }]));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/") {
      return Promise.resolve(jsonResponse(pdf));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/groups/" && method === "GET") {
      return Promise.resolve(jsonResponse(groups));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/groups/" && method === "POST") {
      return Promise.resolve(
        jsonResponse({ id: 12, members: [{ enrollment_id: 23, name: "Pat Lee" }] }),
      );
    }
    if (
      url === "/api/v1/courses/1/pdf-assignments/7/groups/11/members/" &&
      method === "PUT"
    ) {
      return Promise.resolve(jsonResponse({ id: 11, members: [] }));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/groups/11/" && method === "DELETE") {
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/submissions/") {
      return Promise.resolve(jsonResponse(submissions));
    }
    if (url === "/api/v1/courses/1/assignments/5/grading/release/") {
      if (method === "POST") {
        return Promise.resolve(
          jsonResponse({ ...RELEASE, released: true, pdf_id: 7 }),
        );
      }
      return Promise.resolve(
        release === null
          ? jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404)
          : jsonResponse(release),
      );
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/regrade-requests/") {
      return Promise.resolve(jsonResponse(regradeRequests));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/regrade-requests/11/") {
      return Promise.resolve(jsonResponse(regradeDetail ?? REGRADE_DETAIL));
    }
    if (
      url ===
      "/api/v1/courses/1/pdf-assignments/7/regrade-requests/11/resolve/"
    ) {
      if (method === "POST") {
        const body = requests[requests.length - 1]?.body as { outcome: string };
        return Promise.resolve(
          jsonResponse({
            ...REGRADE_DETAIL,
            status: body.outcome,
            resolution_note: "Score stands.",
          }),
        );
      }
      return Promise.resolve(jsonResponse({ detail: "nf" }, 404));
    }
    if (url.match(/\/api\/v1\/courses\/1\/submission-files\/\d+\/page-text\/$/)) {
      return Promise.resolve(
        jsonResponse({
          status: "complete",
          pages: [
            { page: 1, text: "Lab report introduction text.", source: "embedded" },
          ],
        }),
      );
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/submissions/31/") {
      return Promise.resolve(jsonResponse(detail));
    }
    if (
      url ===
      "/api/v1/courses/1/pdf-assignments/7/submissions/31/versions/41/selections/"
    ) {
      if (method === "PUT") {
        const body = requests[requests.length - 1]?.body as {
          question_id: number;
          pages: number[];
        };
        return Promise.resolve(
          jsonResponse({
            version_id: 41,
            attempt: 2,
            editable: true,
            selections: SUBMISSION_DOC.versions[0].selections.map((s) =>
              s.question_id === body.question_id ? { ...s, pages: body.pages } : s,
            ),
          }),
        );
      }
      return Promise.resolve(jsonResponse({ detail: "nf" }, 404));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("PdfAssignmentSubmissionsPage", () => {
  it("lists submission subjects with state and attempt counts", async () => {
    stubFetch();
    render(
      <MemoryRouter initialEntries={["/courses/1/assignments/5/submissions"]}>
        <Routes>
          <Route
            path="/courses/:courseId/assignments/:assignmentId/submissions"
            element={<PdfAssignmentSubmissionsPage />}
          />
        </Routes>
      </MemoryRouter>,
    );
    expect(await screen.findByText("Alex Doe")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: assignment submissions and groups/ }),
    ).toHaveAttribute("href", "/help/pdf-submissions");
    const heading = screen.getByRole("heading", {
      level: 1,
      name: "Submissions",
    });
    const behalfButton = screen.getByRole("button", {
      name: "Submit on behalf of a student",
    });
    expect(behalfButton.parentElement).toContainElement(heading);
    expect(behalfButton.parentElement).toHaveClass("justify-between");
    expect(screen.getByText("Group 11")).toBeInTheDocument();
    expect(screen.getAllByText("Individual").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Group").length).toBeGreaterThan(0);
    expect(screen.getAllByText("graded").length).toBeGreaterThan(0);
    expect(screen.getByRole("heading", { name: "Groups" })).toBeInTheDocument();
    expect(await screen.findByText("Group #11")).toBeInTheDocument();
    expect(screen.getByText("Pat Lee")).toBeInTheDocument();
  });

  it("searches and filters submission subjects", async () => {
    stubFetch();
    render(
      <MemoryRouter initialEntries={["/courses/1/assignments/5/submissions"]}>
        <Routes>
          <Route
            path="/courses/:courseId/assignments/:assignmentId/submissions"
            element={<PdfAssignmentSubmissionsPage />}
          />
        </Routes>
      </MemoryRouter>,
    );

    await screen.findByText("Alex Doe");
    await userEvent.type(screen.getByLabelText("Search student or group"), "group 11");
    expect(screen.queryByText("Alex Doe")).not.toBeInTheDocument();
    expect(screen.getByText("Group 11")).toBeInTheDocument();
    expect(screen.getByText("Showing 1 of 2 subjects.")).toBeInTheDocument();

    await userEvent.clear(screen.getByLabelText("Search student or group"));
    await userEvent.selectOptions(screen.getByLabelText("Subject"), "individual");
    expect(screen.getByText("Alex Doe")).toBeInTheDocument();
    expect(screen.queryByText("Group 11")).not.toBeInTheDocument();

    await userEvent.selectOptions(screen.getByLabelText("Subject"), "all");
    await userEvent.selectOptions(screen.getByLabelText("State"), "submitted");
    expect(screen.queryByText("Alex Doe")).not.toBeInTheDocument();
    expect(screen.getByText("Group 11")).toBeInTheDocument();
  });

  it("paginates submission subjects", async () => {
    const many = Array.from({ length: 51 }, (_, index) => ({
      id: 100 + index,
      display_name: index === 50 ? "Zed Last" : `Student ${String(index + 1).padStart(2, "0")}`,
      state: "submitted",
      subject: { kind: "individual", enrollment_id: 200 + index },
      attempt_count: 1,
      last_attempt_at: null,
    }));
    stubFetch(undefined, { submissions: many });
    render(
      <MemoryRouter initialEntries={["/courses/1/assignments/5/submissions"]}>
        <Routes>
          <Route
            path="/courses/:courseId/assignments/:assignmentId/submissions"
            element={<PdfAssignmentSubmissionsPage />}
          />
        </Routes>
      </MemoryRouter>,
    );

    await screen.findByText("Student 01");
    expect(screen.queryByText("Zed Last")).not.toBeInTheDocument();
    expect(screen.getByText(/Page 1 of 2/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Next/ }));
    expect(await screen.findByText("Zed Last")).toBeInTheDocument();
    expect(screen.getByText(/Page 2 of 2/)).toBeInTheDocument();
  });

  it("edits groups through the pdf-assignment endpoints", async () => {
    const requests = stubFetch();
    render(
      <MemoryRouter initialEntries={["/courses/1/assignments/5/submissions"]}>
        <Routes>
          <Route
            path="/courses/:courseId/assignments/:assignmentId/submissions"
            element={<PdfAssignmentSubmissionsPage />}
          />
        </Routes>
      </MemoryRouter>,
    );

    await userEvent.click(await screen.findByRole("button", { name: "New group" }));
    await userEvent.click(screen.getByLabelText("Pat Lee"));
    await userEvent.click(screen.getByRole("button", { name: "Save members" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/pdf-assignments/7/groups/" &&
            r.method === "POST" &&
            (r.body as { member_enrollment_ids: number[] }).member_enrollment_ids.join() === "23",
        ),
      ).toBe(true),
    );
  });

  it("hides group editing when group submissions are disabled", async () => {
    const requests = stubFetch(SUBMISSION_DOC, {
      pdf: { ...PDF, group_submissions: false },
    });
    render(
      <MemoryRouter initialEntries={["/courses/1/assignments/5/submissions"]}>
        <Routes>
          <Route
            path="/courses/:courseId/assignments/:assignmentId/submissions"
            element={<PdfAssignmentSubmissionsPage />}
          />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("Alex Doe")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Groups" })).not.toBeInTheDocument();
    expect(
      requests.some((r) => r.url === "/api/v1/courses/1/pdf-assignments/7/groups/"),
    ).toBe(false);
  });

  it("keeps grade release and regrade requests on the review page", async () => {
    const requests = stubFetch(SUBMISSION_DOC, {
      release: RELEASE,
      regradeRequests: REGRADE_REQUESTS,
    });
    render(
      <MemoryRouter initialEntries={["/courses/1/assignments/5/submissions"]}>
        <Routes>
          <Route
            path="/courses/:courseId/assignments/:assignmentId/submissions"
            element={<PdfAssignmentSubmissionsPage />}
          />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("Alex Doe")).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Learner grade release" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Regrade requests" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Release grades to learners" }),
    ).not.toBeInTheDocument();
    expect(
      requests.some((r) =>
        r.url === "/api/v1/courses/1/assignments/5/grading/release/",
      ),
    ).toBe(false);
    expect(
      requests.some((r) =>
        r.url === "/api/v1/courses/1/pdf-assignments/7/regrade-requests/",
      ),
    ).toBe(false);
  });
});

describe("PdfAssignmentSubmissionPage", () => {
  it("shows attempt history with the newest attempt marked as selected for grade", async () => {
    stubFetch();
    render(
      <MemoryRouter
        initialEntries={["/courses/1/assignments/5/submissions/31"]}
      >
        <Routes>
          <Route
            path="/courses/:courseId/assignments/:assignmentId/submissions/:submissionId"
            element={<PdfAssignmentSubmissionPage />}
          />
        </Routes>
      </MemoryRouter>,
    );
    expect(await screen.findByText("Alex Doe")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: question page selections/ }),
    ).toHaveAttribute("href", "/help/pdf-submissions#question-page-selections");
    expect(screen.getByText("Attempt 2")).toBeInTheDocument();
    expect(screen.getByText("Attempt 1")).toBeInTheDocument();
    expect(screen.getByText("Selected for grade")).toBeInTheDocument();
    expect(screen.getByText("report.pdf")).toBeInTheDocument();
    expect(screen.getByText("draft.pdf")).toBeInTheDocument();
    // File names open the authenticated PDF viewer (dialog not opened here).
    expect(screen.getByRole("button", { name: "report.pdf" })).toBeInTheDocument();
  });

  it("lets staff override a question's page selection on an attempt", async () => {
    const requests = stubFetch();
    render(
      <MemoryRouter
        initialEntries={["/courses/1/assignments/5/submissions/31"]}
      >
        <Routes>
          <Route
            path="/courses/:courseId/assignments/:assignmentId/submissions/:submissionId"
            element={<PdfAssignmentSubmissionPage />}
          />
        </Routes>
      </MemoryRouter>,
    );
    await screen.findByText("Alex Doe");
    // Two attempts → two thumbnail editors; attempt 2 (newest) is first.
    const attempt2 = screen
      .getByRole("heading", { name: /Attempt 2/ })
      .closest("li") as HTMLElement;
    const editor = within(attempt2);
    // Attempt 2 Problem 1 is on "Whole document" — leave it, then mark
    // only page 4 for the question.
    await userEvent.click(
      editor.getByRole("checkbox", { name: "Whole document" }),
    );
    await userEvent.click(editor.getByRole("button", { name: /^Page 4 —/ }));
    await userEvent.click(
      editor.getByRole("button", { name: "Save selections" }),
    );
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url ===
              "/api/v1/courses/1/pdf-assignments/7/submissions/31/versions/41/selections/" &&
            r.method === "PUT" &&
            (r.body as { question_id: number; pages: number[] }).question_id ===
              21 &&
            (r.body as { pages: number[] }).pages.join() === "4",
        ),
      ).toBe(true),
    );
    // Attempt 1's editor is untouched (its Problem 1 already had page 1).
    const attempt1 = screen
      .getByRole("heading", { name: /Attempt 1/ })
      .closest("li") as HTMLElement;
    expect(
      within(attempt1).getByRole("button", { name: "Save selections" }),
    ).toBeDisabled();
  });
});

describe("PdfAssignmentSubmissionPage page-text transcript", () => {
  function renderDetail() {
    render(
      <MemoryRouter
        initialEntries={["/courses/1/assignments/5/submissions/31"]}
      >
        <Routes>
          <Route
            path="/courses/:courseId/assignments/:assignmentId/submissions/:submissionId"
            element={<PdfAssignmentSubmissionPage />}
          />
        </Routes>
      </MemoryRouter>,
    );
  }

  it("defers extraction fetch until the disclosure is opened, then renders the transcript", async () => {
    const requests = stubFetch();
    renderDetail();
    // The detail page mounts one transcript per file of every attempt —
    // none of them may fetch (let alone lazy-dispatch heavy-queue OCR)
    // before a user actually opens the disclosure.
    const summaries = await screen.findAllByText("Text transcript of the PDF");
    expect(summaries.length).toBeGreaterThan(0);
    expect(screen.queryByText("Lab report introduction text.")).not.toBeInTheDocument();
    expect(
      requests.some((r) => r.url.includes("/page-text/")),
    ).toBe(false);

    // Opening one transcript fetches exactly that file's document; the
    // embedded text appears inside the disclosure.
    await userEvent.click(summaries[0]);
    expect(await screen.findByText("Lab report introduction text.")).toBeInTheDocument();
    const transcriptFetches = requests.filter((r) => r.url.includes("/page-text/"));
    expect(transcriptFetches.length).toBe(1);
    expect(
      screen.queryByText(/Ask\s*your instructor/),
    ).not.toBeInTheDocument();
  });
});
