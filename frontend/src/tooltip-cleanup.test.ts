import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, it } from "vitest";

const srcRoot = __dirname;

function productionTsxFiles(dir = srcRoot): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const path = join(dir, entry);
    if (statSync(path).isDirectory()) return productionTsxFiles(path);
    if (!entry.endsWith(".tsx") || entry.endsWith(".test.tsx")) return [];
    return [relative(srcRoot, path)];
  });
}

function readSource(path: string): string {
  return readFileSync(join(srcRoot, path), "utf8");
}

describe("A11Y-26 residual tooltip/truncation cleanup", () => {
  it("does not introduce new unreviewed visual truncation of content values", () => {
    const offenders = productionTsxFiles()
      .filter((path) => /\btruncate\b/.test(readSource(path)))
      .sort();

    // The remaining uses are deliberate compact hierarchical/navigation
    // presentations, not sole-tooltip values. Their complete values are
    // programmatically available as asserted below.
    expect(offenders).toEqual([
      "components/CourseContextChip.tsx",
      "components/FileTree.tsx",
    ]);
    expect(readSource("components/CourseContextChip.tsx")).toContain(
      "aria-label={`Back to ${destination}`}",
    );
    expect(readSource("components/FileTree.tsx")).toContain(
      '<span className="sr-only">{item.path}</span>',
    );
  });

  it("keeps formerly title-only explanations persistent or operable", () => {
    expect(readSource("components/InkToggle.tsx")).toContain(
      "Enhanced ink is tinted dark red.",
    );
    expect(readSource("pages/GradingPage.tsx")).toContain(
      "(not on this student&apos;s exam version)",
    );
    expect(readSource("pages/GradingPage.tsx")).toContain(
      '<span className="text-slate-600">{detail}</span>',
    );
    expect(readSource("pages/LearnerExamPage.tsx")).toContain(
      "(not on your exam version)",
    );
    expect(readSource("pages/GradingMatrixPage.tsx")).toContain(
      "historical — not gradable",
    );
    expect(readSource("components/QuizExportsPanel.tsx")).toContain(
      "Grade changed after acceptance.",
    );
    expect(readSource("pages/CourseOverviewPage.tsx")).toContain(
      "Created in CornMark; link through LTI before grade export",
    );
    expect(readSource("pages/ReviewPage.tsx")).toContain(
      "The gradebook CSV uses the Canvas import format",
    );
    expect(readSource("pages/AnswerGroupsPage.tsx")).toContain(
      "Select answers below to split or move them. Shift+click selects a range.",
    );
  });

  it("uses an operable disclosure rather than a hover-only supplemental tip", () => {
    const disclosure = readSource("components/InlineDisclosure.tsx");
    expect(disclosure).toContain("<details");
    expect(disclosure).toContain("<summary");
    expect(readSource("pages/AnswerGroupsPage.tsx")).toContain(
      'summary="Machine comparison key"',
    );
    expect(readSource("pages/AnswerGroupsPage.tsx")).not.toContain(
      "formatComparisonKey(group.machine_key).slice(0, 24)",
    );
  });

  it("keeps long file/image values visible instead of tooltip-truncated", () => {
    const picker = readSource("components/FilePicker.tsx");
    expect(picker).toContain("break-all");
    expect(picker).not.toContain("max-w-56 truncate");

    expect(readSource("components/AttemptDebugDialog.tsx")).toContain(
      "break-all font-mono text-xs",
    );
    expect(readSource("pages/CodeProjectGradingPage.tsx")).not.toContain(
      "max-w-32 truncate",
    );
  });
});
