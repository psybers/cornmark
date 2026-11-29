import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CourseContextChip } from "./CourseContextChip";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <CourseContextChip />
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("CourseContextChip", () => {
  it("links staff workflow pages back to the course overview with its name", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonResponse({ name: "BIO 101" })),
    );
    renderAt("/courses/c1/assignments/a1/grading/v1");
    const link = await screen.findByRole("link", { name: "BIO 101" });
    expect(link).toHaveAttribute("href", "/courses/c1");
    expect(link).toHaveAttribute("title", "Back to course overview");
  });

  it("links learner pages back to the coursework list with the course name", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse({
          course_links: [
            {
              id: "l1",
              course_id: "c1",
              course_name: "CS 201",
              status: "approved",
              auto_approved: false,
              enrollment_id: "e1",
              student_name: "Alex Doe",
              enrollment_state: "active",
              decided_at: null,
              created_at: "2026-01-01T00:00:00Z",
            },
          ],
        }),
      ),
    );
    renderAt("/learner/courses/c1/pdf-assignments/p1");
    const link = await screen.findByRole("link", { name: "CS 201" });
    expect(link).toHaveAttribute(
      "href",
      "/learner/courses/c1/code-projects",
    );
    expect(link).toHaveAttribute("title", "Back to coursework");
  });

  it("is hidden on the course overview page itself", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonResponse({ name: "BIO 101" })),
    );
    renderAt("/courses/c1");
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("is hidden on the learner coursework landing page", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonResponse({ course_links: [] })),
    );
    renderAt("/learner/courses/c1/code-projects");
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("still renders a generic link when the name lookup fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonResponse({ detail: "nope" }, 500)),
    );
    renderAt("/courses/c1/exams");
    const link = await screen.findByRole("link", { name: "Course" });
    expect(link).toHaveAttribute("href", "/courses/c1");
  });

  it("renders nothing outside course routes", () => {
    vi.stubGlobal("fetch", vi.fn());
    renderAt("/settings");
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });
});
