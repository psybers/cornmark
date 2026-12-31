import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CourseNav } from "./CourseNav";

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
  open_at: null,
  due_at: null,
  effective_open_at: null,
  effective_due_at: null,
  group_submissions: false,
  group_max_size: null,
  description: "",
  revision: 1,
  can_delete: true,
  submission_format: "fixed",
};

function assignment(overrides: Record<string, unknown>) {
  return {
    id: "5",
    name: "Lab report",
    points_possible: "25.00",
    published: true,
    has_template: false,
    has_batches: false,
    has_confirmed_matches: false,
    has_outline: false,
    has_grades: false,
    grading_complete: false,
    has_submissions: false,
    has_code_project: false,
    has_pdf_assignment: false,
    has_quiz: false,
    ...overrides,
  };
}

function stubApi({
  assignments = [],
  pdfs = [PDF],
  pdf = PDF,
  course = COURSE,
  quizState = "draft",
  projectState = "draft",
}: {
  assignments?: unknown[];
  pdfs?: unknown[];
  pdf?: unknown;
  course?: typeof COURSE;
  quizState?: string;
  projectState?: string;
} = {}) {
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input : input.toString();
    if (url === "/api/v1/courses/1/") {
      return Promise.resolve(jsonResponse(course));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/") {
      return Promise.resolve(jsonResponse(pdf));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/") {
      return Promise.resolve(jsonResponse(pdfs));
    }
    if (url === "/api/v1/courses/1/quizzes/7/") {
      return Promise.resolve(jsonResponse({ id: 7, assignment_id: 5, assignment_name: "Test quiz", state: quizState }));
    }
    if (url === "/api/v1/courses/1/code-projects/4/") {
      return Promise.resolve(jsonResponse({ id: 4, assignment_id: 5, assignment_name: "Program 1", state: projectState }));
    }
    if (url === "/api/v1/courses/1/assignments/") {
      return Promise.resolve(
        jsonResponse({ count: assignments.length, next: null, previous: null, results: assignments }),
      );
    }
    const detailMatch = /^\/api\/v1\/courses\/1\/assignments\/([^/]+)\/$/.exec(url);
    if (detailMatch) {
      const found = (assignments as { id?: unknown }[]).find(
        (a) => String(a.id) === detailMatch[1],
      );
      return Promise.resolve(
        found
          ? jsonResponse(found)
          : jsonResponse({ detail: "not found", code: "not_found", request_id: "t" }, 404),
      );
    }
    if (url === "/api/v1/courses/1/quizzes/") {
      return Promise.resolve(jsonResponse([]));
    }
    if (url === "/api/v1/courses/1/code-projects/") {
      return Promise.resolve(jsonResponse([]));
    }
    return Promise.resolve(
      jsonResponse({ detail: "not found", code: "not_found", request_id: "t" }, 404),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderNav(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <CourseNav />
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("CourseNav", () => {
  it("renders nothing outside course routes", () => {
    stubApi();
    const { container } = renderNav("/settings");
    expect(container).toBeEmptyDOMElement();
  });

  it("shows course tabs with the active section on a course page", async () => {
    stubApi();
    renderNav("/courses/1/exams");
    expect(await screen.findByText("Bio 101")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Bio 101" })).not.toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Course sections" });
    expect(nav).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Exams" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: "Overview" })).toHaveAttribute(
      "href",
      "/courses/1",
    );
    expect(
      screen.getByRole("link", { name: "Help: The exam grading workflow" }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("navigation")).toHaveLength(1);
  });

  it("uses compact spacing on the course settings page for its sub-navigation", async () => {
    stubApi();
    const { container } = renderNav("/courses/1/settings");
    expect(await screen.findByText("Bio 101")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Settings" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(container.firstElementChild).toHaveClass("mb-2");
    expect(screen.getAllByRole("navigation")).toHaveLength(1);
  });

  it("keeps course tabs and adds assignment sections on a pdf sub-page", async () => {
    stubApi();
    renderNav("/courses/1/assignments/5/submissions");
    // Entity pages render the course and entity names as context, not a second h1.
    expect(await screen.findByText(/Bio 101 · Lab report/)).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Help: Assignments for staff" }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Assignments" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    const sectionNav = await screen.findByRole("navigation", {
      name: "Assignment sections",
    });
    expect(sectionNav).toBeInTheDocument();
    expect(
      within(sectionNav).getAllByRole("link").map((link) => link.textContent),
    ).toEqual([
      "Settings",
      "Outline",
      "Template",
      "Submissions",
      "Grading",
      "Review & export",
    ]);
    expect(
      within(sectionNav).getByRole("link", { name: "Submissions" }),
    ).toHaveAttribute("aria-current", "page");
    expect(
      within(sectionNav).getByRole("link", { name: "Outline" }),
    ).toHaveAttribute("href", "/courses/1/assignments/5/outline");
    expect(
      within(sectionNav).getByRole("link", { name: "Template" }),
    ).toHaveAttribute("href", "/courses/1/assignments/5/template");
    expect(
      within(sectionNav).getByRole("link", { name: "Grading" }),
    ).toHaveAttribute("href", "/courses/1/assignments/5/grading-matrix");
    expect(
      within(sectionNav).getByRole("link", { name: "Review & export" }),
    ).toHaveAttribute("href", "/courses/1/assignments/5/review");
  });

  it("shows quiz sections with Grading active on a question-grade page", async () => {
    stubApi();
    renderNav("/courses/1/quizzes/7/grading/3");
    expect(await screen.findByText(/Bio 101 · Test quiz/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Quizzes" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    const sectionNav = await screen.findByRole("navigation", {
      name: "Quiz sections",
    });
    expect(
      within(sectionNav).getAllByRole("link").map((link) => link.textContent),
    ).toEqual(["Settings", "Outline", "Submissions", "Grading", "Review & export"]);
    expect(
      within(sectionNav).getByRole("link", { name: "Grading" }),
    ).toHaveAttribute("aria-current", "page");
    expect(
      within(sectionNav).getByRole("link", { name: "Settings" }),
    ).toHaveAttribute("href", "/courses/1/quizzes/7");
    expect(
      within(sectionNav).getByRole("link", { name: "Outline" }),
    ).toHaveAttribute("href", "/courses/1/quizzes/7/outline");
  });

  it("shows project sections with Submissions active on an attempt page", async () => {
    stubApi();
    renderNav("/courses/1/code-projects/4/submissions/9");
    expect(await screen.findByText(/Bio 101 · Program 1/)).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Help: Code projects for staff" }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Code projects" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    const sectionNav = await screen.findByRole("navigation", {
      name: "Code project sections",
    });
    expect(
      within(sectionNav).getAllByRole("link").map((link) => link.textContent),
    ).toEqual(["Settings", "Tests", "Submissions", "Grading", "Review & export"]);
    expect(
      within(sectionNav).getByRole("link", { name: "Submissions" }),
    ).toHaveAttribute("aria-current", "page");
    expect(
      within(sectionNav).getByRole("link", { name: "Settings" }),
    ).toHaveAttribute("href", "/courses/1/code-projects/4");
    expect(
      within(sectionNav).getByRole("link", { name: "Grading" }),
    ).toHaveAttribute("href", "/courses/1/code-projects/4/grading");
    expect(
      within(sectionNav).getByRole("link", { name: "Review & export" }),
    ).toHaveAttribute("href", "/courses/1/code-projects/4/review");
  });

  it("locks pdf grading and review until the outline and grades exist", async () => {
    stubApi({
      assignments: [assignment({ has_pdf_assignment: true })],
    });
    renderNav("/courses/1/assignments/5/outline");
    const sectionNav = await screen.findByRole("navigation", {
      name: "Assignment sections",
    });
    // Outline is the current step; grading and review are locked non-links
    // whose reasons are persistent text, never tooltips.
    expect(
      within(sectionNav).getByRole("link", { name: "Outline (current step)" }),
    ).toHaveAttribute("aria-current", "page");
    for (const label of ["Grading", "Review & export"]) {
      expect(
        within(sectionNav).queryByRole("link", { name: new RegExp(`^${label}`) }),
      ).not.toBeInTheDocument();
      expect(
        within(sectionNav).getByText(label, { exact: true }).closest("[aria-disabled]"),
      ).toHaveAttribute("aria-disabled", "true");
    }
    expect(
      within(sectionNav).getByText("(locked: Set up the outline)"),
    ).toBeInTheDocument();
    expect(
      within(sectionNav).getByText("(locked: Save at least one grade)"),
    ).toBeInTheDocument();
    // Once the outline exists and grades are saved, the chain completes:
    // grading is done and review becomes the current step.
  });

  it("marks pdf review as the current step once grades exist", async () => {
    stubApi({
      assignments: [
        assignment({
          has_pdf_assignment: true,
          has_outline: true,
          has_submissions: true,
          has_grades: true,
          grading_complete: true,
        }),
      ],
    });
    renderNav("/courses/1/assignments/5/outline");
    const sectionNav = await screen.findByRole("navigation", {
      name: "Assignment sections",
    });
    expect(
      within(sectionNav).getByRole("link", { name: "Outline (completed)" }),
    ).toBeInTheDocument();
    expect(
      within(sectionNav).getByRole("link", { name: "Submissions (completed)" }),
    ).toBeInTheDocument();
    expect(
      within(sectionNav).getByRole("link", { name: "Grading (completed)" }),
    ).toBeInTheDocument();
    expect(
      within(sectionNav).getByRole("link", { name: "Review & export (current step)" }),
    ).toBeInTheDocument();
  });

  it("keeps pdf grading current and review available while grading is partial", async () => {
    stubApi({
      assignments: [
        assignment({
          has_pdf_assignment: true,
          has_outline: true,
          has_submissions: true,
          has_grades: true,
          grading_complete: false,
        }),
      ],
    });
    renderNav("/courses/1/assignments/5/outline");
    const sectionNav = await screen.findByRole("navigation", {
      name: "Assignment sections",
    });

    expect(
      within(sectionNav).getByRole("link", { name: "Grading (current step)" }),
    ).toBeInTheDocument();
    const review = within(sectionNav).getByRole("link", {
      name: "Review & export (available)",
    });
    expect(review).toHaveAttribute("href", "/courses/1/assignments/5/review");
    expect(review.querySelector("circle")).toHaveAttribute("fill", "none");
  });

  it("marks pdf submissions current after setup until learner work exists", async () => {
    stubApi({
      assignments: [
        assignment({ has_pdf_assignment: true, has_outline: true }),
      ],
    });
    renderNav("/courses/1/assignments/5/outline");
    const sectionNav = await screen.findByRole("navigation", {
      name: "Assignment sections",
    });
    expect(
      within(sectionNav).getByRole("link", { name: "Submissions (current step)" }),
    ).toBeInTheDocument();
    expect(
      within(sectionNav).queryByRole("link", { name: /^Grading/ }),
    ).not.toBeInTheDocument();
  });

  it("locks quiz downstream steps until published and submitted", async () => {
    // Draft quiz, no submissions anywhere: only Settings/Outline stay
    // navigable; the locked chain names publishing as the remedy.
    stubApi({
      assignments: [assignment({ has_quiz: true })],
    });
    renderNav("/courses/1/quizzes/7/outline");
    const sectionNav = await screen.findByRole("navigation", {
      name: "Quiz sections",
    });
    for (const label of ["Submissions", "Grading", "Review & export"]) {
      expect(
        within(sectionNav).queryByRole("link", { name: new RegExp(`^${label}`) }),
      ).not.toBeInTheDocument();
    }
    expect(screen.getByText("Publish the quiz")).toBeInTheDocument();
  });

  it("unlocks the quiz chain once published with submissions and grades", async () => {
    stubApi({
      assignments: [
        assignment({
          has_quiz: true,
          has_submissions: true,
          has_grades: true,
          grading_complete: true,
        }),
      ],
      quizState: "published",
    });
    renderNav("/courses/1/quizzes/7/outline");
    const sectionNav = await screen.findByRole("navigation", {
      name: "Quiz sections",
    });
    expect(
      within(sectionNav).getByRole("link", { name: "Outline (completed)" }),
    ).toBeInTheDocument();
    expect(
      within(sectionNav).getByRole("link", { name: "Submissions (completed)" }),
    ).toBeInTheDocument();
    expect(
      within(sectionNav).getByRole("link", { name: "Grading (completed)" }),
    ).toBeInTheDocument();
    expect(
      within(sectionNav).getByRole("link", { name: "Review & export (current step)" }),
    ).toBeInTheDocument();
  });

  it("locks project downstream steps until published and submitted", async () => {
    stubApi({
      assignments: [assignment({ has_code_project: true })],
    });
    renderNav("/courses/1/code-projects/4/tests");
    const sectionNav = await screen.findByRole("navigation", {
      name: "Code project sections",
    });
    for (const label of ["Submissions", "Grading", "Review & export"]) {
      expect(
        within(sectionNav).queryByRole("link", { name: new RegExp(`^${label}`) }),
      ).not.toBeInTheDocument();
    }
    expect(screen.getByText("Publish the project")).toBeInTheDocument();
  });

  it("marks project submissions completed once learner work exists", async () => {
    stubApi({
      assignments: [
        assignment({
          has_code_project: true,
          has_submissions: true,
          has_grades: true,
          grading_complete: true,
        }),
      ],
      projectState: "published",
    });
    renderNav("/courses/1/code-projects/4/tests");
    const sectionNav = await screen.findByRole("navigation", {
      name: "Code project sections",
    });
    expect(
      within(sectionNav).getByRole("link", { name: "Tests (completed)" }),
    ).toBeInTheDocument();
    expect(
      within(sectionNav).getByRole("link", { name: "Submissions (completed)" }),
    ).toBeInTheDocument();
    expect(
      within(sectionNav).getByRole("link", { name: "Grading (completed)" }),
    ).toBeInTheDocument();
    expect(
      within(sectionNav).getByRole("link", { name: "Review & export (current step)" }),
    ).toBeInTheDocument();
  });

  it("marks project Grading active on matrix and focused manual-entry pages", async () => {
    stubApi();
    const { unmount } = renderNav("/courses/1/code-projects/4/grading");
    let sectionNav = await screen.findByRole("navigation", {
      name: "Code project sections",
    });
    expect(
      within(sectionNav).getByRole("link", { name: "Grading" }),
    ).toHaveAttribute("aria-current", "page");
    unmount();

    stubApi();
    renderNav("/courses/1/code-projects/4/grading/criteria/style/attempts/9");
    sectionNav = await screen.findByRole("navigation", {
      name: "Code project sections",
    });
    expect(
      within(sectionNav).getByRole("link", { name: "Grading" }),
    ).toHaveAttribute("aria-current", "page");
  });

  it("shows exam sections on an exam-workflow page", async () => {
    stubApi({
      assignments: [
        assignment({
          id: "7",
          name: "Exam 1",
          has_template: true,
          has_batches: true,
          has_confirmed_matches: true,
          has_outline: true,
          has_grades: true,
          grading_complete: true,
        }),
      ],
    });
    renderNav("/courses/1/exams/7/verify-matches");
    expect(await screen.findByText(/Bio 101 · Exam 1/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Exams" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    const sectionNav = await screen.findByRole("navigation", {
      name: "Exam sections",
    });
    expect(
      within(sectionNav).getByRole("link", { name: /^Verify matches/ }),
    ).toHaveAttribute("aria-current", "page");
    expect(
      within(sectionNav).getAllByRole("link").map((link) => link.textContent),
    ).toEqual([
      "Settings",
      "Outline (completed)",
      "Exam template (completed)",
      "Scan batches (completed)",
      "Verify matches (completed)",
      "Grading (completed)",
      "Review & export (current step)",
    ]);
    expect(
      within(sectionNav).getByRole("link", { name: "Settings" }),
    ).toHaveAttribute("href", "/courses/1/exams/7/settings");
    for (const label of [
      "Settings",
      "Exam template",
      "Outline",
      "Scan batches",
      "Verify matches",
      "Grading",
      "Review & export",
    ]) {
      expect(
        within(sectionNav).getByRole("link", { name: new RegExp(`^${label}`) }),
      ).toBeInTheDocument();
    }
  });

  it("locks exam workflow steps until their prerequisite output exists", async () => {
    // Only the template exists: scan batches is the current step, and
    // matches/grading/review stay locked non-links with a lock glyph. The
    // visible text must not depend on the glyph, so each state also has a
    // visually-hidden text equivalent in the accessible name.
    stubApi({
      assignments: [
        assignment({
          id: "7",
          name: "Exam 1",
          has_template: true,
          has_outline: true,
        }),
      ],
    });
    renderNav("/courses/1/exams/7/outline");
    const sectionNav = await screen.findByRole("navigation", {
      name: "Exam sections",
    });
    expect(
      within(sectionNav).getByRole("link", { name: "Scan batches (current step)" }),
    ).toBeInTheDocument();
    for (const label of ["Verify matches", "Grading", "Review & export"]) {
      expect(
        within(sectionNav).queryByRole("link", { name: new RegExp(`^${label}`) }),
      ).not.toBeInTheDocument();
    }
    expect(
      within(sectionNav).getByText("Verify matches", { exact: true })
        .closest("[aria-disabled]"),
    ).toHaveAttribute("aria-disabled", "true");
    expect(
      within(sectionNav).getByText(
        "(locked: Upload and split a scan batch)",
      ),
    ).toBeInTheDocument();
    expect(
      within(sectionNav).getByText("(locked: Confirm at least one packet match)"),
    ).toBeInTheDocument();
    expect(
      within(sectionNav).getByText("(locked: Save at least one grade)"),
    ).toBeInTheDocument();
    // No locked step may hide its reason in a tooltip.
    for (const el of within(sectionNav).getAllByText(/\(locked:/)) {
      expect(el.closest("[title]")).toBeNull();
    }
    // The first locked step's remediation is persistent visible content
    // beneath the navigation, not only iconography or screen-reader text.
    expect(
      screen.getByText("Upload and split a scan batch"),
    ).toBeInTheDocument();
    expect(
      within(sectionNav).getByRole("link", { name: "Outline (completed)" }),
    ).toBeInTheDocument();
    expect(
      within(sectionNav).getByRole("link", { name: "Exam template (completed)" }),
    ).toBeInTheDocument();
  });


  it("keeps the Exam template tab visible for TAs with scan workflow tabs", async () => {
    stubApi({
      course: { ...COURSE, role: "ta" },
      assignments: [
        assignment({
          id: "7",
          name: "Exam 1",
          has_template: true,
          has_batches: true,
          has_confirmed_matches: true,
          has_outline: true,
          has_grades: true,
        }),
      ],
    });
    renderNav("/courses/1/exams/7/verify-matches");
    const sectionNav = await screen.findByRole("navigation", {
      name: "Exam sections",
    });
    expect(
      within(sectionNav).getByRole("link", { name: /^Exam template/ }),
    ).toHaveAttribute("href", "/courses/1/exams/7/exam-template");
    expect(
      within(sectionNav).getByRole("link", { name: /^Scan batches/ }),
    ).toBeInTheDocument();
    expect(
      within(sectionNav).getByRole("link", { name: /^Verify matches/ }),
    ).toBeInTheDocument();
  });

  it("shows no exam section nav for a quiz assignment id", async () => {
    stubApi({ assignments: [assignment({ id: "7", has_quiz: true })] });
    renderNav("/courses/1/exams/7/verify-matches");

    expect(await screen.findByText("Bio 101")).toBeInTheDocument();
    expect(
      screen.queryByRole("navigation", { name: "Exam sections" }),
    ).not.toBeInTheDocument();
  });

  it("shows no exam section nav for a nonexistent exam assignment", async () => {
    stubApi({ assignments: [] });
    renderNav("/courses/1/exams/999/verify-matches");

    expect(await screen.findByText("Bio 101")).toBeInTheDocument();
    expect(
      screen.queryByRole("navigation", { name: "Exam sections" }),
    ).not.toBeInTheDocument();
  });

  it("shows no section nav for a nonexistent PDF assignment review path", async () => {
    stubApi({ assignments: [] });
    renderNav("/courses/1/assignments/999/review");

    expect(await screen.findByText("Bio 101")).toBeInTheDocument();
    expect(
      screen.queryByRole("navigation", { name: "Exam sections" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("navigation", { name: "Assignment sections" }),
    ).not.toBeInTheDocument();
  });

  it("omits the PDF Template tab for variable-length assignments", async () => {
    stubApi({
      pdfs: [{ ...PDF, submission_format: "variable" }],
      pdf: { ...PDF, submission_format: "variable" },
    });
    renderNav("/courses/1/assignments/5/outline");
    const sectionNav = await screen.findByRole("navigation", {
      name: "Assignment sections",
    });
    expect(
      within(sectionNav).queryByRole("link", { name: "Template" }),
    ).not.toBeInTheDocument();
  });

  it("marks the PDF Template tab active on the template page", async () => {
    stubApi();
    renderNav("/courses/1/assignments/5/template");
    const sectionNav = await screen.findByRole("navigation", {
      name: "Assignment sections",
    });
    expect(
      within(sectionNav).getByRole("link", { name: "Template" }),
    ).toHaveAttribute("aria-current", "page");
  });

  it("marks exam Settings active on the canonical settings page", async () => {
    stubApi({
      assignments: [assignment({ id: "7", name: "Exam 1", has_grades: true })],
    });
    const { unmount } = renderNav("/courses/1/exams/7/settings");
    const sectionNav = await screen.findByRole("navigation", {
      name: "Exam sections",
    });
    expect(
      within(sectionNav).getByRole("link", { name: "Settings" }),
    ).toHaveAttribute("aria-current", "page");
    unmount();
  });

  it("resolves a pdf-mapped assignment's shared grading-matrix to pdf sections", async () => {
    stubApi({
      assignments: [assignment({ has_pdf_assignment: true, has_outline: true, has_submissions: true })],
      pdfs: [PDF],
    });
    renderNav("/courses/1/assignments/5/grading-matrix");
    const sectionNav = await screen.findByRole("navigation", {
      name: "Assignment sections",
    });
    expect(
      screen.queryByRole("link", { name: "Help: Assignments for staff" }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Assignments" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(
      within(sectionNav).getByRole("link", { name: /^Grading/ }),
    ).toHaveAttribute("aria-current", "page");
    expect(
      within(sectionNav).getByRole("link", { name: "Settings" }),
    ).toHaveAttribute("href", "/courses/1/assignments/5");
  });

  it("resolves an exam review page to exam sections", async () => {
    stubApi({ assignments: [assignment({ has_grades: true })] });
    renderNav("/courses/1/exams/5/review");
    expect(screen.getByRole("link", { name: "Exams" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    const sectionNav = await screen.findByRole("navigation", {
      name: "Exam sections",
    });
    expect(
      within(sectionNav).getByRole("link", { name: /^Review & export/ }),
    ).toHaveAttribute("aria-current", "page");
  });

  it("shows no section nav for an unmapped coursework setup page", async () => {
    stubApi({ assignments: [assignment({})] });
    renderNav("/courses/1/coursework/5/setup");
    await screen.findByText("Bio 101");
    // Unmapped setup belongs to course overview, not the exam workflow.
    expect(screen.getByRole("link", { name: "Overview" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: "Exams" })).not.toHaveAttribute(
      "aria-current",
    );
    expect(screen.getAllByRole("navigation")).toHaveLength(1);
  });
});
