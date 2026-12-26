import { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  MIN_REGION,
  RegionBox,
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

describe("RegionBox adaptive resize handles", () => {
  function renderBox() {
    const { container } = render(
      <RegionBox
        region={{ id: 1, kind: "name", rect: [0.1, 0.1, 0.4, 0.3] }}
        canEdit
        onRemove={() => {}}
        onResizeStart={() => {}}
      />,
    );
    return container;
  }

  it("renders all 8 hit-slop handles when the rendered size is unmeasured", () => {
    // jsdom performs no layout, so the measured size is 0 and the editor
    // must fall back to the full default handle plan — the same rendering
    // normal-sized regions get in a real browser.
    const container = renderBox();
    expect(container.querySelectorAll(".hit-slop")).toHaveLength(8);
  });

  it("keeps the original fixed glyph styling and no shrunk slop vars by default", () => {
    const container = renderBox();
    const handles = container.querySelectorAll<HTMLElement>(".hit-slop");
    for (const handle of handles) {
      expect(handle).toHaveClass("h-3", "w-3");
      expect(handle.style.width).toBe("");
      expect(handle.style.getPropertyValue("--hit-slop-min-x")).toBe("");
      expect(handle.style.getPropertyValue("--hit-slop-min-y")).toBe("");
    }
    // Corner handles keep the exact original offsets.
    const nw = Array.from(handles).find((el) => el.style.left === "-5px" && el.style.top === "-5px");
    expect(nw).toBeDefined();
  });

  it("renders no handles at all when editing is not allowed", () => {
    const { container } = render(
      <RegionBox
        region={{ id: 1, kind: "name", rect: [0.1, 0.1, 0.4, 0.3] }}
        canEdit={false}
        onRemove={() => {}}
        onResizeStart={() => {}}
      />,
    );
    expect(container.querySelectorAll(".hit-slop")).toHaveLength(0);
  });

  it("lightly shades the region and shows its concise label inside", () => {
    const { container } = render(
      <RegionBox
        region={{ id: 1, kind: "name", rect: [0.1, 0.1, 0.4, 0.3] }}
        canEdit
        displayLabel="Name"
        onRemove={() => {}}
        onResizeStart={() => {}}
      />,
    );
    expect(container.firstElementChild).toHaveClass("bg-sky-300/20");
    const label = screen.getByText("Name");
    expect(label).toHaveClass(
      "max-w-full",
      "overflow-hidden",
      "bg-white/80",
      "text-sm",
      "leading-5",
    );
    // The editable box's accessible name and the template image text
    // equivalent already carry the region identity; the visual chip is
    // hidden from AT to avoid duplicate announcement. It is centered and
    // clipped by an inner overlay so even a shallow region cannot overflow
    // its box.
    expect(label.parentElement).toHaveAttribute("aria-hidden", "true");
    expect(label.parentElement).toHaveClass(
      "absolute",
      "inset-0",
      "flex",
      "items-center",
      "justify-center",
      "overflow-hidden",
    );
  });
});
