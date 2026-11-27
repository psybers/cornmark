/**
 * Help-center content loader.
 *
 * Articles are plain Markdown files under `src/help/articles/` with a small
 * frontmatter block (no YAML dependency):
 *
 *   ---
 *   title: Verifying scanned packets
 *   description: One-line summary shown on the help index.
 *   audience: staff        # everyone | staff | learner
 *   category: Exam grading
 *   order: 20
 *   ---
 *
 * Scalar values may carry a trailing `# comment`. Content ships in the
 * frontend bundle, so it is public by construction — `audience` only
 * controls what the help index surfaces to learner accounts; article
 * pages themselves are reachable by anyone (deep links/bookmarks).
 */

export type HelpAudience = "everyone" | "staff" | "learner";

export interface HelpArticle {
  slug: string;
  title: string;
  description: string;
  audience: HelpAudience;
  category: string;
  order: number;
  body: string;
}

const FRONTMATTER_RE = /^---\s*\r?\n([\s\S]*?)\r?\n---\s*\r?\n?/;
const AUDIENCES: readonly HelpAudience[] = ["everyone", "staff", "learner"];

export function parseHelpArticle(path: string, raw: string): HelpArticle {
  const match = FRONTMATTER_RE.exec(raw);
  const metaBlock = match?.[1] ?? "";
  const body = match ? raw.slice(match[0].length) : raw;

  const meta: Record<string, string> = {};
  for (const line of metaBlock.split(/\r?\n/)) {
    const idx = line.indexOf(":");
    if (idx === -1) continue;
    // Strip a trailing ` # comment` (a `#` mid-value without a preceding
    // space is kept, e.g. `C#`).
    meta[line.slice(0, idx).trim()] = line
      .slice(idx + 1)
      .replace(/\s+#.*$/, "")
      .trim();
  }

  const file = path.split("/").pop() ?? path;
  const slug = file.replace(/\.md$/, "");
  const audience = AUDIENCES.find((a) => a === meta.audience) ?? "everyone";
  const order = Number.parseInt(meta.order ?? "", 10);

  return {
    slug,
    title: meta.title || slug,
    description: meta.description ?? "",
    audience,
    category: meta.category || "General",
    order: Number.isNaN(order) ? 0 : order,
    body: body.trim(),
  };
}

const rawModules = import.meta.glob("../help/articles/*.md", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

export const HELP_ARTICLES: HelpArticle[] = Object.entries(rawModules)
  .map(([path, raw]) => parseHelpArticle(path, raw))
  .sort(
    (a, b) =>
      a.category.localeCompare(b.category) ||
      a.order - b.order ||
      a.title.localeCompare(b.title),
  );

export function getHelpArticle(slug: string): HelpArticle | undefined {
  return HELP_ARTICLES.find((a) => a.slug === slug);
}

/**
 * Articles shown on the help index. Learner accounts don't see staff-only
 * articles there; anonymous visitors and staff see everything. This is a
 * UX curation filter, not access control — article pages are public and
 * reachable by direct link regardless of audience.
 */
export function helpArticlesFor(user: { is_learner: boolean } | null): HelpArticle[] {
  if (user?.is_learner) {
    return HELP_ARTICLES.filter((a) => a.audience !== "staff");
  }
  return HELP_ARTICLES;
}

/** Case-insensitive match: every whitespace-separated term must appear. */
export function searchHelpArticles(query: string, articles: HelpArticle[]): HelpArticle[] {
  const terms = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (terms.length === 0) return articles;
  return articles.filter((a) => {
    const haystack = `${a.title} ${a.description} ${a.body}`.toLowerCase();
    return terms.every((t) => haystack.includes(t));
  });
}

/** Group articles by category, preserving the sorted order within each. */
export function groupHelpArticles(articles: HelpArticle[]): [string, HelpArticle[]][] {
  const groups = new Map<string, HelpArticle[]>();
  for (const article of articles) {
    const list = groups.get(article.category);
    if (list) list.push(article);
    else groups.set(article.category, [article]);
  }
  return [...groups.entries()];
}
