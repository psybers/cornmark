import type { QuizSection } from "../lib/quizSections";
import { Button } from "./Button";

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
  summaries = {},
}: {
  sections: QuizSection[];
  index: number;
  onSelect: (index: number, via: "step" | "jump") => void;
  /** Optional visible per-page completion/save text keyed by section key. */
  summaries?: Record<string, string>;
}) {
  const current = sections[index];
  return (
    <nav
      aria-label="Quiz pages"
      className="rounded-lg border border-slate-200 bg-white p-3"
    >
      <div className="flex items-center justify-between gap-2">
        <Button
          variant="secondary"
          size="sm"
          type="button"
          disabled={index <= 0}
          onClick={() => onSelect(index - 1, "step")}
        >
          ← Previous
        </Button>
        <span role="status" className="text-sm text-slate-600">
          Page {index + 1} of {sections.length}
          {current ? ` — ${current.label}` : ""}
        </span>
        <Button
          variant="secondary"
          size="sm"
          type="button"
          disabled={index >= sections.length - 1}
          onClick={() => onSelect(index + 1, "step")}
        >
          Next →
        </Button>
      </div>
      <ul className="mt-2 flex flex-wrap gap-1.5">
        {sections.map((section, i) => {
          const summary = summaries[section.key];
          const summaryId = summary ? `${section.key}-progress` : undefined;
          return (
            <li key={section.key} className="flex max-w-40 flex-col items-start gap-0.5">
              <button
                type="button"
                onClick={() => onSelect(i, "jump")}
                aria-current={i === index ? "page" : undefined}
                aria-describedby={summaryId}
                className={`${chipClass} ${
                  i === index
                    ? "border-sky-600 bg-sky-50 text-sky-800"
                    : "border-slate-300 bg-white text-slate-600 hover:bg-slate-50"
                }`}
              >
                {section.label}
              </button>
              {summary ? (
                <span id={summaryId} className="px-1 text-[11px] leading-tight text-slate-600">
                  {summary}
                </span>
              ) : null}
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
