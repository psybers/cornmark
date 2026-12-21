import { describe, expect, it } from "vitest";

import { HELP_ARTICLES, resolveHelpArticle } from "./help";
import { helpHeadingIds } from "./helpHeadings";
import { type ContextualHelpTarget, STAFF_HELP } from "./helpTargets";

describe("staff contextual help targets", () => {
  it("uses deep links that resolve in both instructor and TA article variants", () => {
    for (const [name, target] of Object.entries<ContextualHelpTarget>(STAFF_HELP)) {
      for (const role of ["instructor", "ta"] as const) {
        const article = resolveHelpArticle(target.slug, role);
        expect(article, `${name} / ${role} article`).toBeDefined();
        if (!target.hash) continue;
        expect(
          helpHeadingIds(article!.body),
          `${name} / ${role} #${target.hash}`,
        ).toContain(target.hash);
      }
    }
  });

  it("keeps hashed Markdown cross-links pointed at real headings", () => {
    for (const source of HELP_ARTICLES) {
      for (const match of source.body.matchAll(/\[[^\]]+\]\(([^)]+\.md(?:#[^)\s]+)?)\)/g)) {
        const href = match[1];
        if (!href.includes("#")) continue;
        const [path, hash] = href.split("#", 2);
        const slug = path.split("/").pop()!.replace(/\.md$/, "");
        for (const target of HELP_ARTICLES.filter((a) => a.slug === slug)) {
          expect(
            helpHeadingIds(target.body),
            `${source.origin}/${source.slug} → ${target.origin}/${target.slug}#${hash}`,
          ).toContain(hash);
        }
      }
    }
  });

  it("keeps heading anchors unique within every bundled article variant", () => {
    for (const article of HELP_ARTICLES) {
      const ids = helpHeadingIds(article.body);
      expect(
        new Set(ids).size,
        `${article.origin}/${article.slug} duplicate heading anchors`,
      ).toBe(ids.length);
    }
  });
});
