import { useRef, useState } from "react";

import { AnnotationMarkdown } from "./AnnotationMarkdown";
import { applyMdTool, MD_TOOLS } from "../lib/mdTools";

/**
 * Inline Markdown editing field: the same toolbar tools as the
 * annotation popover (MarkdownEditor) plus an optional rendered
 * preview. For form settings like the code-project description.
 */
export function MarkdownField({
  id,
  value,
  onChange,
  rows = 6,
  placeholder,
  disabled = false,
  preview = true,
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  rows?: number;
  placeholder?: string;
  disabled?: boolean;
  /** Show a Write/Preview toggle rendering the Markdown. */
  preview?: boolean;
}) {
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const [showPreview, setShowPreview] = useState(false);

  function runTool(tool: (typeof MD_TOOLS)[number]) {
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
    <div>
      <div className="mb-1.5 flex flex-wrap items-center gap-1">
        {MD_TOOLS.map((tool) => (
          <button
            key={tool.title}
            type="button"
            title={tool.title}
            disabled={disabled || showPreview}
            onClick={() => runTool(tool)}
            className="rounded border border-slate-200 px-1.5 py-0.5 font-mono text-[11px] text-slate-600 hover:bg-slate-100 disabled:opacity-40"
          >
            {tool.label}
          </button>
        ))}
        {preview ? (
          <span className="ml-auto flex rounded border border-slate-200 text-xs">
            <button
              type="button"
              onClick={() => setShowPreview(false)}
              aria-pressed={!showPreview}
              className={`px-2 py-0.5 ${
                !showPreview
                  ? "bg-slate-700 font-medium text-white"
                  : "text-slate-600 hover:bg-slate-50"
              }`}
            >
              Write
            </button>
            <button
              type="button"
              onClick={() => setShowPreview(true)}
              aria-pressed={showPreview}
              className={`px-2 py-0.5 ${
                showPreview
                  ? "bg-slate-700 font-medium text-white"
                  : "text-slate-600 hover:bg-slate-50"
              }`}
            >
              Preview
            </button>
          </span>
        ) : null}
      </div>
      {showPreview ? (
        <div className="min-h-24 rounded border border-slate-200 bg-white px-3 py-2 text-sm">
          {value.trim() ? (
            <AnnotationMarkdown text={value} />
          ) : (
            <p className="text-slate-400">Nothing to preview.</p>
          )}
        </div>
      ) : (
        <textarea
          id={id}
          ref={inputRef}
          rows={rows}
          value={value}
          disabled={disabled}
          onChange={(e) => onChange(e.target.value)}
          placeholder={placeholder}
          className="w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
        />
      )}
    </div>
  );
}
