import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "../api/client";
import {
  RegradeDisputeForm,
  RegradeRequestStatus,
  regradeStatusExplanation,
} from "./RegradeRequestStatus";

function apiValidationError(fieldErrors: Record<string, string[]>): ApiError {
  return new ApiError(400, {
    detail: "Validation failed.",
    code: "invalid",
    request_id: "req-test",
    field_errors: fieldErrors,
  } as never);
}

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

  it.each([
    [
      "pending",
      "Staff have received your request and have not decided it yet. This request has not changed the grade.",
    ],
    ["upheld", "Staff reviewed your request and kept the grade as it was."],
    [
      "adjusted",
      "Staff reviewed your request and recorded an adjusted grading decision.",
    ],
    [
      "denied",
      "Staff reviewed your request and did not approve the requested change.",
    ],
  ])("explains the %s outcome in plain language", (status, explanation) => {
    render(
      <RegradeRequestStatus
        summaries={[{
          id: 1,
          reason: "Please review.",
          status,
          resolution_note: "",
          created_at: "2026-01-03T00:00:00Z",
          resolved_at: null,
        }]}
        canDispute={false}
        onDispute={vi.fn()}
        currentScore="8.00 / 10.00 pts"
      />,
    );

    expect(screen.getByText(explanation)).toBeInTheDocument();
    expect(
      screen.getByText("Current score for this item: 8.00 / 10.00 pts"),
    ).toBeInTheDocument();
  });

  it("does not fabricate score changes when no persisted score is supplied", () => {
    render(
      <RegradeRequestStatus
        summaries={[{
          id: 1,
          reason: "Please review.",
          status: "adjusted",
          resolution_note: "The rubric was reviewed.",
          created_at: "2026-01-03T00:00:00Z",
          resolved_at: "2026-01-04T00:00:00Z",
        }]}
        canDispute={false}
        onDispute={vi.fn()}
      />,
    );

    expect(screen.queryByText(/Current score for this item:/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Outcome:/)).not.toBeInTheDocument();
    expect(screen.queryByText(/before|after|increased|decreased/i)).not.toBeInTheDocument();
  });

  function summaryWith(overrides: Record<string, unknown>) {
    return {
      id: 1,
      reason: "Please review.",
      status: "adjusted",
      resolution_note: "",
      created_at: "2026-01-03T00:00:00Z",
      resolved_at: "2026-01-04T00:00:00Z",
      ...overrides,
    };
  }

  function renderWith(summaries: unknown[]) {
    return render(
      <RegradeRequestStatus
        summaries={summaries as never}
        canDispute={false}
        onDispute={vi.fn()}
      />,
    );
  }

  it("shows the before/after delta for an adjusted resolution", () => {
    renderWith([summaryWith({ score_before: "45.00", score_after: "50.00" })]);

    expect(
      screen.getByText("Score changed from 45 to 50 points."),
    ).toBeInTheDocument();
  });

  it("keeps meaningful decimal places in the delta line", () => {
    renderWith([summaryWith({ score_before: "45.50", score_after: "50.25" })]);

    expect(
      screen.getByText("Score changed from 45.5 to 50.25 points."),
    ).toBeInTheDocument();
  });

  it("describes a create-from-scratch resolution as new-score-only", () => {
    renderWith([summaryWith({ score_before: null, score_after: "50.00" })]);

    expect(
      screen.getByText("Score changed from no recorded score to 50 points."),
    ).toBeInTheDocument();
  });

  it("describes a cleared score as no recorded score", () => {
    renderWith([summaryWith({ score_before: "45.00", score_after: null })]);

    expect(
      screen.getByText("Score changed from 45 points to no recorded score."),
    ).toBeInTheDocument();
  });

  it("uses the singular point for a one-point score", () => {
    renderWith([summaryWith({ score_before: "0.00", score_after: "1.00" })]);

    expect(
      screen.getByText("Score changed from 0 to 1 point."),
    ).toBeInTheDocument();
  });

  it("uses the singular point in the unchanged and cleared phrasings", () => {
    const { unmount } = renderWith([summaryWith({ score_before: "1.00", score_after: "1.00" })]);
    expect(screen.getByText("Score unchanged: 1 point.")).toBeInTheDocument();
    unmount();

    renderWith([summaryWith({ score_before: "1.00", score_after: null })]);
    expect(
      screen.getByText("Score changed from 1 point to no recorded score."),
    ).toBeInTheDocument();
  });

  it("says the score is unchanged when the adjustment nets the same score", () => {
    renderWith([summaryWith({ score_before: "45.00", score_after: "45.00" })]);

    expect(screen.getByText("Score unchanged: 45 points.")).toBeInTheDocument();
  });

  it.each(["pending", "upheld", "denied"])(
    "shows no delta line for the %s outcome",
    (status) => {
      renderWith([summaryWith({ status, score_before: "45.00", score_after: "50.00" })]);

      expect(screen.queryByText(/Outcome:/)).not.toBeInTheDocument();
      expect(screen.queryByText(/Score changed/)).not.toBeInTheDocument();
    },
  );

  it("shows no delta line when the adjusted resolution recorded no scores", () => {
    renderWith([summaryWith({ score_before: null, score_after: null })]);

    expect(screen.queryByText(/Outcome:/)).not.toBeInTheDocument();
  });

  it("still exposes the plain-language explanation alongside the delta", () => {
    expect(regradeStatusExplanation("adjusted")).toContain(
      "recorded an adjusted grading decision",
    );
  });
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

  it("associates API field errors with the reason textarea", () => {
    render(
      <RegradeDisputeForm
        itemLabel="Question 1"
        busy={false}
        error={apiValidationError({ reason: ["This field may not be blank."] })}
        onSubmit={vi.fn()}
        onCancel={vi.fn()}
      />,
    );

    const textarea = screen.getByRole("textbox");
    expect(textarea).toHaveAttribute("aria-invalid", "true");
    const describedBy = textarea.getAttribute("aria-describedby");
    expect(describedBy).toBeTruthy();
    const errorEl = document.getElementById(describedBy!.split(" ")[0]);
    expect(errorEl).toHaveTextContent("This field may not be blank.");
    expect(screen.getByRole("link", { name: /Regrade request reason/ })).toBeInTheDocument();
  });

  it("keeps non-field API errors at the form level", () => {
    render(
      <RegradeDisputeForm
        itemLabel="Question 1"
        busy={false}
        error={apiValidationError({ non_field_errors: ["The request window has closed."] })}
        onSubmit={vi.fn()}
        onCancel={vi.fn()}
      />,
    );

    const textarea = screen.getByRole("textbox");
    expect(textarea).not.toHaveAttribute("aria-invalid");
    expect(screen.getByText(/The request window has closed/)).toBeInTheDocument();
  });
});
