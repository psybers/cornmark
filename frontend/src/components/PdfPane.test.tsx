import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { PdfPane } from "./PdfPane";

// react-pdf/pdf.js cannot run in jsdom; mock Document so tests can
// drive load success/failure explicitly.
const pdfMock = vi.hoisted(() => ({ failUrls: new Set<string>() }));
vi.mock("react-pdf", async () => {
  const React = await import("react");
  return {
    pdfjs: { GlobalWorkerOptions: { workerSrc: "" } },
    Document: ({
      children,
      file,
      onLoadSuccess,
      onLoadError,
    }: {
      children: React.ReactNode;
      file?: unknown;
      onLoadSuccess?: (doc: { numPages: number }) => void;
      onLoadError?: (error: Error) => void;
    }) => {
      React.useEffect(() => {
        if (typeof file === "string" && pdfMock.failUrls.has(file)) {
          onLoadError?.(new Error("Unexpected server response (400)"));
          return;
        }
        onLoadSuccess?.({ numPages: 2 });
      }, [file, onLoadSuccess, onLoadError]);
      return <div data-testid="pdf-document">{children}</div>;
    },
    Page: ({
      onRenderSuccess,
    }: {
      onRenderSuccess?: (page: { width: number; height: number }) => void;
    }) => {
      React.useEffect(() => {
        onRenderSuccess?.({ width: 600, height: 800 });
      }, [onRenderSuccess]);
      return <div data-testid="pdf-page" />;
    },
  };
});

function renderPane(url = "/file.pdf", onLoadError?: () => void) {
  return render(
    <PdfPane
      url={url}
      page={1}
      onPageChange={() => {}}
      zoom={1}
      onZoomChange={() => {}}
      rotation={0}
      onRotate={() => {}}
      pan={{ x: 0, y: 0 }}
      onPanChange={() => {}}
      onLoadError={onLoadError}
    />,
  );
}

describe("PdfPane", () => {
  it("shows an inline error when the document fails to load", async () => {
    pdfMock.failUrls.add("/missing.pdf");
    const onLoadError = vi.fn();
    renderPane("/missing.pdf", onLoadError);
    expect(
      await screen.findByText(/The PDF could not be loaded/),
    ).toBeInTheDocument();
    expect(onLoadError).toHaveBeenCalled();
    expect(screen.queryByTestId("pdf-document")).not.toBeInTheDocument();
  });

  it("recovers when the url changes after a failure", async () => {
    pdfMock.failUrls.add("/bad.pdf");
    const { rerender } = renderPane("/bad.pdf");
    expect(
      await screen.findByText(/The PDF could not be loaded/),
    ).toBeInTheDocument();

    // Parent falls back to a working URL: the pane retries and clears
    // the error instead of staying stuck.
    rerender(
      <PdfPane
        url="/good.pdf"
        page={1}
        onPageChange={() => {}}
        zoom={1}
        onZoomChange={() => {}}
        rotation={0}
        onRotate={() => {}}
        pan={{ x: 0, y: 0 }}
        onPanChange={() => {}}
      />,
    );
    await waitFor(() =>
      expect(screen.getByTestId("pdf-document")).toBeInTheDocument(),
    );
    expect(
      screen.queryByText(/The PDF could not be loaded/),
    ).not.toBeInTheDocument();
    expect(await screen.findByTestId("pdf-page")).toBeInTheDocument();
  });

  it("keeps working controls usable alongside the error state", async () => {
    pdfMock.failUrls.add("/err.pdf");
    const user = userEvent.setup();
    renderPane("/err.pdf");
    await screen.findByText(/The PDF could not be loaded/);
    // Toolbar still renders; zoom controls remain operable.
    await user.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(screen.getByRole("button", { name: "Zoom in" })).toBeEnabled();
  });

  it("exposes a focusable named viewport region", async () => {
    renderPane();
    await screen.findByTestId("pdf-document");
    const viewer = screen.getByRole("group", { name: "PDF page viewer" });
    expect(viewer).toHaveAttribute("tabindex", "0");
  });

  it("pans with arrow keys when the viewer is focused", async () => {
    const onPanChange = vi.fn();
    render(
      <PdfPane
        url="/file.pdf"
        page={1}
        onPageChange={() => {}}
        zoom={1}
        onZoomChange={() => {}}
        rotation={0}
        onRotate={() => {}}
        pan={{ x: 10, y: 20 }}
        onPanChange={onPanChange}
      />,
    );
    await screen.findByTestId("pdf-document");
    const viewer = screen.getByRole("group", { name: "PDF page viewer" });
    viewer.focus();
    fireEvent.keyDown(viewer, { key: "ArrowRight" });
    // Revealing content to the right shifts it left: x decreases.
    expect(onPanChange).toHaveBeenCalledWith({ x: -30, y: 20 });
    fireEvent.keyDown(viewer, { key: "ArrowDown" });
    expect(onPanChange).toHaveBeenCalledWith({ x: 10, y: -20 });
    fireEvent.keyDown(viewer, { key: "ArrowDown", shiftKey: true });
    expect(onPanChange).toHaveBeenCalledWith({ x: 10, y: -180 });
    fireEvent.keyDown(viewer, { key: "PageUp" });
    expect(onPanChange).toHaveBeenCalledWith({ x: 10, y: 220 });
    fireEvent.keyDown(viewer, { key: "Home" });
    expect(onPanChange).toHaveBeenCalledWith({ x: 0, y: 0 });
  });

  it("zooms with + and - keys when the viewer is focused", async () => {
    const onZoomChange = vi.fn();
    render(
      <PdfPane
        url="/file.pdf"
        page={1}
        onPageChange={() => {}}
        zoom={1}
        onZoomChange={onZoomChange}
        rotation={0}
        onRotate={() => {}}
        pan={{ x: 0, y: 0 }}
        onPanChange={() => {}}
      />,
    );
    await screen.findByTestId("pdf-document");
    const viewer = screen.getByRole("group", { name: "PDF page viewer" });
    viewer.focus();
    fireEvent.keyDown(viewer, { key: "+" });
    await waitFor(() => expect(onZoomChange).toHaveBeenCalled());
    expect(onZoomChange.mock.calls[0][0]).toBeGreaterThan(1);
  });

  it("stops handled keys from propagating to workspace shortcut listeners", async () => {
    renderPane();
    await screen.findByTestId("pdf-document");
    const viewer = screen.getByRole("group", { name: "PDF page viewer" });
    const spy = vi.fn();
    window.addEventListener("keydown", spy);
    try {
      viewer.focus();
      fireEvent.keyDown(viewer, { key: "ArrowRight" });
      expect(spy).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener("keydown", spy);
    }
  });

  it("offers single-pointer pan controls", async () => {
    const onPanChange = vi.fn();
    render(
      <PdfPane
        url="/file.pdf"
        page={1}
        onPageChange={() => {}}
        zoom={1}
        onZoomChange={() => {}}
        rotation={0}
        onRotate={() => {}}
        pan={{ x: 0, y: 0 }}
        onPanChange={onPanChange}
      />,
    );
    await screen.findByTestId("pdf-document");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Pan down" }));
    expect(onPanChange).toHaveBeenCalledWith({ x: 0, y: -40 });
    await user.click(screen.getByRole("button", { name: "Pan right" }));
    expect(onPanChange).toHaveBeenCalledWith({ x: -40, y: 0 });
  });


  it("ignores Ctrl/Meta/Alt-modified keys so browser shortcuts survive", async () => {
    const onPanChange = vi.fn();
    const onZoomChange = vi.fn();
    render(
      <PdfPane
        url="/file.pdf"
        page={1}
        onPageChange={() => {}}
        zoom={1}
        onZoomChange={onZoomChange}
        rotation={0}
        onRotate={() => {}}
        pan={{ x: 0, y: 0 }}
        onPanChange={onPanChange}
      />,
    );
    await screen.findByTestId("pdf-document");
    const viewer = screen.getByRole("group", { name: "PDF page viewer" });
    viewer.focus();
    fireEvent.keyDown(viewer, { key: "-", ctrlKey: true });
    fireEvent.keyDown(viewer, { key: "=", metaKey: true });
    fireEvent.keyDown(viewer, { key: "ArrowLeft", altKey: true });
    fireEvent.keyDown(viewer, { key: "Home", ctrlKey: true });
    expect(onPanChange).not.toHaveBeenCalled();
    expect(onZoomChange).not.toHaveBeenCalled();
  });

  it("does not start a drag from pointer interactions on the pan pad", async () => {
    const onPanChange = vi.fn();
    render(
      <PdfPane
        url="/file.pdf"
        page={1}
        onPageChange={() => {}}
        zoom={1}
        onZoomChange={() => {}}
        rotation={0}
        onRotate={() => {}}
        pan={{ x: 0, y: 0 }}
        onPanChange={onPanChange}
      />,
    );
    await screen.findByTestId("pdf-document");
    const viewer = screen.getByRole("group", { name: "PDF page viewer" });
    const padButton = screen.getByRole("button", { name: "Pan down" });
    // Press on the pad and drag across the viewport: no drag-pan may
    // result — the press belongs to the button, not the drag surface.
    fireEvent.pointerDown(padButton, { button: 0, pointerId: 1, clientX: 10, clientY: 10 });
    fireEvent.pointerMove(viewer, { pointerId: 1, clientX: 40, clientY: 60 });
    expect(onPanChange).not.toHaveBeenCalled();
    // The click itself still pans exactly once.
    fireEvent.pointerUp(padButton, { pointerId: 1 });
    const user = userEvent.setup();
    await user.click(padButton);
    expect(onPanChange).toHaveBeenCalledTimes(1);
    expect(onPanChange).toHaveBeenCalledWith({ x: 0, y: -40 });
  });

});
