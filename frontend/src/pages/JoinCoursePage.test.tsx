import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { JoinCoursePage } from "./JoinCoursePage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderInvite(token = "invite-token") {
  return render(
    <MemoryRouter initialEntries={[`/join/${token}`]}>
      <Routes>
        <Route path="/join/:token" element={<JoinCoursePage />} />
      </Routes>
    </MemoryRouter>,
  );
}

function stubInviteFetch({
  approvalMode = "auto",
  joinStatus = "approved",
}: {
  approvalMode?: "auto" | "manual";
  joinStatus?: "approved" | "pending";
} = {}) {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === "/api/v1/invites/invite-token/") {
        return Promise.resolve(
          jsonResponse({ course_name: "Biology 101", approval_mode: approvalMode }),
        );
      }
      if (url === "/api/v1/auth/me/") {
        return Promise.resolve(
          jsonResponse({ code: "not_authenticated", detail: "Not signed in.", request_id: "" }, 401),
        );
      }
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
      }
      if (url === "/api/v1/invites/invite-token/join/" && init?.method === "POST") {
        return Promise.resolve(jsonResponse({ status: joinStatus }, 201));
      }
      return Promise.resolve(
        jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404),
      );
    }),
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("JoinCoursePage", () => {
  it("focuses the invite code field on /join", () => {
    render(
      <MemoryRouter initialEntries={["/join"]}>
        <Routes>
          <Route path="/join" element={<JoinCoursePage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(screen.getByLabelText("Invite code or link")).toHaveFocus();
  });


  it("explains required student ID and the email-or-ID auto-approve rule", async () => {
    stubInviteFetch({ approvalMode: "auto" });
    renderInvite();

    expect(
      await screen.findByRole("heading", { name: "Join Biology 101" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Student ID is required on every join request."),
    ).toBeInTheDocument();
    expect(screen.getByText(/email and student ID together produce exactly one/)).toBeInTheDocument();
  });

  it("describes approved access as coursework rather than only code projects", async () => {
    stubInviteFetch({ joinStatus: "approved" });
    renderInvite();

    fireEvent.change(await screen.findByLabelText("Email address"), {
      target: { value: "student@example.com" },
    });
    fireEvent.change(screen.getByLabelText("Name"), {
      target: { value: "Claimed Student" },
    });
    fireEvent.change(screen.getByLabelText("Student ID"), {
      target: { value: "S001" },
    });
    fireEvent.change(screen.getByLabelText("Password", { exact: true }), {
      target: { value: "a-good-passphrase" },
    });
    fireEvent.change(screen.getByLabelText("Confirm password"), {
      target: { value: "a-good-passphrase" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Submit join request" }));

    expect(await screen.findByText(/access this course's coursework/)).toBeInTheDocument();
    expect(screen.queryByText(/code projects/)).not.toBeInTheDocument();
  });



  it("explains how an existing pending registration attaches to a new invite", async () => {
    stubInviteFetch();
    renderInvite();

    expect(
      await screen.findByText(/Already registered with this email\?/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Enter the same password above/)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Submit join request" }),
    ).toBeInTheDocument();
  });

});
