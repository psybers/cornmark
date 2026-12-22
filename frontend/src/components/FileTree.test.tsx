import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { FileTree } from "./FileTree";

describe("FileTree", () => {
  it("nests files under their directories", () => {
    render(
      <FileTree
        items={[
          { path: "pkg/__init__.py" },
          { path: "pkg/util.py" },
          { path: "main.py" },
        ]}
      />,
    );
    expect(screen.getByText("pkg/")).toBeInTheDocument();
    // Basenames render; the hierarchy stays visible and full paths are
    // exposed programmatically rather than only through a mouse tooltip.
    expect(screen.getAllByText("__init__.py")).toHaveLength(1);
    expect(screen.getByText("main.py", { selector: '[aria-hidden="true"]' })).toBeInTheDocument();
  });

  it("reports selection by full path", () => {
    const onSelect = vi.fn();
    render(
      <FileTree
        items={[
          { path: "a/b/deep.py", selected: true },
          { path: "a/shallow.py" },
        ]}
        onSelect={onSelect}
      />,
    );
    fireEvent.click(screen.getByText("deep.py"));
    expect(onSelect).toHaveBeenCalledWith("a/b/deep.py");
  });

  it("exposes the selected file as the current item to assistive tech", () => {
    render(
      <FileTree
        items={[
          { path: "a/b/deep.py", selected: true },
          { path: "a/shallow.py" },
        ]}
        onSelect={() => {}}
      />,
    );
    expect(screen.getByRole("button", { name: "a/b/deep.py" })).toHaveAttribute(
      "aria-current",
      "true",
    );
    expect(screen.getByRole("button", { name: /shallow\.py/ })).not.toHaveAttribute(
      "aria-current",
    );
  });

  it("sorts directories before files and renders labels", () => {
    render(
      <FileTree
        items={[
          { path: "zeta.py" },
          { path: "alpha/beta.py", label: "(binary)" },
        ]}
      />,
    );
    const alpha = screen.getByText("alpha/");
    const zeta = screen.getByText("zeta.py", { selector: '[aria-hidden="true"]' });
    expect(alpha.compareDocumentPosition(zeta)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(screen.getByText("(binary)")).toBeInTheDocument();
  });

  it("renders per-item children under the file row", () => {
    render(
      <FileTree
        items={[
          {
            path: "main.py",
            children: <pre>file contents</pre>,
          },
        ]}
        onSelect={vi.fn()}
      />,
    );
    expect(screen.getByText("file contents")).toBeInTheDocument();
  });

  it("renders plain rows without a select handler", () => {
    render(<FileTree items={[{ path: "docs/readme.txt", label: "12 bytes" }]} />);
    expect(screen.getByText("readme.txt")).toBeInTheDocument();
    expect(screen.getByText("docs/")).toBeInTheDocument();
    expect(screen.getByText("docs/readme.txt")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
