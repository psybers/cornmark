import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { HelpMarkdown } from "./HelpMarkdown";

function renderMd(text: string) {
  return render(
    <MemoryRouter>
      <HelpMarkdown text={text} />
    </MemoryRouter>,
  );
}

describe("HelpMarkdown links", () => {
  it("routes relative .md cross-links to /help/<slug>", () => {
    renderMd("See [the guide](other-article.md) for details.");
    expect(screen.getByRole("link", { name: "the guide" })).toHaveAttribute(
      "href",
      "/help/other-article",
    );
  });

  it("handles .md links in subdirectories and with query/hash suffixes", () => {
    renderMd("[a](guides/other.md#section) [b](other.md?x=1)");
    expect(screen.getByRole("link", { name: "a" })).toHaveAttribute(
      "href",
      "/help/other",
    );
    expect(screen.getByRole("link", { name: "b" })).toHaveAttribute(
      "href",
      "/help/other",
    );
  });

  it("does not rewrite absolute or external .md URLs", () => {
    renderMd(
      "[ext](https://example.com/spec.md) [proto](//cdn.example.com/x.md)",
    );
    const ext = screen.getByRole("link", { name: "ext" });
    expect(ext).toHaveAttribute("href", "https://example.com/spec.md");
    expect(ext).toHaveAttribute("target", "_blank");
    expect(ext).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getByRole("link", { name: "proto" })).toHaveAttribute(
      "href",
      "//cdn.example.com/x.md",
    );
  });

  it("routes other internal /… links via the SPA router", () => {
    renderMd("[home](/) [settings](/settings)");
    expect(screen.getByRole("link", { name: "home" })).toHaveAttribute(
      "href",
      "/",
    );
    expect(screen.getByRole("link", { name: "settings" })).toHaveAttribute(
      "href",
      "/settings",
    );
  });

  it("keeps same-page #anchor links as plain anchors", () => {
    renderMd("[section](#details)");
    const link = screen.getByRole("link", { name: "section" });
    expect(link).toHaveAttribute("href", "#details");
    expect(link).not.toHaveAttribute("target");
  });
});

describe("HelpMarkdown images", () => {
  it("passes through image sources that are not bundled help images", () => {
    renderMd("![diagram](https://example.com/diagram.png)");
    const img = screen.getByRole("img", { name: "diagram" });
    expect(img).toHaveAttribute("src", "https://example.com/diagram.png");
    expect(img).toHaveAttribute("loading", "lazy");
  });
});
