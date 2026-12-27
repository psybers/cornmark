import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PdfAssignmentsPage } from "./PdfAssignmentsPage";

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

const PDF_LIST_ITEM = {
  id: 7,
  assignment_id: 5,
  assignment_name: "Lab report",
  points_possible: "25.00",
  open_at: null,
  due_at: null,
  effective_open_at: null,
  effective_due_at: "2026-03-01T06:59:00Z",
  group_submissions: true,
  group_max_size: 3,
  state: "published",
  revision: 2,
  published: true,
  submitted_count: 2,
  enrolled_count: 5,
};

const ASSIGNMENTS = {
  results: [
    {
      id: "5",
      name: "Lab report",
      points_possible: "25.00",
      published: true,
      external_assignment_id: "ext-5",
      has_template: false,
      has_code_project: false,
      has_pdf_assignment: true,
      has_batches: false,
      has_confirmed_matches: false,
      has_grades: false,
      unlock_at: "2026-02-01T10:00:00Z",
      due_at: "2026-02-10T23:59:00Z",
    },
    {
      id: "6",
      name: "Problem set",
      points_possible: "20.00",
      published: true,
      external_assignment_id: "ext-6",
      has_template: false,
      has_code_project: false,
      has_pdf_assignment: false,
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
      has_template: true,
      has_code_project: false,
      has_pdf_assignment: false,
      has_batches: false,
      has_confirmed_matches: false,
      has_grades: false,
      unlock_at: null,
      due_at: null,
    },
    {
      id: "8",
      name: "Project 1",
      points_possible: "10.00",
      published: true,
      external_assignment_id: "ext-8",
      has_template: false,
      has_code_project: true,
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
      name: "Weekly Quiz",
      points_possible: "5.00",
      published: true,
      external_assignment_id: "ext-9",
      has_template: false,
      has_code_project: false,
      has_pdf_assignment: false,
      has_quiz: true,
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

const OTHER_COURSE_PDFS = [
  {
    ...PDF_LIST_ITEM,
    id: 70,
    assignment_id: 20,
    assignment_name: "Instructor assignment",
  },
];

const OTHER_COURSE_ASSIGNMENTS = {
  results: [
    {
      ...ASSIGNMENTS.results[0],
      id: "20",
      name: "Instructor assignment",
      has_pdf_assignment: true,
    },
  ],
  next: null,
};

function stubFetch(
  onPost?: (body: unknown) => Response,
  pdfs: unknown[] = [PDF_LIST_ITEM],
  course: unknown = COURSE,
  courseRows: unknown = COURSES,
  assignments: unknown = ASSIGNMENTS,
) {
  const requests: { url: string; method: string; body: unknown }[] = [];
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
    if (url === "/api/v1/courses/1/" && method === "GET") {
      return Promise.resolve(jsonResponse(course));
    }
    if (url === "/api/v1/courses/2/pdf-assignments/" && method === "GET") {
      return Promise.resolve(jsonResponse(OTHER_COURSE_PDFS));
    }
    if (url === "/api/v1/courses/2/assignments/" && method === "GET") {
      return Promise.resolve(jsonResponse(OTHER_COURSE_ASSIGNMENTS));
    }
    if (url === "/api/v1/courses/1/assignments/local/" && method === "POST") {
      return Promise.resolve(jsonResponse({ id: "42", name: "New PDF" }, 201));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/duplicate/" && method === "POST") {
      return Promise.resolve(jsonResponse({ id: 11, assignment_id: 6 }, 201));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/" && method === "GET") {
      return Promise.resolve(jsonResponse(pdfs));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/" && method === "POST") {
      return Promise.resolve(
        onPost ? onPost(parsed) : jsonResponse({ id: 9, assignment_id: 6 }, 201),
      );
    }
    if (url === "/api/v1/courses/1/assignments/" && method === "GET") {
      return Promise.resolve(jsonResponse(assignments));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderPage(path = "/courses/1/assignments") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/courses/:courseId/assignments" element={<PdfAssignmentsPage />} />
        <Route
          path="/courses/:courseId/assignments/:assignmentId"
          element={<div>assignment detail</div>}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("PdfAssignmentsPage", () => {
  it("lists assignments with the Assignments tab active", async () => {
    stubFetch();
    renderPage();
    expect(await screen.findByText("Lab report")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Assignments", level: 1 })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Actions" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Assignment" })).toHaveClass("whitespace-nowrap");
    expect(screen.getByRole("columnheader", { name: "Points" })).toHaveClass("whitespace-nowrap");
    expect(screen.getByText("Lab report").closest("td")).toHaveClass("whitespace-nowrap");
    expect(screen.getByText("25.00 pts")).toBeInTheDocument();
    expect(screen.getByText("25.00 pts").closest("td")).toHaveClass("whitespace-nowrap");
    // Fixture's effective due date is in the past, so the badge shows Closed.
    expect(screen.getByText("Closed")).toBeInTheDocument();
    expect(screen.getByText("2 / 5")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Outline (current step)" }),
    ).toHaveAttribute("href", "/courses/1/assignments/5/outline");
    expect(
      screen.getByRole("link", { name: "Submissions" }),
    ).toHaveAttribute("href", "/courses/1/assignments/5/submissions");
    // Assignment 5 has no outline/grades yet, so those phase links are disabled.
    expect(screen.getByText("Grading")).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByText("Review")).toHaveAttribute("aria-disabled", "true");
    // The blocker phase's remediation is persistent visible text, not a
    // `title` tooltip; the transitively locked Review phase does not repeat
    // its own hint as visible noise.
    expect(screen.getByText("Set up the outline")).toBeInTheDocument();
    expect(screen.queryByText("Save at least one grade")).not.toBeInTheDocument();
    expect(
      screen.getByText("(locked: complete the earlier phases first)"),
    ).toBeInTheDocument();
    expect(screen.getByText("Grading")).not.toHaveAttribute("title");
    expect(screen.getByText("Review")).not.toHaveAttribute("title");
  });

  it("locks grading until a submission exists even with the outline set", async () => {
    const outlinedAssignments = {
      results: (ASSIGNMENTS.results as Record<string, unknown>[]).map((a) => ({
        ...a,
        has_outline: true,
        has_submissions: false,
        has_grades: false,
      })),
      next: null,
    };
    stubFetch(undefined, [PDF_LIST_ITEM], COURSE, COURSES, outlinedAssignments);
    renderPage();
    expect(await screen.findByText("Lab report")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Submissions (current step)" })).toBeInTheDocument();
    expect(screen.getByText("Grading")).toHaveAttribute("aria-disabled", "true");
    // With setup complete, the blocker is the missing learner work.
    expect(screen.getByText("Receive a submission")).toBeInTheDocument();
    expect(screen.queryByText("Set up the outline")).not.toBeInTheDocument();
  });

  it("creates an assignment linked to an existing LMS assignment", async () => {
    const requests = stubFetch((body) => jsonResponse({ id: 9, ...(body as object) }, 201), []);
    renderPage();
    await screen.findByText("No assignments yet");
    fireEvent.click(screen.getByRole("button", { name: "New assignment" }));
    expect(screen.getByRole("dialog", { name: "New assignment" })).toHaveAttribute(
      "aria-modal",
      "true",
    );
    fireEvent.change(screen.getByLabelText(/LMS assignment/), {
      target: { value: "6" },
    });
    fireEvent.click(screen.getByRole("checkbox", { name: "Group submissions" }));
    fireEvent.change(screen.getByLabelText("Max group size"), { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "Create assignment" }));
    await waitFor(() =>
      expect(
        requests.some((r) => r.url.endsWith("/pdf-assignments/") && r.method === "POST"),
      ).toBe(true),
    );
    const post = requests.find((r) => r.method === "POST");
    expect(post?.body).toMatchObject({
      assignment_id: 6,
      group_submissions: true,
      group_max_size: 4,
      submission_format: "variable",
    });
    expect(await screen.findByText("assignment detail")).toBeInTheDocument();
  });

  it("creates a fixed-length assignment when that format is chosen", async () => {
    const requests = stubFetch((body) => jsonResponse({ id: 9, ...(body as object) }, 201), []);
    renderPage();
    await screen.findByText("No assignments yet");
    fireEvent.click(screen.getByRole("button", { name: "New assignment" }));
    fireEvent.change(screen.getByLabelText(/LMS assignment/), {
      target: { value: "6" },
    });
    fireEvent.click(screen.getByRole("radio", { name: /Fixed length/ }));
    fireEvent.click(screen.getByRole("button", { name: "Create assignment" }));
    await waitFor(() =>
      expect(
        requests.some((r) => r.url.endsWith("/pdf-assignments/") && r.method === "POST"),
      ).toBe(true),
    );
    const post = requests.find((r) => r.method === "POST");
    expect(post?.body).toMatchObject({
      assignment_id: 6,
      submission_format: "fixed",
    });
  });

  it("creates an assignment with a new CornMark assignment on a disconnected course", async () => {
    const requests = stubFetch(undefined, [], {
      ...COURSE,
      has_lms: false,
      lms_provider: null,
    });
    renderPage();
    await screen.findByText("No assignments yet");
    fireEvent.click(screen.getByRole("button", { name: "New assignment" }));
    // Disconnected courses default to a new CornMark assignment.
    expect(await screen.findByLabelText("Assignment name")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Assignment name"), {
      target: { value: "Take-home set" },
    });
    fireEvent.change(screen.getByLabelText("Points possible"), {
      target: { value: "30" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create assignment" }));
    await waitFor(() => {
      const localPost = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/assignments/local/" &&
          r.method === "POST",
      );
      expect(localPost?.body).toEqual({
        name: "Take-home set",
        points_possible: "30",
      });
      const post = requests.find(
        (r) => r.url === "/api/v1/courses/1/pdf-assignments/" && r.method === "POST",
      );
      expect(post?.body).toMatchObject({ assignment_id: 42 });
    });
    expect(await screen.findByText("assignment detail")).toBeInTheDocument();
  });

  it("prefills open/due dates from the selected LMS assignment", async () => {
    stubFetch(undefined, []);
    renderPage();
    await screen.findByText("No assignments yet");
    fireEvent.click(screen.getByRole("button", { name: "New assignment" }));
    const openInput = screen.getByLabelText(/Opens at/) as HTMLInputElement;
    const dueInput = screen.getByLabelText(/Due at/) as HTMLInputElement;
    fireEvent.change(screen.getByLabelText(/LMS assignment/), {
      target: { value: "6" },
    });
    // Course tz America/Denver: 10:00Z -> 03:00 MST, 23:59Z -> 16:59 MST.
    expect(openInput.value).toBe("2026-02-01T03:00");
    expect(dueInput.value).toBe("2026-02-10T16:59");
  });

  it("opens the create form with the assignment preselected via query params", async () => {
    stubFetch(undefined, []);
    renderPage("/courses/1/assignments?new=1&assignment=6");
    await screen.findByText("No assignments yet");
    const select = (await screen.findByLabelText(
      /LMS assignment/,
    )) as HTMLSelectElement;
    expect(select.value).toBe("6");
    // LMS dates are prefilled in the course timezone like a manual pick.
    expect((screen.getByLabelText(/Opens at/) as HTMLInputElement).value).toBe(
      "2026-02-01T03:00",
    );
    expect((screen.getByLabelText(/Due at/) as HTMLInputElement).value).toBe(
      "2026-02-10T16:59",
    );
  });

  it("does not preselect an already-mapped assignment via query params", async () => {
    stubFetch(undefined, []);
    renderPage("/courses/1/assignments?new=1&assignment=7");
    await screen.findByText("No assignments yet");
    const select = (await screen.findByLabelText(
      /LMS assignment/,
    )) as HTMLSelectElement;
    expect(select.value).toBe("");
  });

  it("disables assignments already used by exams, projects, quizzes, or PDF profiles", async () => {
    stubFetch();
    renderPage();
    await screen.findByText("Lab report");
    fireEvent.click(screen.getByRole("button", { name: "New assignment" }));
    const select = screen.getByLabelText(/LMS assignment/) as HTMLSelectElement;
    const byId = (v: string) => Array.from(select.options).find((o) => o.value === v);
    expect(byId("5")?.disabled).toBe(true);
    expect(byId("5")?.textContent).toContain("already a direct-upload assignment");
    expect(byId("7")?.disabled).toBe(true);
    expect(byId("7")?.textContent).toContain("already an exam");
    expect(byId("8")?.disabled).toBe(true);
    expect(byId("8")?.textContent).toContain("already a project");
    expect(byId("9")?.disabled).toBe(true);
    expect(byId("9")?.textContent).toContain("already a quiz");
    expect(byId("6")?.disabled).toBe(false);
  });

  it("requires a max group size when group submissions are enabled", async () => {
    const requests = stubFetch(undefined, []);
    renderPage();
    await screen.findByText("No assignments yet");
    fireEvent.click(screen.getByRole("button", { name: "New assignment" }));
    fireEvent.change(screen.getByLabelText(/LMS assignment/), {
      target: { value: "6" },
    });
    fireEvent.click(screen.getByRole("checkbox", { name: "Group submissions" }));
    fireEvent.click(screen.getByRole("button", { name: "Create assignment" }));
    expect(
      await screen.findByText(/whole-number maximum group size/),
    ).toBeInTheDocument();
    const maxGroupSize = screen.getByLabelText("Max group size");
    expect(maxGroupSize).toHaveAttribute("aria-invalid", "true");
    expect(maxGroupSize).toHaveAccessibleDescription(/whole-number maximum group size/);
    expect(
      requests.some((r) => r.url.endsWith("/pdf-assignments/") && r.method === "POST"),
    ).toBe(false);
  });
  it("renders Duplicate left of New assignment and duplicates within the course", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Lab report");
    const duplicate = screen.getByRole("button", { name: "Duplicate / import" });
    const create = screen.getByRole("button", { name: "New assignment" });
    expect(duplicate.compareDocumentPosition(create) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    fireEvent.click(duplicate);
    expect(screen.getByRole("dialog", { name: "Duplicate an assignment" })).toBeInTheDocument();
    const sourceSelect = (await screen.findByLabelText(/Assignment to copy/)) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceSelect.options).some((o) => o.value === "7")).toBe(true),
    );
    fireEvent.change(sourceSelect, { target: { value: "7" } });
    const targetSelect = screen.getByLabelText("LMS assignment") as HTMLSelectElement;
    fireEvent.change(targetSelect, { target: { value: "6" } });
    fireEvent.click(screen.getByRole("button", { name: "Duplicate assignment" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) => r.url === "/api/v1/courses/1/pdf-assignments/duplicate/" && r.method === "POST",
        ),
      ).toBe(true),
    );
    const post = requests.find((r) => r.url.endsWith("/duplicate/"));
    expect(post?.body).toEqual({ source_pdf_assignment_id: 7, assignment_id: 6 });
    expect(await screen.findByText("assignment detail")).toBeInTheDocument();
  });

  it("keeps assignment package import available to a TA with no instructor roles", async () => {
    stubFetch(undefined, [PDF_LIST_ITEM], { ...COURSE, role: "ta" }, {
      results: [{ ...COURSE, id: "1", role: "ta" }],
      next: null,
    });
    renderPage();
    await screen.findByText("Lab report");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));
    expect(screen.getByText("Import from a CornMark package file instead")).toBeInTheDocument();
  });

  it("lets a TA duplicate from another course they instruct", async () => {
    const requests = stubFetch(undefined, [PDF_LIST_ITEM], { ...COURSE, role: "ta" }, {
      results: [
        { ...COURSE, id: "1", name: "Bio 101", role: "ta" },
        { ...COURSE, id: "2", name: "Bio 102", role: "instructor" },
      ],
      next: null,
    });
    renderPage();
    await screen.findByText("Lab report");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));

    const sourceCourse = screen.getByLabelText("Source course") as HTMLSelectElement;
    expect(sourceCourse.value).toBe("2");
    expect(Array.from(sourceCourse.options).map((o) => o.value)).toEqual(["2"]);
    const targetCourse = screen.getByLabelText("Target course") as HTMLSelectElement;
    expect(targetCourse.value).toBe("1");

    const sourceSelect = (await screen.findByLabelText(/Assignment to copy/)) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceSelect.options).some((o) => o.value === "70")).toBe(true),
    );
    fireEvent.change(sourceSelect, { target: { value: "70" } });
    const targetSelect = screen.getByLabelText("LMS assignment") as HTMLSelectElement;
    fireEvent.change(targetSelect, { target: { value: "6" } });
    fireEvent.click(screen.getByRole("button", { name: "Duplicate assignment" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/pdf-assignments/duplicate/" &&
            r.method === "POST" &&
            (r.body as { source_pdf_assignment_id?: number }).source_pdf_assignment_id === 70,
        ),
      ).toBe(true),
    );
  });


  it("duplicates an assignment into a new CornMark assignment on a disconnected course", async () => {
    const disconnectedCourse = { ...COURSE, has_lms: false, lms_provider: null };
    const requests = stubFetch(undefined, [PDF_LIST_ITEM], disconnectedCourse, {
      results: [disconnectedCourse],
      next: null,
    });
    renderPage();
    await screen.findByText("Lab report");
    fireEvent.click(screen.getByRole("button", { name: "Duplicate / import" }));

    const sourceSelect = (await screen.findByLabelText(/Assignment to copy/)) as HTMLSelectElement;
    await waitFor(() =>
      expect(Array.from(sourceSelect.options).some((o) => o.value === "7")).toBe(true),
    );
    fireEvent.change(sourceSelect, { target: { value: "7" } });

    const targetSelect = screen.getByLabelText("Assignment") as HTMLSelectElement;
    expect(screen.queryByLabelText("LMS assignment")).not.toBeInTheDocument();
    await waitFor(() =>
      expect(Array.from(targetSelect.options).some((o) => o.value === "6")).toBe(true),
    );
    fireEvent.change(screen.getByLabelText("Assignment name"), {
      target: { value: "Copied lab report" },
    });
    fireEvent.change(screen.getByLabelText("Points possible"), {
      target: { value: "40" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Duplicate assignment" }));

    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/assignments/local/" &&
            r.method === "POST" &&
            (r.body as { name?: string }).name === "Copied lab report",
        ),
      ).toBe(true),
    );
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/pdf-assignments/duplicate/" &&
            r.method === "POST" &&
            (r.body as { assignment_id?: number }).assignment_id === 42,
        ),
      ).toBe(true),
    );
    expect(await screen.findByText("assignment detail")).toBeInTheDocument();
  });
});
