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
      "/help/other#section",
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
    const ext = screen.getByRole("link", {
      name: "ext opens in a new tab",
    });
    expect(ext).toHaveAttribute("href", "https://example.com/spec.md");
    expect(ext).toHaveAttribute("target", "_blank");
    expect(ext).toHaveAttribute("rel", "noopener noreferrer");
    expect(
      screen.getByRole("link", { name: "proto opens in a new tab" }),
    ).toHaveAttribute("href", "//cdn.example.com/x.md");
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


  it("adds stable anchor ids to headings", () => {
    renderMd("## Review, release, and export\n\nBody.");
    const heading = screen.getByRole("heading", {
      name: "Review, release, and export",
    });
    expect(heading).toHaveAttribute("id", "review-release-and-export");
    expect(heading).toHaveAttribute("tabindex", "-1");
  });

describe("HelpMarkdown images", () => {
  it("resolves bundled help images to their asset URL", () => {
    renderMd("![course](images/course-overview.png)");
    const img = screen.getByRole("img", { name: "course" });
    // The literal markdown path is never a valid asset URL — a bundled
    // resolution must rewrite it to the imported asset.
    expect(img.getAttribute("src")).not.toBe("images/course-overview.png");
    expect(img.getAttribute("src")).toContain("course-overview.png");
  });

  it("passes through image sources that are not bundled help images", () => {
    renderMd("![diagram](https://example.com/diagram.png)");
    const img = screen.getByRole("img", { name: "diagram" });
    expect(img).toHaveAttribute("src", "https://example.com/diagram.png");
    expect(img).toHaveAttribute("loading", "lazy");
  });

  it("does not rewrite absolute URLs whose basename matches a bundled image", () => {
    renderMd("![ext](https://cdn.example.com/course-overview.png)");
    const img = screen.getByRole("img", { name: "ext" });
    expect(img).toHaveAttribute("src", "https://cdn.example.com/course-overview.png");
  });
});


describe("HelpMarkdown tables", () => {
  it("renders GFM pipe tables as accessible tables with column headers", () => {
    renderMd(
      "| Capability | Instructor | TA |\n| --- | --- | --- |\n| Grade | Yes | Yes |\n| Export | Yes | No |",
    );
    const table = screen.getByRole("table");
    expect(table).toBeInTheDocument();
    expect(
      screen.getByRole("columnheader", { name: "Capability" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "TA" })).toBeInTheDocument();
    expect(screen.getAllByRole("cell", { name: "Yes" })).toHaveLength(3);
    expect(screen.getByRole("cell", { name: "No" })).toBeInTheDocument();
  });

  it("promotes first-column body cells to row headers", () => {
    renderMd(
      "| Capability | Instructor | TA |\n| --- | --- | --- |\n| Grade | Yes | Yes |\n| Export | Yes | No |",
    );
    const rowHeader = screen.getByRole("rowheader", { name: "Grade" });
    expect(rowHeader).toBeInTheDocument();
    expect(rowHeader).toHaveAttribute("scope", "row");
    expect(screen.getByRole("rowheader", { name: "Export" })).toBeInTheDocument();
    // Header-row cells keep their columnheader role rather than becoming row headers.
    expect(screen.queryByRole("rowheader", { name: "Capability" })).not.toBeInTheDocument();
  });

  it("stamps explicit column scope on header cells", () => {
    renderMd(
      "| Capability | Instructor | TA |\n| --- | --- | --- |\n| Grade | Yes | Yes |",
    );
    for (const name of ["Capability", "Instructor", "TA"]) {
      expect(screen.getByRole("columnheader", { name })).toHaveAttribute(
        "scope",
        "col",
      );
    }
  });
});
