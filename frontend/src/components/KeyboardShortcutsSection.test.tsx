import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { KeyboardShortcutsSection } from "./KeyboardShortcutsSection";
import {
  resetCharacterShortcutPreferenceCache,
  useCharacterShortcutsEnabled,
} from "../lib/shortcutPreferences";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const ME = {
  id: "1",
  email: "ada@example.com",
  first_name: "Ada",
  last_name: "Lovelace",
  is_superuser: false,
  is_learner: false,
  is_observer: false,
  is_course_staff: true,
  keyboard_shortcuts_enabled: true,
};

function stubApi(me: unknown = ME) {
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
      if (method === "GET") return Promise.resolve(jsonResponse(me));
      if (method === "PATCH") {
        return Promise.resolve(
          jsonResponse({ ...ME, ...(calls.at(-1)?.body as object) }),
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
  resetCharacterShortcutPreferenceCache();
});

describe("KeyboardShortcutsSection", () => {
  it("renders the toggle on by default and saves the round-trip", async () => {
    const calls = stubApi();
    render(<KeyboardShortcutsSection />);
    const box = await screen.findByRole("checkbox", {
      name: /Enable single-character keyboard shortcuts/,
    });
    expect(box).toBeChecked();

    await userEvent.click(box);
    expect(box).not.toBeChecked();
    await userEvent.click(screen.getByRole("button", { name: "Save preference" }));

    await waitFor(() => {
      const patch = calls.find((c) => c.method === "PATCH");
      expect(patch).toBeDefined();
      expect(patch?.body).toEqual({ keyboard_shortcuts_enabled: false });
    });
    expect(await screen.findByRole("status")).toHaveTextContent("Preference saved.");
  });

  it("reflects a server-side disabled preference", async () => {
    stubApi({ ...ME, keyboard_shortcuts_enabled: false });
    render(<KeyboardShortcutsSection />);
    const box = await screen.findByRole("checkbox", {
      name: /Enable single-character keyboard shortcuts/,
    });
    expect(box).not.toBeChecked();
  });

  it("documents what stays active while shortcuts are off", async () => {
    stubApi();
    render(<KeyboardShortcutsSection />);
    expect(
      await screen.findByText(/arrow keys, PageUp\/PageDown, Escape, and modifier shortcuts/),
    ).toBeInTheDocument();
  });
});

function Probe() {
  const enabled = useCharacterShortcutsEnabled();
  return <output>{enabled ? "on" : "off"}</output>;
}

describe("useCharacterShortcutsEnabled", () => {
  it("hydrates from /auth/me/ and updates after a settings save", async () => {
    stubApi();
    render(
      <>
        <Probe />
        <KeyboardShortcutsSection />
      </>,
    );
    expect((await screen.findAllByText("on")).length).toBeGreaterThan(0);

    const box = await screen.findByRole("checkbox", {
      name: /Enable single-character keyboard shortcuts/,
    });
    await userEvent.click(box);
    await userEvent.click(screen.getByRole("button", { name: "Save preference" }));
    expect(await screen.findByText("off")).toBeInTheDocument();
  });

  it("defaults to enabled when the probe fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(jsonResponse({ detail: "err" }, 500))),
    );
    render(<Probe />);
    // Even after the failed probe settles, the default stays enabled.
    await waitFor(() => expect(screen.getByText("on")).toBeInTheDocument());
  });
});
