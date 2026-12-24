import { useState } from "react";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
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

/** Stateful harness: the editor is controlled, so accumulated edits
 * (repeat nudges, focus-after-create) need a wrapper that applies
 * onChange back into state. */
function StatefulEditor() {
  const [regions, setRegions] = useState<OptionRegion[]>(REGIONS);
  return (
    <OptionRegionsEditor
      previewUrl="/preview.png"
      regions={regions}
      optionLabels={["A", "B", "C"]}
      disabled={false}
      onChange={setRegions}
      onDetect={() => Promise.resolve([])}
    />
  );
}

function regionBox(name: string | RegExp) {
  return screen.getByRole("group", { name });
}

describe("OptionRegionsEditor", () => {
  it("renders a labeled box per region in option order with coordinates in the name", () => {
    renderEditor();
    const a = regionBox(/Option region A/);
    expect(a).toBeInTheDocument();
    expect(a).toHaveAccessibleName(
      "Option region A, option 1, x 0.100, y 0.200, width 0.100, height 0.100",
    );
    expect(a).toHaveAttribute("aria-roledescription", "editable region");
    expect(regionBox(/Option region B/)).toBeInTheDocument();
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
    const box = regionBox(/Option region A/);
    box.focus();
    await user.keyboard("{ArrowRight}");
    const next = onChange.mock.calls[0][0] as OptionRegion[];
    expect(next[0].rect[0]).toBeCloseTo(0.105, 5);
    expect(next[1]).toEqual(REGIONS[1]);
  });

  it("resizes a region with Shift+arrow keys", async () => {
    const user = userEvent.setup();
    const { onChange } = renderEditor();
    const box = regionBox(/Option region A/);
    box.focus();
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    const next = onChange.mock.calls[0][0] as OptionRegion[];
    expect(next[0].rect[2]).toBeCloseTo(0.105, 5);
    expect(next[0].rect[0]).toBeCloseTo(0.1, 5);
    await user.keyboard("{Shift>}{ArrowUp}{/Shift}");
    const next2 = onChange.mock.calls[1][0] as OptionRegion[];
    expect(next2[0].rect[3]).toBeCloseTo(0.095, 5);
  });

  it("clamps keyboard movement at the image bounds", async () => {
    const user = userEvent.setup();
    render(<StatefulEditor />);
    const box = regionBox(/Option region A/);
    box.focus();
    for (let i = 0; i < 30; i += 1) {
      await user.keyboard("{ArrowLeft}");
    }
    expect(regionBox(/Option region A/)).toHaveAccessibleName(
      "Option region A, option 1, x 0.000, y 0.200, width 0.100, height 0.100",
    );
  });

  it("focuses a keyboard-created region once it renders", async () => {
    const user = userEvent.setup();
    render(<StatefulEditor />);
    await user.click(screen.getByRole("button", { name: "Add region" }));
    expect(regionBox(/Option region C/)).toHaveFocus();
    // …and it is immediately keyboard-editable.
    await user.keyboard("{ArrowRight}");
    expect(regionBox(/Option region C/)).toHaveAccessibleName(
      "Option region C, option 3, x 0.135, y 0.130, width 0.120, height 0.080",
    );
  });

  it("removes the focused region with the Delete key", async () => {
    const user = userEvent.setup();
    const { onChange } = renderEditor();
    const box = regionBox(/Option region A/);
    box.focus();
    await user.keyboard("{Delete}");
    expect(onChange).toHaveBeenCalledWith([REGIONS[1]]);
  });

  it("Escape leaves the region by moving focus to the Add region button", async () => {
    const user = userEvent.setup();
    const { onChange } = renderEditor();
    const box = regionBox(/Option region A/);
    box.focus();
    expect(box).toHaveFocus();
    await user.keyboard("{Escape}");
    // Predictable documented target — never a silent drop to <body>.
    expect(screen.getByRole("button", { name: "Add region" })).toHaveFocus();
    expect(onChange).not.toHaveBeenCalled();
  });

  it("never intercepts Tab: focus walks the natural order through the editor", async () => {
    const user = userEvent.setup();
    renderEditor();
    const box = regionBox(/^Option region A/);
    box.focus();
    // The region's keydown handler must not preventDefault Tab.
    expect(fireEvent.keyDown(box, { key: "Tab" })).toBe(true);
    // Focus walks the natural DOM order forward through the editor's
    // controls: out of region A's box into its overlay remove button,
    // then onward to region B's box — no redirection, no trap.
    await user.tab();
    expect(
      screen.getAllByRole("button", { name: "Remove option region A" })[0],
    ).toHaveFocus();
    await user.tab();
    expect(regionBox(/^Option region B/)).toHaveFocus();
  });

  it("Add region creates a focused, default-sized, keyboard-editable region and announces it", async () => {
    const user = userEvent.setup();
    const { onChange } = renderEditor();
    await user.click(screen.getByRole("button", { name: "Add region" }));
    const next = onChange.mock.calls[0][0] as OptionRegion[];
    expect(next).toHaveLength(3);
    const created = next[2].rect;
    expect(created[2]).toBeGreaterThanOrEqual(0.01);
    expect(created[3]).toBeGreaterThanOrEqual(0.01);
    // The live region announces the creation with its geometry — no
    // embedded tutorial text (the instructions are already visible and
    // linked through aria-describedby).
    expect(screen.getByText("Option region #3 created — x 0.130, y 0.130, width 0.120, height 0.080.")).toBeInTheDocument();
  });

  it("keeps the pointer draw-create workflow behind the draw-mode toggle", async () => {
    const user = userEvent.setup();
    renderEditor();
    expect(screen.queryByText(/Drag on the image to draw a region/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Draw region with pointer" }));
    expect(screen.getByText(/Drag on the image to draw a region/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel drawing" }));
    expect(screen.queryByText(/Drag on the image to draw a region/)).not.toBeInTheDocument();
  });

  it("shows visible keyboard instructions that do not present dragging as the only method", () => {
    renderEditor();
    const instructions = screen.getByText(/Keyboard: Tab to a region/);
    expect(instructions).toBeInTheDocument();
    expect(instructions).toHaveTextContent(/arrow keys to move/);
    expect(instructions).toHaveTextContent(/Shift \+ arrow keys to resize/);
    // The region body references the instructions programmatically.
    expect(regionBox(/Option region A/)).toHaveAttribute(
      "aria-describedby",
      instructions.id,
    );
  });

  it("coalesces keyboard movement announcements to the settled final position", async () => {
    vi.useFakeTimers();
    try {
      render(<StatefulEditor />);
      const box = regionBox(/Option region A/);
      box.focus();
      // A burst of autorepeat-speed keystrokes (fireEvent is
      // synchronous, so no timer-dependent user-event interplay):
      // nothing is announced per keystroke — only the settled final
      // geometry, once.
      fireEvent.keyDown(box, { key: "ArrowRight" });
      fireEvent.keyDown(box, { key: "ArrowRight" });
      fireEvent.keyDown(box, { key: "ArrowRight" });
      expect(screen.queryByText(/Option region A moved/)).not.toBeInTheDocument();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(500);
      });
      const announcements = screen.getAllByText(/Option region A moved — /);
      expect(announcements).toHaveLength(1);
      expect(announcements[0]).toHaveTextContent(
        "Option region A moved — x 0.115, y 0.200, width 0.100, height 0.100.",
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it("announces reordering through the polite live region", async () => {
    const user = userEvent.setup();
    renderEditor();
    const list = screen.getByRole("list", { name: "Option region order" });
    await user.click(within(list).getByRole("button", { name: "Move option B earlier" }));
    expect(screen.getByText(/moved earlier — now first of 2/)).toBeInTheDocument();
  });

  it("announces removal through the polite live region", async () => {
    const user = userEvent.setup();
    renderEditor();
    const list = screen.getByRole("list", { name: "Option region order" });
    await user.click(within(list).getByRole("button", { name: "Remove option region A" }));
    expect(screen.getByText("Option region A removed.")).toBeInTheDocument();
  });

  it("moves focus to the surviving region when the focused region is deleted", async () => {
    const user = userEvent.setup();
    render(<StatefulEditor />);
    const box = regionBox(/Option region A/);
    box.focus();
    await user.keyboard("{Delete}");
    // The region that shifted into the removed one's position receives
    // focus — never the document body. (Labels are positional: array
    // order maps to option order, so the x 0.300 region is now option
    // 1 and carries label A.)
    expect(regionBox(/^Option region A, option 1, x 0\.300/)).toHaveFocus();
  });

  it("moves focus to the previous survivor when the last region is deleted", async () => {
    const user = userEvent.setup();
    render(<StatefulEditor />);
    const box = regionBox(/Option region B/);
    box.focus();
    await user.keyboard("{Delete}");
    expect(regionBox(/^Option region A, option 1, x 0\.100/)).toHaveFocus();
  });

  it("moves focus to the Add region button when the final region is removed", async () => {
    const user = userEvent.setup();
    render(<StatefulEditor />);
    const list = screen.getByRole("list", { name: "Option region order" });
    await user.click(within(list).getByRole("button", { name: "Remove option region A" }));
    // After the first removal the survivor shifts into position 1 and
    // is labelled A (positional labels) — remove it too.
    await user.click(within(list).getByRole("button", { name: "Remove option region A" }));
    expect(screen.getByRole("button", { name: "Add region" })).toHaveFocus();
  });

  it("moves focus to the survivor when removal starts from the order list", async () => {
    const user = userEvent.setup();
    render(<StatefulEditor />);
    const list = screen.getByRole("list", { name: "Option region order" });
    await user.click(within(list).getByRole("button", { name: "Remove option region A" }));
    expect(regionBox(/^Option region A, option 1, x 0\.300/)).toHaveFocus();
  });

  it("Escape exits pointer draw mode", async () => {
    const user = userEvent.setup();
    renderEditor();
    await user.click(screen.getByRole("button", { name: "Draw region with pointer" }));
    expect(screen.getByText(/Drag on the image to draw a region/)).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByText(/Drag on the image to draw a region/)).not.toBeInTheDocument();
  });

  it("commits numeric geometry edits through the per-region inputs", async () => {
    const user = userEvent.setup();
    const { onChange } = renderEditor();
    const xInput = screen.getByLabelText("X (0–1) option A");
    await user.clear(xInput);
    await user.type(xInput, "0.25");
    await user.tab();
    const next = onChange.mock.calls[0][0] as OptionRegion[];
    expect(next[0].rect[0]).toBeCloseTo(0.25, 5);
    expect(next[0].rect[1]).toBeCloseTo(0.2, 5);
  });

  it("rejects out-of-bounds numeric input with inline error and announcement", async () => {
    const user = userEvent.setup();
    const { onChange } = renderEditor();
    const xInput = screen.getByLabelText("X (0–1) option A");
    await user.clear(xInput);
    await user.type(xInput, "0.95");
    await user.tab();
    expect(onChange).not.toHaveBeenCalled();
    expect(xInput).toHaveAttribute("aria-invalid", "true");
    expect(screen.getAllByText(/X \+ width must not exceed 1/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/Option region A: X \+ width must not exceed 1/)).toBeInTheDocument();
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
    // The resize handle is a pointer-only aria-hidden affordance — its
    // keyboard equivalent is Shift+arrows on the region body plus the
    // numeric width/height inputs.
    const resize = document.querySelector("span.hit-slop.cursor-nwse-resize");
    expect(resize).not.toBeNull();
    expect(resize).toHaveAttribute("aria-hidden", "true");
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
    const resize = document.querySelector<HTMLElement>("span.hit-slop.cursor-nwse-resize")!;
    expect(resize).toHaveClass("h-3", "w-3");
    expect(resize.style.width).toBe("");
    expect(resize.style.getPropertyValue("--hit-slop-min-x")).toBe("");
    expect(resize.style.getPropertyValue("--hit-slop-min-y")).toBe("");
  });

  it("disables editing controls when disabled", () => {
    renderEditor({ disabled: true });
    expect(screen.getByRole("button", { name: "Auto-detect regions" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Add region" })).toBeDisabled();
    const list = screen.getByRole("list", { name: "Option region order" });
    expect(
      within(list).getByRole("button", { name: "Remove option region A" }),
    ).toBeDisabled();
    // The region body leaves the tab order and the numeric inputs disable.
    expect(regionBox(/Option region A/)).toHaveAttribute("tabindex", "-1");
    expect(screen.getByLabelText("X (0–1) option A")).toBeDisabled();
  });
});
