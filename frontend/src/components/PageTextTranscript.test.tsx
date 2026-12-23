import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { PageTextTranscript } from "./PageTextTranscript";
import type { PageTextDocument } from "../api/client";

function doc(status: string, pages: PageTextDocument["pages"] = []): PageTextDocument {
  return { status, pages };
}

describe("PageTextTranscript", () => {
  it("announces extraction progress in a polite live region while pending", () => {
    render(<PageTextTranscript doc={doc("pending")} error={null} />);
    expect(screen.getByRole("status")).toHaveTextContent(
      /Text extraction is in progress/,
    );
  });

  it("renders per-page headings and text when complete", () => {
    render(
      <PageTextTranscript
        doc={doc("complete", [
          { page: 1, text: "First page content", source: "embedded" },
          { page: 2, text: "Second page handwriting", source: "ocr" },
        ])}
        error={null}
      />,
    );
    expect(
      screen.getByRole("heading", { name: "Page 1" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Page 2" }),
    ).toBeInTheDocument();
    expect(screen.getByText("First page content")).toBeInTheDocument();
    expect(screen.getByText("Second page handwriting")).toBeInTheDocument();
  });

  it("labels OCR-sourced text as approximate", () => {
    render(
      <PageTextTranscript
        doc={doc("complete", [{ page: 1, text: "Scan text", source: "ocr" }])}
        error={null}
      />,
    );
    expect(screen.getByText(/Recognized by OCR/)).toBeInTheDocument();
  });

  it("does not label embedded text as approximate", () => {
    render(
      <PageTextTranscript
        doc={doc("complete", [{ page: 1, text: "Digital text", source: "embedded" }])}
        error={null}
      />,
    );
    expect(screen.queryByText(/Recognized by OCR/)).not.toBeInTheDocument();
  });

  it("explains pages with no recoverable text", () => {
    render(
      <PageTextTranscript
        doc={doc("complete", [{ page: 1, text: "", source: "none" }])}
        error={null}
      />,
    );
    expect(
      screen.getByText(/No text could be recovered from this page/),
    ).toBeInTheDocument();
  });

  it("points at the instructor path when extraction failed", () => {
    render(<PageTextTranscript doc={doc("failed")} error={null} />);
    expect(
      screen.getByText(/Ask\s*your instructor for an accessible copy/),
    ).toBeInTheDocument();
  });

  it("surfaces load errors", () => {
    render(
      <PageTextTranscript doc={null} error="The text alternative could not be loaded." />,
    );
    expect(
      screen.getByText("The text alternative could not be loaded."),
    ).toBeInTheDocument();
  });
});

describe("PageTextTranscript staff audience", () => {
  it("omits the learner-facing instructor instruction when failed", () => {
    render(<PageTextTranscript doc={doc("failed")} error={null} audience="staff" />);
    expect(
      screen.getByText(/Text could not be extracted automatically/),
    ).toBeInTheDocument();
    expect(
      screen.queryByText(/instructor for an accessible copy/),
    ).not.toBeInTheDocument();
  });

  it("explains redacted pages honestly instead of rendering text", () => {
    render(
      <PageTextTranscript
        doc={doc("complete", [
          { page: 1, text: "", source: "redacted" },
          { page: 2, text: "Answer text", source: "ocr" },
        ])}
        error={null}
        audience="staff"
      />,
    );
    expect(
      screen.getByText(/withheld because it contains the student/),
    ).toBeInTheDocument();
    expect(screen.getByText(/anonymizes grading/)).toBeInTheDocument();
    // No redacted text leaks through, and other pages are unaffected.
    expect(screen.getByText("Answer text")).toBeInTheDocument();
  });
});
