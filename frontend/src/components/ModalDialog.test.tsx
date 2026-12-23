import { useState } from "react";

import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ModalDialog } from "./ModalDialog";

function renderDialog(onClose = vi.fn()) {
  const view = render(
    <div>
      <button type="button">Outside</button>
      <ModalDialog ariaLabelledBy="dialog-title" onClose={onClose}>
        <h2 id="dialog-title">Dialog title</h2>
        <button type="button">First</button>
        <button type="button">Last</button>
      </ModalDialog>
    </div>,
  );
  return { onClose, ...view };
}

describe("ModalDialog", () => {
  it("exposes modal dialog semantics and initial focus", () => {
    renderDialog();

    const dialog = screen.getByRole("dialog", { name: "Dialog title" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(screen.getByRole("button", { name: "First" })).toHaveFocus();
  });

  it("caps the card at the overlay width so narrow viewports cannot overflow", () => {
    renderDialog();

    // A11Y-18: dialog content can be wider than a 320px viewport; without
    // the cap the flex overlay lets the card push past the viewport edge.
    expect(screen.getByRole("dialog", { name: "Dialog title" }).className).toContain("max-w-full");
  });

  it("closes on Escape", async () => {
    const onClose = vi.fn();
    renderDialog(onClose);

    await userEvent.keyboard("{Escape}");

    expect(onClose).toHaveBeenCalledOnce();
  });

  it("closes when the backdrop is pressed, but not when the card is pressed", () => {
    const onClose = vi.fn();
    renderDialog(onClose);

    const dialog = screen.getByRole("dialog", { name: "Dialog title" });
    fireEvent.mouseDown(dialog);
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.mouseDown(dialog.parentElement as HTMLElement);
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("traps tab focus inside the dialog", async () => {
    renderDialog();

    screen.getByRole("button", { name: "Last" }).focus();
    await userEvent.tab();
    expect(screen.getByRole("button", { name: "First" })).toHaveFocus();

    await userEvent.tab({ shift: true });
    expect(screen.getByRole("button", { name: "Last" })).toHaveFocus();
  });

  it("restores opener focus when it closes", async () => {
    function Harness() {
      const [open, setOpen] = useState(false);
      return (
        <div>
          <button type="button" onClick={() => setOpen(true)}>
            Open
          </button>
          {open ? (
            <ModalDialog ariaLabel="Test dialog" onClose={() => setOpen(false)}>
              <button type="button">Inside</button>
            </ModalDialog>
          ) : null}
        </div>
      );
    }
    render(<Harness />);

    const opener = screen.getByRole("button", { name: "Open" });
    await userEvent.click(opener);
    expect(screen.getByRole("button", { name: "Inside" })).toHaveFocus();

    await userEvent.keyboard("{Escape}");
    expect(opener).toHaveFocus();
  });
});
