import { useEffect, useState } from "react";
import { Link } from "react-router";

import { getMe } from "../api/client";
import type { CurrentUser } from "../api/client";
import { usePageTitle } from "../lib/usePageTitle";
import {
  groupHelpArticles,
  helpArticlesFor,
  searchHelpArticles,
} from "../lib/help";

export function HelpPage() {
  usePageTitle("Help");
  const [query, setQuery] = useState("");
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [checked, setChecked] = useState(false);

  // Learner accounts don't see staff-only articles; anonymous visitors and
  // staff see the full public docs. /auth/me/ 401s for logged-out visitors,
  // which is the expected anonymous state — not an error.
  useEffect(() => {
    let cancelled = false;
    getMe()
      .then((me) => {
        if (!cancelled) setUser(me);
      })
      .catch(() => {
        if (!cancelled) setUser(null);
      })
      .finally(() => {
        if (!cancelled) setChecked(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const articles = checked
    ? searchHelpArticles(query, helpArticlesFor(user))
    : [];
  const groups = groupHelpArticles(articles);

  return (
    <div className="mx-auto max-w-3xl">
      <h1 className="text-2xl font-bold">Help</h1>
      <p className="mt-2 text-slate-600">
        Guides for instructors, TAs, and students using CornMark.
      </p>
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
      <div aria-live="polite">
        {!checked ? (
          <p className="mt-6 text-sm text-slate-500">Loading…</p>
        ) : articles.length === 0 ? (
          <p className="mt-6 text-sm text-slate-600">
            {query
              ? `No articles match “${query}”.`
              : "No help articles yet."}
          </p>
        ) : (
          groups.map(([category, items]) => (
            <section key={category} className="mt-8">
              <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
                {category}
              </h2>
              <ul className="mt-2 divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white">
                {items.map((article) => (
                  <li key={article.slug}>
                    <Link
                      to={`/help/${article.slug}`}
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
            </section>
          ))
        )}
      </div>
    </div>
  );
}
