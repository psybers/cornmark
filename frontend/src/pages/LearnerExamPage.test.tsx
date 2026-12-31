import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ObserverContext } from "../lib/observer";
import { LearnerExamPage } from "./LearnerExamPage";

// react-pdf/pdf.js cannot run in jsdom; mock Document/Page with simple
// elements that still exercise our props and callbacks.
vi.mock("react-pdf", async () => {
  const React = await import("react");
  return {
    pdfjs: { GlobalWorkerOptions: { workerSrc: "" } },
    Document: ({
      children,
      file,
      onLoadSuccess,
    }: {
      children: React.ReactNode;
      file?: unknown;
      onLoadSuccess?: (doc: { numPages: number }) => void;
    }) => {
      React.useEffect(() => {
        onLoadSuccess?.({ numPages: 3 });
      }, [file, onLoadSuccess]);
      return (
        <div
          data-testid="pdf-document"
          data-file={typeof file === "string" ? file : undefined}
        >
          {children}
        </div>
      );
    },
    Page: ({
      pageNumber,
      scale,
      onRenderSuccess,
    }: {
      pageNumber: number;
      scale: number;
      onRenderSuccess?: (size: { width: number; height: number }) => void;
    }) => {
      const cbRef = React.useRef(onRenderSuccess);
      cbRef.current = onRenderSuccess;
      React.useEffect(() => {
        cbRef.current?.({ width: 612 * scale, height: 792 * scale });
      }, [pageNumber, scale]);
      return <div data-testid="pdf-page" data-page={pageNumber} />;
    },
  };
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const EXAM_DETAIL = {
  id: 11,
  name: "Midterm",
  points_possible: "20.00",
  due_at: "2026-01-01T00:00:00Z",
  time_zone: "America/Chicago",
  released_at: "2026-02-01T00:00:00Z",
  regrade_requests_enabled: true,
  regrade_request_deadline: "2099-02-15T05:59:59Z",
  version: { id: 5, attempt: 1, source_type: "uploaded_exam" },
  applicable_question_ids: null,
  questions: [
    {
      id: 1,
      title: "Question 1",
      points: "10.00",
      scoring_mode: "rubric",
      result: {
        status: "graded",
        score: "8.00",
        adjustment: "0.00",
        comment: "Good work overall.",
        items: [
          {
            id: 21,
            title: "Setup",
            description: "Correct environment",
            points: "2.00",
            group: null,
          },
        ],
      },
    },
    {
      id: 2,
      title: "Question 2",
      points: "10.00",
      scoring_mode: "manual",
      result: {
        status: "graded",
        score: "5.00",
        adjustment: "-1.00",
        comment: "",
        items: [],
      },
    },
    {
      id: 3,
      title: "Question 3",
      points: "5.00",
      scoring_mode: "rubric",
      result: null,
    },
  ],
  total: "13.00",
  all_graded: false,
  files: [
    { id: 101, filename: "scan.pdf", position: 0, page_count: 3, status: "imported" },
  ],
  question_regions: {
    "1": [{ page: 0, rect: [0.1, 0.1, 0.5, 0.2] }],
  },
  packet_id: 9,
  packet_page_count: 3,
};

function stubFetch(detail: unknown = EXAM_DETAIL, status = 200) {
  const fetchMock = vi.fn().mockImplementation(
    (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "t" }));
      }
      if (url === "/api/v1/learner/courses/1/exams/11/") {
        return Promise.resolve(jsonResponse(detail, status));
      }
      if (url === "/api/v1/learner/courses/1/exams/11/files/101/page-text/") {
        return Promise.resolve(
          jsonResponse({
            status: "complete",
            pages: [
              { page: 1, text: "Midterm answers in plain text", source: "ocr" },
            ],
          }),
        );
      }
      if (
        url === "/api/v1/learner/courses/1/exams/11/regrade-requests/" &&
        method === "POST"
      ) {
        const body = JSON.parse(String(init?.body ?? "{}")) as { reason?: string };
        return Promise.resolve(
          jsonResponse(
            {
              id: 9,
              status: "pending",
              reason: body.reason ?? "",
              resolution_note: "",
              created_at: "2026-11-21T00:00:00Z",
              resolved_at: null,
            },
            201,
          ),
        );
      }
      return Promise.resolve(
        jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404),
      );
    },
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderPage(
  entry = "/learner/courses/1/exams/11",
  observer = false,
) {
  const page = (
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route
          path="/learner/courses/:courseId/exams/:assignmentId"
          element={<LearnerExamPage />}
        />
        <Route path="/" element={<div>coursework</div>} />
      </Routes>
    </MemoryRouter>
  );
  return render(
    observer ? (
      <ObserverContext.Provider
        value={{
          courseId: "1",
          enrollmentId: 12,
          studentName: "Alex Doe",
          targets: [{ enrollment_id: 12, student_name: "Alex Doe" }],
          readOnly: true,
        }}
      >
        {page}
      </ObserverContext.Provider>
    ) : (
      page
    ),
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("LearnerExamPage", () => {
  it("shows the released grade breakdown and exam PDF", async () => {
    stubFetch();
    renderPage();

    expect(
      await screen.findByRole("heading", { name: "Midterm" }),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(document.title).toBe("CornMark — Midterm — Exam grades")
    );
    expect(screen.getByText(/Partial score:/)).toHaveTextContent("13.00");
    expect(screen.getByText(/not all questions graded/)).toBeInTheDocument();

    // Per-question strip shows scores for graded questions.
    expect(
      screen.getByRole("button", { name: /Question 1: 8\.00/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Question 3: —/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "All-question overview" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Earned / max:")).toHaveLength(3);
    expect(screen.getAllByText("Good work overall.")).toHaveLength(2);
    expect(screen.getByText("Not available until this question is graded.")).toBeInTheDocument();

    // The PDF pane loads the learner file endpoint.
    await waitFor(() => {
      const doc = screen.getByTestId("pdf-document");
      expect(doc.getAttribute("data-file")).toBe(
        "/api/v1/learner/courses/1/exams/11/files/101/",
      );
    });

    // Selected question panel shows rubric items and comment; the question
    // title is a level-2 heading under the h1 exam name (WCAG heading order).
    expect(await screen.findByText("Setup")).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { level: 2, name: "Question 1" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Good work overall.")).toHaveLength(2);
  });

  it("switches the question panel and PDF framing via the strip", async () => {
    stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Midterm" });

    await userEvent.click(
      screen.getByRole("button", { name: /Question 2: 5\.00/ }),
    );
    await waitFor(() => {
      expect(screen.getByLabelText("Question")).toHaveValue("2");
    });
    expect(
      within(screen.getByRole("complementary", { name: "Question results" })).queryByText(
        "Good work overall.",
      ),
    ).not.toBeInTheDocument();
    expect(await screen.findByText("Adjustment: -1.00 pt")).toBeInTheDocument();
  });

  it("frames the current question when 0 is pressed in the PDF viewer", async () => {
    stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Midterm" });
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "1"),
    );

    await userEvent.click(screen.getByLabelText("Next page"));
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "2"),
    );

    const viewer = screen.getByRole("group", { name: "PDF page viewer" });
    viewer.focus();
    await userEvent.keyboard("0");
    await waitFor(() =>
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "1"),
    );
    expect(screen.getByRole("button", { name: "Zoom question" })).toHaveAttribute(
      "aria-keyshortcuts",
      "0",
    );
  });

  it("navigates from the all-question overview and focuses the detailed panel", async () => {
    const detail = {
      ...EXAM_DETAIL,
      question_regions: {
        ...EXAM_DETAIL.question_regions,
        "2": [{ page: 1, rect: [0.2, 0.2, 0.3, 0.2] }],
      },
    };
    stubFetch(detail);
    renderPage();
    await screen.findByRole("heading", { name: "Midterm" });

    const navigate = screen.getByRole("button", {
      name: "View details for Question 2",
    });
    navigate.focus();
    await userEvent.keyboard("{Enter}");

    await waitFor(() => {
      expect(screen.getByLabelText("Question")).toHaveValue("2");
      expect(
        screen.getByRole("heading", { level: 2, name: "Question 2" }),
      ).toHaveFocus();
      expect(screen.getByTestId("pdf-page")).toHaveAttribute("data-page", "2");
    });
    expect(
      screen.getByRole("complementary", { name: "Question results" }),
    ).toContainElement(screen.getByRole("heading", { level: 2, name: "Question 2" }));
  });

  it("resets the detail panel scroll position when the question changes", async () => {
    stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Midterm" });

    const scroller = screen.getByRole("region", { name: "Question panel" });
    // jsdom performs no layout, so scrollTop is a plain property — enough to
    // pin that a stale mid-scroll position is cleared on question switch.
    scroller.scrollTop = 120;

    await userEvent.click(screen.getByRole("button", { name: /Question 2: 5\.00/ }));
    await waitFor(() => {
      expect(screen.getByLabelText("Question")).toHaveValue("2");
    });
    expect(scroller.scrollTop).toBe(0);
  });

  it("shows an empty state when no acknowledged exam version is available", async () => {
    stubFetch({ ...EXAM_DETAIL, version: null, files: [], total: null });
    renderPage();
    expect(await screen.findByText("No submitted work")).toBeInTheDocument();
  });

  it("surfaces the 404 when grades are not released", async () => {
    stubFetch({ code: "nf", detail: "nf", request_id: "" }, 404);
    renderPage();
    expect(await screen.findByText(/not found|nf/i)).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "All-question overview" }),
    ).not.toBeInTheDocument();
  });

  it("lets the learner dispute a graded question and shows pending status", async () => {
    const fetchMock = stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Midterm" });

    // Question 1 is selected by default and has a grade to dispute.
    await userEvent.click(
      await screen.findByRole("button", { name: "Request a regrade" }),
    );
    await userEvent.type(
      screen.getByLabelText(/Why should this grade be reviewed/),
      "Rubric item 2 should have applied",
    );
    await userEvent.click(screen.getByRole("button", { name: "Submit request" }));

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(
        ([url, init]) =>
          url === "/api/v1/learner/courses/1/exams/11/regrade-requests/" &&
          (init as RequestInit | undefined)?.method === "POST",
      );
      expect(call).toBeTruthy();
      expect(JSON.parse(String((call![1] as RequestInit).body))).toEqual({
        question_id: 1,
        reason: "Rubric item 2 should have applied",
      });
    });
    expect(await screen.findAllByText("Pending")).toHaveLength(2);
    // The filed request's own text shows in the history entry.
    expect(
      await screen.findAllByText(/Rubric item 2 should have applied/),
    ).toHaveLength(2);
  });

  it("formats the release instant as course-timezone date-time", async () => {
    stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Midterm" });

    expect(screen.getByText(/Grades released Jan 31, 2026, 6:00 PM/)).toBeInTheDocument();
  });

  it("shows the resolution note and re-dispute after a resolution", async () => {
    const resolved = {
      ...EXAM_DETAIL,
      questions: EXAM_DETAIL.questions.map((q) =>
        q.id === 1
          ? {
              ...q,
              regrade_requests: [
                {
                  id: 4,
                  reason: "I think this was graded too harshly.",
                  status: "upheld",
                  resolution_note: "Rubric applied as written.",
                  created_at: "2026-11-21T00:00:00Z",
                  resolved_at: "2026-11-22T00:00:00Z",
                },
              ],
            }
          : q,
      ),
    };
    stubFetch(resolved);
    renderPage();
    await screen.findByRole("heading", { name: "Midterm" });

    expect(await screen.findAllByText("Upheld")).toHaveLength(2);
    expect(screen.getAllByText("Rubric applied as written.")).toHaveLength(2);
    expect(
      screen.getAllByText("Staff reviewed your request and kept the grade as it was."),
    ).toHaveLength(2);
    expect(
      screen.getByText("Current score for this item: 8.00 / 10.00 pts"),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/I think this was graded too harshly/)).toHaveLength(2);
    expect(screen.getAllByText(/Note from staff:/)).toHaveLength(2);
    expect(
      screen.getByText("Latest regrade request:"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Request another regrade" }),
    ).toBeInTheDocument();
  });

  it("keeps released feedback visible to observers without offering regrade actions", async () => {
    const observed = {
      ...EXAM_DETAIL,
      questions: EXAM_DETAIL.questions.map((q) =>
        q.id === 1
          ? {
              ...q,
              regrade_requests: [
                {
                  id: 4,
                  reason: "Please review this answer.",
                  status: "pending",
                  resolution_note: "",
                  created_at: "2026-11-21T00:00:00Z",
                  resolved_at: null,
                },
              ],
            }
          : q,
      ),
    };
    stubFetch(observed);
    renderPage("/learner/courses/1/exams/11", true);
    await screen.findByRole("heading", { name: "Midterm" });

    expect(screen.getAllByText("Pending")).toHaveLength(2);
    expect(screen.getAllByText("Please review this answer.")).toHaveLength(2);
    expect(
      screen.queryByRole("button", { name: /Request (another )?regrade/ }),
    ).not.toBeInTheDocument();
  });

  it("explains non-applicable question chips without relying on a tooltip", async () => {
    stubFetch({ ...EXAM_DETAIL, applicable_question_ids: [1, 2] });
    renderPage();
    await screen.findByRole("heading", { name: "Midterm" });

    expect(screen.getByText(/^Question 3: N\/A/)).toBeInTheDocument();
    expect(screen.getByText("(not on your exam version)")).toBeInTheDocument();
  });

  it("offers no dispute on ungraded or non-applicable questions", async () => {
    stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Midterm" });

    // Question 3 has no result — nothing to dispute.
    await userEvent.click(
      screen.getByRole("button", { name: /Question 3: —/ }),
    );
    await waitFor(() => {
      expect(screen.getByLabelText("Question")).toHaveValue("3");
    });
    expect(
      screen.queryByRole("button", { name: "Request a regrade" }),
    ).not.toBeInTheDocument();
  });
});

describe("LearnerExamPage — LA-01 transcript", () => {
  it("renders the extracted page-text transcript disclosure", async () => {
    stubFetch();
    renderPage();
    expect(
      await screen.findByRole("heading", { name: "Midterm" }),
    ).toBeInTheDocument();
    expect(
      await screen.findByText("Text transcript of the PDF"),
    ).toBeInTheDocument();
    expect(
      await screen.findByText("Midterm answers in plain text"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Page 1" }),
    ).toBeInTheDocument();
    const scrollRegion = screen.getByRole("region", {
      name: "Text transcript of the PDF",
    });
    expect(scrollRegion).toHaveAttribute("data-scroll-region");
    expect(scrollRegion).toContainElement(
      screen.getByText("Text transcript of the PDF"),
    );
  });
});
