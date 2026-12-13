import { useRef, useState } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useDialogFocus } from "./useDialogFocus";

function Harness({
  onEscape,
  initialFocusTarget = false,
}: {
  onEscape?: () => void;
  initialFocusTarget?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const secondRef = useRef<HTMLButtonElement | null>(null);
  useDialogFocus(open, dialogRef, {
    onEscape,
    initialFocus: initialFocusTarget ? secondRef : undefined,
  });
  return (
    <div>
      <button type="button" onClick={() => setOpen(true)}>
        Open dialog
      </button>
      {open ? (
        <div ref={dialogRef} role="dialog" aria-modal="true" tabIndex={-1}>
          <button type="button" onClick={() => setOpen(false)}>
            First action
          </button>
          <button type="button" ref={secondRef}>
            Second action
          </button>
          <button type="button" onClick={() => setOpen(false)}>
            Last action
          </button>
        </div>
      ) : null}
    </div>
  );
}

function openDialog() {
  const opener = screen.getByRole("button", { name: "Open dialog" });
  opener.focus();
  fireEvent.click(opener);
  return opener;
}

afterEach(cleanup);

describe("useDialogFocus", () => {
  it("moves focus to the first focusable element on open", () => {
    render(<Harness />);
    openDialog();
    expect(document.activeElement).toHaveTextContent("First action");
  });

  it("honors an explicit initial focus target", () => {
    render(<Harness initialFocusTarget />);
    openDialog();
    expect(document.activeElement).toHaveTextContent("Second action");
  });

  it("traps Tab from the last element back to the first", () => {
    render(<Harness />);
    openDialog();
    (screen.getByText("Last action") as HTMLElement).focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toHaveTextContent("First action");
  });

  it("traps Shift+Tab from the first element back to the last", () => {
    render(<Harness />);
    openDialog();
    // focus starts on First action
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toHaveTextContent("Last action");
  });

  it("invokes onEscape", () => {
    const onEscape = vi.fn();
    render(<Harness onEscape={onEscape} />);
    openDialog();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onEscape).toHaveBeenCalledTimes(1);
  });

  it("restores focus to the opener on close", () => {
    render(<Harness />);
    const opener = openDialog();
    expect(document.activeElement).not.toBe(opener);
    fireEvent.click(screen.getByText("First action"));
    expect(document.activeElement).toBe(opener);
  });

  it("does not trap or steal focus while closed", () => {
    render(<Harness />);
    const opener = screen.getByRole("button", { name: "Open dialog" });
    opener.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toBe(opener);
  });
});
