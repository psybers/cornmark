import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  AttemptStateBadge,
  ExportBatchStatusBadge,
  ExportItemStatusBadge,
  RegradeStatusBadge,
  regradeStatusLabel,
} from "./StatusBadge";

describe("shared status badges", () => {
  it("labels export batch states consistently", () => {
    render(<ExportBatchStatusBadge status="partial" />);

    expect(screen.getByText("Partially exported")).toBeInTheDocument();
  });

  it("humanizes export item state fallback labels", () => {
    render(<ExportItemStatusBadge status="not_sent" />);

    expect(screen.getByText("not sent")).toBeInTheDocument();
  });

  it("uses a shared regrade label map with unknown-state fallback", () => {
    render(<RegradeStatusBadge status="adjusted" />);

    expect(screen.getByText("Adjusted")).toBeInTheDocument();
    expect(regradeStatusLabel("new_state")).toBe("new_state");
  });

  it("keeps caller-provided attempt detail inside the shared badge", () => {
    render(<AttemptStateBadge state="failed">Failed (timeout)</AttemptStateBadge>);

    expect(screen.getByText("Failed (timeout)")).toBeInTheDocument();
  });
});
