import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { PdfPane } from "./PdfPane";

// react-pdf/pdf.js cannot run in jsdom; mock Document so tests can
// drive load success/failure explicitly.
const pdfMock = vi.hoisted(() => ({
  failUrls: new Set<string>(),
  pageProps: [] as Record<string, unknown>[],
  deferRender: false,
  pendingRenders: [] as {
    bufferId: unknown;
    scale: unknown;
    render: () => void;
  }[],
}));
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
      ...rest
    }: {
      onRenderSuccess?: (page: { width: number; height: number }) => void;
      [key: string]: unknown;
    }) => {
      pdfMock.pageProps.push(rest);
      const cbRef = React.useRef(onRenderSuccess);
      cbRef.current = onRenderSuccess;
      const { bufferId, pageNumber, rotate, scale } = rest;
      React.useEffect(() => {
        const renderPage = () => cbRef.current?.({ width: 600, height: 800 });
        if (pdfMock.deferRender) {
          pdfMock.pendingRenders = pdfMock.pendingRenders.filter(
            (pending) => pending.bufferId !== bufferId,
          );
          pdfMock.pendingRenders.push({ bufferId, scale, render: renderPage });
          return;
        }
        renderPage();
      }, [bufferId, pageNumber, rotate, scale]);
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

  it("frames the question with the 0 key when the viewer is focused", async () => {
    const onZoomQuestion = vi.fn();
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
        onPanChange={() => {}}
        onZoomQuestion={onZoomQuestion}
      />,
    );
    await screen.findByTestId("pdf-document");
    const viewer = screen.getByRole("group", { name: "PDF page viewer" });
    viewer.focus();
    fireEvent.keyDown(viewer, { key: "0" });
    expect(onZoomQuestion).toHaveBeenCalledTimes(1);
  });

  it("leaves 0 unhandled when no question frame action is available", async () => {
    renderPane();
    await screen.findByTestId("pdf-document");
    const viewer = screen.getByRole("group", { name: "PDF page viewer" });
    const spy = vi.fn();
    window.addEventListener("keydown", spy);
    try {
      viewer.focus();
      fireEvent.keyDown(viewer, { key: "0" });
      expect(spy).toHaveBeenCalled();
    } finally {
      window.removeEventListener("keydown", spy);
    }
  });

  it("accumulates zoom steps while the prior hidden-buffer render is still pending", async () => {
    pdfMock.deferRender = true;
    pdfMock.pendingRenders = [];
    try {
      const zoomCommits: number[] = [];
      function Harness() {
        const [zoom, setZoom] = useState(1);
        return (
          <PdfPane
            url="/file.pdf"
            page={1}
            onPageChange={() => {}}
            zoom={zoom}
            onZoomChange={(z) => {
              zoomCommits.push(z);
              setZoom(z);
            }}
            rotation={0}
            onRotate={() => {}}
            pan={{ x: 0, y: 0 }}
            onPanChange={() => {}}
          />
        );
      }
      const flushRender = (bufferId: string, scale: number) => {
        const index = pdfMock.pendingRenders.findIndex(
          (pending) => pending.bufferId === bufferId && pending.scale === scale,
        );
        expect(index).toBeGreaterThanOrEqual(0);
        const [pending] = pdfMock.pendingRenders.splice(index, 1);
        act(() => pending.render());
      };

      render(<Harness />);
      await screen.findByTestId("pdf-document");
      flushRender("a", 1);

      fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
      await waitFor(() =>
        expect(
          pdfMock.pendingRenders.some(
            (pending) => pending.bufferId === "b" && pending.scale === 1.25,
          ),
        ).toBe(true),
      );
      fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
      await waitFor(() =>
        expect(
          pdfMock.pendingRenders.some(
            (pending) => pending.bufferId === "b" && pending.scale === 1.5,
          ),
        ).toBe(true),
      );

      flushRender("b", 1.5);
      await waitFor(() => expect(zoomCommits.at(-1)).toBe(1.5));
    } finally {
      pdfMock.deferRender = false;
      pdfMock.pendingRenders = [];
    }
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


  it("enables the PDF text layer so embedded text is screen-reader accessible", async () => {
    renderPane();
    await waitFor(() => expect(pdfMock.pageProps.length).toBeGreaterThan(0));
    // Exactly one buffer renders the text layer (the front one);
    // hidden duplicates could collide on pdf.js marked-content IDs.
    const enabled = pdfMock.pageProps.filter((props) => props.renderTextLayer !== false);
    expect(enabled.length).toBeGreaterThan(0);
    expect(pdfMock.pageProps.some((props) => props.renderTextLayer === false)).toBe(true);
  });

  it("offers a clearly labelled path to open the PDF in the native viewer", async () => {
    renderPane();
    const link = await screen.findByRole("link", {
      name: /Open PDF in a new tab.*more accessible/i,
    });
    expect(link).toHaveAttribute("href", "/file.pdf");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", expect.stringContaining("noopener"));
  });

  it("sizes pan-pad controls above the 24px target minimum with solid full-contrast colors", async () => {
    renderPane();
    await screen.findByTestId("pdf-document");
    for (const name of ["Pan up", "Pan down", "Pan left", "Pan right"]) {
      const button = screen.getByRole("button", { name });
      // WCAG 2.5.8: fixed 28×28px targets (h-7/w-7), above the 24px
      // minimum for these repetitive precision controls.
      expect(button.className).toContain("h-7");
      expect(button.className).toContain("w-7");
      // Solid, contrasting surface in all states — no opacity or
      // translucent background utilities, dark glyph on solid white.
      expect(button.className).toContain("bg-white");
      expect(button.className).not.toContain("bg-white/90");
      // (disabled:opacity-50 is the shared Button disabled treatment;
      // the failure mode here was resting-state/hover-dependent dimming)
      expect(button.className).not.toMatch(
        /(?:^|\s)(?:hover:|focus-within:|focus:)?opacity-(?:[0-9]+)(?:\s|$)/,
      );
      expect(button.className).toContain("text-slate-900");
    }
    // The pad container must not dim the cluster until hover/focus.
    const pad = screen.getByRole("button", { name: "Pan up" }).parentElement;
    expect(pad?.className ?? "").not.toMatch(
      /(?:hover:|focus-within:|focus:)?opacity-(?:[0-9]+)/,
    );
  });

  it("shows the viewer hint as readable solid-contrast text", async () => {
    renderPane();
    await screen.findByTestId("pdf-document");
    const hint = screen.getByText(/Focus viewer, then arrows pan/);
    // At least 12px (text-xs), full opacity, solid background, and a
    // slate-700 foreground that passes 4.5:1 on white.
    expect(hint.className).toContain("text-xs");
    expect(hint.className).not.toMatch(/text-\[10px\]/);
    expect(hint.className).not.toMatch(
      /(?:hover:|focus-within:|focus:)?opacity-(?:[0-9]+)/,
    );
    expect(hint.className).toContain("bg-white");
    expect(hint.className).toContain("text-slate-700");
  });

  it("exposes full keyboard instructions through a visible Keyboard help disclosure", async () => {
    renderPane();
    await screen.findByTestId("pdf-document");
    const user = userEvent.setup();
    const toggle = screen.getByRole("button", { name: "Keyboard help" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    // Full instructions are not visible to sighted users before opening
    // (the screen-reader copy is sr-only, so the visible panel is keyed
    // by its id rather than by text queries).
    expect(document.getElementById("pdf-pane-keyboard-help")).toBeNull();
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const panel = document.getElementById("pdf-pane-keyboard-help");
    expect(panel).not.toBeNull();
    expect(toggle).toHaveAttribute("aria-controls", "pdf-pane-keyboard-help");
    // The panel is visible (not sr-only) and covers the complete model.
    expect(panel?.className ?? "").not.toContain("sr-only");
    const visible = within(panel as HTMLElement);
    expect(visible.getByText(/Arrow keys pan the page/)).toBeInTheDocument();
    expect(visible.getByText(/Page Up and Page Down move vertically/)).toBeInTheDocument();
    expect(visible.getByText(/Home resets the view/)).toBeInTheDocument();
    expect(visible.getByText(/Plus and minus zoom/)).toBeInTheDocument();
    await user.click(toggle);
    expect(document.getElementById("pdf-pane-keyboard-help")).toBeNull();
  });

  it("keeps the full keyboard instructions available to screen readers even when the panel is closed", async () => {
    renderPane();
    await screen.findByTestId("pdf-document");
    const srHint = screen.getByText(
      /Keyboard: arrow keys pan the page, Shift plus arrow keys pan/,
    );
    expect(srHint.className).toContain("sr-only");
  });

  it("does not start a pan drag from the text layer so text stays selectable", async () => {
    renderPane();
    const viewport = await screen.findByRole("group", { name: /pdf/i });
    const textSpan = document.createElement("span");
    textSpan.className = "react-pdf-text-span";
    const textLayer = document.createElement("div");
    textLayer.className = "react-pdf__Page__textContent";
    textLayer.appendChild(textSpan);
    viewport.appendChild(textLayer);

    const setPointerCapture = vi.fn();
    (viewport as HTMLElement).setPointerCapture = setPointerCapture;
    fireEvent.pointerDown(textSpan, { button: 0, pointerId: 7, clientX: 10, clientY: 10 });
    expect(setPointerCapture).not.toHaveBeenCalled();

    // The text-layer container fills the whole page; drag-panning must
    // still work when the press lands on it (scans have no text spans).
    fireEvent.pointerDown(textLayer, { button: 0, pointerId: 9, clientX: 10, clientY: 10 });
    expect(setPointerCapture).toHaveBeenCalledTimes(1);

    // Panning outside the text layer is unaffected.
    fireEvent.pointerDown(viewport, { button: 0, pointerId: 8, clientX: 10, clientY: 10 });
    expect(setPointerCapture).toHaveBeenCalledTimes(2);
  });
});
