import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { RegradeDisputeForm } from "./RegradeRequestStatus";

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
});
