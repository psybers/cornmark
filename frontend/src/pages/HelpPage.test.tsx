import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { HelpPage } from "./HelpPage";

const ME = {
  id: "1",
  email: "u@example.com",
  first_name: "",
  last_name: "",
  is_superuser: false,
  is_learner: false,
};

const UNAUTH = { code: "unauthenticated", detail: "no", request_id: "" };

function stubFetch(handler: (url: string) => Response) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => handler(String(input))),
  );
}

function stubMe(body: unknown, status = 200) {
  stubFetch(() =>
    new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    }),
  );
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/help"]}>
      <HelpPage />
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  document.cookie = "cornmark_help_role=; path=/; max-age=0";
});

describe("HelpPage", () => {
  it("shows every role's article sets to anonymous visitors", async () => {
    stubMe(UNAUTH, 401);
    renderPage();
    // All four sections render: shared + one per role.
    expect(await screen.findByText("For everyone")).toBeInTheDocument();
    expect(screen.getByText("For instructors")).toBeInTheDocument();
    expect(screen.getByText("For teaching assistants")).toBeInTheDocument();
    expect(screen.getByText("For students")).toBeInTheDocument();
    expect(screen.getByText("Welcome to CornMark")).toBeInTheDocument();
    // Role-specific variants of the same slug both appear.
    expect(screen.getByText("The exam grading workflow")).toBeInTheDocument();
    expect(screen.getByText("Grading exams as a TA")).toBeInTheDocument();
  });

  it("persists the selected role in a cookie and filters the index", async () => {
    stubMe(UNAUTH, 401);
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("For everyone");

    await user.click(screen.getByRole("button", { name: "Student" }));
    expect(document.cookie).toContain("cornmark_help_role=student");
    expect(screen.queryByText("For instructors")).not.toBeInTheDocument();
    expect(screen.getByText("Coursework for students")).toBeInTheDocument();
    expect(screen.queryByText("The exam grading workflow")).not.toBeInTheDocument();
    // Shared articles remain visible in a role view.
    expect(screen.getByText("Welcome to CornMark")).toBeInTheDocument();
  });

  it("keeps category groups in all-roles order when switching roles", async () => {
    stubMe(UNAUTH, 401);
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("For everyone");

    await user.click(screen.getByRole("button", { name: "Instructor" }));
    const categories = screen
      .getAllByRole("heading", { level: 3 })
      .map((heading) => heading.textContent);
    expect(categories).toEqual([
      "Getting started",
      "Code projects",
      "Exam grading",
      "PDF assignments",
      "Quizzes",
    ]);
  });

  it("honors a pre-existing role cookie without calling the API", async () => {
    document.cookie = "cornmark_help_role=ta; path=/";
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    renderPage();
    expect(await screen.findByText("Grading exams as a TA")).toBeInTheDocument();
    expect(screen.queryByText("For everyone")).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("defaults learner accounts to the student set", async () => {
    stubMe({ ...ME, is_learner: true });
    renderPage();
    expect(await screen.findByText("Coursework for students")).toBeInTheDocument();
    expect(screen.queryByText("The exam grading workflow")).not.toBeInTheDocument();
    expect(screen.getByText("Welcome to CornMark")).toBeInTheDocument();
    // The student button reflects the detected role.
    expect(screen.getByRole("button", { name: "Student" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("defaults staff accounts with an instructor membership to instructor", async () => {
    stubFetch((url) => {
      if (url.includes("/auth/me/")) {
        return new Response(JSON.stringify(ME), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(
        JSON.stringify({
          count: 1,
          next: null,
          previous: null,
          results: [{ id: "c1", name: "Bio", role: "instructor" }],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });
    renderPage();
    expect(await screen.findByText("The exam grading workflow")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Instructor" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("filters articles by search query within the current view", async () => {
    stubMe(UNAUTH, 401);
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Welcome to CornMark");

    await user.type(screen.getByLabelText("Search help articles"), "hidden tests");
    // "hidden tests" appears in both staff code-projects variants.
    expect(screen.getByText("Code projects for staff")).toBeInTheDocument();
    expect(screen.getByText("Grading code projects as a TA")).toBeInTheDocument();
    expect(screen.queryByText("Welcome to CornMark")).not.toBeInTheDocument();
  });

  it("shows an empty state when nothing matches", async () => {
    stubMe(UNAUTH, 401);
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Welcome to CornMark");

    await user.type(screen.getByLabelText("Search help articles"), "zzzznope");
    expect(screen.getByText(/No articles match/)).toBeInTheDocument();
  });
});
