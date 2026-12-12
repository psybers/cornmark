import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AnnotationMarkdown } from "./AnnotationMarkdown";

describe("AnnotationMarkdown", () => {
  it("renders Markdown formatting", async () => {
    const { container } = render(
      <AnnotationMarkdown text={"**bold** and `code`\n\n- one\n- two"} />,
    );
    expect(await screen.findByText("bold")).toBeInTheDocument();
    expect(container.querySelector("strong")).toHaveTextContent("bold");
    expect(container.querySelector("code")).toHaveTextContent("code");
    expect(container.querySelectorAll("li")).toHaveLength(2);
  });

  it("renders headings and horizontal rules", async () => {
    const { container } = render(
      <AnnotationMarkdown text={"# Title\n\n## Sub\n\n---\n\nafter"} />,
    );
    expect(await screen.findByRole("heading", { level: 1, name: "Title" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "Sub" })).toBeInTheDocument();
    expect(container.querySelector("hr")).not.toBeNull();
    expect(screen.getByText("after")).toBeInTheDocument();
  });

  it("syntax-highlights fenced code blocks by language", async () => {
    const { container } = render(
      <AnnotationMarkdown text={"example:\n\n```python\ndef f():\n    return 1\n```"} />,
    );
    await waitFor(() => {
      expect(container.querySelector(".token.keyword")).not.toBeNull();
    });
    expect(container.querySelector("pre code")).toHaveTextContent("def f():");
  });

  it("opens links in a new tab", async () => {
    render(<AnnotationMarkdown text={"see [docs](https://example.com/x)"} />);
    const link = await screen.findByRole("link", {
      name: "docs opens in a new tab",
    });
    expect(link).toHaveAttribute("href", "https://example.com/x");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", expect.stringContaining("noopener"));
  });

  it("leaves inline code and unlabeled fences unhighlighted", async () => {
    const { container } = render(
      <AnnotationMarkdown text={"`x = 1`\n\n```\nplain text\n```"} />,
    );
    expect(container.querySelector("code")).toBeInTheDocument();
    // Give any lazy highlighter a chance to run, then assert no tokens.
    await new Promise((r) => setTimeout(r, 50));
    expect(container.querySelector(".token")).toBeNull();
  });
});
