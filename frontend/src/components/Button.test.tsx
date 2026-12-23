import { createRef } from "react";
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

  it("offers emphasis and success variants distinct from primary and secondary", () => {
    render(
      <>
        <Button variant="emphasis">Emphasis</Button>
        <Button variant="success">Success</Button>
        <Button variant="warning">Warning</Button>
      </>,
    );
    const emphasis = screen.getByRole("button", { name: "Emphasis" });
    expect(emphasis).toHaveClass("bg-slate-700", "text-white", "hover:bg-slate-800");
    expect(emphasis).not.toHaveClass("bg-sky-700", "border", "bg-emerald-700");
    const success = screen.getByRole("button", { name: "Success" });
    expect(success).toHaveClass("bg-emerald-700", "text-white", "hover:bg-emerald-800");
    expect(success).not.toHaveClass("bg-sky-700", "bg-slate-700");
    const warning = screen.getByRole("button", { name: "Warning" });
    expect(warning).toHaveClass("bg-amber-700", "text-white", "hover:bg-amber-800");
    expect(warning).not.toHaveClass("bg-sky-700", "bg-slate-700", "bg-emerald-700");
  });

  it("passes through native button attributes and forwards refs", () => {
    const ref = createRef<HTMLButtonElement>();
    render(
      <Button ref={ref} type="submit" disabled aria-label="Save form">
        Save
      </Button>,
    );
    expect(screen.getByRole("button", { name: "Save form" })).toBeDisabled();
    expect(ref.current).toBe(screen.getByRole("button", { name: "Save form" }));
  });

  it("offers compact text-action variants that read as buttons rather than links", () => {
    render(
      <>
        <Button variant="text" size="xs">
          Edit
        </Button>
        <Button variant="textDanger" size="xs">
          Delete
        </Button>
      </>,
    );
    const edit = screen.getByRole("button", { name: "Edit" });
    expect(edit).toHaveClass("text-sky-700", "hover:bg-sky-100", "px-2", "py-0.5");
    expect(edit).not.toHaveClass("underline", "hover:underline");
    const del = screen.getByRole("button", { name: "Delete" });
    expect(del).toHaveClass("text-red-700", "hover:bg-red-100");
    expect(del).not.toHaveClass("underline", "hover:underline");
  });

  it("lets callers override conflicting visual utilities when necessary", () => {
    render(
      <Button variant="secondary" size="sm" className="px-1.5 py-0.5 text-red-700">
        Compact
      </Button>,
    );
    const button = screen.getByRole("button", { name: "Compact" });
    expect(button).toHaveClass("px-1.5", "py-0.5", "text-red-700");
    expect(button).not.toHaveClass("px-3", "py-1", "text-slate-700");
  });
});

describe("Button target size (A11Y-17)", () => {
  it("enforces the 24x24 CSS px floor on every size, including compact xs", () => {
    render(
      <>
        <Button size="xs">xs</Button>
        <Button size="sm">sm</Button>
        <Button size="md">md</Button>
        <Button size="lg">lg</Button>
      </>,
    );
    for (const name of ["xs", "sm", "md", "lg"]) {
      expect(screen.getByRole("button", { name })).toHaveClass("min-h-6", "min-w-6");
    }
  });

  it("keeps flex centering so the minimum-size box does not misalign short labels", () => {
    render(<Button size="xs">×</Button>);
    expect(screen.getByRole("button", { name: "×" })).toHaveClass(
      "inline-flex",
      "items-center",
      "justify-center",
    );
  });

  it("holds the minimum even when a call site overrides the padding", () => {
    // Pan-pad style overrides (h-7 w-7 px-0 py-0) and one-off px-1.5
    // overrides shrink padding; the size token's min constraints still hold.
    render(
      <Button size="xs" className="px-1.5">
        Edit
      </Button>,
    );
    expect(screen.getByRole("button", { name: "Edit" })).toHaveClass("min-h-6", "min-w-6");
  });
});
