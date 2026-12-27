import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CourseDetailPage } from "./CourseDetailPage";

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
  can_export_grades: true,
};

const ASSIGNMENT_BASE = {
  points_possible: "20.00",
  published: true,
  external_assignment_id: "ext",
  has_template: false,
  has_batches: false,
  has_confirmed_matches: false,
  has_outline: false,
  has_grades: false,
  has_code_project: false,
  has_pdf_assignment: false,
  has_quiz: false,
  unlock_at: null,
  due_at: null,
};

const ASSIGNMENTS = {
  results: [
    {
      ...ASSIGNMENT_BASE,
      id: "5",
      name: "Midterm",
      has_template: true,
      has_outline: true,
      has_batches: true,
    },
    { ...ASSIGNMENT_BASE, id: "6", name: "Quiz 1" },
    {
      ...ASSIGNMENT_BASE,
      id: "7",
      name: "Lab report",
      has_code_project: true,
      has_grades: true,
    },
    {
      ...ASSIGNMENT_BASE,
      id: "8",
      name: "Graded quiz",
      has_quiz: true,
      has_grades: true,
    },
  ],
  next: null,
};

const COURSES = {
  results: [
    { ...COURSE, id: "1", name: "Bio 101", role: "instructor" },
    { ...COURSE, id: "2", name: "Bio 102", role: "instructor" },
  ],
  next: null,
};

const EMPTY_EXAM_ATTENTION = [
  {
    assignment_id: 5,
    unresolved_batch_count: 0,
    unverified_packet_count: 0,
    eligible_count: 0,
    complete_count: 0,
    incomplete_count: 0,
    approval_state: "missing",
    export_failed_count: 0,
    export_uncertain_count: 0,
    needs_reexport_count: 0,
  },
];

const OTHER_COURSE_ASSIGNMENTS = {
  results: [
    {
      ...ASSIGNMENT_BASE,
      id: "21",
      name: "Final exam",
      has_template: true,
      has_outline: true,
      has_batches: true,
    },
    { ...ASSIGNMENT_BASE, id: "22", name: "Problem set" },
  ],
  next: null,
};

function stubFetch(
  duplicateResponse: unknown = {
    assignment_id: 6,
    questions: 4,
    template_copied: true,
    versions: 1,
  },
  courseRole = "instructor",
  course: unknown = COURSE,
  courseRows: unknown = COURSES,
  examAttention: unknown = EMPTY_EXAM_ATTENTION,
  assignmentRows: unknown = ASSIGNMENTS,
) {
  const requests: { url: string; method: string; body: unknown }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const parsed = init?.body && typeof init.body === "string" ? JSON.parse(init.body) : undefined;
    requests.push({ url, method, body: parsed });
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/courses/" && method === "GET") {
      return Promise.resolve(jsonResponse(courseRows));
    }
    if (url === "/api/v1/courses/2/assignments/" && method === "GET") {
      return Promise.resolve(jsonResponse(OTHER_COURSE_ASSIGNMENTS));
    }
    if (
      /^\/api\/v1\/courses\/1\/assignments\/\d+\/exam-duplicate\/$/.test(url) &&
      method === "POST"
    ) {
      return Promise.resolve(jsonResponse(duplicateResponse, 201));
    }
    if (url === "/api/v1/courses/1/" && method === "GET") {
      return Promise.resolve(
        jsonResponse({ ...(course as object), role: courseRole }),
      );
    }
    if (url === "/api/v1/courses/1/assignments/local/" && method === "POST") {
      return Promise.resolve(jsonResponse({ id: "42", name: "Final" }, 201));
    }
    if (url === "/api/v1/courses/1/exam-attention/" && method === "GET") {
      return Promise.resolve(jsonResponse(examAttention));
    }
    if (url === "/api/v1/courses/1/assignments/" && method === "GET") {
      return Promise.resolve(jsonResponse(assignmentRows));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/courses/1/exams"]}>
      <Routes>
        <Route path="/courses/:courseId/exams" element={<CourseDetailPage />} />
        <Route
          path="/courses/:courseId/exams/:assignmentId/exam-template"
          element={<div>Exam template</div>}
        />
        <Route
          path="/courses/:courseId/exams/:assignmentId/outline"
          element={<div>Outline editor</div>}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("CourseDetailPage exams", () => {
  it("lists exam-mapped assignments and shows Duplicate for instructors", async () => {
    stubFetch();
    renderPage();
    expect(await screen.findByText("Midterm")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Exams", level: 1 })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Exam" })).toHaveClass("whitespace-nowrap");
    expect(screen.getByRole("columnheader", { name: "Points" })).toHaveClass("whitespace-nowrap");
    expect(screen.getByRole("columnheader", { name: "Actions" })).toBeInTheDocument();
    expect(screen.getByText("Midterm").closest("td")).toHaveClass("whitespace-nowrap");
    expect(screen.getByText("20.00 pts").closest("td")).toHaveClass("whitespace-nowrap");
    // Graded quizzes and code projects are not listed as zero-row exams.
    expect(screen.queryByText("Quiz 1")).not.toBeInTheDocument();
    expect(screen.queryByText("Lab report")).not.toBeInTheDocument();
    expect(screen.queryByText("Graded quiz")).not.toBeInTheDocument();
    const duplicate = screen.getByRole("button", { name: "Duplicate / import" });
    const create = screen.getByRole("button", { name: "New exam" });
    expect(duplicate.compareDocumentPosition(create) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("links the exam name to the furthest enabled phase", async () => {
    stubFetch();
    renderPage();
    const link = await screen.findByRole("link", { name: "Midterm" });
    expect(link).toHaveAttribute(
      "href",
      "/courses/1/exams/5/verify-matches",
    );
  });

  it("shows textual exam attention counts and a next-step action", async () => {
    stubFetch(undefined, "instructor", COURSE, COURSES, [
      {
        assignment_id: 5,
        unresolved_batch_count: 1,
        unverified_packet_count: 2,
        eligible_count: 5,
        complete_count: 3,
        incomplete_count: 2,
        approval_state: "stale",
        export_failed_count: 1,
        export_uncertain_count: 1,
        needs_reexport_count: 2,
      },
    ]);
    renderPage();

    expect(
      await screen.findByRole("link", { name: "1 scan batch awaiting processing or failed" }),
    ).toHaveAttribute("href", "/courses/1/exams/5/scan-batches");
    expect(
      screen.getByRole("link", { name: "2 unverified packet matches" }),
    ).toHaveAttribute("href", "/courses/1/exams/5/verify-matches");
    expect(
      screen.getByRole("link", { name: "3 of 5 eligible submissions fully graded" }),
    ).toHaveAttribute("href", "/courses/1/assignments/5/grading-matrix");
    expect(
      screen.getByRole("link", { name: "1 export write needs reconciliation" }),
    ).toHaveAttribute("href", "/courses/1/assignments/5/review");
    expect(screen.getByText("1 export write failed")).toBeInTheDocument();
    expect(screen.getByText("2 exported grades changed")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Next: resolve scan batch blockers" }),
    ).toHaveAttribute("href", "/courses/1/exams/5/scan-batches");
  });

  it("uses instructor-only approval wording for instructors and neutral wording for TAs", async () => {
    const attention = [
      {
        assignment_id: 5,
        unresolved_batch_count: 0,
        unverified_packet_count: 0,
        eligible_count: 2,
        complete_count: 2,
        incomplete_count: 0,
        approval_state: "missing",
        export_failed_count: 0,
        export_uncertain_count: 0,
        needs_reexport_count: 0,
      },
    ];
    const gradedAssignments = {
      ...ASSIGNMENTS,
      results: ASSIGNMENTS.results.map((a) =>
        a.id === "5" ? { ...a, has_grades: true } : a,
      ),
    };

    stubFetch(undefined, "instructor", COURSE, COURSES, attention, gradedAssignments);
    const { unmount } = renderPage();
    expect(
      await screen.findByRole("link", { name: "Next: review and approve grades" }),
    ).toBeInTheDocument();
    unmount();

    stubFetch(
      undefined,
      "ta",
      { ...COURSE, can_export_grades: false },
      { results: [{ ...COURSE, id: "1", role: "ta" }], next: null },
      attention,
      gradedAssignments,
    );
    renderPage();
    expect(
      await screen.findByRole("link", { name: "Next: instructor review approval is needed" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Next: review and approve grades" }),
    ).not.toBeInTheDocument();
  });

  it("uses export-capability wording for failed export follow-up", async () => {
    const attention = [
      {
        assignment_id: 5,
        unresolved_batch_count: 0,
        unverified_packet_count: 0,
        eligible_count: 2,
        complete_count: 2,
        incomplete_count: 0,
        approval_state: "current",
        export_failed_count: 1,
        export_uncertain_count: 0,
        needs_reexport_count: 0,
      },
    ];

    stubFetch(undefined, "instructor", COURSE, COURSES, attention);
    const { unmount } = renderPage();
    expect(
      await screen.findByRole("link", { name: "Next: retry failed exports" }),
    ).toBeInTheDocument();
    unmount();

    stubFetch(
      undefined,
      "ta",
      { ...COURSE, can_export_grades: false },
      { results: [{ ...COURSE, id: "1", role: "ta" }], next: null },
      attention,
    );
    renderPage();
    expect(
      await screen.findByRole("link", {
        name: "Next: failed exports await export-permitted staff",
      }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Next: retry failed exports" }),
    ).not.toBeInTheDocument();
  });

  it("shows exam creation and template links and keeps package import available to a TA", async () => {
    stubFetch(undefined, "ta", COURSE, {
      results: [{ ...COURSE, id: "1", role: "ta" }],
      next: null,
    });
    renderPage();
    expect(await screen.findByText("Midterm")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));
    expect(screen.getByText("Import from a CornMark package file instead")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New exam" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Template (completed)" })).toHaveAttribute(
      "href",
      "/courses/1/exams/5/exam-template",
    );
    expect(screen.getByRole("link", { name: "Batches (completed)" })).toHaveAttribute(
      "href",
      "/courses/1/exams/5/scan-batches",
    );
    expect(screen.getByRole("link", { name: "Matches (current step)" })).toHaveAttribute(
      "href",
      "/courses/1/exams/5/verify-matches",
    );
    expect(screen.getByRole("link", { name: "Midterm" })).toHaveAttribute(
      "href",
      "/courses/1/exams/5/verify-matches",
    );
  });

  it("lets a TA duplicate from another course they instruct into the current course", async () => {
    const requests = stubFetch(undefined, "ta", COURSE, {
      results: [
        { ...COURSE, id: "1", name: "Bio 101", role: "ta" },
        { ...COURSE, id: "2", name: "Bio 102", role: "instructor" },
      ],
      next: null,
    });
    renderPage();
    expect(await screen.findByText("Midterm")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));

    const sourceCourse = screen.getByLabelText("Source course") as HTMLSelectElement;
    expect(sourceCourse.value).toBe("2");
    expect(Array.from(sourceCourse.options).map((o) => o.value)).toEqual(["2"]);
    const targetCourse = screen.getByLabelText("Target course") as HTMLSelectElement;
    expect(targetCourse.value).toBe("1");
    expect(Array.from(targetCourse.options).map((o) => o.value)).toEqual(["1", "2"]);

    const sourceSelect = (await screen.findByLabelText(/Exam to copy/)) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceSelect.options).some((o) => o.value === "21")).toBe(true),
    );
    fireEvent.change(sourceSelect, { target: { value: "21" } });
    const targetSelect = screen.getByLabelText("LMS assignment") as HTMLSelectElement;
    fireEvent.change(targetSelect, { target: { value: "6" } });
    fireEvent.click(screen.getByRole("button", { name: "Duplicate exam" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/assignments/6/exam-duplicate/" &&
            r.method === "POST" &&
            (r.body as { source_assignment_id?: number }).source_assignment_id === 21,
        ),
      ).toBe(true),
    );
  });

  it("duplicates an exam within the same course and opens the template", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Midterm");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));
    expect(screen.getByRole("dialog", { name: "Duplicate an exam" })).toHaveAttribute(
      "aria-modal",
      "true",
    );
    const sourceSelect = (await screen.findByLabelText(/Exam to copy/)) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceSelect.options).some((o) => o.value === "5")).toBe(true),
    );
    fireEvent.change(sourceSelect, { target: { value: "5" } });
    const targetSelect = screen.getByLabelText("LMS assignment") as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(targetSelect.options).some((o) => o.value === "6")).toBe(true),
    );
    fireEvent.change(targetSelect, { target: { value: "6" } });
    fireEvent.click(screen.getByRole("button", { name: "Duplicate exam" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/assignments/6/exam-duplicate/" &&
            r.method === "POST",
        ),
      ).toBe(true),
    );
    const post = requests.find((r) => r.url.endsWith("/exam-duplicate/"));
    expect(post?.body).toEqual({ source_assignment_id: 5 });
    expect(await screen.findByText("Exam template")).toBeInTheDocument();
  });

  it("navigates to the outline when no template was copied", async () => {
    const requests0 = stubFetch({
      assignment_id: 6,
      questions: 4,
      template_copied: false,
      versions: 0,
    });
    renderPage();
    await screen.findByText("Midterm");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));
    const sourceSelect = (await screen.findByLabelText(/Exam to copy/)) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceSelect.options).some((o) => o.value === "5")).toBe(true),
    );
    fireEvent.change(sourceSelect, { target: { value: "5" } });
    const targetSelect = screen.getByLabelText("LMS assignment") as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(targetSelect.options).some((o) => o.value === "6")).toBe(true),
    );
    fireEvent.change(targetSelect, { target: { value: "6" } });
    fireEvent.click(screen.getByRole("button", { name: "Duplicate exam" }));
    await waitFor(() =>
      expect(
        requests0.some(
          (r) => r.url.endsWith("/exam-duplicate/") && r.method === "POST",
        ),
      ).toBe(true),
    );
    expect(await screen.findByText("Outline editor")).toBeInTheDocument();
  });

  it("duplicates an exam from another course", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Midterm");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));
    const sourceCourse = (await screen.findByLabelText("Source course")) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceCourse.options).some((o) => o.value === "2")).toBe(true),
    );
    fireEvent.change(sourceCourse, { target: { value: "2" } });
    const sourceSelect = (await screen.findByLabelText(/Exam to copy/)) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceSelect.options).some((o) => o.value === "21")).toBe(true),
    );
    // Only exam-mapped assignments appear as sources.
    expect(
      Array.from(sourceSelect.options).some((o) => o.value === "22"),
    ).toBe(false);
    fireEvent.change(sourceSelect, { target: { value: "21" } });
    const targetSelect = screen.getByLabelText("LMS assignment") as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(targetSelect.options).some((o) => o.value === "6")).toBe(true),
    );
    fireEvent.change(targetSelect, { target: { value: "6" } });
    fireEvent.click(screen.getByRole("button", { name: "Duplicate exam" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/assignments/6/exam-duplicate/" &&
            r.method === "POST",
        ),
      ).toBe(true),
    );
    const post = requests.find((r) => r.url.endsWith("/exam-duplicate/"));
    expect(post?.body).toEqual({ source_assignment_id: 21 });
  });

  it("creates a new CornMark assignment in the exam dialog on a disconnected course", async () => {
    const requests = stubFetch(undefined, "instructor", {
      ...COURSE,
      has_lms: false,
      lms_provider: null,
    });
    renderPage();
    await screen.findByText("Midterm");
    fireEvent.click(screen.getByRole("button", { name: "New exam" }));
    expect(screen.getByRole("dialog", { name: "New exam" })).toHaveAttribute(
      "aria-modal",
      "true",
    );
    // Disconnected courses default to a new CornMark assignment.
    await screen.findByLabelText("Assignment name");
    fireEvent.change(screen.getByLabelText("Assignment name"), {
      target: { value: "Final exam" },
    });
    fireEvent.change(screen.getByLabelText("Points possible"), {
      target: { value: "100" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Continue to template" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/assignments/local/" &&
            r.method === "POST" &&
            (r.body as { name?: string })?.name === "Final exam",
        ),
      ).toBe(true),
    );
    expect(await screen.findByText("Exam template")).toBeInTheDocument();
  });

  it("disables already-mapped and code-project target assignments", async () => {
    stubFetch();
    renderPage();
    await screen.findByText("Midterm");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));
    const sourceSelect = (await screen.findByLabelText(/Exam to copy/)) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceSelect.options).some((o) => o.value === "5")).toBe(true),
    );
    expect(Array.from(sourceSelect.options).some((o) => o.value === "7")).toBe(false);
    expect(Array.from(sourceSelect.options).some((o) => o.value === "8")).toBe(false);
    fireEvent.change(sourceSelect, { target: { value: "5" } });
    const targetSelect = screen.getByLabelText("LMS assignment") as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(targetSelect.options).some((o) => o.value === "6")).toBe(true),
    );
    const exam = Array.from(targetSelect.options).find((o) => o.value === "5");
    expect(exam?.disabled).toBe(true);
    expect(exam?.textContent).toContain("already an exam");
    const project = Array.from(targetSelect.options).find((o) => o.value === "7");
    expect(project?.disabled).toBe(true);
    expect(project?.textContent).toContain("already a project");
    const free = Array.from(targetSelect.options).find((o) => o.value === "6");
    expect(free?.disabled).toBe(false);
  });

  it("duplicates an exam into a new CornMark assignment on a disconnected course", async () => {
    const disconnectedCourse = { ...COURSE, has_lms: false, lms_provider: null };
    const requests = stubFetch(
      { assignment_id: 42, questions: 4, template_copied: true, versions: 1 },
      "instructor",
      disconnectedCourse,
      { results: [disconnectedCourse], next: null },
    );
    renderPage();
    await screen.findByText("Midterm");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));

    const sourceSelect = (await screen.findByLabelText(/Exam to copy/)) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceSelect.options).some((o) => o.value === "5")).toBe(true),
    );
    fireEvent.change(sourceSelect, { target: { value: "5" } });

    const targetSelect = screen.getByLabelText("Assignment") as HTMLSelectElement;
    expect(screen.queryByLabelText("LMS assignment")).not.toBeInTheDocument();
    await waitFor(() =>
      expect(Array.from(targetSelect.options).some((o) => o.value === "6")).toBe(true),
    );
    fireEvent.change(screen.getByLabelText("Assignment name"), {
      target: { value: "Copied final exam" },
    });
    fireEvent.change(screen.getByLabelText("Points possible"), {
      target: { value: "100" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Duplicate exam" }));

    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/assignments/local/" &&
            r.method === "POST" &&
            (r.body as { name?: string }).name === "Copied final exam",
        ),
      ).toBe(true),
    );
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/assignments/42/exam-duplicate/" &&
            r.method === "POST" &&
            (r.body as { source_assignment_id?: number }).source_assignment_id === 5,
        ),
      ).toBe(true),
    );
    expect(await screen.findByText("Exam template")).toBeInTheDocument();
  });
});
