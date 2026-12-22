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
    <span className="inline-flex flex-wrap items-center gap-2">
      <button
        type="button"
        role="switch"
        aria-checked={enhanced}
        aria-label={enhanced ? "Ink: enhanced" : "Ink: original"}
        onClick={() => onChange(enhanced ? "" : "enhance")}
        title="Tint detected student handwriting dark red"
        className={`inline-flex items-center gap-1 rounded border px-2 py-1 text-xs ${
          enhanced
            ? "border-red-300 bg-red-50 text-red-800"
            : "border-slate-300 text-slate-600 hover:bg-slate-50"
        }`}
      >
        <svg
          aria-hidden="true"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
          className="h-3.5 w-3.5"
        >
          <g transform="rotate(35 12 12)">
            <path d="M7 4h10l-1.8 8.5L12 20l-3.2-7.5z" />
            <path d="M12 8v5.5" />
            <circle cx="12" cy="15.5" r="1.1" />
          </g>
        </svg>
        {enhanced ? "enhanced" : "original"}
      </button>
      <span className="text-xs text-slate-600">
        Enhanced ink is tinted dark red.
      </span>
    </span>
  );
}
