import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { MatrixPagination } from "./MatrixPagination";

describe("MatrixPagination", () => {
  it("uses one shared paging contract and reports the filtered count", async () => {
    const onPageChange = vi.fn();
    render(
      <MatrixPagination page={1} count={51} itemLabel="submissions" onPageChange={onPageChange} />,
    );
    expect(screen.getByText("Page 1 of 2 (51 submissions)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "← Previous" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Next →" }));
    expect(onPageChange).toHaveBeenCalledWith(2);
  });

  it("clamps an out-of-range page", () => {
    render(
      <MatrixPagination page={9} count={2} itemLabel="submissions" onPageChange={vi.fn()} />,
    );
    expect(screen.getByText("Page 1 of 1 (2 submissions)")).toBeInTheDocument();
  });
});
