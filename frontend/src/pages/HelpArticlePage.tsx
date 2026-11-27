import { Link, useParams } from "react-router";

import { HelpMarkdown } from "../components/HelpMarkdown";
import { getHelpArticle, groupHelpArticles, helpArticlesFor } from "../lib/help";
import { usePageTitle } from "../lib/usePageTitle";

export function HelpArticlePage() {
  const { slug } = useParams<{ slug: string }>();
  const article = slug ? getHelpArticle(slug) : undefined;
  usePageTitle(article?.title ?? "Help");

  if (!article) {
    return (
      <div className="mx-auto max-w-3xl rounded-lg border border-slate-200 bg-white p-6 text-center">
        <h1 className="text-xl font-semibold">Help article not found</h1>
        <p className="mt-2 text-slate-600">
          The article you requested does not exist.
        </p>
        <Link
          to="/help"
          className="mt-4 inline-block rounded bg-slate-800 px-4 py-2 text-sm text-white"
        >
          Browse all help articles
        </Link>
      </div>
    );
  }

  // Same-category links are a "related articles" footer; help content is
  // public, so no audience filtering is applied here.
  const related = groupHelpArticles(helpArticlesFor(null))
    .find(([category]) => category === article.category)?.[1]
    .filter((a) => a.slug !== article.slug) ?? [];

  return (
    <div className="mx-auto max-w-3xl">
      <nav aria-label="Breadcrumb" className="text-sm text-slate-500">
        <Link to="/help" className="text-sky-700 hover:underline">
          Help
        </Link>
        <span aria-hidden="true"> / </span>
        <span>{article.category}</span>
      </nav>
      <h1 className="mt-2 text-2xl font-bold">{article.title}</h1>
      {article.description ? (
        <p className="mt-2 text-slate-600">{article.description}</p>
      ) : null}
      <article className="mt-6 rounded-lg border border-slate-200 bg-white p-6">
        <HelpMarkdown text={article.body} />
      </article>
      {related.length > 0 ? (
        <nav aria-label="Related articles" className="mt-6">
          <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
            Related articles
          </h2>
          <ul className="mt-2 space-y-1">
            {related.map((a) => (
              <li key={a.slug}>
                <Link
                  to={`/help/${a.slug}`}
                  className="text-sm text-sky-700 hover:underline"
                >
                  {a.title}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
      ) : null}
    </div>
  );
}
