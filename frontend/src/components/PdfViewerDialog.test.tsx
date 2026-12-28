import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { PdfViewerDialog } from "./PdfViewerDialog";

// react-pdf/pdf.js cannot run in jsdom; mock Document so tests can
// drive load success/failure explicitly and read the requested page.
const pdfMock = vi.hoisted(() => ({
  failUrls: new Set<string>(),
  numPages: 3,
}));
vi.mock("react-pdf", async () => {
  const React = await import("react");
  return {
    pdfjs: { GlobalWorkerOptions: { workerSrc: "" } },
    Document: ({
      children,
      file,
      error,
      onLoadSuccess,
      onLoadError,
    }: {
      children: React.ReactNode;
      file?: unknown;
      error?: React.ReactNode;
      onLoadSuccess?: (doc: { numPages: number }) => void;
      onLoadError?: (error: Error) => void;
    }) => {
      const failed = typeof file === "string" && pdfMock.failUrls.has(file);
      React.useEffect(() => {
        if (failed) {
          onLoadError?.(new Error("Unexpected server response (400)"));
          return;
        }
        onLoadSuccess?.({ numPages: pdfMock.numPages });
      }, [failed, onLoadSuccess, onLoadError]);
      // Mirror react-pdf: a failed document renders the `error` node
      // instead of children.
      return failed ? (
        <div data-testid="pdf-document">{error}</div>
      ) : (
        <div data-testid="pdf-document">{children}</div>
      );
    },
    Page: ({
      pageNumber,
      onRenderSuccess,
    }: {
      pageNumber: number;
      onRenderSuccess?: () => void;
    }) => {
      const cbRef = React.useRef(onRenderSuccess);
      cbRef.current = onRenderSuccess;
      React.useEffect(() => {
        cbRef.current?.();
      }, [pageNumber]);
      return <div data-testid="pdf-page">page {pageNumber}</div>;
    },
  };
});

function renderViewer(
  props: Partial<Parameters<typeof PdfViewerDialog>[0]> = {},
) {
  const onClose = vi.fn();
  const utils = render(
    <PdfViewerDialog
      url="/packet.pdf"
      initialPage={1}
      pageCount={3}
      label="Packet 1"
      onClose={onClose}
      {...props}
    />,
  );
  return { onClose, ...utils };
}

describe("PdfViewerDialog", () => {
  it("opens at the requested page and shows the page indicator", async () => {
    renderViewer({ initialPage: 2 });
    expect(await screen.findByText("page 2")).toBeInTheDocument();
    expect(screen.getByText("2 / 3")).toBeInTheDocument();
    expect(
      screen.getByRole("dialog", { name: "PDF viewer — Packet 1" }),
    ).toBeInTheDocument();
  });

  it("navigates pages with the side buttons and disables them at bounds", async () => {
    const user = userEvent.setup();
    renderViewer({ initialPage: 1 });
    await screen.findByText("page 1");

    const prev = screen.getByRole("button", { name: "Previous page" });
    const next = screen.getByRole("button", { name: "Next page" });
    expect(prev).toBeDisabled();
    expect(next).toBeEnabled();

    await user.click(next);
    expect(await screen.findByText("page 2")).toBeInTheDocument();
    expect(screen.getByText("2 / 3")).toBeInTheDocument();
    expect(prev).toBeEnabled();

    await user.click(next);
    await user.click(next); // clamped at last page
    expect(await screen.findByText("page 3")).toBeInTheDocument();
    expect(next).toBeDisabled();
    expect(prev).toBeEnabled();

    await user.click(prev);
    expect(await screen.findByText("page 2")).toBeInTheDocument();
  });

  it("can open initially zoomed and centers the highlighted region", async () => {
    const originalScrollIntoView = HTMLElement.prototype.scrollIntoView;
    const scrollIntoView = vi.fn();
    Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
      configurable: true,
      value: scrollIntoView,
    });
    try {
      renderViewer({
        initialZoom: 2,
        highlight: { page: 1, rect: [0.1, 0.2, 0.3, 0.4] },
      });
      await screen.findByText("page 1");

      expect(screen.getByText("200%")).toBeInTheDocument();
      await waitFor(() => expect(scrollIntoView).toHaveBeenCalled());
      expect(scrollIntoView).toHaveBeenCalledWith({
        block: "center",
        inline: "center",
      });
    } finally {
      if (originalScrollIntoView) {
        Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
          configurable: true,
          value: originalScrollIntoView,
        });
      } else {
        Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
      }
    }
  });

  it("zooms in and out from the bottom-right controls", async () => {
    const user = userEvent.setup();
    renderViewer();
    await screen.findByTestId("pdf-document");

    expect(screen.getByText("100%")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(screen.getByText("125%")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Zoom out" }));
    expect(screen.getByText("100%")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Rotate 90 degrees" })).toBeEnabled();
  });

  it("outlines the highlight rect on its page only and can disable rotate", async () => {
    const user = userEvent.setup();
    renderViewer({
      initialPage: 2,
      highlight: { page: 2, rect: [0.1, 0.2, 0.3, 0.4] },
      allowRotate: false,
    });
    await screen.findByText("page 2");

    expect(screen.getByTestId("pdf-highlight")).toHaveStyle({
      left: "10%",
      top: "20%",
      width: "30%",
      height: "40%",
    });
    expect(
      screen.getByRole("button", { name: "Rotate 90 degrees" }),
    ).toBeDisabled();
    // Zoom controls stay usable.
    expect(screen.getByRole("button", { name: "Zoom in" })).toBeEnabled();

    // Navigating away hides the outline.
    await user.click(screen.getByRole("button", { name: "Next page" }));
    await screen.findByText("page 3");
    expect(screen.queryByTestId("pdf-highlight")).not.toBeInTheDocument();
  });

  it("steps pages with arrow keys except when the event comes from the document scroll region (A11Y-20)", async () => {
    renderViewer({ initialPage: 1 });
    await screen.findByText("page 1");

    // Arrow keys from inside the PDF document scroll region must be left
    // alone so horizontal keyboard scrolling works — no page stepping.
    const region = screen.getByRole("region", { name: "PDF document pages" });
    fireEvent.keyDown(region, { key: "ArrowRight" });
    expect(screen.getByText("page 1")).toBeInTheDocument();
    expect(screen.getByText("1 / 3")).toBeInTheDocument();
    // Same for nested content inside the region.
    fireEvent.keyDown(screen.getByTestId("pdf-document"), { key: "ArrowRight" });
    expect(screen.getByText("page 1")).toBeInTheDocument();

    // Keys originating outside the region still step pages.
    fireEvent.keyDown(document.body, { key: "ArrowRight" });
    expect(await screen.findByText("page 2")).toBeInTheDocument();
    expect(screen.getByText("2 / 3")).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "ArrowLeft" });
    expect(await screen.findByText("page 1")).toBeInTheDocument();
  });

  it("zooms with +/- keyboard shortcuts, including from inside the document scroll region", async () => {
    renderViewer();
    await screen.findByTestId("pdf-document");
    expect(screen.getByText("100%")).toBeInTheDocument();

    // '+' and '=' both zoom in; '-' and '_' both zoom out.
    fireEvent.keyDown(document.body, { key: "+" });
    expect(screen.getByText("125%")).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "=" });
    expect(screen.getByText("150%")).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "-" });
    expect(screen.getByText("125%")).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "_" });
    expect(screen.getByText("100%")).toBeInTheDocument();

    // Focus inside the scrollable PDF document region must not disable
    // the zoom shortcuts — unlike arrows, +/- never scroll the region.
    const region = screen.getByRole("region", { name: "PDF document pages" });
    fireEvent.keyDown(region, { key: "+" });
    expect(screen.getByText("125%")).toBeInTheDocument();
    fireEvent.keyDown(screen.getByTestId("pdf-document"), { key: "-" });
    expect(screen.getByText("100%")).toBeInTheDocument();
  });

  it("never hijacks browser zoom or plain key presses with modifiers", async () => {
    renderViewer();
    await screen.findByTestId("pdf-document");
    for (const mods of [
      { ctrlKey: true },
      { metaKey: true },
      { altKey: true },
    ]) {
      fireEvent.keyDown(document.body, { key: "+", ...mods });
      fireEvent.keyDown(document.body, { key: "-", ...mods });
    }
    expect(screen.getByText("100%")).toBeInTheDocument();
  });

  it("suppresses zoom and page stepping when the target is editable", async () => {
    renderViewer();
    await screen.findByTestId("pdf-document");
    const input = document.createElement("input");
    document.body.appendChild(input);
    try {
      for (const key of ["+", "-", "=", "_"]) {
        fireEvent.keyDown(input, { key });
      }
      expect(screen.getByText("100%")).toBeInTheDocument();
      fireEvent.keyDown(input, { key: "ArrowRight" });
      expect(screen.getByText("page 1")).toBeInTheDocument();
    } finally {
      input.remove();
    }
  });

  it("closes on Escape, the close button, and backdrop click — but not on viewer clicks", async () => {
    const user = userEvent.setup();
    const { onClose, unmount } = renderViewer();
    await screen.findByTestId("pdf-document");

    await user.click(screen.getByRole("button", { name: "Close PDF viewer" }));
    expect(onClose).toHaveBeenCalledTimes(1);

    await user.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalledTimes(2);
    unmount();

    const second = renderViewer();
    await screen.findByTestId("pdf-document");
    // Clicking inside the viewer (e.g. on the PDF pane) must not close.
    await user.click(screen.getByTestId("pdf-document"));
    expect(second.onClose).not.toHaveBeenCalled();
    await user.click(screen.getByTestId("pdf-viewer-backdrop"));
    expect(second.onClose).toHaveBeenCalledTimes(1);
  });

  it("moves focus inside on open and traps Tab within the dialog", async () => {
    renderViewer();
    await screen.findByTestId("pdf-document");

    const dialog = screen.getByRole("dialog", { name: "PDF viewer — Packet 1" });
    // Focus starts inside the dialog on the first control.
    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Close PDF viewer" }),
    );

    // Tab from the last focusable control (the Open-PDF link) wraps back
    // to the first.
    const openLink = screen.getByRole("link", { name: /Open PDF in a new tab/ });
    openLink.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Close PDF viewer" }),
    );

    // Shift+Tab from the first control wraps to the last.
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(openLink);
  });

  it("locks page scroll while open and restores it on close", async () => {
    document.body.style.overflow = "";
    const { unmount } = renderViewer();
    await screen.findByTestId("pdf-document");
    expect(document.body.style.overflow).toBe("hidden");
    unmount();
    expect(document.body.style.overflow).toBe("");
  });

  it("shows an inline error when the PDF fails to load", async () => {
    pdfMock.failUrls.add("/broken.pdf");
    renderViewer({ url: "/broken.pdf" });
    expect(
      await screen.findByText(/The PDF could not be loaded/),
    ).toBeInTheDocument();
    // Controls stay usable so the user can still close or retry.
    expect(
      screen.getByRole("button", { name: "Close PDF viewer" }),
    ).toBeEnabled();
    pdfMock.failUrls.delete("/broken.pdf");
  });
});
