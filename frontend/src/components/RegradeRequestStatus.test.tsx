import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { RegradeDisputeForm, RegradeRequestStatus } from "./RegradeRequestStatus";

describe("RegradeRequestStatus", () => {
  it("renders nothing when there is no history or dispute action", () => {
    const { container } = render(
      <RegradeRequestStatus
        summaries={[]}
        canDispute={false}
        onDispute={vi.fn()}
      />,
    );

    expect(container).toBeEmptyDOMElement();
  });
});

  it("formats request timestamps in the supplied course timezone", () => {
    render(
      <RegradeRequestStatus
        summaries={[{
          id: 1,
          reason: "Please review.",
          status: "upheld",
          resolution_note: "Reviewed.",
          created_at: "2026-01-03T00:00:00Z",
          resolved_at: "2026-01-04T00:00:00Z",
        }]}
        canDispute={false}
        onDispute={vi.fn()}
        timeZone="America/Chicago"
      />,
    );

    expect(screen.getByText(/Requested Jan 2, 2026, 6:00 PM/)).toBeInTheDocument();
    expect(screen.getByText(/resolved Jan 3, 2026, 6:00 PM/)).toBeInTheDocument();
  });
describe("RegradeDisputeForm", () => {
  it("focuses the reason editor when the request box opens", async () => {
    function Harness() {
      const [open, setOpen] = useState(false);
      return open ? (
        <RegradeDisputeForm
          itemLabel="Question 1"
          busy={false}
          error={null}
          onSubmit={vi.fn()}
          onCancel={() => setOpen(false)}
        />
      ) : (
        <button type="button" onClick={() => setOpen(true)}>
          Request a regrade
        </button>
      );
    }

    render(<Harness />);
    await userEvent.click(screen.getByRole("button", { name: "Request a regrade" }));

    expect(screen.getByRole("textbox")).toHaveFocus();
  });

  it("gives simultaneous forms unique textarea IDs", () => {
    const { container } = render(
      <>
        <RegradeDisputeForm
          itemLabel="Question 1"
          busy={false}
          error={null}
          onSubmit={vi.fn()}
          onCancel={vi.fn()}
        />
        <RegradeDisputeForm
          itemLabel="Question 2"
          busy={false}
          error={null}
          onSubmit={vi.fn()}
          onCancel={vi.fn()}
        />
      </>,
    );

    const forms = [...container.querySelectorAll("form")];
    const ids = forms.map((form) => form.querySelector("textarea")?.id);
    expect(ids[0]).toBeTruthy();
    expect(ids[1]).toBeTruthy();
    expect(ids[0]).not.toBe(ids[1]);
    for (const form of forms) {
      expect(form.querySelector("label")).toHaveAttribute(
        "for",
        form.querySelector("textarea")?.id,
      );
    }
  });

  it("cancels from the top-right close button", async () => {
    const onCancel = vi.fn();
    render(
      <RegradeDisputeForm
        itemLabel="Question 1"
        busy={false}
        error={null}
        onSubmit={vi.fn()}
        onCancel={onCancel}
      />,
    );

    expect(screen.queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: "Cancel regrade request" }),
    );

    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it("cancels on Escape", async () => {
    const onCancel = vi.fn();
    render(
      <RegradeDisputeForm
        itemLabel="Question 1"
        busy={false}
        error={null}
        onSubmit={vi.fn()}
        onCancel={onCancel}
      />,
    );

    expect(screen.getByRole("textbox")).toHaveFocus();
    await userEvent.keyboard("{Escape}");

    expect(onCancel).toHaveBeenCalledTimes(1);
  });
});
