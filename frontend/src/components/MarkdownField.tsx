import { useRef, useState } from "react";

import { AnnotationMarkdown } from "./AnnotationMarkdown";
import { MarkdownEditingHint, type MarkdownSaveBehavior } from "./MarkdownEditingHint";
import { MarkdownModeToggle } from "./MarkdownModeToggle";
import { applyMdTool, MD_TOOLS, mdToolName } from "../lib/mdTools";

/**
 * Inline Markdown editing field: the same toolbar tools as the
 * annotation popover (MarkdownEditor) plus an optional rendered
 * preview. For form settings like the code-project description.
 *
 * Every usage must have a persistent visible name, normally through an
 * external `<label htmlFor={id}>` or through `ariaLabelledby` pointing at
 * visible question/context text. Placeholder text is supplemental input
 * guidance only and is never the field's label.
 */
export function MarkdownField({
  id,
  value,
  onChange,
  rows = 6,
  placeholder,
  disabled = false,
  preview = true,
  ariaLabel,
  ariaLabelledby,
  ariaDescribedby,
  ariaInvalid,
  saveBehavior = "form",
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  rows?: number;
  placeholder?: string;
  disabled?: boolean;
  /** Show a Write/Preview toggle rendering the Markdown. */
  preview?: boolean;
  ariaLabel?: string;
  ariaLabelledby?: string;
  ariaDescribedby?: string;
  ariaInvalid?: boolean;
  /** How edits made in this field are persisted. */
  saveBehavior?: MarkdownSaveBehavior;
}) {
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const [showPreview, setShowPreview] = useState(false);
  const hintId = `${id}-markdown-hint`;
  const descriptionIds = [ariaDescribedby, hintId].filter(Boolean).join(" ");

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
            data-md-tool
            aria-label={mdToolName(tool)}
            title={tool.title}
            disabled={disabled || showPreview}
            onClick={() => runTool(tool)}
            className="inline-flex min-h-6 min-w-6 items-center justify-center rounded border border-slate-200 px-1.5 py-0.5 font-mono text-[11px] text-slate-600 hover:bg-slate-100 disabled:opacity-40"
          >
            {tool.label}
          </button>
        ))}
        {preview ? (
          <MarkdownModeToggle showPreview={showPreview} onToggle={setShowPreview} />
        ) : null}
      </div>
      {preview && showPreview ? (
        <div className="min-h-24 rounded border border-slate-200 bg-white px-3 py-2 text-sm">
          {value.trim() ? (
            <AnnotationMarkdown text={value} />
          ) : (
            <p className="text-slate-600">Nothing to preview.</p>
          )}
        </div>
      ) : (
        <textarea
          id={id}
          ref={inputRef}
          aria-label={ariaLabel}
          aria-labelledby={ariaLabelledby}
          aria-describedby={descriptionIds}
          aria-invalid={ariaInvalid}
          rows={rows}
          value={value}
          disabled={disabled}
          onChange={(e) => onChange(e.target.value)}
          placeholder={placeholder}
          className="w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
        />
      )}
      {!showPreview ? <MarkdownEditingHint id={hintId} behavior={saveBehavior} /> : null}
    </div>
  );
}
