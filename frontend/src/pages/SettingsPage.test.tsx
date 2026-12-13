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

const CONNECTION = {
  id: "7",
  provider: "canvas",
  base_url: "https://canvas.example.edu",
  status: "active",
  created_at: "2026-01-01T00:00:00Z",
};

const USER = {
  id: 1,
  email: "instructor@example.edu",
  first_name: "Ada",
  last_name: "Instructor",
  is_learner: false,
};

const FINISHED_JOB = {
  id: "j1",
  kind: "lms.connection_metadata",
  status: "succeeded",
  total_items: 1,
  completed_items: 1,
  error: "",
  created_at: "2026-01-01T00:00:00Z",
  started_at: "2026-01-01T00:00:01Z",
  finished_at: "2026-01-01T00:00:02Z",
};

function stubApi(
  connections: unknown[] = [CONNECTION],
  jobs: unknown[] = [],
  user: unknown = USER,
) {
  const calls: { url: string; method: string; body: unknown }[] = [];
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    calls.push({
      url,
      method,
      body: init?.body ? JSON.parse(String(init.body)) : null,
    });
    if (url === "/api/v1/config/") {
      return Promise.resolve(
        jsonResponse({
          demo_mode: false,
          lms_providers: [
            {
              key: "canvas",
              name: "Canvas",
              credential: "token",
              demo_allowed: false,
              default_base_url: null,
            },
            {
              key: "d2l",
              name: "D2L Brightspace",
              credential: "oauth2",
              demo_allowed: false,
              default_base_url: null,
            },
            {
              key: "fake",
              name: "offline fake",
              credential: "none",
              demo_allowed: true,
              default_base_url: "fake://offline",
            },
          ],
        }),
      );
    }
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/auth/me/") {
      if (method === "PATCH") {
        const patch = init?.body ? JSON.parse(String(init.body)) : {};
        return Promise.resolve(
          jsonResponse({ ...(user as Record<string, unknown>), ...patch }),
        );
      }
      return Promise.resolve(jsonResponse(user));
    }
    if (url === "/api/v1/lms/connections/" && method === "GET") {
      return Promise.resolve(
        jsonResponse({ count: connections.length, next: null, previous: null, results: connections }),
      );
    }
    if (url === "/api/v1/lms/connections/" && method === "POST") {
      return Promise.resolve(jsonResponse({ ...CONNECTION, id: "8" }, 201));
    }
    if (url === "/api/v1/lms/connections/8/authorize/") {
      return Promise.resolve(
        jsonResponse({
          authorization_url:
            "https://auth.brightspace.com/oauth2/auth?client_id=x&state=y",
        }),
      );
    }
    if (url === "/api/v1/lms/connections/7/" && method === "DELETE") {
      return Promise.resolve(jsonResponse(null, 204));
    }
    if (url === "/api/v1/lms/connections/7/" && method === "PATCH") {
      return Promise.resolve(jsonResponse(CONNECTION));
    }
    if (url === "/api/v1/lms/connections/7/jobs/") {
      return Promise.resolve(
        jsonResponse({ count: jobs.length, next: null, previous: null, results: jobs }),
      );
    }
    if (url === "/api/v1/lms/connections/7/jobs/j1/") {
      return Promise.resolve(
        jsonResponse({
          id: "j1",
          kind: "lms.connection_metadata",
          status: "succeeded",
          total_items: 1,
          completed_items: 1,
          error: "",
          created_at: "2026-01-01T00:00:00Z",
          started_at: "2026-01-01T00:00:01Z",
          finished_at: "2026-01-01T00:00:02Z",
          items: [
            {
              id: "i1",
              key: "course-1",
              position: 0,
              status: "failed",
              attempts: 1,
              error: "LMSAmbiguousError: Canvas error 500 on /courses/1/enrollments.",
            },
          ],
        }),
      );
    }
    if (url === "/api/v1/lms/connections/7/sync/" && method === "POST") {
      return Promise.resolve(
        jsonResponse({
          id: "j1",
          kind: "lms.connection_metadata",
          status: "pending",
          total_items: 1,
          completed_items: 0,
          error: "",
          created_at: "2026-01-01T00:00:00Z",
          started_at: null,
          finished_at: null,
        }),
      );
    }
    return Promise.resolve(
      jsonResponse({ detail: "not found", code: "not_found", request_id: "t" }, 404),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

function renderSettings() {
  return render(
    <MemoryRouter initialEntries={["/settings"]}>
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

describe("SettingsPage", () => {
  it("uses normalized ellipsis copy while loading settings", async () => {
    renderSettings();

    expect(screen.getByText("Loading settings…")).toBeInTheDocument();
    expect(
      await screen.findByRole("heading", { name: "Your profile" }),
    ).toBeInTheDocument();
  });

  it("redirects learners to the learner settings page", async () => {
    stubApi([CONNECTION], [], { ...USER, is_learner: true });
    renderSettings();
    expect(
      await screen.findByRole("heading", { name: "Change password" }),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText("LMS connections")).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/First name/)).not.toBeInTheDocument();
  });

  it("saves the display name through PATCH /auth/me/", async () => {
    const user = userEvent.setup();
    const calls = stubApi();
    renderSettings();

    const firstName = await screen.findByLabelText(/First name/);
    expect(firstName).toHaveValue("Ada");
    await user.clear(firstName);
    await user.type(firstName, "Grace");
    const lastName = screen.getByLabelText(/Last name/);
    await user.clear(lastName);
    await user.type(lastName, "Hopper");
    await user.click(screen.getByRole("button", { name: "Save name" }));

    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "PATCH" &&
            c.url === "/api/v1/auth/me/" &&
            (c.body as Record<string, unknown>).first_name === "Grace" &&
            (c.body as Record<string, unknown>).last_name === "Hopper",
        ),
      ).toBe(true),
    );
    expect(await screen.findByText("Name saved.")).toBeInTheDocument();
  });

  it("lists existing connections with provider, URL, and status", async () => {
    renderSettings();
    expect(await screen.findByText("Canvas connection")).toBeInTheDocument();
    expect(screen.getByText("https://canvas.example.edu")).toBeInTheDocument();
    expect(screen.getByText("active")).toBeInTheDocument();
  });

  it("requires a token before posting a Canvas connection", async () => {
    const user = userEvent.setup();
    const calls = stubApi([CONNECTION]);
    renderSettings();
    await screen.findByText("Canvas connection");

    await user.type(screen.getByLabelText(/Base URL/), "https://canvas.example.edu");
    await user.click(screen.getByRole("button", { name: "Connect" }));

    expect(
      await screen.findByText("Enter a Canvas API token."),
    ).toBeInTheDocument();
    const tokenInput = screen.getByLabelText(/API token/);
    expect(tokenInput).toHaveAttribute("aria-invalid", "true");
    expect(tokenInput).toHaveAccessibleDescription("Enter a Canvas API token.");
    expect(calls.some((c) => c.method === "POST" && c.url === "/api/v1/lms/connections/")).toBe(
      false,
    );
  });

  it("posts provider, base_url, and token when creating a connection", async () => {
    const user = userEvent.setup();
    const calls = stubApi([CONNECTION]);
    renderSettings();
    await screen.findByText("Canvas connection");

    await user.type(screen.getByLabelText(/Base URL/), "https://canvas.example.edu");
    await user.type(screen.getByLabelText(/API token/), "canvas-token-123");
    await user.click(screen.getByRole("button", { name: "Connect" }));

    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "POST" &&
            c.url === "/api/v1/lms/connections/" &&
            (c.body as Record<string, unknown>).provider === "canvas" &&
            (c.body as Record<string, unknown>).base_url ===
              "https://canvas.example.edu" &&
            (c.body as Record<string, unknown>).token === "canvas-token-123",
        ),
      ).toBe(true),
    );
  });

  it("drops stale token/base URL when switching to a credential-less provider", async () => {
    const user = userEvent.setup();
    const calls = stubApi([CONNECTION]);
    renderSettings();
    await screen.findByText("Canvas connection");

    await user.type(screen.getByLabelText(/Base URL/), "https://canvas.example.edu");
    await user.type(screen.getByLabelText(/API token/), "canvas-token-123");
    await user.selectOptions(screen.getByLabelText("Provider"), "fake");

    // The token field disappears and its value must not be submitted.
    expect(screen.queryByLabelText(/API token/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Connect" }));

    await waitFor(() =>
      expect(
        calls.some((c) => {
          if (!(c.method === "POST" && c.url === "/api/v1/lms/connections/")) {
            return false;
          }
          const body = c.body as Record<string, unknown>;
          return (
            body.provider === "fake" &&
            body.base_url === "fake://offline" &&
            !("token" in body)
          );
        }),
      ).toBe(true),
    );
  });

  it("creates an OAuth connection then fetches the authorize URL", async () => {
    const user = userEvent.setup();
    const calls = stubApi([CONNECTION]);
    renderSettings();
    await screen.findByText("Canvas connection");

    await user.selectOptions(screen.getByLabelText("Provider"), "d2l");
    // OAuth providers take no inline token field.
    expect(screen.queryByLabelText(/API token/)).not.toBeInTheDocument();
    await user.type(
      screen.getByLabelText(/Base URL/),
      "https://d2l.example.edu",
    );
    await user.click(
      screen.getByRole("button", { name: "Authorize with provider" }),
    );

    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "POST" &&
            c.url === "/api/v1/lms/connections/" &&
            (c.body as Record<string, unknown>).provider === "d2l" &&
            !("token" in (c.body as Record<string, unknown>)),
        ),
      ).toBe(true),
    );
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "GET" &&
            c.url === "/api/v1/lms/connections/8/authorize/",
        ),
      ).toBe(true),
    );
  });

  it("requires a second click before deleting a connection", async () => {
    const user = userEvent.setup();
    const calls = stubApi([CONNECTION]);
    renderSettings();
    await screen.findByText("Canvas connection");

    await user.click(screen.getByRole("button", { name: "Delete" }));
    expect(
      calls.some((c) => c.method === "DELETE" && c.url === "/api/v1/lms/connections/7/"),
    ).toBe(false);

    await user.click(screen.getByRole("button", { name: "Confirm delete" }));
    await waitFor(() =>
      expect(
        calls.some((c) => c.method === "DELETE" && c.url === "/api/v1/lms/connections/7/"),
      ).toBe(true),
    );
  });

  it("surfaces per-item errors from a finished sync job", async () => {
    stubApi([CONNECTION], [FINISHED_JOB]);
    renderSettings();
    await screen.findByText("Canvas connection");
    expect(await screen.findByText(/Last sync job: succeeded/)).toBeInTheDocument();
    expect(
      await screen.findByText(/Canvas error 500 on \/courses\/1\/enrollments/),
    ).toBeInTheDocument();
  });

  it("reconnect PATCHes a new token for the connection", async () => {
    const user = userEvent.setup();
    const calls = stubApi([CONNECTION]);
    renderSettings();
    await screen.findByText("Canvas connection");

    await user.click(screen.getByRole("button", { name: "Reconnect" }));
    await user.type(
      screen.getByLabelText(/New API token/),
      "fresh-token",
    );
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "PATCH" &&
            c.url === "/api/v1/lms/connections/7/" &&
            (c.body as Record<string, unknown>).token === "fresh-token",
        ),
      ).toBe(true),
    );
  });
});
