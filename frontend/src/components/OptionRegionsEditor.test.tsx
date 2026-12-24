import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { OptionRegionsEditor, type OptionRegion } from "./OptionRegionsEditor";

const REGIONS: OptionRegion[] = [
  { rect: [0.1, 0.2, 0.1, 0.1] },
  { rect: [0.3, 0.2, 0.1, 0.1] },
];

function renderEditor(overrides: Partial<Parameters<typeof OptionRegionsEditor>[0]> = {}) {
  const onChange = vi.fn();
  const onDetect = vi.fn().mockResolvedValue([{ rect: [0.5, 0.5, 0.1, 0.1] }]);
  render(
    <OptionRegionsEditor
      previewUrl="/preview.png"
      regions={REGIONS}
      optionLabels={["A", "B"]}
      disabled={false}
      onChange={onChange}
      onDetect={onDetect}
      {...overrides}
    />,
  );
  return { onChange, onDetect };
}

describe("OptionRegionsEditor", () => {
  it("renders a labeled box per region in option order", () => {
    renderEditor();
    expect(screen.getByRole("button", { name: "Option region A" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Option region B" })).toBeInTheDocument();
    expect(screen.getByAltText(/Blank template rendering of the question region/)).toHaveAttribute(
      "src",
      "/preview.png",
    );
  });

  it("removes a region via its delete button", async () => {
    const user = userEvent.setup();
    const { onChange } = renderEditor();
    const list = screen.getByRole("list", { name: "Option region order" });
    await user.click(
      within(list).getByRole("button", { name: "Remove option region A" }),
    );
    expect(onChange).toHaveBeenCalledWith([REGIONS[1]]);
  });

  it("reorders regions with the earlier/later buttons", async () => {
    const user = userEvent.setup();
    const { onChange } = renderEditor();
    const list = screen.getByRole("list", { name: "Option region order" });
    await user.click(
      within(list).getByRole("button", { name: "Move option B earlier" }),
    );
    expect(onChange).toHaveBeenCalledWith([REGIONS[1], REGIONS[0]]);
  });

  it("nudges a region with arrow keys", async () => {
    const user = userEvent.setup();
    const { onChange } = renderEditor();
    const box = screen.getByRole("button", { name: "Option region A" });
    box.focus();
    await user.keyboard("{ArrowRight}");
    const next = onChange.mock.calls[0][0] as OptionRegion[];
    expect(next[0].rect[0]).toBeCloseTo(0.105, 5);
    expect(next[1]).toEqual(REGIONS[1]);
  });

  it("replaces regions with auto-detected suggestions", async () => {
    const user = userEvent.setup();
    const { onChange, onDetect } = renderEditor();
    await user.click(screen.getByRole("button", { name: "Auto-detect regions" }));
    expect(onDetect).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenCalledWith([{ rect: [0.5, 0.5, 0.1, 0.1] }]);
  });

  it("warns when region count differs from option count", () => {
    renderEditor({ optionLabels: ["A", "B", "C"] });
    expect(screen.getByText(/counts must match/)).toBeInTheDocument();
  });


  it("keeps compact overlay affordances at a 24px hit area via hit-slop (A11Y-17)", () => {
    renderEditor();
    // The visual glyphs stay small for canvas-overlay density, but the
    // hit-slop pseudo-element expands the hit-testable area to 24×24.
    const resize = screen.getByRole("button", { name: "Resize option region A" });
    expect(resize).toHaveClass("hit-slop");
    const overlayRemove = document.querySelector(
      'button[aria-label="Remove option region A"].hit-slop',
    );
    expect(overlayRemove).not.toBeNull();
    // Inside the region's own top-left corner: the hit area can never
    // leave the region box and collide with neighbors or canvas chrome.
    expect(overlayRemove).toHaveClass("left-0.5", "top-0.5");
    // The list-row reorder/remove text buttons carry explicit min sizing.
    const list = screen.getByRole("list", { name: "Option region order" });
    expect(
      within(list).getByRole("button", { name: "Move option A later" }),
    ).toHaveClass("min-h-6", "min-w-6");
  });

  it("keeps the full-size handle glyph and slop when the rendered size is unmeasured", () => {
    // jsdom performs no layout, so the measured size is 0 and the editor
    // falls back to the full default plan — the same rendering
    // normal-sized regions get in a real browser. Small-region shrinking
    // is unit-tested against planRegionHandles directly.
    renderEditor();
    const resize = screen.getByRole("button", { name: "Resize option region A" });
    expect(resize).toHaveClass("h-3", "w-3");
    expect((resize as HTMLElement).style.width).toBe("");
    expect((resize as HTMLElement).style.getPropertyValue("--hit-slop-min-x")).toBe("");
    expect((resize as HTMLElement).style.getPropertyValue("--hit-slop-min-y")).toBe("");
  });

  it("disables editing controls when disabled", () => {
    renderEditor({ disabled: true });
    expect(screen.getByRole("button", { name: "Auto-detect regions" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Add region" })).toBeDisabled();
    const list = screen.getByRole("list", { name: "Option region order" });
    expect(
      within(list).getByRole("button", { name: "Remove option region A" }),
    ).toBeDisabled();
  });
});
