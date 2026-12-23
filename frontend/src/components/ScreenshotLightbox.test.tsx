import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ZoomableImage } from "./ScreenshotLightbox";

function renderZoomable() {
  return render(
    <ZoomableImage src="/img/shot.png" alt="Grading matrix screenshot" />,
  );
}

describe("ZoomableImage", () => {
  it("opens a dialog with the image when the thumbnail is clicked", async () => {
    renderZoomable();
    fireEvent.click(
      screen.getByRole("button", { name: "Enlarge image: Grading matrix screenshot" }),
    );

    const dialog = await screen.findByRole("dialog", {
      name: "Image preview",
    });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog.querySelector("img")).toHaveAttribute("src", "/img/shot.png");
  });

  it("shows the image's text equivalent as a caption inside the dialog (A11Y-15)", async () => {
    renderZoomable();
    fireEvent.click(
      screen.getByRole("button", { name: "Enlarge image: Grading matrix screenshot" }),
    );
    const dialog = await screen.findByRole("dialog", { name: "Image preview" });

    // The enlarged image carries the content, so the alt text is repeated
    // as a visible in-flow caption (never overlapping the image) and wired
    // as the dialog's description — the dialog's own name stays generic so
    // the text equivalent is announced once, not duplicated across name
    // and description.
    const caption = within(dialog).getByText("Grading matrix screenshot");
    expect(caption.id).not.toBe("");
    expect(dialog).toHaveAttribute("aria-describedby", caption.id);
    expect(dialog).toHaveAccessibleName("Image preview");
    expect(dialog).toHaveAccessibleDescription("Grading matrix screenshot");
    // The caption sits in the flex flow below the image, not overlaid on it.
    expect(caption).not.toHaveClass("absolute");
  });

  it("omits the caption when the image is decorative", async () => {
    render(<ZoomableImage src="/img/deco.png" alt="" />);
    fireEvent.click(screen.getByRole("button", { name: "Enlarge image" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).not.toHaveAttribute("aria-describedby");
  });

  it("closes on Escape", async () => {
    renderZoomable();
    fireEvent.click(
      screen.getByRole("button", { name: "Enlarge image: Grading matrix screenshot" }),
    );
    await screen.findByRole("dialog");

    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
  });

  it("closes on a backdrop click but not on an image click", async () => {
    renderZoomable();
    fireEvent.click(
      screen.getByRole("button", { name: "Enlarge image: Grading matrix screenshot" }),
    );
    const dialog = await screen.findByRole("dialog");

    // Clicking the image itself must not dismiss the preview.
    fireEvent.click(dialog.querySelector("img")!);
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    // A click on the backdrop (the dialog element itself) does.
    fireEvent.click(dialog);
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
  });

  it("closes via the close button", async () => {
    renderZoomable();
    fireEvent.click(
      screen.getByRole("button", { name: "Enlarge image: Grading matrix screenshot" }),
    );
    await screen.findByRole("dialog");

    fireEvent.click(screen.getByRole("button", { name: "Close preview" }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
  });

  it("moves focus into the dialog on open and traps Tab within it", async () => {
    renderZoomable();
    fireEvent.click(
      screen.getByRole("button", { name: "Enlarge image: Grading matrix screenshot" }),
    );
    const dialog = await screen.findByRole("dialog");

    // Initial focus lands inside the dialog on the close button, the
    // only focusable element.
    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Close preview" }),
    );

    // Tab and Shift+Tab stay trapped on the close button.
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Close preview" }),
    );
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Close preview" }),
    );
  });

  it("restores focus to the thumbnail trigger after closing", async () => {
    renderZoomable();
    const trigger = screen.getByRole("button", {
      name: "Enlarge image: Grading matrix screenshot",
    });
    trigger.focus();
    fireEvent.click(trigger);
    await screen.findByRole("dialog");

    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    expect(document.activeElement).toBe(trigger);
  });
});
