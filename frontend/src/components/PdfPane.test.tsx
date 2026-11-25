import { render, screen, waitFor } from "@testing-library/react";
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
    Page: () => <div data-testid="pdf-page" />,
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
});
