import { useState, type ComponentProps } from "react";

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { OnBehalfSubmitDialog } from "./OnBehalfSubmitDialog";

const TITLE = "Submit on behalf of a student";

const ENROLLMENT = {
  id: "e1",
  student_name: "Alex Doe",
  provider_user_id: "42",
  sis_user_id: "00000001",
  login_id: null,
  section: "Section A",
  state: "active",
  needs_review: false,
  last_synced_at: "2026-01-01T00:00:00Z",
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function stubRoster() {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      if (String(input) === "/api/v1/courses/c1/roster/") {
        return Promise.resolve(
          jsonResponse({ count: 1, next: null, previous: null, results: [ENROLLMENT] }),
        );
      }
      return Promise.resolve(
        jsonResponse({ detail: "not found", code: "not_found", request_id: "t" }, 404),
      );
    }),
  );
}

type DialogProps = ComponentProps<typeof OnBehalfSubmitDialog>;

function renderDialog(overrides: Partial<DialogProps> = {}) {
  const props: DialogProps = {
    courseId: "c1",
    open: true,
    title: TITLE,
    helpText: "Upload a file as this student's submission.",
    accept: "application/pdf,.pdf",
    showPenaltyOption: true,
    busy: false,
    error: null,
    onSubmit: vi.fn(),
    onClose: vi.fn(),
    ...overrides,
  };
  const view = render(<OnBehalfSubmitDialog {...props} />);
  return { ...view, props, onClose: props.onClose };
}

afterEach(() => vi.unstubAllGlobals());

describe("OnBehalfSubmitDialog", () => {
  it("closes on Escape or backdrop press while idle, but not on card press", async () => {
    stubRoster();
    const { onClose } = renderDialog();

    const dialog = await screen.findByRole("dialog", { name: TITLE });
    fireEvent.mouseDown(dialog);
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.mouseDown(dialog.parentElement as HTMLElement);
    expect(onClose).toHaveBeenCalledOnce();

    await userEvent.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("stops closing on Escape or backdrop press once submission becomes busy", async () => {
    stubRoster();
    const { onClose, props, rerender } = renderDialog();

    const dialog = await screen.findByRole("dialog", { name: TITLE });
    rerender(<OnBehalfSubmitDialog {...props} busy />);
    fireEvent.mouseDown(dialog.parentElement as HTMLElement);
    await userEvent.keyboard("{Escape}");

    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled();
  });

  it("keeps focus inside the dialog and restores it to the opener when closed", async () => {
    function Harness() {
      const [open, setOpen] = useState(false);
      return (
        <div>
          <button type="button" onClick={() => setOpen(true)}>
            Open submit dialog
          </button>
          <OnBehalfSubmitDialog
            courseId="c1"
            open={open}
            title={TITLE}
            helpText="Upload a file as this student's submission."
            accept="application/pdf,.pdf"
            showPenaltyOption={false}
            busy={false}
            error={null}
            onSubmit={vi.fn()}
            onClose={() => setOpen(false)}
          />
        </div>
      );
    }

    stubRoster();
    render(<Harness />);
    const opener = screen.getByRole("button", { name: "Open submit dialog" });
    await userEvent.click(opener);

    const dialog = await screen.findByRole("dialog", { name: TITLE });
    expect(dialog.contains(document.activeElement)).toBe(true);
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(dialog.contains(document.activeElement)).toBe(true);

    await userEvent.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(document.activeElement).toBe(opener);
  });
});
