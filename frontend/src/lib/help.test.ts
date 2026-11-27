import { describe, expect, it } from "vitest";

import {
  getHelpArticle,
  groupHelpArticles,
  HELP_ARTICLES,
  helpArticlesFor,
  parseHelpArticle,
  searchHelpArticles,
} from "./help";

const RAW = `---
title: Test Article
description: A description.
audience: staff
category: Exam grading
order: 20
---

Body text with **markdown**.
`;

describe("parseHelpArticle", () => {
  it("parses frontmatter and body", () => {
    const article = parseHelpArticle("/x/articles/foo-bar.md", RAW);
    expect(article).toMatchObject({
      slug: "foo-bar",
      title: "Test Article",
      description: "A description.",
      audience: "staff",
      category: "Exam grading",
      order: 20,
      body: "Body text with **markdown**.",
    });
  });

  it("applies defaults when frontmatter is missing or invalid", () => {
    const article = parseHelpArticle("bare.md", "# Just a heading\n\nNo frontmatter.");
    expect(article.slug).toBe("bare");
    expect(article.title).toBe("bare");
    expect(article.audience).toBe("everyone");
    expect(article.category).toBe("General");
    expect(article.order).toBe(0);
    expect(article.body).toContain("No frontmatter.");
  });

  it("strips trailing # comments from frontmatter values", () => {
    const article = parseHelpArticle(
      "a.md",
      "---\ntitle: T # the title\naudience: staff # staff-only\n---\n\nBody.",
    );
    expect(article.title).toBe("T");
    expect(article.audience).toBe("staff");
  });

  it("falls back to everyone for an unknown audience", () => {
    const article = parseHelpArticle(
      "a.md",
      "---\ntitle: T\naudience: wizard\n---\n\nBody.",
    );
    expect(article.audience).toBe("everyone");
  });
});

describe("bundled articles", () => {
  it("loads every article with a unique slug and title", () => {
    expect(HELP_ARTICLES.length).toBeGreaterThan(0);
    const slugs = new Set(HELP_ARTICLES.map((a) => a.slug));
    expect(slugs.size).toBe(HELP_ARTICLES.length);
    for (const article of HELP_ARTICLES) {
      expect(article.title).not.toBe(article.slug);
      expect(article.body.length).toBeGreaterThan(0);
    }
  });

  it("getHelpArticle resolves slugs", () => {
    const article = getHelpArticle(HELP_ARTICLES[0].slug);
    expect(article?.slug).toBe(HELP_ARTICLES[0].slug);
    expect(getHelpArticle("does-not-exist")).toBeUndefined();
  });
});

describe("helpArticlesFor", () => {
  it("shows everything to anonymous visitors and staff", () => {
    for (const user of [null, { is_learner: false }]) {
      const slugs = helpArticlesFor(user).map((a) => a.slug);
      expect(slugs).toContain("exam-grading-workflow"); // staff
      expect(slugs).toContain("code-projects-learner"); // learner
      expect(slugs).toContain("welcome"); // everyone
    }
  });

  it("hides staff articles from learners", () => {
    const slugs = helpArticlesFor({ is_learner: true }).map((a) => a.slug);
    expect(slugs).not.toContain("exam-grading-workflow");
    expect(slugs).not.toContain("code-projects-staff");
    expect(slugs).toContain("code-projects-learner");
    expect(slugs).toContain("welcome");
  });
});

describe("searchHelpArticles", () => {
  const articles = HELP_ARTICLES;

  it("returns all articles for an empty query", () => {
    expect(searchHelpArticles("", articles)).toEqual(articles);
    expect(searchHelpArticles("   ", articles)).toEqual(articles);
  });

  it("matches title, description, and body terms case-insensitively", () => {
    const byTitle = searchHelpArticles("canvas export", articles);
    expect(byTitle.some((a) => a.slug === "grading-review-export")).toBe(true);
    const byBody = searchHelpArticles("invite code", articles);
    expect(byBody.some((a) => a.slug === "courses-and-roles")).toBe(true);
  });

  it("requires every term to match", () => {
    expect(searchHelpArticles("canvas zebra", articles)).toEqual([]);
  });
});

describe("groupHelpArticles", () => {
  it("groups by category preserving order", () => {
    const groups = groupHelpArticles(HELP_ARTICLES);
    const categories = groups.map(([c]) => c);
    expect(new Set(categories).size).toBe(categories.length);
    for (const [, items] of groups) {
      for (const item of items) {
        expect(groupHelpArticles([item])[0][0]).toBe(item.category);
      }
    }
  });
});
