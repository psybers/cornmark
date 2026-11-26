import { render, screen } from "@testing-library/react";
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
    expect(screen.getByAltText("Question region on the blank template")).toHaveAttribute(
      "src",
      "/preview.png",
    );
  });

  it("removes a region via its delete button", async () => {
    const user = userEvent.setup();
    const { onChange } = renderEditor();
    await user.click(screen.getByRole("button", { name: "Remove option region A" }));
    expect(onChange).toHaveBeenCalledWith([REGIONS[1]]);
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

  it("disables editing controls when disabled", () => {
    renderEditor({ disabled: true });
    expect(screen.getByRole("button", { name: "Auto-detect regions" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Add region" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Remove option region A" })).toBeDisabled();
  });
});
