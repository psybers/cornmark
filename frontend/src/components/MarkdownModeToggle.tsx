/** Write/Preview segmented toggle shared by MarkdownField and the
 * floating annotation MarkdownEditor. */
export function MarkdownModeToggle({
  showPreview,
  onToggle,
}: {
  showPreview: boolean;
  onToggle: (showPreview: boolean) => void;
}) {
  return (
    <span className="ml-auto flex shrink-0 rounded border border-slate-200 text-xs">
      <button
        type="button"
        onClick={() => onToggle(false)}
        aria-pressed={!showPreview}
        className={`inline-flex min-h-6 items-center px-2 py-0.5 ${
          !showPreview
            ? "bg-slate-700 font-medium text-white"
            : "text-slate-600 hover:bg-slate-50"
        }`}
      >
        Write
      </button>
      <button
        type="button"
        onClick={() => onToggle(true)}
        aria-pressed={showPreview}
        className={`inline-flex min-h-6 items-center px-2 py-0.5 ${
          showPreview
            ? "bg-slate-700 font-medium text-white"
            : "text-slate-600 hover:bg-slate-50"
        }`}
      >
        Preview
      </button>
    </span>
  );
}
