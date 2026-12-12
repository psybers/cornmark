import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { useGradingWorkspaceShortcuts } from "./GradingWorkspaceShortcuts";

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
