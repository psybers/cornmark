import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PdfAssignmentSubmissionPage } from "./PdfAssignmentSubmissionPage";
import { PdfAssignmentSubmissionsPage } from "./PdfAssignmentSubmissionsPage";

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
    },
    {
      id: 42,
      attempt: 1,
      submitted_at: "2026-02-01T12:00:00Z",
      page_count: 3,
      files: [
        { id: 52, filename: "draft.pdf", size_bytes: 102400, page_count: 3 },
      ],
    },
  ],
};

function stubFetch(detail: unknown = SUBMISSION_DOC) {
  const fetchMock = vi.fn().mockImplementation((url: string) => {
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
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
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
});
