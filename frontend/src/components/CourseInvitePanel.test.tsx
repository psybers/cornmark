import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CourseInvitePanel } from "./CourseInvitePanel";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("CourseInvitePanel", () => {
  it("describes auto-approval as matching either claimed identifier", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url === "/api/v1/courses/c1/invite/") {
          return Promise.resolve(
            jsonResponse({
              active: true,
              approval_mode: "auto",
              created_at: "2026-01-01T00:00:00Z",
              token: "invite-token",
              invite_path: "/join/invite-token",
            }),
          );
        }
        return Promise.resolve(
          jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404),
        );
      }),
    );

    render(
      <MemoryRouter>
        <CourseInvitePanel courseId="c1" hasLms />
      </MemoryRouter>,
    );

    expect(
      await screen.findByText(/either the claimed email or the claimed student ID/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Zero, multiple, or conflicting matches/)).toBeInTheDocument();
    expect(screen.queryByText(/matches the claimed email via login ID/)).not.toBeInTheDocument();
    expect(
      screen.getByRole("link", {
        name: "Help: student join invites in Courses, roles, and joining",
      }),
    ).toHaveAttribute("href", "/help/courses-and-roles#joining-a-course-students");
  });
});
