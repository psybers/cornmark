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
  canvas_open_at: null,
  canvas_due_at: null,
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

function stubFetch(detail: unknown = SUBMISSION_DOC) {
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
    if (url === "/api/v1/courses/1/pdf-assignments/7/") {
      return Promise.resolve(jsonResponse(PDF));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/submissions/") {
      return Promise.resolve(jsonResponse(SUBMISSIONS));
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
      <MemoryRouter initialEntries={["/courses/1/pdf-assignments/7/submissions"]}>
        <Routes>
          <Route
            path="/courses/:courseId/pdf-assignments/:pdfId/submissions"
            element={<PdfAssignmentSubmissionsPage />}
          />
        </Routes>
      </MemoryRouter>,
    );
    expect(await screen.findByText("Alex Doe")).toBeInTheDocument();
    expect(screen.getByText("Group 11")).toBeInTheDocument();
    expect(screen.getAllByText("Individual").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Group").length).toBeGreaterThan(0);
    expect(screen.getByText("graded")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Assignments" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });
});

describe("PdfAssignmentSubmissionPage", () => {
  it("shows attempt history with the newest attempt marked as graded", async () => {
    stubFetch();
    render(
      <MemoryRouter
        initialEntries={["/courses/1/pdf-assignments/7/submissions/31"]}
      >
        <Routes>
          <Route
            path="/courses/:courseId/pdf-assignments/:pdfId/submissions/:submissionId"
            element={<PdfAssignmentSubmissionPage />}
          />
        </Routes>
      </MemoryRouter>,
    );
    expect(await screen.findByText("Alex Doe")).toBeInTheDocument();
    expect(screen.getByText("Attempt 2")).toBeInTheDocument();
    expect(screen.getByText("Attempt 1")).toBeInTheDocument();
    expect(screen.getByText("latest — graded")).toBeInTheDocument();
    expect(screen.getByText("report.pdf")).toBeInTheDocument();
    expect(screen.getByText("draft.pdf")).toBeInTheDocument();
    // File names open the authenticated PDF viewer (dialog not opened here).
    expect(screen.getByRole("button", { name: "report.pdf" })).toBeInTheDocument();
  });

  it("lets staff override a question's page selection on an attempt", async () => {
    const requests = stubFetch();
    render(
      <MemoryRouter
        initialEntries={["/courses/1/pdf-assignments/7/submissions/31"]}
      >
        <Routes>
          <Route
            path="/courses/:courseId/pdf-assignments/:pdfId/submissions/:submissionId"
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
