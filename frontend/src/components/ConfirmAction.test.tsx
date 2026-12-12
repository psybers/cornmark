import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ConfirmAction } from "./ConfirmAction";

function renderAction(overrides: Partial<Parameters<typeof ConfirmAction>[0]> = {}) {
  const onConfirm = vi.fn();
  render(
    <ConfirmAction
      actionLabel="Release grades to learners"
      confirmLabel="Yes, release grades"
      description="Learners will see their scores. This cannot be undone."
      onConfirm={onConfirm}
      {...overrides}
    />,
  );
  return onConfirm;
}

describe("ConfirmAction", () => {
  it("requires a second confirmation click before acting", async () => {
    const onConfirm = renderAction();

    await userEvent.click(screen.getByRole("button", { name: "Release grades to learners" }));
    expect(onConfirm).not.toHaveBeenCalled();
    expect(screen.getByText(/This cannot be undone/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Yes, release grades" }));
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it("can cancel without acting", async () => {
    const onConfirm = renderAction();

    await userEvent.click(screen.getByRole("button", { name: "Release grades to learners" }));
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));

    expect(onConfirm).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Release grades to learners" })).toBeInTheDocument();
  });

  it("explains why a disabled action is unavailable", () => {
    renderAction({ disabled: true, disabledReason: "Approve the current review first." });

    expect(screen.getByRole("button", { name: "Release grades to learners" })).toBeDisabled();
    expect(screen.getByText("Approve the current review first.")).toBeInTheDocument();
  });

  it("returns focus to the trigger when cancelled", async () => {
    render(
      <ConfirmAction
        actionLabel="Release grades to learners"
        confirmLabel="Yes, release grades"
        description={<p>Release grades?</p>}
        onConfirm={vi.fn()}
      />,
    );

    const trigger = screen.getByRole("button", {
      name: "Release grades to learners",
    });
    await userEvent.click(trigger);
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));

    expect(trigger).toHaveFocus();
  });

  it("closes a pending confirmation when the action becomes disabled", async () => {
    const { rerender } = render(
      <ConfirmAction
        actionLabel="Export grades to LMS"
        confirmLabel="Yes, export grades"
        description={<p>Export grades?</p>}
        onConfirm={vi.fn()}
      />,
    );

    await userEvent.click(
      screen.getByRole("button", { name: "Export grades to LMS" }),
    );
    expect(screen.getByRole("button", { name: "Yes, export grades" })).toBeInTheDocument();

    rerender(
      <ConfirmAction
        actionLabel="Export grades to LMS"
        confirmLabel="Yes, export grades"
        description={<p>Export grades?</p>}
        disabled
        disabledReason="Wait for the active export batch to finish."
        onConfirm={vi.fn()}
      />,
    );

    expect(screen.queryByRole("button", { name: "Yes, export grades" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export grades to LMS" })).toBeDisabled();
  });

});
