import { render, screen, waitFor, within } from "@testing-library/react";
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
  it("is hidden on staff course pages (CourseNav covers them)", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    renderAt("/courses/c1/assignments/a1/grading/v1");
    await waitFor(() => expect(fetchMock).not.toHaveBeenCalled());
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("links learner pages back to the homepage course tab with the course name", async () => {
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
    renderAt("/learner/courses/c1/assignments/p1");
    const link = await screen.findByRole("link", { name: "Back to CS 201" });
    expect(link).toHaveAttribute("href", "/?course=c1");
    expect(link).toHaveAttribute("title", "Back to CS 201");
  });

  it("wraps long course names instead of truncating them", async () => {
    const longName = "Biology 303 - Advanced Physiology and Cellular Mechanisms";
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse({
          course_links: [
            {
              id: "l1",
              course_id: "c1",
              course_name: longName,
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
    renderAt("/learner/courses/c1/assignments/p1");
    const link = await screen.findByRole("link", { name: `Back to ${longName}` });
    // jsdom cannot measure layout, so assert the truncation utility is gone:
    // the full destination stays visible by wrapping instead of clipping.
    const destinationSpan = within(link).getByText(longName);
    expect(destinationSpan).not.toHaveClass("truncate");
  });

  it("is hidden on staff course pages", () => {
    vi.stubGlobal("fetch", vi.fn());
    renderAt("/courses/c1");
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("is hidden on the learner homepage", () => {
    vi.stubGlobal("fetch", vi.fn());
    renderAt("/?course=c1");
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });

  it("still renders a generic link when the name lookup fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonResponse({ detail: "nope" }, 500)),
    );
    renderAt("/learner/courses/c1/assignments/p1");
    const link = await screen.findByRole("link", { name: "Back to coursework" });
    expect(link).toHaveAttribute("href", "/?course=c1");
  });

  it("renders nothing outside course routes", () => {
    vi.stubGlobal("fetch", vi.fn());
    renderAt("/settings");
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });
});
