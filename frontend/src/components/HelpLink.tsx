import { Link } from "react-router";

import { getHelpArticle } from "../lib/help";
import type { ContextualHelpTarget } from "../lib/helpTargets";

/**
 * Small "?" button linking to a help article. Renders nothing if the slug
 * doesn't resolve, so pages can link unconditionally.
 */
export function HelpLink({ slug, hash, topic }: ContextualHelpTarget) {
  const article = getHelpArticle(slug);
  if (!article) return null;
  const label = topic ? `Help: ${topic} in ${article.title}` : `Help: ${article.title}`;
  return (
    <Link
      to={`/help/${article.slug}${hash ? `#${hash}` : ""}`}
      aria-label={label}
      title={topic ? `${topic} — ${article.title}` : article.title}
      className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-slate-300 text-sm font-semibold text-slate-600 hover:border-slate-400 hover:bg-slate-100 hover:text-slate-800"
    >
      ?
    </Link>
  );
}
