import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  LateSubmissionSettings,
  type LateSubmissionFormValue,
} from "./LateSubmissionSettings";

function formValue(
  unit: "percent" | "points",
  thresholds: { afterHours: string; amount: string }[],
): LateSubmissionFormValue {
  return {
    allowLate: true,
    cutoff: "",
    penaltyPreset: "custom",
    custom: {
      kind: "thresholds",
      unit,
      amount: "10",
      intervalHours: "24",
      thresholds,
      percentBase: "earned",
      maxPenalty: "",
      maxPenaltyUnit: "percent",
      graceMinutes: "0",
    },
  };
}

describe("LateSubmissionSettings", () => {
  it("formats each point threshold with its own singular or plural unit", () => {
    render(
      <LateSubmissionSettings
        idPrefix="late"
        value={formValue("points", [
          { afterHours: "24", amount: "1" },
          { afterHours: "48", amount: "2" },
        ])}
        onChange={vi.fn()}
      />,
    );

    expect(screen.getByText(/After 24h late/)).toHaveTextContent(
      "After 24h late → 1 pt",
    );
    expect(screen.getByText(/After 48h late/)).toHaveTextContent(
      "After 48h late → 2 pts",
    );
  });

  it("keeps percent thresholds compact", () => {
    render(
      <LateSubmissionSettings
        idPrefix="late"
        value={formValue("percent", [{ afterHours: "24", amount: "10" }])}
        onChange={vi.fn()}
      />,
    );

    expect(screen.getByText(/After 24h late/)).toHaveTextContent(
      "After 24h late → 10%",
    );
  });
});
