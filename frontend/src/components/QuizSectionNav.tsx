import type { QuizSection } from "../lib/quizSections";

const chipClass =
  "rounded-full border px-3 py-1 text-xs font-medium focus-visible:outline-2 focus-visible:outline-sky-600";

/**
 * Section navigation for a group-paginated quiz: previous/next
 * controls plus a jump list of every page (outline groups and
 * ungrouped runs) in document order.
 */
/**
 * `onSelect` receives how the page was chosen: "step" for the
 * Previous/Next buttons (focus stays on the control so repeated
 * navigation is convenient; the change is announced in a live region
 * by the caller) and "jump" for the direct page chips (the caller
 * moves focus to the new section heading so screen-reader users land
 * at the start of the content they asked for).
 */
export function QuizSectionNav({
  sections,
  index,
  onSelect,
}: {
  sections: QuizSection[];
  index: number;
  onSelect: (index: number, via: "step" | "jump") => void;
}) {
  const current = sections[index];
  return (
    <nav
      aria-label="Quiz pages"
      className="rounded-lg border border-slate-200 bg-white p-3"
    >
      <div className="flex items-center justify-between gap-2">
        <button
          type="button"
          disabled={index <= 0}
          onClick={() => onSelect(index - 1, "step")}
          className="rounded border border-slate-300 px-3 py-1 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
        >
          ← Previous
        </button>
        <span role="status" className="text-sm text-slate-600">
          Page {index + 1} of {sections.length}
          {current ? ` — ${current.label}` : ""}
        </span>
        <button
          type="button"
          disabled={index >= sections.length - 1}
          onClick={() => onSelect(index + 1, "step")}
          className="rounded border border-slate-300 px-3 py-1 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
        >
          Next →
        </button>
      </div>
      <ul className="mt-2 flex flex-wrap gap-1.5">
        {sections.map((section, i) => (
          <li key={section.key}>
            <button
              type="button"
              onClick={() => onSelect(i, "jump")}
              aria-current={i === index ? "page" : undefined}
              className={`${chipClass} ${
                i === index
                  ? "border-sky-600 bg-sky-50 text-sky-800"
                  : "border-slate-300 bg-white text-slate-600 hover:bg-slate-50"
              }`}
            >
              {section.label}
            </button>
          </li>
        ))}
      </ul>
    </nav>
  );
}
