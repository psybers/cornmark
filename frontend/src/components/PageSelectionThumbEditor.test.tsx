import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { SelectionItem } from "../api/client";
import {
  PageSelectionThumbEditor,
  type PageSelectionChange,
} from "./PageSelectionThumbEditor";

// react-pdf/pdf.js cannot run in jsdom; mock Document/Page with simple
// elements (same convention as PdfPane/LearnerExamPage tests).
vi.mock("react-pdf", () => ({
  pdfjs: { GlobalWorkerOptions: { workerSrc: "" } },
  Document: ({
    children,
    file,
  }: {
    children: ReactNode;
    file?: unknown;
  }) => (
    <div
      data-testid="pdf-document"
      data-file={typeof file === "string" ? file : undefined}
    >
      {children}
    </div>
  ),
  Page: ({ pageNumber }: { pageNumber: number }) => (
    <div data-testid="pdf-page" data-page={pageNumber} />
  ),
}));

const ITEMS: SelectionItem[] = [
  { question_id: 21, title: "Problem 1", points: "10.00", pages: [] },
  { question_id: 22, title: "Problem 2", points: "15.00", pages: [2] },
];

function renderEditor({
  items = ITEMS,
  pageCount = 3,
  editable = true,
  wholeDocumentClickBehavior = "select-only",
  onSaveAll,
  pageTexts,
}: {
  items?: SelectionItem[];
  pageCount?: number;
  editable?: boolean;
  wholeDocumentClickBehavior?: "select-only" | "exclude";
  onSaveAll?: (changes: PageSelectionChange[]) => Promise<SelectionItem[]>;
  pageTexts?: { page: number; text: string; source: string }[];
} = {}) {
  const saveMock = onSaveAll ?? vi.fn(async () => items);
  render(
    <PageSelectionThumbEditor
      items={items}
      pageCount={pageCount}
      editable={editable}
      wholeDocumentClickBehavior={wholeDocumentClickBehavior}
      pdfUrl="/api/v1/learner/courses/1/assignments/7/submission/files/71/"
      onSaveAll={saveMock}
      pageTexts={pageTexts}
    />,
  );
  return saveMock;
}

afterEach(() => {
  vi.clearAllMocks();
});

describe("PageSelectionThumbEditor", () => {
  it("renders a tab per question and one thumb per page", () => {
    renderEditor();
    expect(
      screen.getByRole("button", { name: /Q1 Problem 1/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Q2 Problem 2/ }),
    ).toBeInTheDocument();
    for (const n of [1, 2, 3]) {
      expect(
        screen.getByRole("button", { name: new RegExp(`^Page ${n} —`) }),
      ).toBeInTheDocument();
    }
    expect(
      screen.getByRole("button", {
        name: /Page 2 — .*Q2 \(Problem 2\)/,
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Shift\+click another page to select or deselect/),
    ).toHaveTextContent("Shift+Enter or Shift+Space");
  });

  it("clicking a thumb in whole-document mode selects only that page", async () => {
    const user = userEvent.setup();
    const onSaveAll = renderEditor();
    // Q1 is active by default and on Whole document: every page pressed.
    const page2 = screen.getByRole("button", { name: /^Page 2 —/ });
    expect(page2).toHaveAttribute("aria-pressed", "true");
    await user.click(page2);
    // The first click starts an explicit one-page selection.
    expect(page2).toHaveAttribute("aria-pressed", "true");
    expect(
      screen.getByRole("checkbox", { name: "Whole document" }),
    ).not.toBeChecked();
    expect(
      screen.getByText(
        "Click pages to add or remove them for this question.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("Not saved — use Save selections.")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /^Page 1 —/ }),
    ).toHaveAttribute("aria-pressed", "false");
    expect(
      screen.getByRole("button", { name: /^Page 3 —/ }),
    ).toHaveAttribute("aria-pressed", "false");
    expect(page2).toHaveAccessibleName(/selected for Problem 1; activate to remove/);
    // Save persists the explicit one-page selection for Q1 only.
    await user.click(screen.getByRole("button", { name: "Save selections" }));
    await waitFor(() => expect(onSaveAll).toHaveBeenCalledTimes(1));
    expect(onSaveAll).toHaveBeenCalledWith([
      { question_id: 21, pages: [2] },
    ]);
  });

  it("shift+click selects the inclusive range from the last clicked page", async () => {
    const user = userEvent.setup();
    const onSaveAll = renderEditor({
      items: [{ question_id: 21, title: "Problem 1", points: null, pages: [] }],
      pageCount: 5,
    });

    await user.click(screen.getByRole("button", { name: /^Page 2 —/ }));
    fireEvent.click(screen.getByRole("button", { name: /^Page 4 —/ }), {
      shiftKey: true,
    });

    for (const n of [2, 3, 4]) {
      expect(
        screen.getByRole("button", { name: new RegExp(`^Page ${n} —`) }),
      ).toHaveAttribute("aria-pressed", "true");
    }
    for (const n of [1, 5]) {
      expect(
        screen.getByRole("button", { name: new RegExp(`^Page ${n} —`) }),
      ).toHaveAttribute("aria-pressed", "false");
    }

    await user.click(screen.getByRole("button", { name: "Save selections" }));
    await waitFor(() => expect(onSaveAll).toHaveBeenCalledTimes(1));
    expect(onSaveAll).toHaveBeenCalledWith([
      { question_id: 21, pages: [2, 3, 4] },
    ]);
  });

  it("shift+click deselects the inclusive range when the target is selected", async () => {
    const user = userEvent.setup();
    const onSaveAll = renderEditor({
      items: [{ question_id: 21, title: "Problem 1", points: null, pages: [] }],
      pageCount: 5,
    });

    await user.click(screen.getByRole("button", { name: /^Page 1 —/ }));
    fireEvent.click(screen.getByRole("button", { name: /^Page 4 —/ }), {
      shiftKey: true,
    });
    await user.click(screen.getByRole("button", { name: /^Page 3 —/ }));
    fireEvent.click(screen.getByRole("button", { name: /^Page 1 —/ }), {
      shiftKey: true,
    });

    for (const n of [1, 2, 3, 5]) {
      expect(
        screen.getByRole("button", { name: new RegExp(`^Page ${n} —`) }),
      ).toHaveAttribute("aria-pressed", "false");
    }
    expect(
      screen.getByRole("button", { name: /^Page 4 —/ }),
    ).toHaveAttribute("aria-pressed", "true");

    await user.click(screen.getByRole("button", { name: "Save selections" }));
    await waitFor(() => expect(onSaveAll).toHaveBeenCalledTimes(1));
    expect(onSaveAll).toHaveBeenCalledWith([
      { question_id: 21, pages: [4] },
    ]);
  });

  it("keeps staff whole-document clicks as single-page exclusions", async () => {
    const user = userEvent.setup();
    const onSaveAll = renderEditor({ wholeDocumentClickBehavior: "exclude" });
    const page2 = screen.getByRole("button", { name: /^Page 2 —/ });

    expect(
      screen.getByText("Every page is shown to graders — click a page to exclude it."),
    ).toBeInTheDocument();
    await user.click(page2);

    expect(page2).toHaveAttribute("aria-pressed", "false");
    expect(
      screen.getByRole("button", { name: /^Page 1 —/ }),
    ).toHaveAttribute("aria-pressed", "true");
    await user.click(screen.getByRole("button", { name: "Save selections" }));
    await waitFor(() => expect(onSaveAll).toHaveBeenCalledTimes(1));
    expect(onSaveAll).toHaveBeenCalledWith([
      { question_id: 21, pages: [1, 3] },
    ]);
  });

  it("shift+click extends staff whole-document exclusions across the range", async () => {
    const user = userEvent.setup();
    const onSaveAll = renderEditor({
      items: [{ question_id: 21, title: "Problem 1", points: null, pages: [] }],
      pageCount: 5,
      wholeDocumentClickBehavior: "exclude",
    });

    await user.click(screen.getByRole("button", { name: /^Page 2 —/ }));
    fireEvent.click(screen.getByRole("button", { name: /^Page 4 —/ }), {
      shiftKey: true,
    });

    for (const n of [1, 5]) {
      expect(
        screen.getByRole("button", { name: new RegExp(`^Page ${n} —`) }),
      ).toHaveAttribute("aria-pressed", "true");
    }
    for (const n of [2, 3, 4]) {
      expect(
        screen.getByRole("button", { name: new RegExp(`^Page ${n} —`) }),
      ).toHaveAttribute("aria-pressed", "false");
    }

    await user.click(screen.getByRole("button", { name: "Save selections" }));
    await waitFor(() => expect(onSaveAll).toHaveBeenCalledTimes(1));
    expect(onSaveAll).toHaveBeenCalledWith([
      { question_id: 21, pages: [1, 5] },
    ]);
  });

  it("toggling the last selected page returns to whole document", async () => {
    const user = userEvent.setup();
    const onSaveAll = renderEditor();
    // Switch to Q2 (pages [2]) and deselect page 2.
    await user.click(screen.getByRole("button", { name: /Q2 Problem 2/ }));
    const page2 = screen.getByRole("button", { name: /^Page 2 —/ });
    expect(page2).toHaveAttribute("aria-pressed", "true");
    await user.click(page2);
    // Empty selection collapses back to Whole document: all pressed.
    expect(
      screen.getByRole("checkbox", { name: "Whole document" }),
    ).toBeChecked();
    await user.click(screen.getByRole("button", { name: "Save selections" }));
    await waitFor(() => expect(onSaveAll).toHaveBeenCalledTimes(1));
    expect(onSaveAll).toHaveBeenCalledWith([{ question_id: 22, pages: [] }]);
  });

  it("unchecking Whole document then clicking a thumb selects only that page", async () => {
    const user = userEvent.setup();
    const onSaveAll = renderEditor();
    await user.click(screen.getByRole("checkbox", { name: "Whole document" }));
    expect(
      screen.getByRole("checkbox", { name: "Whole document" }),
    ).not.toBeChecked();
    await user.click(screen.getByRole("button", { name: /^Page 3 —/ }));
    await user.click(screen.getByRole("button", { name: "Save selections" }));
    await waitFor(() => expect(onSaveAll).toHaveBeenCalledTimes(1));
    expect(onSaveAll).toHaveBeenCalledWith([{ question_id: 21, pages: [3] }]);
  });

  it("selecting every page collapses back to whole document", async () => {
    const user = userEvent.setup();
    const onSaveAll = renderEditor({
      items: [{ question_id: 21, title: "Problem 1", points: null, pages: [1] }],
      pageCount: 2,
    });
    await user.click(screen.getByRole("button", { name: /^Page 2 —/ }));
    expect(
      screen.getByRole("checkbox", { name: "Whole document" }),
    ).toBeChecked();
    await user.click(screen.getByRole("button", { name: "Save selections" }));
    await waitFor(() => expect(onSaveAll).toHaveBeenCalledTimes(1));
    expect(onSaveAll).toHaveBeenCalledWith([{ question_id: 21, pages: [] }]);
  });

  it("saves changes for multiple questions in one click", async () => {
    const user = userEvent.setup();
    const onSaveAll = renderEditor();
    // Q1 (whole): select page 1. Q2 already has [2]; add page 1.
    await user.click(screen.getByRole("button", { name: /^Page 1 —/ }));
    await user.click(screen.getByRole("button", { name: /Q2 Problem 2/ }));
    await user.click(screen.getByRole("button", { name: /^Page 1 —/ }));
    await user.click(screen.getByRole("button", { name: "Save selections" }));
    await waitFor(() => expect(onSaveAll).toHaveBeenCalledTimes(1));
    expect(onSaveAll).toHaveBeenCalledWith([
      { question_id: 21, pages: [1] },
      { question_id: 22, pages: [1, 2] },
    ]);
  });

  it("collapses a one-page pick back to whole document", async () => {
    const user = userEvent.setup();
    const onSaveAll = renderEditor({
      items: [{ question_id: 21, title: "Problem 1", points: null, pages: [] }],
      pageCount: 1,
    });
    await user.click(screen.getByRole("checkbox", { name: "Whole document" }));
    await user.click(screen.getByRole("button", { name: /^Page 1 —/ }));
    expect(
      screen.getByRole("checkbox", { name: "Whole document" }),
    ).toBeChecked();
    // Picking state with no effective change is not dirty — no save.
    expect(
      screen.getByRole("button", { name: "Save selections" }),
    ).toBeDisabled();
    expect(onSaveAll).not.toHaveBeenCalled();
  });

  it("resyncs drafts when the persisted items change", async () => {
    const user = userEvent.setup();
    const items: SelectionItem[] = [
      { question_id: 21, title: "Problem 1", points: null, pages: [] },
    ];
    const { rerender } = render(
      <PageSelectionThumbEditor
        items={items}
        pageCount={2}
        editable
        wholeDocumentClickBehavior="select-only"
        pdfUrl="/api/v1/learner/courses/1/assignments/7/submission/files/71/"
        onSaveAll={vi.fn(async () => items)}
      />,
    );
    // Make an in-progress edit, then simulate a persisted change.
    await user.click(screen.getByRole("button", { name: /^Page 1 —/ }));
    const nextItems: SelectionItem[] = [
      { question_id: 21, title: "Problem 1", points: null, pages: [2] },
    ];
    rerender(
      <PageSelectionThumbEditor
        items={nextItems}
        pageCount={2}
        editable
        wholeDocumentClickBehavior="select-only"
        pdfUrl="/api/v1/learner/courses/1/assignments/7/submission/files/71/"
        onSaveAll={vi.fn(async () => nextItems)}
      />,
    );
    // Drafts resynced to the persisted [2]: page 2 pressed, page 1 not,
    // and nothing is dirty.
    expect(
      screen.getByRole("button", { name: /^Page 2 —/ }),
    ).toHaveAttribute("aria-pressed", "true");
    expect(
      screen.getByRole("button", { name: /^Page 1 —/ }),
    ).toHaveAttribute("aria-pressed", "false");
    expect(
      screen.getByRole("button", { name: "Save selections" }),
    ).toBeDisabled();
  });

  it("discards in-progress edits back to the persisted selections", async () => {
    const user = userEvent.setup();
    renderEditor();
    await user.click(screen.getByRole("button", { name: /^Page 1 —/ }));
    await user.click(screen.getByRole("button", { name: "Discard changes" }));
    // Back to whole document: every page pressed again.
    expect(
      screen.getByRole("button", { name: /^Page 1 —/ }),
    ).toHaveAttribute("aria-pressed", "true");
    expect(
      screen.getByRole("button", { name: "Save selections" }),
    ).toBeDisabled();
  });

  it("shows an error when saving fails", async () => {
    const user = userEvent.setup();
    renderEditor({
      onSaveAll: vi.fn(async () => {
        throw new Error("deadline passed");
      }),
    });
    await user.click(screen.getByRole("button", { name: /^Page 1 —/ }));
    await user.click(screen.getByRole("button", { name: "Save selections" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "deadline passed",
    );
  });

  it("disables thumbs and hides save when not editable", () => {
    renderEditor({ editable: false });
    expect(
      screen.getByRole("button", { name: /^Page 1 —/ }),
    ).toBeDisabled();
    expect(
      screen.queryByRole("button", { name: "Save selections" }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: "Whole document" }),
    ).toBeDisabled();
  });

  it("shows an empty-state message without questions or pages", () => {
    renderEditor({ items: [], pageCount: 3 });
    expect(
      screen.getByText("This assignment has no graded outline questions yet."),
    ).toBeInTheDocument();
  });
});

describe("PageSelectionThumbEditor — LA-09 page text", () => {
  const TEXTS = [
    { page: 1, text: "Answer to problem one: x equals 4", source: "embedded" },
    { page: 2, text: "Work for problem two", source: "ocr" },
  ];

  it("exposes a text digest in each thumb's accessible description", () => {
    renderEditor({ pageTexts: TEXTS });
    const thumb = screen.getByRole("button", { name: /^Page 1 —/ });
    expect(thumb).toHaveAccessibleDescription(/Answer to problem one/);
  });

  it("renders an expandable page-text disclosure per thumbnail", async () => {
    renderEditor({ pageTexts: TEXTS });
    const summaries = screen.getAllByText("Page text");
    expect(summaries.length).toBe(3);
    expect(screen.getByText("Work for problem two")).toBeInTheDocument();
  });

  it("notes pages with no recoverable text", () => {
    renderEditor({
      pageTexts: [{ page: 3, text: "", source: "none" }],
    });
    expect(
      screen.getAllByText(/No text could be recovered from this page/).length,
    ).toBeGreaterThan(0);
  });

  it("renders no disclosures when page text is unavailable", () => {
    renderEditor();
    expect(screen.queryByText("Page text")).not.toBeInTheDocument();
  });
});
