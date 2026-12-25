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
  authenticated = false,
}: {
  approvalMode?: "auto" | "manual";
  joinStatus?: "approved" | "pending";
  authenticated?: boolean;
} = {}) {
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    if (url === "/api/v1/invites/invite-token/") {
      return Promise.resolve(
        jsonResponse({ course_name: "Biology 101", approval_mode: approvalMode }),
      );
    }
    if (url === "/api/v1/auth/me/") {
      return Promise.resolve(
        authenticated
          ? jsonResponse({ email: "student@example.com" })
          : jsonResponse(
              { code: "not_authenticated", detail: "Not signed in.", request_id: "" },
              401,
            ),
      );
    }
    if (url === "/api/v1/learner/registration/") {
      return Promise.resolve(jsonResponse({ student_id: "" }));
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
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function joinPostCount(fetchMock: ReturnType<typeof vi.fn>): number {
  return fetchMock.mock.calls.filter((call) => {
    const [url, init] = call as [string, RequestInit?];
    return url === "/api/v1/invites/invite-token/join/" && init?.method === "POST";
  }).length;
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

  it("requires a student ID before anonymous join submission", async () => {
    const fetchMock = stubInviteFetch();
    renderInvite();

    fireEvent.click(
      await screen.findByRole("button", { name: "Submit join request" }),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Enter your student ID.",
    );
    expect(joinPostCount(fetchMock)).toBe(0);
  });

  it("requires a student ID before authenticated join submission", async () => {
    const fetchMock = stubInviteFetch({ authenticated: true });
    renderInvite();

    fireEvent.click(
      await screen.findByRole("button", { name: "Request to join" }),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Enter your student ID.",
    );
    expect(joinPostCount(fetchMock)).toBe(0);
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
    expect(
      screen.getByText(/equal to either your email or your student ID/),
    ).toBeInTheDocument();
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

    expect(
      await screen.findByText(/access this course's coursework/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/code projects/)).not.toBeInTheDocument();
  });

  it("tells pending joiners how the decision reaches them and what to expect", async () => {
    stubInviteFetch({ approvalMode: "manual", joinStatus: "pending" });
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

    expect(
      await screen.findByText(/waiting for approval by the course instructor or TA/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/email the decision to the address you entered/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/cannot sign in until the request is approved/),
    ).toBeInTheDocument();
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
