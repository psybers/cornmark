import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LearnerPdfAssignmentPage } from "./LearnerPdfAssignmentPage";
import { ObserverContext } from "../lib/observer";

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

const DETAIL = {
  id: 7,
  assignment_id: 5,
  name: "Lab report",
  points_possible: "25.00",
  description: "Upload your **lab report** PDF.",
  effective_open_at: null,
  effective_due_at: "2099-03-01T23:59:00Z",
  group_submissions: true,
  group_max_size: 3,
  time_zone: "America/Chicago",
  submission: {
    id: 41,
    state: "submitted",
    attempt_count: 1,
    last_attempt_at: "2099-01-15T10:00:00Z",
    subject: { kind: "group", group_id: 11 },
  },
  can_upload: true,
  max_file_bytes: 50 * 1024 * 1024,
  max_file_pages: 200,
  template_page_count: null,
  submission_detail: {
    id: 41,
    state: "submitted",
    subject: { kind: "group", group_id: 11 },
    attempt_count: 1,
    versions: [
      {
        id: 61,
        attempt: 1,
        submitted_at: "2099-01-15T10:00:00Z",
        page_count: 4,
        files: [
          { id: 71, filename: "report.pdf", size_bytes: 204800, page_count: 4 },
        ],
        selections: [
          { question_id: 21, title: "Problem 1", points: "10.00", pages: [] },
          { question_id: 22, title: "Problem 2", points: "15.00", pages: [] },
        ],
      },
    ],
  },
};

const GROUP_DOC = {
  enabled: true,
  group_max_size: 3,
  enrollment_id: 51,
  group: {
    id: 11,
    members: [
      { enrollment_id: 51, name: "Alex Doe" },
      { enrollment_id: 52, name: "Sam Roe" },
    ],
  },
  candidates: [{ enrollment_id: 53, name: "Pat Lee" }],
};

const SELECTIONS_DOC = {
  version_id: 61,
  attempt: 1,
  editable: true,
  selections: [
    { question_id: 21, title: "Problem 1", points: "10.00", pages: [] },
    { question_id: 22, title: "Problem 2", points: "15.00", pages: [2, 3] },
  ],
};

const GRADES_DOC = {
  pdf_id: 7,
  assignment_id: 5,
  name: "Lab report",
  points_possible: "25.00",
  released_at: "2099-02-01T00:00:00Z",
  regrade_requests_enabled: true,
  regrade_request_deadline: "2099-03-01T05:59:59Z",
  time_zone: "America/Chicago",
  version: { id: 61, attempt: 1 },
  total: "18.00",
  all_graded: true,
  questions: [
    {
      id: 21,
      title: "Problem 1",
      points: "10.00",
      scoring_mode: "rubric",
      answer_crop_available: false,
      regrade_requests: [],
      result: {
        status: "graded",
        score: "8.00",
        adjustment: "0.00",
        comment: "Good work.",
        items: [
          {
            id: 91,
            title: "Core method",
            description: "Used the right approach",
            points: "8.00",
            group: null,
          },
        ],
      },
    },
    {
      id: 22,
      title: "Problem 2",
      points: "15.00",
      scoring_mode: "rubric",
      answer_crop_available: false,
      regrade_requests: [
        {
          id: 31,
          reason: "I think this was marked wrong",
          status: "pending",
          resolution_note: "",
          created_at: "2099-02-02T00:00:00Z",
          resolved_at: null,
        },
      ],
      result: {
        status: "graded",
        score: "10.00",
        adjustment: "0.00",
        comment: "",
        items: [],
      },
    },
  ],
};

function stubFetch({
  detail = DETAIL,
  group = GROUP_DOC,
  selections = SELECTIONS_DOC,
  grades = null as unknown,
  uploadStatus = 201,
  groupStatus = 200,
  addResponse,
}: {
  detail?: unknown;
  group?: unknown;
  selections?: unknown;
  grades?: unknown;
  uploadStatus?: number;
  groupStatus?: number;
  addResponse?: () => Promise<Response>;
} = {}) {
  const requests: { url: string; method: string; body: unknown }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    requests.push({
      url,
      method,
      body:
        init?.body instanceof FormData
          ? init.body
          : typeof init?.body === "string"
            ? JSON.parse(init.body)
            : undefined,
    });
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/learner/courses/1/assignments/7/") {
      return Promise.resolve(jsonResponse(detail));
    }
    if (url === "/api/v1/learner/courses/1/assignments/7/submission/") {
      if (method === "POST") {
        return Promise.resolve(
          jsonResponse(
            uploadStatus >= 400
              ? {
                  code: "validation_error",
                  detail: "File is not a valid PDF.",
                  request_id: "",
                }
              : { id: 41, state: "submitted" },
            uploadStatus,
          ),
        );
      }
      return Promise.resolve(jsonResponse({ detail: "nf" }, 404));
    }
    if (url === "/api/v1/learner/courses/1/assignments/7/submission/files/71/page-text/") {
      return Promise.resolve(
        jsonResponse({
          status: "complete",
          pages: [{ page: 1, text: "Report answers in plain text", source: "embedded" }],
        }),
      );
    }
    if (url === "/api/v1/learner/courses/1/assignments/7/selections/") {
      if (method === "PUT") {
        const body = requests[requests.length - 1]?.body as {
          question_id: number;
          pages: number[];
        };
        return Promise.resolve(
          jsonResponse({
            ...SELECTIONS_DOC,
            selections: SELECTIONS_DOC.selections.map((s) =>
              s.question_id === body.question_id ? { ...s, pages: body.pages } : s,
            ),
          }),
        );
      }
      return Promise.resolve(
        selections === null
          ? jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404)
          : jsonResponse(selections),
      );
    }
    if (url === "/api/v1/learner/courses/1/assignments/7/grades/") {
      return Promise.resolve(
        grades === null
          ? jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404)
          : jsonResponse(grades),
      );
    }
    if (url === "/api/v1/learner/courses/1/assignments/7/regrade-requests/") {
      if (method === "POST") {
        const body = requests[requests.length - 1]?.body as {
          question_id: number;
          reason: string;
        };
        return Promise.resolve(
          jsonResponse({
            id: 41,
            status: "pending",
            reason: body.reason,
            resolution_note: "",
            created_at: "2099-02-03T00:00:00Z",
            resolved_at: null,
          }, 201),
        );
      }
      return Promise.resolve(jsonResponse({ detail: "nf" }, 404));
    }
    if (url === "/api/v1/learner/courses/1/assignments/7/group/") {
      return Promise.resolve(
        groupStatus >= 400
          ? jsonResponse({ detail: "nf" }, groupStatus)
          : jsonResponse(group),
      );
    }
    if (
      url === "/api/v1/learner/courses/1/assignments/7/group/members/" &&
      method === "POST"
    ) {
      return addResponse?.() ?? Promise.resolve(jsonResponse({
        enabled: true,
        group_max_size: 3,
        enrollment_id: 51,
        group: {
          id: 11,
          members: [
            { enrollment_id: 51, name: "Alex Doe" },
            { enrollment_id: 52, name: "Sam Roe" },
            { enrollment_id: 53, name: "Pat Lee" },
          ],
        },
        candidates: [],
      }));
    }
    if (
      url ===
      "/api/v1/learner/courses/1/assignments/7/group/members/52/"
    ) {
      return Promise.resolve(jsonResponse(group));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderPage(observer = false) {
  const page = <LearnerPdfAssignmentPage />;
  return render(
    <MemoryRouter initialEntries={["/learner/courses/1/assignments/7"]}>
      <Routes>
        <Route
          path="/learner/courses/:courseId/assignments/:pdfId"
          element={
            observer ? (
              <ObserverContext.Provider
                value={{
                  courseId: "1",
                  enrollmentId: 51,
                  studentName: "Alex Doe",
                  targets: [{ enrollment_id: 51, student_name: "Alex Doe" }],
                  readOnly: true,
                }}
              >
                {page}
              </ObserverContext.Provider>
            ) : (
              page
            )
          }
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("LearnerPdfAssignmentPage", () => {
  it("shows assignment details, group, attempts, and file links", async () => {
    stubFetch();
    renderPage();
    expect(await screen.findByRole("heading", { name: "Lab report" })).toBeInTheDocument();
    await waitFor(() =>
      expect(document.title).toBe("CornMark — Lab report — Assignment")
    );
    expect(screen.getByText(/25\.00 pts/)).toBeInTheDocument();
    // Group section lists members with the caller marked.
    expect(await screen.findByRole("heading", { name: "Your group" })).toBeInTheDocument();
    expect(screen.getByText("(you)")).toBeInTheDocument();
    expect(screen.getByText("Sam Roe")).toBeInTheDocument();
    // Attempt history with the file download link.
    expect(screen.getByText("Attempt 1")).toBeInTheDocument();
    expect(screen.getByText("Selected for grade")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "report.pdf opens in a new tab" }),
    ).toHaveAttribute(
      "href",
      "/api/v1/learner/courses/1/assignments/7/submission/files/71/",
    );
  });


  it("hides write affordances in observer mode while keeping read content", async () => {
    stubFetch();
    renderPage(true);
    expect(await screen.findByRole("heading", { name: "Lab report" })).toBeInTheDocument();
    expect(screen.getByText("Observer mode is read-only — uploads are unavailable.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Choose PDF file")).not.toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Your group" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Add a classmate")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove" })).not.toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Page selections" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save selections" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Page 1 —/ })).toBeDisabled();
  });

  it("uploads a PDF via multipart and reloads history", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Lab report" });
    const input = screen.getByLabelText("Choose PDF file");
    const file = new File(["%PDF-1.4 fake"], "report.pdf", { type: "application/pdf" });
    await userEvent.upload(input, file);
    await userEvent.click(screen.getByRole("button", { name: "Upload PDF" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/learner/courses/1/assignments/7/submission/" &&
            r.method === "POST",
        ),
      ).toBe(true),
    );
    const post = requests.find((r) => r.method === "POST");
    const form = post?.body as FormData;
    expect((form.get("file") as File).name).toBe("report.pdf");
    // The completion is announced in a polite live region (LA-08).
    const notice = await screen.findByText(/Upload complete/);
    expect(notice.closest("[role='status']")).not.toBeNull();
  });

  it("puts submission before secondary configuration and shows server limits before file selection", async () => {
    const user = userEvent.setup();
    stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Lab report" });
    const submitHeading = screen.getByRole("heading", { name: "Submit your work" });
    const groupHeading = await screen.findByRole("heading", { name: "Your group" });
    const selectionsHeading = await screen.findByRole("heading", { name: "Page selections" });
    const transcriptHeading = await screen.findByText("Text transcript of the PDF");

    for (const laterSection of [groupHeading, selectionsHeading, transcriptHeading]) {
      expect(
        Boolean(
          submitHeading.compareDocumentPosition(laterSection) &
            Node.DOCUMENT_POSITION_FOLLOWING,
        ),
      ).toBe(true);
    }

    const limitCopy = screen.getByText(/PDF limits: up to 50 MiB and 200 pages/);
    const filePicker = screen.getByLabelText("Choose PDF file");
    expect(
      Boolean(
        limitCopy.compareDocumentPosition(filePicker) &
          Node.DOCUMENT_POSITION_FOLLOWING,
      ),
    ).toBe(true);

    await user.upload(
      filePicker,
      new File(["%PDF-1.4 test"], "small.pdf", { type: "application/pdf" }),
    );
    filePicker.focus();
    await user.tab();
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Upload PDF" }),
    );
    await user.tab();
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Remove Sam Roe" }),
    );
  });

  it("preflights files above the server-configured byte limit without uploading", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Lab report" });
    const file = new File(
      [new Uint8Array(50 * 1024 * 1024 + 1)],
      "too-large.pdf",
      { type: "application/pdf" },
    );
    await userEvent.upload(screen.getByLabelText("Choose PDF file"), file);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This file is 52,428,801 bytes; the maximum is 50 MiB. Choose a smaller PDF.",
    );
    expect(screen.getByRole("button", { name: "Upload PDF" })).toBeDisabled();
    expect(requests.some((request) => request.method === "POST")).toBe(false);
  });

  it("hides the upload form and explains when uploads are closed", async () => {
    stubFetch({
      detail: {
        ...DETAIL,
        can_upload: false,
        submission_detail: {
          ...(DETAIL.submission_detail as object),
          state: "excluded",
        },
      },
      group: { enabled: false, group_max_size: null, enrollment_id: 51, group: null, candidates: [] },
    });
    renderPage();
    expect(
      await screen.findByText("This submission was excluded by the course staff."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Upload PDF" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Your group" })).not.toBeInTheDocument();
    expect(screen.queryByText("Selected for grade")).not.toBeInTheDocument();
  });

  it("explains that grade release closed uploads", async () => {
    stubFetch({
      detail: { ...DETAIL, can_upload: false, grade_released: true },
      grades: GRADES_DOC,
      group: { enabled: false, group_max_size: null, enrollment_id: 51, group: null, candidates: [] },
    });
    renderPage();
    expect(
      await screen.findByText("Grades have been released; submissions are closed."),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText("Choose PDF file")).not.toBeInTheDocument();
  });

  it("adds a classmate to start/extend the group", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Your group" });
    await userEvent.selectOptions(
      screen.getByLabelText("Add a classmate"),
      "53",
    );
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(
      screen.getByText(/They will be able to see the group’s shared submissions and attempts/),
    ).toBeInTheDocument();
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Confirm add" }),
    );
    expect(requests.some((r) => r.method === "POST" && r.url.includes("/group/"))).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Confirm add" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url ===
              "/api/v1/learner/courses/1/assignments/7/group/members/" &&
            r.method === "POST",
        ),
      ).toBe(true),
    );
    const post = requests.find((r) => r.method === "POST" && r.url.includes("/group/"));
    expect(post?.body).toEqual({ enrollment_id: 53 });
    // Membership changes re-resolve the submission subject group-first,
    // so the page must refetch the assignment document.
    await waitFor(() =>
      expect(
        requests.filter(
          (r) =>
            r.url === "/api/v1/learner/courses/1/assignments/7/" &&
            r.method === "GET",
        ).length,
      ).toBeGreaterThanOrEqual(2),
    );
    expect(await screen.findByText("Pat Lee added to your group.")).toHaveAttribute(
      "role",
      "status",
    );
    expect(document.activeElement).toBe(
      screen.getByRole("heading", { name: "Your group" }),
    );
  });

  it("keeps add confirmation open with a visible error and busy state until the request resolves", async () => {
    let finishAdd!: (response: Response) => void;
    const requests = stubFetch({
      addResponse: () =>
        new Promise<Response>((resolve) => {
          finishAdd = resolve;
        }),
    });
    renderPage();
    await screen.findByRole("heading", { name: "Your group" });
    await userEvent.selectOptions(screen.getByLabelText("Add a classmate"), "53");
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    await userEvent.click(screen.getByRole("button", { name: "Confirm add" }));
    expect(screen.getByText("Updating group membership…")).toHaveAttribute("role", "status");
    expect(screen.getByRole("button", { name: "Adding…" })).toBeDisabled();
    expect(requests.some((r) => r.method === "POST")).toBe(true);
    finishAdd(jsonResponse({ detail: "Membership update failed." }, 400));
    expect(await screen.findByText("Membership update failed.")).toHaveAttribute("role", "alert");
    expect(screen.getByRole("button", { name: "Confirm add" })).toBeInTheDocument();
    expect(screen.getByText(/shared submissions and attempts/)).toBeInTheDocument();
  });

  it("keeps the classmate selector operable after an enrollment_id error and closes the stale confirmation on change", async () => {
    stubFetch({
      addResponse: () =>
        Promise.resolve(
          jsonResponse(
            {
              code: "validation_error",
              detail: "Validation failed.",
              field_errors: {
                enrollment_id: ["This student already belongs to a group in this project."],
              },
              request_id: "r1",
            },
            400,
          ),
        ),
    });
    const user = userEvent.setup();
    renderPage();
    await screen.findByRole("heading", { name: "Your group" });
    const select = screen.getByLabelText("Add a classmate");
    await user.selectOptions(select, "53");
    await user.click(screen.getByRole("button", { name: "Add" }));
    await user.click(screen.getByRole("button", { name: "Confirm add" }));
    // The field error renders inline and in the repair summary; the
    // confirmation stays open but the selector must stay operable so the
    // repair link can move focus to it.
    expect(
      await screen.findByText("This student already belongs to a group in this project."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm add" })).toBeInTheDocument();
    expect(select).toBeEnabled();
    await user.click(screen.getByRole("link", { name: "Add a classmate" }));
    expect(document.activeElement).toBe(select);
    // Choosing a different candidate invalidates the open confirmation —
    // its copy names the previous choice — without dropping focus.
    await user.selectOptions(select, "");
    expect(screen.queryByRole("button", { name: "Confirm add" })).not.toBeInTheDocument();
    expect(document.activeElement).toBe(select);
  });

  it("cancels the add prompt with Escape and restores focus without changing membership", async () => {
    const requests = stubFetch();
    const user = userEvent.setup();
    renderPage();
    await screen.findByRole("heading", { name: "Your group" });
    const select = screen.getByLabelText("Add a classmate");
    await user.selectOptions(select, "53");
    const trigger = screen.getByRole("button", { name: "Add" });
    await user.click(trigger);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Confirm add" }));
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("button", { name: "Confirm add" })).not.toBeInTheDocument();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Add" }));
    expect(requests.some((r) => r.method === "POST" && r.url.includes("/group/"))).toBe(false);
  });

  it("explains PDF-group removal and the supported next step for leaving", async () => {
    stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Your group" });
    expect(screen.getByText(/You can’t leave this group yourself/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Remove Sam Roe" }));
    expect(
      screen.getByText(/Remove Sam Roe\? They will lose access to this group’s shared submissions/),
    ).toBeInTheDocument();
    expect(screen.getByText(/ask another member or course staff to remove you/))
      .toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Keep" }));
  });

  it("keeps the selected file and shows the error when upload fails", async () => {
    stubFetch({ uploadStatus: 400 });
    renderPage();
    await screen.findByRole("heading", { name: "Lab report" });
    const input = screen.getByLabelText("Choose PDF file");
    const file = new File(["not a pdf"], "bad.pdf", { type: "application/pdf" });
    await userEvent.upload(input, file);
    await userEvent.click(screen.getByRole("button", { name: "Upload PDF" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("not a valid PDF");
    // The picked file stays selected so the student can retry.
    expect(screen.getByText("bad.pdf")).toBeInTheDocument();
  });

  it("hides the group section when the learner group endpoint 404s", async () => {
    const requests = stubFetch({ groupStatus: 404 });
    renderPage();
    await screen.findByRole("heading", { name: "Lab report" });
    // Wait until the group fetch has actually resolved before asserting.
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/learner/courses/1/assignments/7/group/" &&
            r.method === "GET",
        ),
      ).toBe(true),
    );
    await waitFor(() =>
      expect(screen.queryByRole("heading", { name: "Your group" })).not.toBeInTheDocument(),
    );
  });

  it("explains a passed acceptance deadline", async () => {
    stubFetch({
      detail: {
        ...DETAIL,
        can_upload: false,
        effective_due_at: "2020-01-01T00:00:00Z",
      },
      group: { enabled: false, group_max_size: null, enrollment_id: 51, group: null, candidates: [] },
    });
    renderPage();
    expect(await screen.findByText(/deadline passed/)).toBeInTheDocument();
  });

  it("renders page thumbnails and saves a leaf question's pages", async () => {
    const requests = stubFetch();
    renderPage();
    expect(
      await screen.findByRole("heading", { name: "Page selections" }),
    ).toBeInTheDocument();
    // Q1 starts on "Whole document"; the first page click selects only
    // that page for the question.
    await userEvent.click(
      screen.getByRole("button", { name: /^Page 1 —/ }),
    );
    const saveButton = screen.getByRole("button", {
      name: "Save selections",
    });
    expect(saveButton).toBeEnabled();
    await userEvent.click(saveButton);
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/learner/courses/1/assignments/7/selections/" &&
            r.method === "PUT" &&
            (r.body as { question_id: number; pages: number[] }).question_id ===
              21 &&
            (r.body as { pages: number[] }).pages.join() === "1",
        ),
      ).toBe(true),
    );
  });

  it("shows frozen selections read-only when the document is not editable", async () => {
    stubFetch({
      selections: { ...SELECTIONS_DOC, editable: false },
    });
    renderPage();
    expect(
      await screen.findByRole("heading", { name: "Page selections" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Selections are frozen/),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Save selections" }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /^Page 1 —/ }),
    ).toBeDisabled();
    expect(
      screen.getByRole("checkbox", { name: "Whole document" }),
    ).toBeDisabled();
  });

  it("hides pickers when there is no active attempt", async () => {
    stubFetch({ selections: null });
    renderPage();
    await screen.findByRole("heading", { name: "Lab report" });
    await waitFor(() =>
      expect(
        screen.queryByRole("heading", { name: "Page selections" }),
      ).not.toBeInTheDocument(),
    );
  });

  it("shows released grades with per-question results and dispute flow", async () => {
    const requests = stubFetch({
      detail: { ...DETAIL, grade_released: true },
      grades: GRADES_DOC,
    });
    renderPage();
    expect(
      await screen.findByRole("heading", { name: "Your grades" }),
    ).toBeInTheDocument();
    expect(await screen.findByText("18.00")).toBeInTheDocument();
    expect(screen.getAllByText("Problem 1").length).toBeGreaterThan(0);
    expect(screen.getByText("Core method")).toBeInTheDocument();
    expect(screen.getByText("Good work.")).toBeInTheDocument();
    // Problem 2 already has a pending request — no dispute button there.
    expect(
      screen.getByText("Pending"),
    ).toBeInTheDocument();
    // Problem 1 can be disputed.
    const disputeButtons = screen.getAllByRole("button", {
      name: "Request a regrade",
    });
    expect(disputeButtons).toHaveLength(1);
    await userEvent.click(disputeButtons[0]);
    await userEvent.type(
      screen.getByLabelText(/Why should this grade be reviewed/),
      "Rubric item should apply",
    );
    await userEvent.click(screen.getByRole("button", { name: "Submit request" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url ===
              "/api/v1/learner/courses/1/assignments/7/regrade-requests/" &&
            r.method === "POST" &&
            (r.body as { question_id: number }).question_id === 21,
        ),
      ).toBe(true),
    );
    // The new pending request appears in the history (Problem 1 joins
    // Problem 2's existing pending request).
    await waitFor(() =>
      expect(
        screen.getAllByText("Pending"),
      ).toHaveLength(2),
    );
  });

  it("shows fixed-template answer crops beside scores and rubric items", async () => {
    const fixedGrades = {
      ...GRADES_DOC,
      questions: GRADES_DOC.questions.map((q, index) => ({
        ...q,
        answer_crop_available: index === 0,
      })),
    };
    stubFetch({
      detail: {
        ...DETAIL,
        grade_released: true,
        submission_format: "fixed",
        template_available: true,
      },
      grades: fixedGrades,
    });
    renderPage();
    expect(
      await screen.findByRole("heading", { name: "Your grades" }),
    ).toBeInTheDocument();
    const crop = await screen.findByRole("img", { name: "Your answer for Problem 1" });
    expect(crop).toHaveAttribute(
      "src",
      "/api/v1/learner/courses/1/assignments/7/grades/questions/21/answer-crop/",
    );
    expect(
      screen.queryByRole("img", { name: "Your answer for Problem 2" }),
    ).not.toBeInTheDocument();
    // The crop is additive context: the existing score/rubric display remains.
    expect(screen.getByText("8.00")).toBeInTheDocument();
    expect(screen.getByText("Core method")).toBeInTheDocument();
  });

  it("hides the grades section until staff release", async () => {
    stubFetch({ detail: { ...DETAIL, grade_released: false } });
    renderPage();
    await screen.findByRole("heading", { name: "Lab report" });
    await waitFor(() =>
      expect(
        screen.queryByRole("heading", { name: "Your grades" }),
      ).not.toBeInTheDocument(),
    );
  });

  it("shows the template download and hides page selections for fixed assignments", async () => {
    stubFetch({
      detail: {
        ...DETAIL,
        submission_format: "fixed",
        template_available: true,
        template_page_count: 2,
      },
    });
    renderPage();
    await screen.findByRole("heading", { name: "Lab report" });
    // Template download link points at the learner template file endpoint.
    expect(
      screen.getByRole("link", { name: "blank template PDF" }),
    ).toHaveAttribute(
      "href",
      "/api/v1/learner/courses/1/assignments/7/template/file/",
    );
    // Fixed-length uploads need no per-question page selection.
    expect(screen.getAllByText(/exactly 2 pages/).length).toBeGreaterThan(0);
    expect(
      screen.getByText(
        /PDF limits: up to 50 MiB and 200 pages/,
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Your upload must have exactly 2 pages and the same page sizes/),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(
        screen.queryByRole("heading", { name: "Page selections" }),
      ).not.toBeInTheDocument(),
    );
  });

  it("warns when the fixed template is not configured yet", async () => {
    stubFetch({
      detail: { ...DETAIL, submission_format: "fixed", template_available: false },
    });
    renderPage();
    await screen.findByRole("heading", { name: "Lab report" });
    expect(
      screen.getByText(/has not uploaded the template yet/),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "blank template PDF" }),
    ).not.toBeInTheDocument();
  });
});

describe("LearnerPdfAssignmentPage — LA-01 transcript", () => {
  it("renders the extracted page-text transcript for the active attempt", async () => {
    stubFetch();
    renderPage();
    expect(
      await screen.findByText("Text transcript of the PDF"),
    ).toBeInTheDocument();
    // The text appears both in the transcript disclosure and in the
    // LA-09 page-selection thumbnail digest — both surfaces share the
    // same extraction.
    expect(
      (await screen.findAllByText("Report answers in plain text")).length,
    ).toBeGreaterThanOrEqual(1);
  });
});
