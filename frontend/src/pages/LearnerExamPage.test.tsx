import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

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
  const fetchMock = vi.fn().mockImplementation((url: string) => {
    if (url === "/api/v1/learner/courses/1/exams/11/") {
      return Promise.resolve(jsonResponse(detail, status));
    }
    return Promise.resolve(
      jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderPage(entry = "/learner/courses/1/exams/11") {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route
          path="/learner/courses/:courseId/exams/:assignmentId"
          element={<LearnerExamPage />}
        />
        <Route
          path="/learner/courses/:courseId/code-projects"
          element={<div>coursework</div>}
        />
      </Routes>
    </MemoryRouter>,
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
    expect(screen.getByText(/Partial score:/)).toHaveTextContent("13.00");
    expect(screen.getByText(/not all questions graded/)).toBeInTheDocument();

    // Per-question strip shows scores for graded questions.
    expect(
      screen.getByRole("button", { name: /Question 1: 8\.00/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Question 3: —/ }),
    ).toBeInTheDocument();

    // The PDF pane loads the learner file endpoint.
    await waitFor(() => {
      const doc = screen.getByTestId("pdf-document");
      expect(doc.getAttribute("data-file")).toBe(
        "/api/v1/learner/courses/1/exams/11/files/101/",
      );
    });

    // Selected question panel shows rubric items and comment.
    expect(await screen.findByText("Setup")).toBeInTheDocument();
    expect(screen.getByText("Good work overall.")).toBeInTheDocument();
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
      screen.queryByText("Good work overall."),
    ).not.toBeInTheDocument();
    expect(await screen.findByText("Adjustment: -1.00")).toBeInTheDocument();
  });

  it("shows an empty state when the learner has no submitted work", async () => {
    stubFetch({ ...EXAM_DETAIL, version: null, files: [], total: null });
    renderPage();
    expect(await screen.findByText("No submitted work")).toBeInTheDocument();
  });

  it("surfaces the 404 when grades are not released", async () => {
    stubFetch({ code: "nf", detail: "nf", request_id: "" }, 404);
    renderPage();
    expect(await screen.findByText(/not found|nf/i)).toBeInTheDocument();
  });
});
