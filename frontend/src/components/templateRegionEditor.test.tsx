import { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  MIN_REGION,
  RegionNumericRow,
  validateRegionRect,
  type Rect,
} from "./templateRegionEditor";

describe("validateRegionRect", () => {
  it("accepts a valid rect unchanged", () => {
    const result = validateRegionRect([0.1, 0.1, 0.5, 0.4]);
    expect(result).toEqual({ rect: [0.1, 0.1, 0.5, 0.4] });
  });

  it("clamps width and height up to the minimum region size", () => {
    const result = validateRegionRect([0.1, 0.1, 0.001, 0.002]);
    expect(result).toEqual({ rect: [0.1, 0.1, MIN_REGION, MIN_REGION] });
  });

  it("rejects x + width beyond the page", () => {
    const result = validateRegionRect([0.9, 0.1, 0.5, 0.4]);
    expect("error" in result && result.error).toMatch(/X \+ width/);
  });

  it("rejects y + height beyond the page", () => {
    const result = validateRegionRect([0.1, 0.9, 0.5, 0.4]);
    expect("error" in result && result.error).toMatch(/Y \+ height/);
  });

  it("rejects out-of-range coordinates", () => {
    expect("error" in validateRegionRect([-0.1, 0.1, 0.5, 0.4])).toBe(true);
    expect("error" in validateRegionRect([0.1, 0.1, 0, 0.4])).toBe(true);
    expect("error" in validateRegionRect([0.1, 0.1, 1.5, 0.4])).toBe(true);
  });
});

type Draft = { id: number; page: number; rect: Rect };

function Harness({
  initial,
  onChange,
}: {
  initial: Draft;
  onChange: (update: { page?: number; rect?: Rect }) => void;
}) {
  const [region, setRegion] = useState(initial);
  return (
    <ul>
      <RegionNumericRow
        region={region}
        title="Question: Q1 — Matrix algebra"
        pageCount={3}
        canEdit
        onChange={(_id, update) => {
          setRegion((r) => ({
            ...r,
            ...(update.page !== undefined ? { page: update.page } : {}),
            ...(update.rect !== undefined ? { rect: update.rect } : {}),
          }));
          onChange(update);
        }}
        onRemove={() => {}}
      />
    </ul>
  );
}

function renderHarness(initial: Draft) {
  const spy = vi.fn();
  render(<Harness initial={initial} onChange={spy} />);
  return spy;
}

const BASE: Draft = { id: 1, page: 0, rect: [0.1, 0.1, 0.5, 0.4] };

describe("RegionNumericRow", () => {
  it("exposes type, question association, and page as readable text", () => {
    renderHarness(BASE);
    expect(screen.getAllByText(/Question: Q1 — Matrix algebra/).length).toBeGreaterThan(0);
    expect(screen.getByText(/· page 1/)).toBeInTheDocument();
  });

  it("labels every numeric input persistently", () => {
    renderHarness(BASE);
    expect(screen.getByLabelText(/Page \(1–3\)/)).toBeInTheDocument();
    expect(screen.getByLabelText(/X \(0–1 of page width\)/)).toBeInTheDocument();
    expect(screen.getByLabelText(/Y \(0–1 of page height\)/)).toBeInTheDocument();
    expect(screen.getByLabelText(/Width \(0–1\)/)).toBeInTheDocument();
    expect(screen.getByLabelText(/Height \(0–1\)/)).toBeInTheDocument();
  });

  it("commits a valid x edit on blur", async () => {
    const spy = renderHarness(BASE);
    const input = screen.getByLabelText(/X \(0–1 of page width\)/);
    fireEvent.change(input, { target: { value: "0.25" } });
    fireEvent.blur(input);
    expect(spy).toHaveBeenCalledWith({ rect: [0.25, 0.1, 0.5, 0.4] });
    // The committed value resyncs to the canonical display.
    expect((input as HTMLInputElement).value).toBe("0.25");
  });

  it("commits a page change as a 0-based page update", async () => {
    const spy = renderHarness(BASE);
    const input = screen.getByLabelText(/Page \(1–3\)/);
    fireEvent.change(input, { target: { value: "3" } });
    fireEvent.blur(input);
    expect(spy).toHaveBeenCalledWith({ page: 2 });
  });

  it("clamps a too-small width up to the minimum on commit", async () => {
    const spy = renderHarness(BASE);
    const input = screen.getByLabelText(/Width \(0–1\)/);
    fireEvent.change(input, { target: { value: "0.001" } });
    fireEvent.blur(input);
    expect(spy).toHaveBeenCalledWith({ rect: [0.1, 0.1, MIN_REGION, 0.4] });
    expect((input as HTMLInputElement).value).toBe(String(MIN_REGION));
  });

  it("rejects out-of-page geometry with linked error text and keeps the draft", async () => {
    const spy = renderHarness(BASE);
    const input = screen.getByLabelText(/X \(0–1 of page width\)/);
    fireEvent.change(input, { target: { value: "0.8" } });
    fireEvent.blur(input);
    expect(spy).not.toHaveBeenCalled();
    const error = screen.getByText(/X \+ width must not exceed 1/);
    expect(error).toBeInTheDocument();
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input.getAttribute("aria-describedby")).toBe(error.id);
    // The invalid draft is preserved for correction, not discarded.
    expect((input as HTMLInputElement).value).toBe("0.8");
  });

  it("rejects non-numeric input without losing it", async () => {
    const spy = renderHarness(BASE);
    const input = screen.getByLabelText(/Y \(0–1 of page height\)/);
    fireEvent.change(input, { target: { value: "" } });
    fireEvent.blur(input);
    expect(spy).not.toHaveBeenCalled();
    expect(screen.getByText("Enter a number.")).toBeInTheDocument();
  });

  it("Escape discards the draft and resyncs to the committed value", async () => {
    const spy = renderHarness(BASE);
    const input = screen.getByLabelText(/X \(0–1 of page width\)/);
    fireEvent.change(input, { target: { value: "0.9" } });
    fireEvent.keyDown(input, { key: "Escape" });
    expect((input as HTMLInputElement).value).toBe("0.1");
    expect(spy).not.toHaveBeenCalled();
  });

  it("renders read-only geometry text when editing is not allowed", () => {
    render(
      <ul>
        <RegionNumericRow
          region={BASE}
          title="NAME region"
          pageCount={3}
          canEdit={false}
          onChange={() => {}}
          onRemove={() => {}}
        />
      </ul>,
    );
    expect(screen.getByText(/x=0.100 y=0.100 w=0.500 h=0.400/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/Width/)).not.toBeInTheDocument();
  });
});
