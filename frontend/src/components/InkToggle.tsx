import type { InkVariant } from "../api/client";

/** Toggle between the original scan render and the student-ink
 * enhanced variant, which tints detected handwriting dark red so it
 * stands out from printed template content. */
export function InkToggle({
  value,
  onChange,
}: {
  value: InkVariant;
  onChange: (value: InkVariant) => void;
}) {
  const enhanced = value === "enhance";
  return (
    <button
      type="button"
      role="switch"
      aria-checked={enhanced}
      onClick={() => onChange(enhanced ? "" : "enhance")}
      title="Tint detected student handwriting dark red"
      className={`rounded border px-2 py-1 text-xs ${
        enhanced
          ? "border-red-300 bg-red-50 text-red-800"
          : "border-slate-300 text-slate-600 hover:bg-slate-50"
      }`}
    >
      Ink: {enhanced ? "enhanced" : "original"}
    </button>
  );
}
