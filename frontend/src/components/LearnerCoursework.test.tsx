import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LearnerCoursework } from "./LearnerCoursework";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const PROJECT = {
  id: 7,
  assignment_id: 5,
  assignment_name: "Build a parser",
  points_possible: "20.00",
  state: "published",
  language: "python",
  published: true,
  open_at: null,
  due_at: "2099-12-01T23:59:00Z",
  attempt_limit: 3,
  attempts_used: 1,
  attempts_remaining: 2,
  cooldown_until: null,
  has_extension: false,
  allow_student_dependencies: true,
  group_submissions: false,
  group_max_size: null,
  description: "",
  released: false,
  grade_released: false,
  time_zone: "America/Chicago",
};

const RELEASED_PROJECT = {
  ...PROJECT,
  id: 8,
  assignment_name: "Released project",
  due_at: "2020-01-01T00:00:00Z",
  released: true,
  grade_released: true,
};

const PENDING_PROJECT = {
  ...PROJECT,
  id: 10,
  assignment_name: "Pending project",
  due_at: "2020-01-02T00:00:00Z",
  released: false,
  grade_released: false,
};

const UNPUBLISHED_PROJECT = {
  ...PROJECT,
  id: 9,
  assignment_name: "Draft project",
  state: "draft",
  published: false,
};

const EXAM = {
  id: 11,
  name: "Fall midterm",
  points_possible: "100.00",
  due_at: "2099-06-01T23:59:00Z",
  time_zone: "America/Chicago",
  grade_released: false,
};

const NO_DUE_EXAM = {
  ...EXAM,
  id: 14,
  name: "Undated exam",
  due_at: null,
};

const RELEASED_EXAM = {
  ...EXAM,
  id: 12,
  name: "Released exam",
  due_at: "2020-02-01T00:00:00Z",
  grade_released: true,
};

const PENDING_EXAM = {
  ...EXAM,
  id: 13,
  name: "Pending exam",
  due_at: "2020-03-01T00:00:00Z",
  grade_released: false,
};

const PDF_ASSIGNMENT = {
  id: 21,
  assignment_id: 31,
  name: "Lab report",
  points_possible: "25.00",
  effective_open_at: null,
  effective_due_at: "2099-03-01T23:59:00Z",
  group_submissions: false,
  group_max_size: null,
  time_zone: "America/Chicago",
  submission: {
    id: 41,
    state: "submitted",
    attempt_count: 2,
    last_attempt_at: "2099-01-01T00:00:00Z",
    subject: { kind: "individual", enrollment_id: 51 },
  },
  can_upload: true,
};

function stubFetch({
  projects = [PROJECT],
  exams = [EXAM],
  pdfs = [] as unknown[],
  quizzes = { quizzes: [] } as unknown,
  failFirstProjects = false,
}: {
  projects?: unknown[] | null;
  exams?: unknown[] | null;
  pdfs?: unknown[] | null;
  quizzes?: unknown;
  failFirstProjects?: boolean;
} = {}) {
  let projectsCalls = 0;
  const fetchMock = vi.fn().mockImplementation((url: string) => {
    if (url === "/api/v1/learner/courses/1/code-projects/") {
      projectsCalls += 1;
      if (failFirstProjects && projectsCalls === 1) {
        return Promise.resolve(jsonResponse({ detail: "boom" }, 500));
      }
      return Promise.resolve(jsonResponse(projects ?? []));
    }
    if (url === "/api/v1/learner/courses/1/exams/") {
      return Promise.resolve(jsonResponse(exams ?? []));
    }
    if (url === "/api/v1/learner/courses/1/assignments/") {
      return Promise.resolve(jsonResponse(pdfs ?? []));
    }
    if (url === "/api/v1/learner/courses/1/quizzes/") {
      return Promise.resolve(jsonResponse(quizzes));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderCoursework() {
  return render(
    <MemoryRouter>
      <LearnerCoursework courseId="1" />
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("LearnerCoursework", () => {
  it("lists open projects and groups exams by release state", async () => {
    stubFetch({ exams: [NO_DUE_EXAM] });
    renderCoursework();
    const openSection = (
      await screen.findByRole("heading", { name: "Currently open" })
    ).closest("section") as HTMLElement;
    const projectCard = within(openSection)
      .getByRole("heading", { name: "Build a parser" })
      .closest("li") as HTMLElement;
    expect(within(projectCard).getByText("Project")).toBeInTheDocument();
    expect(within(projectCard).getByText(/2 of 3 attempts remaining/)).toBeInTheDocument();
    // Exams never sit in the open/upcoming sections — even with a future
    // due date they group under Grades pending until the instructor
    // releases them.
    const pending = screen.getByRole("heading", { name: "Grades pending" });
    const pendingSection = pending.closest("section") as HTMLElement;
    const examCard = within(pendingSection)
      .getByRole("heading", { name: "Undated exam" })
      .closest("li") as HTMLElement;
    expect(within(examCard).getByText("Exam")).toBeInTheDocument();
    expect(within(examCard).queryByText(/due date/i)).not.toBeInTheDocument();
    expect(within(examCard).getByText(/100\.00 pts/)).toBeInTheDocument();
    expect(
      within(examCard).queryByRole("link"),
    ).not.toBeInTheDocument();
    expect(examCard).toHaveTextContent("Submitted — awaiting grade release.");
    expect(examCard).toHaveTextContent("Your matched exam has been received.");
    expect(examCard).toHaveTextContent("after course staff release grades");

    const projectLink = within(projectCard).getByRole("link", {
      name: "Resubmit project for Build a parser",
    });
    expect(projectLink).toHaveAttribute("href", "/learner/courses/1/code-projects/7");
    // Unreleased exams show receipt/release status only (ADR 0070).
    expect(within(examCard).queryByRole("button")).not.toBeInTheDocument();
  });

  it("does not list unpublished code projects", async () => {
    stubFetch({ projects: [PROJECT, UNPUBLISHED_PROJECT], exams: [] });
    renderCoursework();
    expect(await screen.findByRole("heading", { name: "Build a parser" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Draft project" })).not.toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Resubmit project for Build a parser" }),
    ).toBeInTheDocument();
  });

  it("groups past-due items into released and pending sections", async () => {
    stubFetch({
      projects: [RELEASED_PROJECT, PENDING_PROJECT],
      exams: [RELEASED_EXAM, PENDING_EXAM],
    });
    renderCoursework();

    const released = await screen.findByRole("heading", { name: "Grades released" });
    const releasedSection = released.closest("section") as HTMLElement;
    expect(
      within(releasedSection).getByRole("heading", { name: "Released project" }),
    ).toBeInTheDocument();
    const releasedExamCard = within(releasedSection)
      .getByRole("heading", { name: "Released exam" })
      .closest("li") as HTMLElement;
    const viewExam = within(releasedExamCard).getByRole("link", {
      name: "View grade for Released exam",
    });
    expect(viewExam).toHaveAttribute(
      "href",
      "/learner/courses/1/exams/12",
    );
    expect(
      within(releasedSection).queryByRole("heading", { name: "Pending project" }),
    ).not.toBeInTheDocument();
    expect(
      within(releasedSection).queryByRole("heading", { name: "Pending exam" }),
    ).not.toBeInTheDocument();

    const pending = screen.getByRole("heading", { name: "Grades pending" });
    const pendingSection = pending.closest("section") as HTMLElement;
    expect(
      within(pendingSection).getByRole("heading", { name: "Pending project" }),
    ).toBeInTheDocument();
    const pendingProjectCard = within(pendingSection)
      .getByRole("heading", { name: "Pending project" })
      .closest("li") as HTMLElement;
    expect(
      within(pendingProjectCard).queryByText(/attempts remaining/),
    ).not.toBeInTheDocument();
    const pendingCard = within(pendingSection)
      .getByRole("heading", { name: "Pending exam" })
      .closest("li") as HTMLElement;
    expect(
      within(pendingCard).queryByRole("link"),
    ).not.toBeInTheDocument();
  });

  it("lists assignments with attempt status and a resubmit link", async () => {
    stubFetch({ pdfs: [PDF_ASSIGNMENT] });
    renderCoursework();
    const card = (await screen.findByRole("heading", { name: "Lab report" })).closest(
      "li",
    ) as HTMLElement;
    expect(within(card).getByText("Assignment")).toBeInTheDocument();
    expect(within(card).getByText(/25\.00 pts/)).toBeInTheDocument();
    expect(within(card).getByText(/2 attempts submitted/)).toBeInTheDocument();
    expect(
      within(card).getByRole("link", { name: "Resubmit assignment for Lab report" }),
    ).toHaveAttribute("href", "/learner/courses/1/assignments/21");
  });

  it("omits the due date from exam cards even when one is set", async () => {
    stubFetch({ exams: [EXAM], projects: [] });
    renderCoursework();
    const examCard = (
      await screen.findByRole("heading", { name: "Fall midterm" })
    ).closest("li") as HTMLElement;
    // Exams have no learner-meaningful due date: the list matches the
    // exam detail page, which shows none.
    expect(within(examCard).queryByText(/^Due /)).not.toBeInTheDocument();
    expect(within(examCard).queryByText(/due date/i)).not.toBeInTheDocument();
  });

  it("lists published quizzes with window and attempt status", async () => {
    stubFetch({
      quizzes: {
        quizzes: [
          {
            id: 31,
            title: "Cell biology quiz",
            description: "",
            state: "published",
            points_possible: "15.00",
            opens_at: null,
            due_at: "2099-06-01T23:59:00Z",
            attempt_state: "in_progress",
            time_zone: "America/Chicago",
          },
          {
            id: 32,
            title: "Untouched quiz",
            description: "",
            state: "published",
            points_possible: "10.00",
            opens_at: null,
            due_at: "2099-06-02T23:59:00Z",
            attempt_state: "not_started",
          },
        ],
      },
    });
    renderCoursework();
    const card = (await screen.findByRole("heading", { name: "Cell biology quiz" })).closest(
      "li",
    ) as HTMLElement;
    expect(within(card).getByText("Quiz")).toBeInTheDocument();
    expect(within(card).getByText(/15\.00 pts/)).toBeInTheDocument();
    expect(within(card).getByText(/Due Jun 1, 2099, 6:59 PM/)).toBeInTheDocument();
    const status = within(card).getByText("In progress");
    expect(status).toHaveClass("font-semibold", "text-emerald-700");
    expect(
      within(card).getByRole("link", { name: "Continue quiz for Cell biology quiz" }),
    ).toHaveAttribute("href", "/learner/courses/1/quizzes/31");
    const untouched = screen
      .getByRole("heading", { name: "Untouched quiz" })
      .closest("li") as HTMLElement;
    expect(
      within(untouched).getByRole("link", { name: "Start quiz for Untouched quiz" }),
    ).toHaveAttribute("href", "/learner/courses/1/quizzes/32");
  });

  it("groups quizzes by release state once submitted", async () => {
    stubFetch({
      projects: [],
      exams: [],
      quizzes: {
        quizzes: [
          {
            id: 41,
            title: "Released quiz",
            description: "",
            state: "published",
            points_possible: "15.00",
            opens_at: null,
            due_at: "2020-06-01T00:00:00Z",
            attempt_state: "submitted",
            released: true,
            grade_released: true,
          },
          {
            id: 42,
            title: "Pending quiz",
            description: "",
            state: "published",
            points_possible: "10.00",
            opens_at: null,
            due_at: "2020-06-02T00:00:00Z",
            attempt_state: "submitted",
            released: false,
            grade_released: false,
          },
          {
            id: 43,
            title: "Unsubmitted quiz",
            description: "",
            state: "published",
            points_possible: "10.00",
            opens_at: null,
            due_at: "2099-06-02T00:00:00Z",
            attempt_state: null,
            released: false,
            grade_released: false,
          },
        ],
      },
    });
    renderCoursework();

    const released = (await screen.findByRole("heading", { name: "Grades released" })).closest(
      "section",
    ) as HTMLElement;
    expect(
      within(released).getByRole("heading", { name: "Released quiz" }),
    ).toBeInTheDocument();

    const pending = screen.getByRole("heading", { name: "Grades pending" }).closest(
      "section",
    ) as HTMLElement;
    expect(
      within(pending).getByRole("heading", { name: "Pending quiz" }),
    ).toBeInTheDocument();

    const open = screen.getByRole("heading", { name: "Currently open" }).closest(
      "section",
    ) as HTMLElement;
    expect(
      within(open).getByRole("heading", { name: "Unsubmitted quiz" }),
    ).toBeInTheDocument();
  });

  it("moves open quizzes and projects out of Currently open after grade release", async () => {
    stubFetch({
      projects: [{ ...PROJECT, grade_released: true }],
      exams: [],
      quizzes: {
        quizzes: [
          {
            id: 51,
            title: "Released open quiz",
            description: "",
            state: "published",
            points_possible: "10.00",
            opens_at: null,
            due_at: "2099-06-02T00:00:00Z",
            attempt_state: "in_progress",
            released: false,
            grade_released: true,
          },
        ],
      },
    });
    renderCoursework();

    const released = (await screen.findByRole("heading", { name: "Grades released" })).closest(
      "section",
    ) as HTMLElement;
    expect(
      within(released).getByRole("heading", { name: "Build a parser" }),
    ).toBeInTheDocument();
    expect(
      within(released).getByRole("heading", { name: "Released open quiz" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Currently open" })).not.toBeInTheDocument();
  });

  it("links not-yet-open items to read-only preparation details", async () => {
    const future = "2099-01-01T00:00:00Z";
    stubFetch({
      projects: [{
        ...PROJECT,
        open_at: future,
        description: "Read the parser design before submissions open.",
      }],
      pdfs: [{ ...PDF_ASSIGNMENT, effective_open_at: future }],
      quizzes: {
        quizzes: [
          {
            id: 31,
            title: "Cell biology quiz",
            description: "",
            state: "published",
            points_possible: "15.00",
            opens_at: future,
            due_at: "2099-06-01T23:59:00Z",
            attempt_state: "not_started",
          },
        ],
      },
    });
    renderCoursework();
    const upcoming = (
      await screen.findByRole("heading", { name: "Upcoming" })
    ).closest("section") as HTMLElement;
    for (const title of ["Build a parser", "Lab report", "Cell biology quiz"]) {
      const card = within(upcoming)
        .getByRole("heading", { name: title })
        .closest("li") as HTMLElement;
      expect(
        within(card).getByRole("link", { name: `View details for ${title}` }),
      ).toBeInTheDocument();
      expect(within(card).getByText(/Opens /)).toBeInTheDocument();
      expect(within(card).getByText(/Submission controls stay unavailable/)).toBeInTheDocument();
    }
    const projectCard = within(upcoming)
      .getByRole("heading", { name: "Build a parser" })
      .closest("li") as HTMLElement;
    expect(
      within(projectCard).getByText(/Open the details to review instructions and constraints/),
    ).toBeInTheDocument();
    expect(
      within(projectCard).queryByText(
        "Read the parser design before submissions open.",
      ),
    ).not.toBeInTheDocument();
  });

  it("keeps late-accepted work open after its nominal due date", async () => {
    stubFetch({
      projects: [{
        ...PROJECT,
        due_at: "2020-01-01T00:00:00Z",
        late_acceptance_deadline: "2099-01-01T00:00:00Z",
      }],
      pdfs: [{
        ...PDF_ASSIGNMENT,
        effective_due_at: "2020-01-01T00:00:00Z",
        late_acceptance_deadline: "2099-01-01T00:00:00Z",
      }],
      quizzes: {
        quizzes: [{
          id: 61,
          title: "Late quiz",
          description: "",
          state: "published",
          points_possible: "10.00",
          opens_at: null,
          due_at: "2020-01-01T00:00:00Z",
          allow_late_submissions: true,
          late_acceptance_deadline: "2099-01-01T00:00:00Z",
          attempt_state: null,
          released: false,
          grade_released: false,
          time_zone: "America/Chicago",
        }],
      },
    });
    renderCoursework();
    const open = (await screen.findByRole("heading", { name: "Currently open" })).closest("section") as HTMLElement;
    for (const title of ["Build a parser", "Lab report", "Late quiz"]) {
      expect(within(open).getByRole("heading", { name: title })).toBeInTheDocument();
    }
  });

  it("moves exhausted projects out of Currently open and labels cooldowns", async () => {
    stubFetch({
      projects: [
        { ...PROJECT, id: 71, assignment_name: "Exhausted project", attempts_remaining: 0 },
        { ...PROJECT, id: 72, assignment_name: "Cooldown project", cooldown_until: "2099-01-01T00:00:00Z" },
      ],
    });
    renderCoursework();
    const pending = (await screen.findByRole("heading", { name: "Grades pending" })).closest("section") as HTMLElement;
    expect(within(pending).getByRole("heading", { name: "Exhausted project" })).toBeInTheDocument();
    const open = screen.getByRole("heading", { name: "Currently open" }).closest("section") as HTMLElement;
    const cooldownCard = within(open).getByRole("heading", { name: "Cooldown project" }).closest("li") as HTMLElement;
    expect(cooldownCard).toHaveTextContent("On cooldown");
  });

  it("labels past open dates as opened and keeps the action", async () => {
    const past = "2020-01-01T00:00:00Z";
    stubFetch({
      projects: [{ ...PROJECT, open_at: past }],
      pdfs: [{ ...PDF_ASSIGNMENT, effective_open_at: past }],
      quizzes: {
        quizzes: [
          {
            id: 31,
            title: "Cell biology quiz",
            description: "",
            state: "published",
            points_possible: "15.00",
            opens_at: past,
            due_at: "2099-06-01T23:59:00Z",
            attempt_state: "in_progress",
          },
        ],
      },
    });
    renderCoursework();
    const openSection = (
      await screen.findByRole("heading", { name: "Currently open" })
    ).closest("section") as HTMLElement;
    for (const title of ["Build a parser", "Lab report", "Cell biology quiz"]) {
      const card = within(openSection)
        .getByRole("heading", { name: title })
        .closest("li") as HTMLElement;
      expect(within(card).getByText(/Opened /)).toBeInTheDocument();
      expect(
        within(card).getByRole("link", {
          name:
            title === "Build a parser"
              ? "Resubmit project for Build a parser"
              : title === "Lab report"
                ? "Resubmit assignment for Lab report"
                : "Continue quiz for Cell biology quiz",
        }),
      ).toBeInTheDocument();
    }
  });

  it("shows the empty state when there is no coursework", async () => {
    stubFetch({ projects: [], exams: [] });
    renderCoursework();
    expect(await screen.findByText("No coursework yet")).toBeInTheDocument();
  });

  it("surfaces load errors with a working retry", async () => {
    stubFetch({ failFirstProjects: true });
    renderCoursework();
    expect(await screen.findByText(/boom|Failed to load/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /try again/i }));
    await waitFor(() =>
      expect(screen.getByRole("heading", { name: "Build a parser" })).toBeInTheDocument(),
    );
  });
});
