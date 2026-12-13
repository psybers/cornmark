import { useState } from "react";
import { Link } from "react-router";

import { InlineLoading } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";
import {
  groupHelpArticles,
  HELP_ROLE_LABELS,
  HELP_VIEWS,
  helpSectionsForView,
  searchHelpArticles,
  type HelpView,
} from "../lib/help";
import { useHelpView } from "../lib/helpView";

const SECTION_LABELS: Record<HelpView, string> = {
  all: "For everyone",
  instructor: "For instructors",
  ta: "For teaching assistants",
  student: "For students",
};

export function HelpPage() {
  usePageTitle("Help");
  const { view, ready, setView } = useHelpView();
  const [query, setQuery] = useState("");

  const sections = ready
    ? helpSectionsForView(view)
        .map((section) => ({
          ...section,
          articles: searchHelpArticles(query, section.articles),
        }))
        .filter((section) => section.articles.length > 0)
    : [];
  const total = sections.reduce((n, s) => n + s.articles.length, 0);

  return (
    <div className="mx-auto max-w-3xl">
      <h1 className="text-2xl font-bold">Help</h1>
      <p className="mt-2 text-slate-600">
        Guides for instructors, TAs, and students using CornMark.
      </p>

      <fieldset className="mt-4">
        <legend className="text-sm font-medium text-slate-700">
          Showing articles for
        </legend>
        <div className="mt-1 flex flex-wrap gap-1 rounded-lg border border-slate-300 bg-white p-1">
          {HELP_VIEWS.map((option) => (
            <button
              key={option}
              type="button"
              aria-pressed={view === option}
              onClick={() => setView(option)}
              className={`rounded-md px-3 py-1.5 text-sm font-medium ${
                view === option
                  ? "bg-slate-800 text-white"
                  : "text-slate-600 hover:bg-slate-100"
              }`}
            >
              {HELP_ROLE_LABELS[option]}
            </button>
          ))}
        </div>
      </fieldset>

      <div className="mt-4">
        <label htmlFor="help-search" className="sr-only">
          Search help articles
        </label>
        <input
          id="help-search"
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search help…"
          className="w-full rounded border border-slate-300 px-3 py-2 text-sm"
        />
      </div>

      {!ready ? (
        <InlineLoading as="p" className="mt-6" />
      ) : (
        <p aria-live="polite" className="mt-6 text-sm text-slate-600">
          {total === 0
            ? query
              ? `No articles match “${query}”.`
              : "No help articles yet."
            : `${total} article${total === 1 ? "" : "s"}`}
        </p>
      )}
      {ready && total > 0 ? (
        <div>
          {sections.map((section) => (
            <section key={section.id} className="mt-8">
              {view === "all" ? (
                <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-600">
                  {SECTION_LABELS[section.id]}
                </h2>
              ) : null}
              {groupHelpArticles(section.articles).map(([category, items]) => (
                <div key={category} className={view === "all" ? "mt-4" : "mt-2"}>
                  <h3
                    className={`text-xs font-semibold uppercase tracking-wide ${
                      view === "all"
                        ? "text-slate-600"
                        : "text-sm text-slate-600"
                    }`}
                  >
                    {category}
                  </h3>
                  <ul className="mt-2 divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white">
                    {items.map((article) => (
                      <li key={article.slug}>
                        <Link
                          to={
                            view === "all"
                              ? `/help/${article.slug}?role=${article.origin}`
                              : `/help/${article.slug}`
                          }
                          className="block px-4 py-3 hover:bg-slate-50"
                        >
                          <span className="block text-sm font-medium text-slate-900">
                            {article.title}
                          </span>
                          {article.description ? (
                            <span className="mt-0.5 block text-sm text-slate-600">
                              {article.description}
                            </span>
                          ) : null}
                        </Link>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </section>
          ))}
        </div>
      ) : null}
    </div>
  );
}
