import { Link } from "react-router";

import { getHelpArticle } from "../lib/help";

/**
 * Small "?" button linking to a help article. Renders nothing if the slug
 * doesn't resolve, so pages can link unconditionally.
 */
export function HelpLink({ slug }: { slug: string }) {
  const article = getHelpArticle(slug);
  if (!article) return null;
  return (
    <Link
      to={`/help/${article.slug}`}
      aria-label={`Help: ${article.title}`}
      title={article.title}
      className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-slate-300 text-sm font-semibold text-slate-600 hover:border-slate-400 hover:bg-slate-100 hover:text-slate-800"
    >
      ?
    </Link>
  );
}
