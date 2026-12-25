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
  learner_submission_receipt: true,
  // Opt-in features default off (deadline reminders and the digest).
  learner_deadline_reminder: false,
  learner_digest_frequency: "off",
};

const BOTH_AUDIENCES = { staff: true, learner: true };

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function stubApi(prefs: unknown = { ...ALL_ON, audiences: BOTH_AUDIENCES }) {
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
          jsonResponse({
            ...ALL_ON,
            audiences: BOTH_AUDIENCES,
            ...(calls.at(-1)?.body as object),
          }),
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
  it("renders event toggles on and opt-in deadline features off by default", async () => {
    stubApi();
    render(<NotificationPreferencesSection />);
    expect(screen.getByRole("status")).toHaveTextContent(
      "Loading notification settings…",
    );
    expect(
      await screen.findByRole("heading", { name: "Email notifications" }),
    ).toBeInTheDocument();
    const boxes = screen.getAllByRole("checkbox");
    expect(boxes).toHaveLength(8);
    for (const box of boxes) {
      if (box === screen.getByLabelText(/Deadline reminders/)) {
        expect(box).not.toBeChecked();
      } else {
        expect(box).toBeChecked();
      }
    }
    expect(screen.getByText("Student access requests")).toBeInTheDocument();
    expect(screen.getByText("Regrade requests resolved")).toBeInTheDocument();
    expect(screen.getByText("Submission receipts")).toBeInTheDocument();
    // Digest frequency radio group defaults to Off.
    expect(screen.getByRole("radio", { name: /^Off/ })).toBeChecked();
    expect(screen.getByRole("radio", { name: /^Daily/ })).not.toBeChecked();
    expect(screen.getByRole("radio", { name: /^Weekly/ })).not.toBeChecked();
  });

  it("saves the deadline reminder toggle and digest frequency", async () => {
    const user = userEvent.setup();
    const calls = stubApi();
    render(<NotificationPreferencesSection />);
    await screen.findByRole("heading", { name: "Email notifications" });

    await user.click(screen.getByLabelText(/Deadline reminders/));
    await user.click(screen.getByRole("radio", { name: /^Weekly/ }));
    await user.click(screen.getByRole("button", { name: "Save preferences" }));

    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "PATCH" &&
            (c.body as Record<string, unknown>).learner_deadline_reminder === true &&
            (c.body as Record<string, unknown>).learner_digest_frequency === "weekly",
        ),
      ).toBe(true),
    );
    expect(await screen.findByText("Preferences saved.")).toBeInTheDocument();
  });

  it("hides the deadline digest for staff-only users", async () => {
    stubApi({ ...ALL_ON, audiences: { staff: true, learner: false } });
    render(<NotificationPreferencesSection />);
    await screen.findByRole("heading", { name: "Email notifications" });
    expect(screen.queryByText("Deadline digest")).not.toBeInTheDocument();
    expect(screen.queryAllByRole("radio")).toHaveLength(0);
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
    await user.click(screen.getByLabelText(/Student access requests/));
    expect(screen.queryByText("Preferences saved.")).not.toBeInTheDocument();
  });

  it("shows only the staff group for staff-only users", async () => {
    stubApi({ ...ALL_ON, audiences: { staff: true, learner: false } });
    render(<NotificationPreferencesSection />);
    await screen.findByRole("heading", { name: "Email notifications" });
    expect(screen.getAllByRole("checkbox")).toHaveLength(3);
    expect(screen.getByText("Student access requests")).toBeInTheDocument();
    expect(screen.queryByText("New work opens")).not.toBeInTheDocument();
  });

  it("shows only the learner group for learner-only users", async () => {
    stubApi({ ...ALL_ON, audiences: { staff: false, learner: true } });
    render(<NotificationPreferencesSection />);
    await screen.findByRole("heading", { name: "Email notifications" });
    expect(screen.getAllByRole("checkbox")).toHaveLength(5);
    expect(screen.getAllByRole("radio")).toHaveLength(3);
    expect(screen.getByText("New work opens")).toBeInTheDocument();
    expect(screen.getByText("Deadline reminders")).toBeInTheDocument();
    expect(screen.queryByText("Student access requests")).not.toBeInTheDocument();
  });

  it("renders nothing when the user has neither audience", async () => {
    stubApi({ ...ALL_ON, audiences: { staff: false, learner: false } });
    const { container } = render(<NotificationPreferencesSection />);
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });

  it("PATCHes only the writable preferences, never the audience flags", async () => {
    const user = userEvent.setup();
    const calls = stubApi();
    render(<NotificationPreferencesSection />);
    await screen.findByRole("heading", { name: "Email notifications" });

    await user.click(screen.getByRole("button", { name: "Save preferences" }));

    await waitFor(() =>
      expect(calls.some((c) => c.method === "PATCH")).toBe(true),
    );
    const patch = calls.find((c) => c.method === "PATCH");
    expect(patch?.body).not.toHaveProperty("audiences");
    expect(Object.keys(patch?.body as object).sort()).toEqual(
      Object.keys(ALL_ON).sort(),
    );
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
