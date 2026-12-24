import { useState } from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  GradingShortcutHelpDialog,
  useGradingWorkspaceShortcuts,
} from "./GradingWorkspaceShortcuts";
import { resetCharacterShortcutPreferenceCache } from "../lib/shortcutPreferences";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** Stub /auth/me/ with the given shortcut preference and reset the cache. */
function stubMeWithShortcutPref(enabled: boolean) {
  resetCharacterShortcutPreferenceCache();
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
      }
      if (url === "/api/v1/auth/me/") {
        return Promise.resolve(
          jsonResponse({
            id: "1",
            email: "ada@example.com",
            first_name: "",
            last_name: "",
            is_superuser: false,
            is_learner: false,
            is_observer: false,
            is_course_staff: true,
            keyboard_shortcuts_enabled: enabled,
          }),
        );
      }
      return Promise.resolve(jsonResponse({ detail: "nf", code: "nf", request_id: "t" }, 404));
    }),
  );
}

function ShortcutHarness({
  onNext = vi.fn(),
  onSave = vi.fn(),
  onOpenHelp = vi.fn(),
  includeDialog = false,
}: {
  onNext?: () => void;
  onSave?: () => void;
  onOpenHelp?: () => void;
  includeDialog?: boolean;
}) {
  useGradingWorkspaceShortcuts({ onNext, onSave, onOpenHelp });
  return (
    <>
      <input aria-label="Answer text" />
      {includeDialog ? (
        <div role="dialog" aria-modal="true" aria-label="Nested dialog">
          <button type="button">Dialog action</button>
        </div>
      ) : null}
    </>
  );
}

describe("useGradingWorkspaceShortcuts", () => {
  it("ignores navigation keys while typing or when modifier keys are pressed", () => {
    const onNext = vi.fn();
    render(<ShortcutHarness onNext={onNext} />);

    fireEvent.keyDown(screen.getByLabelText("Answer text"), { key: "ArrowRight" });
    fireEvent.keyDown(window, { key: "ArrowRight", shiftKey: true });
    fireEvent.keyDown(window, { key: "ArrowRight", ctrlKey: true });
    expect(onNext).not.toHaveBeenCalled();

    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(onNext).toHaveBeenCalledOnce();
  });

  it("does not let navigation shortcuts fire from inside a dialog", () => {
    const onNext = vi.fn();
    render(<ShortcutHarness onNext={onNext} includeDialog />);

    fireEvent.keyDown(screen.getByRole("button", { name: "Dialog action" }), {
      key: "ArrowRight",
    });

    expect(onNext).not.toHaveBeenCalled();
  });

  it("suppresses modified help but keeps explicit save shortcuts available", () => {
    const onSave = vi.fn();
    const onOpenHelp = vi.fn();
    render(<ShortcutHarness onSave={onSave} onOpenHelp={onOpenHelp} />);

    fireEvent.keyDown(window, { key: "?", ctrlKey: true });
    expect(onOpenHelp).not.toHaveBeenCalled();

    fireEvent.keyDown(window, { key: "?" });
    expect(onOpenHelp).toHaveBeenCalledOnce();

    fireEvent.keyDown(screen.getByLabelText("Answer text"), {
      key: "s",
      ctrlKey: true,
    });
    expect(onSave).toHaveBeenCalledOnce();
  });
});

describe("GradingShortcutHelpDialog", () => {
  function HelpHarness() {
    const [open, setOpen] = useState(false);
    return (
      <>
        <button type="button" onClick={() => setOpen(true)}>
          Open help
        </button>
        <GradingShortcutHelpDialog
          open={open}
          entries={[{ keys: "→", description: "Next" }]}
          onClose={() => setOpen(false)}
        />
      </>
    );
  }

  it("moves focus inside on open, traps Tab, closes on Escape, and restores focus", () => {
    render(<HelpHarness />);
    const opener = screen.getByRole("button", { name: "Open help" });
    opener.focus();
    fireEvent.click(opener);

    const dialog = screen.getByRole("dialog", { name: "Keyboard shortcuts" });
    const closeButton = within(dialog).getByRole("button", { name: "Close keyboard shortcuts" });
    expect(within(dialog).getAllByRole("button")).toHaveLength(1);
    expect(document.activeElement).toBe(closeButton);

    // The close button is the only focusable element; Tab wraps onto it.
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toBe(closeButton);
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(closeButton);

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(opener);
  });

  it("closes when the backdrop is pressed, but not when the dialog card is pressed", () => {
    render(<HelpHarness />);
    const opener = screen.getByRole("button", { name: "Open help" });
    opener.focus();
    fireEvent.click(opener);

    const dialog = screen.getByRole("dialog", { name: "Keyboard shortcuts" });
    fireEvent.mouseDown(dialog);
    expect(dialog).toBeInTheDocument();

    fireEvent.mouseDown(dialog.parentElement as HTMLElement);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(opener);
  });
});

describe("useGradingWorkspaceShortcuts with the character-shortcut preference off", () => {
  it("keeps z/comma/period/? inert but leaves arrows and modifier saves active", async () => {
    stubMeWithShortcutPref(false);
    const onNext = vi.fn();
    const onSave = vi.fn();
    const onOpenHelp = vi.fn();
    const onNextUngraded = vi.fn();
    function Harness() {
      useGradingWorkspaceShortcuts({ onNext, onSave, onOpenHelp, onNextUngraded });
      return null;
    }
    render(<Harness />);
    // Wait for the preference probe to resolve.
    await vi.waitFor(() => {
      expect(vi.mocked(fetch)).toHaveBeenCalled();
    });
    // Allow the state update to flush.
    await new Promise((resolve) => setTimeout(resolve, 10));

    fireEvent.keyDown(window, { key: "z" });
    fireEvent.keyDown(window, { key: "?" });
    expect(onNextUngraded).not.toHaveBeenCalled();
    expect(onOpenHelp).not.toHaveBeenCalled();

    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(onNext).toHaveBeenCalledOnce();
    fireEvent.keyDown(window, { key: "s", ctrlKey: true });
    expect(onSave).toHaveBeenCalledOnce();
    vi.unstubAllGlobals();
    resetCharacterShortcutPreferenceCache();
  });
});

describe("GradingShortcutHelpDialog preference sync", () => {
  it("marks character-key entries as turned off when the preference is off", async () => {
    stubMeWithShortcutPref(false);
    render(
      <GradingShortcutHelpDialog
        open
        entries={[
          { keys: "z", description: "Next ungraded", characterKey: true },
          { keys: "← / →", description: "Previous / next" },
        ]}
        onClose={() => {}}
      />,
    );
    expect(
      await screen.findByText(/Single-character shortcuts are turned off in your Settings/),
    ).toBeInTheDocument();
    expect(screen.getByText("(turned off in Settings)")).toBeInTheDocument();
    // Arrow-key entries are not marked — they stay active.
    const nextRow = screen.getByText("Previous / next");
    expect(nextRow.textContent).not.toContain("turned off");
    vi.unstubAllGlobals();
    resetCharacterShortcutPreferenceCache();
  });

  it("presents shortcuts as active when the preference is on", async () => {
    stubMeWithShortcutPref(true);
    render(
      <GradingShortcutHelpDialog
        open
        entries={[{ keys: "z", description: "Next ungraded", characterKey: true }]}
        onClose={() => {}}
      />,
    );
    await screen.findByRole("dialog");
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(screen.queryByText(/turned off/)).not.toBeInTheDocument();
    vi.unstubAllGlobals();
    resetCharacterShortcutPreferenceCache();
  });
});
