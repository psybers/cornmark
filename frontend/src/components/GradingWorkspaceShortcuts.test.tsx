import { useState } from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  GradingShortcutHelpDialog,
  useGradingWorkspaceShortcuts,
} from "./GradingWorkspaceShortcuts";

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
