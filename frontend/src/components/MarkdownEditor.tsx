import {
  useEffect,
  useRef,
  type ReactNode,
  type RefObject,
} from "react";

// Markdown toolbar tools: `before`/`after` wrap the selection (or a
// placeholder); `linePrefix` prefixes the cursor's line instead.
const MD_TOOLS: {
  label: string;
  title: string;
  before?: string;
  after?: string;
  placeholder?: string;
  linePrefix?: string;
}[] = [
  { label: "B", title: "Bold", before: "**", after: "**", placeholder: "bold" },
  { label: "I", title: "Italic", before: "*", after: "*", placeholder: "italic" },
  { label: "</>", title: "Inline code", before: "`", after: "`", placeholder: "code" },
  { label: "{ }", title: "Code block", before: "```\n", after: "\n```", placeholder: "code" },
  { label: "link", title: "Link", before: "[", after: "](https://)", placeholder: "link text" },
  { label: "•", title: "Bulleted list", linePrefix: "- " },
  { label: "1.", title: "Numbered list", linePrefix: "1. " },
];

const MAX_EDITOR_HEIGHT = 240;

export interface EditorAnchor {
  left: number;
  top: number;
  above: boolean;
}

/**
 * Floating Markdown comment editor shared by the add-annotation and
 * edit-annotation flows. Renders a toolbar, an auto-growing textarea,
 * and a keyboard hint; the parent owns positioning and submission.
 */
export function MarkdownEditor({
  boxRef,
  anchor,
  title,
  value,
  onChange,
  busy,
  submitLabel,
  onSubmit,
  onCancel,
}: {
  boxRef: RefObject<HTMLDivElement | null>;
  anchor: EditorAnchor;
  title: ReactNode;
  value: string;
  onChange: (value: string) => void;
  busy: boolean;
  submitLabel: string;
  onSubmit: () => void;
  onCancel: () => void;
}) {
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // Focus and park the caret at char 0 on open. Also re-check on the next
  // frame: parent effects (e.g. restoring the source selection) run after
  // this mount effect and could steal focus back in the same commit.
  useEffect(() => {
    const ta = inputRef.current;
    ta?.focus();
    ta?.setSelectionRange(0, 0);
    const raf = requestAnimationFrame(() => {
      const t = inputRef.current;
      if (t && document.activeElement !== t) {
        t.focus();
        t.setSelectionRange(0, 0);
      }
    });
    return () => cancelAnimationFrame(raf);
  }, []);

  // Grow with content up to a cap so longer comments stay visible.
  useEffect(() => {
    const ta = inputRef.current;
    if (!ta || ta.scrollHeight === 0) return;
    ta.style.height = "auto";
    ta.style.height = `${Math.min(ta.scrollHeight, MAX_EDITOR_HEIGHT)}px`;
  }, [value]);

  function submit() {
    if (value.trim()) onSubmit();
  }

  // Wrap the textarea selection (or a placeholder) in Markdown markers,
  // then restore focus and select the inserted content.
  function applyInline(before: string, after: string, placeholder: string) {
    const ta = inputRef.current;
    const start = ta?.selectionStart ?? value.length;
    const end = ta?.selectionEnd ?? value.length;
    const selected = value.slice(start, end) || placeholder;
    onChange(`${value.slice(0, start)}${before}${selected}${after}${value.slice(end)}`);
    requestAnimationFrame(() => {
      const t = inputRef.current;
      t?.focus();
      t?.setSelectionRange(
        start + before.length,
        start + before.length + selected.length,
      );
    });
  }

  // Prefix the line containing the cursor (used for list buttons).
  function prefixLine(prefix: string) {
    const ta = inputRef.current;
    const pos = ta?.selectionStart ?? value.length;
    const lineStart = value.lastIndexOf("\n", pos - 1) + 1;
    onChange(value.slice(0, lineStart) + prefix + value.slice(lineStart));
    requestAnimationFrame(() => {
      const t = inputRef.current;
      t?.focus();
      t?.setSelectionRange(pos + prefix.length, pos + prefix.length);
    });
  }

  function runMdTool(tool: (typeof MD_TOOLS)[number]) {
    if (tool.linePrefix != null) {
      prefixLine(tool.linePrefix);
    } else {
      applyInline(tool.before ?? "", tool.after ?? "", tool.placeholder ?? "text");
    }
  }

  return (
    <div
      ref={boxRef}
      role="dialog"
      aria-label="Markdown editor"
      className="absolute z-20 w-[40rem] max-w-[calc(100vw-2rem)] rounded-lg border border-slate-200 bg-white p-3 shadow-xl"
      style={{
        left: anchor.left,
        top: anchor.top,
        transform: anchor.above ? "translateY(-100%)" : undefined,
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") onCancel();
      }}
    >
      <button
        type="button"
        onClick={onCancel}
        aria-label="Cancel annotation"
        className="absolute top-1.5 right-1.5 rounded px-1.5 py-0.5 text-sm leading-none text-slate-500 hover:bg-slate-100 hover:text-slate-700"
      >
        ×
      </button>
      <p className="mb-2 pr-6 text-xs text-sky-800">{title}</p>
      <div className="mb-1.5 flex flex-wrap gap-1">
        {MD_TOOLS.map((tool) => (
          <button
            key={tool.title}
            type="button"
            title={tool.title}
            onClick={() => runMdTool(tool)}
            className="rounded border border-slate-200 px-1.5 py-0.5 font-mono text-[11px] text-slate-600 hover:bg-slate-100"
          >
            {tool.label}
          </button>
        ))}
      </div>
      <div className="flex items-start gap-2">
        <textarea
          ref={inputRef}
          rows={3}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              submit();
            }
          }}
          placeholder="Annotation comment"
          className="w-full flex-1 resize-y rounded border border-slate-300 px-2 py-1 text-sm"
        />
        <button
          type="button"
          disabled={busy || !value.trim()}
          onClick={submit}
          className="shrink-0 rounded bg-sky-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          {submitLabel}
        </button>
      </div>
      <p className="mt-1.5 text-[11px] text-slate-400">
        Press enter to add, or SHIFT+enter for a new line.
      </p>
    </div>
  );
}
