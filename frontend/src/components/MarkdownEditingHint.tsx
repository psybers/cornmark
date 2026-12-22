export type MarkdownSaveBehavior = "submit" | "autosave" | "form";

const HINT_COPY: Record<MarkdownSaveBehavior, string> = {
  submit: "Press Enter to save, or Shift+Enter for a new line. Escape cancels.",
  autosave: "Press Enter for a new line. Answers save automatically as you type.",
  form: "Press Enter for a new line. Save the surrounding form to apply changes.",
};

/** Keyboard/save hint shared by floating and inline Markdown editors. */
export function MarkdownEditingHint({
  behavior,
  id,
}: {
  behavior: MarkdownSaveBehavior;
  id?: string;
}) {
  return (
    <p id={id} className="mt-1.5 text-[11px] text-slate-600">
      {HINT_COPY[behavior]}
    </p>
  );
}
