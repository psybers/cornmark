import { useEffect } from "react";
import { Link, useLocation, useParams, useSearchParams } from "react-router";

import { HelpMarkdown } from "../components/HelpMarkdown";
import { InlineRouterLink } from "../components/InlineLink";
import {
  groupHelpArticles,
  HELP_VIEWS,
  helpArticlesForView,
  resolveHelpArticle,
  type HelpView,
} from "../lib/help";
import {
  getHelpViewCookie,
  setHelpViewCookie,
  useHelpView,
} from "../lib/helpView";
import { LoadingState } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";

function isHelpView(value: string | null): value is HelpView {
  return HELP_VIEWS.includes(value as HelpView);
}

const ORIGIN_LABELS = {
  instructor: "instructors",
  ta: "teaching assistants",
  student: "students",
} as const;

export function HelpArticlePage() {
  const location = useLocation();
  const { slug } = useParams<{ slug: string }>();
  const [searchParams] = useSearchParams();

  // `?role=` picks which role's variant of the article to show (the help
  // index adds it in the "all roles" view so variants resolve correctly).
  // It persists through the same cookie as the index toggle, and skips
  // the profile lookup entirely when present.
  const paramRole = searchParams.get("role");
  const paramView = isHelpView(paramRole) ? paramRole : null;
  const { view, ready } = useHelpView(paramView);

  useEffect(() => {
    if (paramView !== null && paramView !== getHelpViewCookie()) {
      setHelpViewCookie(paramView);
    }
  }, [paramView]);

  const effectiveView: HelpView = paramView ?? view;
  const article = ready && slug ? resolveHelpArticle(slug, effectiveView) : undefined;
  usePageTitle(article?.title ?? "Help");

  // Deep contextual links target headings inside an article. SPA route
  // changes otherwise focus the main landmark at the top (see AppShell), so
  // after the article commits, move visual and keyboard focus to the target
  // heading. requestAnimationFrame runs after the shell's route-focus effect.
  useEffect(() => {
    if (!article || !location.hash) return;
    const id = location.hash.slice(1);
    const frame = window.requestAnimationFrame(() => {
      const target = document.getElementById(id);
      if (!(target instanceof HTMLElement)) return;
      target.scrollIntoView?.({ block: "start" });
      target.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [article, location.hash]);

  if (!ready) {
    return <div className="mx-auto max-w-3xl"><LoadingState /></div>;
  }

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

  // Same-category links are a "related articles" footer, scoped to the
  // current view's article set. Help content is public, so no access
  // filtering is applied — only which variant is shown.
  const related = groupHelpArticles(helpArticlesForView(effectiveView))
    .find(([category]) => category === article.category)?.[1]
    .filter((a) => a.slug !== article.slug) ?? [];

  // The resolved variant may come from a different role's set than the
  // current view (direct link, or the `all` view's fallback pick).
  const variantNote =
    effectiveView !== "all" && article.origin !== "all" && article.origin !== effectiveView
      ? `This article is written for ${ORIGIN_LABELS[article.origin]} — you're seeing that version.`
      : effectiveView === "all" && article.origin !== "all"
        ? `Showing the ${ORIGIN_LABELS[article.origin]} version of this article.`
        : null;

  return (
    <div className="mx-auto max-w-3xl">
      <nav aria-label="Breadcrumb" className="text-sm text-slate-600">
        <InlineRouterLink to="/help">Help</InlineRouterLink>
        <span aria-hidden="true"> / </span>
        <span>{article.category}</span>
      </nav>
      <h1 className="mt-2 text-2xl font-bold">{article.title}</h1>
      {article.description ? (
        <p className="mt-2 text-slate-600">{article.description}</p>
      ) : null}
      {variantNote ? (
        <p className="mt-2 text-sm text-slate-600">{variantNote}</p>
      ) : null}
      <article className="mt-6 rounded-lg border border-slate-200 bg-white p-6">
        <HelpMarkdown text={article.body} />
      </article>
      {related.length > 0 ? (
        <nav aria-label="Related articles" className="mt-6">
          <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-600">
            Related articles
          </h2>
          <ul className="mt-2 space-y-1">
            {related.map((a) => (
              <li key={a.slug}>
                <InlineRouterLink
                  to={
                    effectiveView === "all"
                      ? `/help/${a.slug}?role=${a.origin}`
                      : `/help/${a.slug}`
                  }
                  className="text-sm"
                >
                  {a.title}
                </InlineRouterLink>
              </li>
            ))}
          </ul>
        </nav>
      ) : null}
    </div>
  );
}
