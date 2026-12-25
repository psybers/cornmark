import {
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";

import { AnnotationMarkdown } from "./AnnotationMarkdown";
import { MarkdownEditingHint } from "./MarkdownEditingHint";
import { MarkdownModeToggle } from "./MarkdownModeToggle";
import { applyMdTool, MD_TOOLS, mdToolName, type MdTool } from "../lib/mdTools";
import { Button } from "./Button";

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
  sourceContext,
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
  sourceContext?: string;
  value: string;
  onChange: (value: string) => void;
  busy: boolean;
  submitLabel: string;
  onSubmit: () => void;
  onCancel: () => void;
}) {
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const titleId = useId();
  const sourceContextId = useId();
  const [showPreview, setShowPreview] = useState(false);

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
  // showPreview is a dep because the textarea remounts when toggling
  // back from preview and needs its height restored.
  useEffect(() => {
    const ta = inputRef.current;
    if (!ta || ta.scrollHeight === 0) return;
    ta.style.height = "auto";
    ta.style.height = `${Math.min(ta.scrollHeight, MAX_EDITOR_HEIGHT)}px`;
  }, [value, showPreview]);

  // Returning from preview remounts the textarea; hand focus back to it.
  useEffect(() => {
    if (!showPreview) inputRef.current?.focus();
  }, [showPreview]);

  function submit() {
    if (value.trim()) onSubmit();
  }

  // Apply a toolbar tool to the textarea selection (or a placeholder),
  // then restore focus and select the inserted content.
  function runMdTool(tool: MdTool) {
    const ta = inputRef.current;
    const start = ta?.selectionStart ?? value.length;
    const end = ta?.selectionEnd ?? value.length;
    const result = applyMdTool(value, start, end, tool);
    onChange(result.value);
    requestAnimationFrame(() => {
      const t = inputRef.current;
      t?.focus();
      t?.setSelectionRange(result.selStart, result.selEnd);
    });
  }

  return (
    <div
      ref={boxRef}
      role="dialog"
      aria-labelledby={titleId}
      aria-describedby={sourceContext ? sourceContextId : undefined}
      className="absolute z-20 w-[40rem] max-w-[calc(100%-0.5rem)] rounded-lg border border-slate-200 bg-white p-3 shadow-xl"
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
        className="inline-flex min-h-6 min-w-6 items-center justify-center absolute top-1.5 right-1.5 rounded px-1.5 py-1 text-sm leading-none text-slate-600 hover:bg-slate-100 hover:text-slate-700"
      >
        ×
      </button>
      <p id={titleId} className="mb-2 pr-6 text-xs text-sky-800">
        {title}
      </p>
      {sourceContext ? (
        <p id={sourceContextId} className="sr-only">
          Selected source excerpt: {sourceContext}
        </p>
      ) : null}
      <div className="mb-1.5 flex flex-wrap items-center gap-1">
        {MD_TOOLS.map((tool) => (
          <button
            key={tool.title}
            type="button"
            data-md-tool
            aria-label={mdToolName(tool)}
            title={tool.title}
            disabled={showPreview}
            onClick={() => runMdTool(tool)}
            className="inline-flex min-h-6 min-w-6 items-center justify-center rounded border border-slate-200 px-1.5 py-0.5 font-mono text-[11px] text-slate-600 hover:bg-slate-100 disabled:opacity-40"
          >
            {tool.label}
          </button>
        ))}
        <MarkdownModeToggle showPreview={showPreview} onToggle={setShowPreview} />
      </div>
      <div className="flex flex-wrap items-start gap-2">
        {showPreview ? (
          <div className="max-h-60 min-h-16 min-w-0 flex-[1_1_12rem] overflow-auto rounded border border-slate-200 bg-white px-2 py-1 text-sm">
            {value.trim() ? (
              <AnnotationMarkdown text={value} />
            ) : (
              <p className="text-slate-600">Nothing to preview.</p>
            )}
          </div>
        ) : (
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
            aria-label="Annotation comment"
            placeholder="Annotation comment"
            className="min-w-0 flex-[1_1_12rem] resize-y rounded border border-slate-300 px-2 py-1 text-sm"
          />
        )}
        <Button
          variant="primary"
          size="md"
          className="shrink-0 text-xs"
          type="button"
          disabled={busy || !value.trim()}
          onClick={submit}
        >
          {submitLabel}
        </Button>
      </div>
      {!showPreview ? <MarkdownEditingHint behavior="submit" /> : null}
    </div>
  );
}
