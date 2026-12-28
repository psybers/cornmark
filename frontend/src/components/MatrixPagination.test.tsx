import { useState } from "react";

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
      <MatrixPagination page={9} count={51} itemLabel="submissions" onPageChange={vi.fn()} />,
    );
    expect(screen.getByText("Page 2 of 2 (51 submissions)")).toBeInTheDocument();
  });

  it("hides paging controls when all rows fit on one page", () => {
    const { container } = render(
      <MatrixPagination page={1} count={50} itemLabel="submissions" onPageChange={vi.fn()} />,
    );
    expect(container).toBeEmptyDOMElement();
    expect(screen.queryByText(/Page 1 of 1/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Next →" })).not.toBeInTheDocument();
  });


  it("announces page state and keeps focus on an enabled paging control", async () => {
    function Harness() {
      const [page, setPage] = useState(1);
      return (
        <MatrixPagination
          page={page}
          count={51}
          itemLabel="submissions"
          onPageChange={setPage}
        />
      );
    }
    render(<Harness />);

    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Page 1 of 2 (51 submissions)");
    await userEvent.click(screen.getByRole("button", { name: "Next →" }));
    expect(status).toHaveTextContent("Page 2 of 2 (51 submissions)");
    await screen.findByText("Page 2 of 2 (51 submissions)");
    expect(screen.getByRole("button", { name: "← Previous" })).toHaveFocus();

    await userEvent.click(screen.getByRole("button", { name: "← Previous" }));
    expect(status).toHaveTextContent("Page 1 of 2 (51 submissions)");
    expect(screen.getByRole("button", { name: "Next →" })).toHaveFocus();
  });

});
