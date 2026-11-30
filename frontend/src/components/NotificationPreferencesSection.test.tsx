import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { NotificationPreferencesSection } from "./NotificationPreferencesSection";

const ALL_ON = {
  staff_join_request: true,
  staff_regrade_request: true,
  staff_grade_release: true,
  learner_assignment_open: true,
  learner_grade_release: true,
  learner_regrade_request: true,
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function stubApi(prefs: unknown = ALL_ON) {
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
    if (url === "/api/v1/notifications/preferences/") {
      if (method === "GET") {
        return Promise.resolve(jsonResponse(prefs));
      }
      if (method === "PATCH") {
        return Promise.resolve(
          jsonResponse({ ...ALL_ON, ...(calls.at(-1)?.body as object) }),
        );
      }
    }
    return Promise.resolve(
      jsonResponse({ detail: "not found", code: "not_found", request_id: "t" }, 404),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("NotificationPreferencesSection", () => {
  it("renders all six toggles on by default", async () => {
    stubApi();
    render(<NotificationPreferencesSection />);
    expect(
      await screen.findByRole("heading", { name: "Email notifications" }),
    ).toBeInTheDocument();
    const boxes = screen.getAllByRole("checkbox");
    expect(boxes).toHaveLength(6);
    for (const box of boxes) {
      expect(box).toBeChecked();
    }
    expect(screen.getByText("Student access requests")).toBeInTheDocument();
    expect(screen.getByText("Regrade requests resolved")).toBeInTheDocument();
  });

  it("PATCHes the full preference document on save", async () => {
    const user = userEvent.setup();
    const calls = stubApi();
    render(<NotificationPreferencesSection />);
    await screen.findByRole("heading", { name: "Email notifications" });

    await user.click(screen.getByLabelText(/New regrade requests/));
    await user.click(screen.getByRole("button", { name: "Save preferences" }));

    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "PATCH" &&
            c.url === "/api/v1/notifications/preferences/" &&
            (c.body as Record<string, unknown>).staff_regrade_request === false &&
            (c.body as Record<string, unknown>).staff_join_request === true,
        ),
      ).toBe(true),
    );
    expect(await screen.findByText("Preferences saved.")).toBeInTheDocument();
  });

  it("renders nothing when the preferences request fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse({ detail: "nope", code: "not_found", request_id: "t" }, 404),
      ),
    );
    const { container } = render(<NotificationPreferencesSection />);
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });
});
