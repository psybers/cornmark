// Markdown toolbar tools shared by the annotation popover
// (MarkdownEditor) and inline markdown fields (MarkdownField):
// `before`/`after` wrap the selection (or a placeholder); `linePrefix`
// prefixes the cursor's line; `insert` drops literal text at the caret.
export interface MdTool {
  label: string;
  title: string;
  before?: string;
  after?: string;
  placeholder?: string;
  linePrefix?: string;
  insert?: string;
}

export const MD_TOOLS: MdTool[] = [
  { label: "B", title: "Bold", before: "**", after: "**", placeholder: "bold" },
  { label: "I", title: "Italic", before: "*", after: "*", placeholder: "italic" },
  { label: "</>", title: "Inline code", before: "`", after: "`", placeholder: "code" },
  { label: "{ }", title: "Code block", before: "```\n", after: "\n```", placeholder: "code" },
  { label: "H1", title: "Heading 1", linePrefix: "# " },
  { label: "H2", title: "Heading 2", linePrefix: "## " },
  { label: "H3", title: "Heading 3", linePrefix: "### " },
  { label: "link", title: "Link", before: "[", after: "](https://)", placeholder: "link text" },
  { label: "•", title: "Bulleted list", linePrefix: "- " },
  { label: "1.", title: "Numbered list", linePrefix: "1. " },
  { label: "---", title: "Horizontal rule", insert: "\n\n---\n\n" },
];

export interface MdToolResult {
  value: string;
  /** Caret/selection range to restore after the edit (char offsets). */
  selStart: number;
  selEnd: number;
}

/** Apply a toolbar tool to ``value`` over ``[start, end)``; returns the
 * new text plus the selection range covering the inserted content. */
export function applyMdTool(
  value: string,
  start: number,
  end: number,
  tool: MdTool,
): MdToolResult {
  if (tool.linePrefix != null) {
    const prefix = tool.linePrefix;
    const lineStart = value.lastIndexOf("\n", Math.max(start, 1) - 1) + 1;
    const next = `${value.slice(0, lineStart)}${prefix}${value.slice(lineStart)}`;
    const caret = start + prefix.length;
    return { value: next, selStart: caret, selEnd: caret };
  }
  if (tool.insert != null) {
    const next = `${value.slice(0, start)}${tool.insert}${value.slice(end)}`;
    const caret = start + tool.insert.length;
    return { value: next, selStart: caret, selEnd: caret };
  }
  const before = tool.before ?? "";
  const after = tool.after ?? "";
  const selected = value.slice(start, end) || tool.placeholder || "text";
  return {
    value: `${value.slice(0, start)}${before}${selected}${after}${value.slice(end)}`,
    selStart: start + before.length,
    selEnd: start + before.length + selected.length,
  };
}

/** Accessible name for a toolbar tool button. WCAG 2.5.3 (label in name)
 * requires the accessible name to contain the visible text so speech-input
 * users can activate the control by speaking what they see. Glyph-only
 * labels (`</>`, `•`, `---`) carry no alphanumeric visible text, so they keep
 * the descriptive title; alphanumeric labels the title does not already
 * contain (H1–H3, `1.`) are prepended. */
export function mdToolName(tool: MdTool): string {
  if (
    /[a-z0-9]/i.test(tool.label) &&
    !tool.title.toLowerCase().includes(tool.label.toLowerCase())
  ) {
    return `${tool.label} — ${tool.title}`;
  }
  return tool.title;
}
