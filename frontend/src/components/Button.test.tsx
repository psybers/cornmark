import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { Button } from "./Button";

describe("Button", () => {
  it("defaults to a non-submit primary button with the shared focus treatment", async () => {
    const onClick = vi.fn();
    render(<Button onClick={onClick}>Continue</Button>);
    const button = screen.getByRole("button", { name: "Continue" });
    expect(button).toHaveAttribute("type", "button");
    expect(button).toHaveClass("bg-sky-700", "px-3", "py-1.5");
    expect(button).toHaveClass("focus-visible:outline-2", "focus-visible:outline-sky-600");
    await userEvent.click(button);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("applies variant and size tokens and merges layout classes", () => {
    render(
      <Button variant="danger" size="lg" className="mt-4 w-full">
        Delete
      </Button>,
    );
    const button = screen.getByRole("button", { name: "Delete" });
    expect(button).toHaveClass("bg-red-700", "px-4", "py-2", "mt-4", "w-full");
  });

  it("passes through native button attributes", () => {
    render(
      <Button type="submit" disabled aria-label="Save form">
        Save
      </Button>,
    );
    expect(screen.getByRole("button", { name: "Save form" })).toBeDisabled();
  });
});
