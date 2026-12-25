import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "../App";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const USER = {
  id: "9",
  email: "learner@example.edu",
  first_name: "",
  last_name: "",
  is_superuser: false,
  is_learner: true,
};

function stubApi(passwordStatus = 204, user: unknown = USER) {
  const calls: { url: string; method: string; body: unknown }[] = [];
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    calls.push({
      url,
      method,
      body: init?.body ? JSON.parse(String(init.body)) : null,
    });
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/auth/me/") {
      return Promise.resolve(jsonResponse(user));
    }
    if (url === "/api/v1/notifications/preferences/" && method === "GET") {
      return Promise.resolve(
        jsonResponse({
          staff_join_request: true,
          staff_regrade_request: true,
          staff_grade_release: true,
          learner_assignment_open: true,
          learner_grade_release: true,
          learner_regrade_request: true,
          learner_submission_receipt: true,
          learner_deadline_reminder: false,
          learner_digest_frequency: "off",
          audiences: { staff: false, learner: true },
        }),
      );
    }
    if (url === "/api/v1/lms/connections/" && method === "GET") {
      return Promise.resolve(
        jsonResponse({ count: 0, next: null, previous: null, results: [] }),
      );
    }
    if (url === "/api/v1/auth/me/password/" && method === "POST") {
      if (passwordStatus === 204) {
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      return Promise.resolve(
        jsonResponse(
          {
            code: "validation_error",
            detail: "Validation failed.",
            field_errors: {
              current_password: ["The current password is incorrect."],
            },
            request_id: "t",
          },
          passwordStatus,
        ),
      );
    }
    return Promise.resolve(
      jsonResponse({ detail: "not found", code: "not_found", request_id: "t" }, 404),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

function renderLearnerSettings() {
  return render(
    <MemoryRouter initialEntries={["/learner/settings"]}>
      <App />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  stubApi();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("LearnerSettingsPage", () => {
  it("uses normalized ellipsis copy while loading settings", async () => {
    renderLearnerSettings();

    expect(screen.getByText("Loading settings…")).toBeInTheDocument();
    expect(
      await screen.findByRole("heading", { name: "Change password" }),
    ).toBeInTheDocument();
  });

  it("shows notification preferences and the password change form", async () => {
    renderLearnerSettings();
    expect(
      await screen.findByRole("heading", { name: "Change password" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { level: 1, name: "Settings" }),
    ).toBeInTheDocument();
    expect(
      await screen.findByRole("heading", { name: "Email notifications" }),
    ).toBeInTheDocument();
    // Learner-only audience: the five learner notification toggles plus
    // the keyboard-shortcut toggle, no staff group.
    expect(await screen.findAllByRole("checkbox")).toHaveLength(6);
    // The opt-in deadline digest radio group renders for learners.
    expect(screen.getAllByRole("radio")).toHaveLength(3);
    expect(screen.getByRole("radio", { name: /^Off/ })).toBeChecked();
    expect(
      screen.getByRole("heading", { name: "Keyboard shortcuts" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", {
        name: /Enable single-character keyboard shortcuts/,
      }),
    ).toBeChecked();
    expect(screen.queryByText("Student access requests")).not.toBeInTheDocument();
    expect(screen.getByLabelText(/Current password/)).toBeInTheDocument();
    expect(screen.getByLabelText(/New password/)).toBeInTheDocument();
    expect(screen.getByLabelText(/Confirm new password/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/First name/)).not.toBeInTheDocument();
    expect(screen.queryByLabelText("LMS connections")).not.toBeInTheDocument();
  });

  it("posts current and confirmed new passwords", async () => {
    const user = userEvent.setup();
    const calls = stubApi();
    renderLearnerSettings();
    await screen.findByRole("heading", { name: "Change password" });

    await user.type(screen.getByLabelText(/Current password/), "old-pass-123");
    await user.type(screen.getByLabelText(/^New password/), "new-pass-456");
    await user.type(screen.getByLabelText(/Confirm new password/), "new-pass-456");
    await user.click(screen.getByRole("button", { name: "Change password" }));

    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "POST" &&
            c.url === "/api/v1/auth/me/password/" &&
            (c.body as Record<string, unknown>).current_password ===
              "old-pass-123" &&
            (c.body as Record<string, unknown>).new_password === "new-pass-456" &&
            (c.body as Record<string, unknown>).new_password_confirm ===
              "new-pass-456",
        ),
      ).toBe(true),
    );
    expect(await screen.findByText("Password changed.")).toBeInTheDocument();
    await user.type(screen.getByLabelText(/Current password/), "x");
    expect(screen.queryByText("Password changed.")).not.toBeInTheDocument();
  });

  it("rejects mismatched new passwords without calling the API", async () => {
    const user = userEvent.setup();
    const calls = stubApi();
    renderLearnerSettings();
    await screen.findByRole("heading", { name: "Change password" });

    await user.type(screen.getByLabelText(/Current password/), "old-pass-123");
    await user.type(screen.getByLabelText(/^New password/), "new-pass-456");
    await user.type(screen.getByLabelText(/Confirm new password/), "new-pass-789");
    await user.click(screen.getByRole("button", { name: "Change password" }));

    expect(
      await screen.findByText("Re-enter the same new password in both fields."),
    ).toBeInTheDocument();
    expect(
      calls.some(
        (c) => c.method === "POST" && c.url === "/api/v1/auth/me/password/",
      ),
    ).toBe(false);
  });

  it("redirects staff to the full settings page", async () => {
    stubApi(204, { ...USER, is_learner: false });
    renderLearnerSettings();
    expect(
      await screen.findByRole("heading", { name: "Your profile" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "LMS connections" })).toBeInTheDocument();
  });

  it("surfaces the API error when the current password is wrong", async () => {
    const user = userEvent.setup();
    stubApi(400);
    renderLearnerSettings();
    await screen.findByRole("heading", { name: "Change password" });

    await user.type(screen.getByLabelText(/Current password/), "wrong-pass");
    await user.type(screen.getByLabelText(/^New password/), "new-pass-456");
    await user.type(screen.getByLabelText(/Confirm new password/), "new-pass-456");
    await user.click(screen.getByRole("button", { name: "Change password" }));

    expect(
      await screen.findByText("The current password is incorrect."),
    ).toBeInTheDocument();
  });
});
