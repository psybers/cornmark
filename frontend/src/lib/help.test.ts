import { describe, expect, it } from "vitest";

import {
  getHelpArticle,
  groupHelpArticles,
  HELP_ARTICLES,
  helpArticlesForView,
  helpSectionsForView,
  parseHelpArticle,
  resolveHelpArticle,
  searchHelpArticles,
} from "./help";

const RAW = `---
title: Test Article
description: A description.
category: Exam grading
order: 20
---

Body text with **markdown**.
`;

describe("parseHelpArticle", () => {
  it("parses frontmatter and body", () => {
    const article = parseHelpArticle("articles/instructor/foo-bar.md", RAW);
    expect(article).toMatchObject({
      slug: "foo-bar",
      origin: "instructor",
      title: "Test Article",
      description: "A description.",
      category: "Exam grading",
      order: 20,
      body: "Body text with **markdown**.",
    });
  });

  it("marks articles outside role directories as shared", () => {
    const article = parseHelpArticle("articles/misc/bare.md", "# Just a heading\n\nNo frontmatter.");
    expect(article.slug).toBe("bare");
    expect(article.origin).toBe("all");
    expect(article.title).toBe("bare");
    expect(article.category).toBe("General");
    expect(article.order).toBe(0);
    expect(article.body).toContain("No frontmatter.");
  });

  it("strips trailing # comments from frontmatter values", () => {
    const article = parseHelpArticle(
      "articles/ta/a.md",
      "---\ntitle: T # the title\ncategory: C # cat\n---\n\nBody.",
    );
    expect(article.title).toBe("T");
    expect(article.category).toBe("C");
  });
});

describe("bundled articles", () => {
  it("loads every article with a unique slug+origin pair", () => {
    expect(HELP_ARTICLES.length).toBeGreaterThan(0);
    const keys = new Set(HELP_ARTICLES.map((a) => `${a.origin}/${a.slug}`));
    expect(keys.size).toBe(HELP_ARTICLES.length);
    for (const article of HELP_ARTICLES) {
      expect(article.title).not.toBe(article.slug);
      expect(article.body.length).toBeGreaterThan(0);
    }
  });

  it("ships articles for all three roles plus shared ones", () => {
    const origins = new Set(HELP_ARTICLES.map((a) => a.origin));
    expect(origins).toEqual(new Set(["all", "instructor", "ta", "student"]));
  });
});

describe("resolveHelpArticle", () => {
  it("prefers the role variant, then shared, then any role", () => {
    // exam-grading-workflow exists for instructor and ta but not student/all.
    expect(resolveHelpArticle("exam-grading-workflow", "instructor")?.title).toBe(
      "The exam grading workflow",
    );
    expect(resolveHelpArticle("exam-grading-workflow", "ta")?.title).toBe(
      "Grading exams as a TA",
    );
    // Student has no variant: falls back to a role variant (content is public).
    expect(resolveHelpArticle("exam-grading-workflow", "student")?.origin).not.toBe("all");
    // welcome is shared only.
    expect(resolveHelpArticle("welcome", "student")?.title).toBe("Welcome to CornMark");
    expect(resolveHelpArticle("does-not-exist", "instructor")).toBeUndefined();
  });

  it("getHelpArticle resolves the all-view variant", () => {
    const article = getHelpArticle("welcome");
    expect(article?.slug).toBe("welcome");
    expect(getHelpArticle("does-not-exist")).toBeUndefined();
  });
});

describe("helpArticlesForView / helpSectionsForView", () => {
  it("scopes a role view to shared + that role's articles", () => {
    const studentSlugs = helpArticlesForView("student").map((a) => a.slug);
    expect(studentSlugs).toContain("welcome"); // shared
    expect(studentSlugs).toContain("code-projects-learner"); // student-only
    expect(studentSlugs).not.toContain("exam-template-outline"); // instructor-only
    expect(studentSlugs).not.toContain("scan-batches-matching");
  });

  it("lets a role variant replace a shared slug", () => {
    // If a slug existed in both `all` and a role dir, the role wins.
    const instructor = helpArticlesForView("instructor");
    const slugs = instructor.map((a) => a.slug);
    expect(new Set(slugs).size).toBe(slugs.length);
  });

  it("returns four browsable sets for the all view", () => {
    const sections = helpSectionsForView("all");
    expect(sections.map((s) => s.id)).toEqual(["all", "instructor", "ta", "student"]);
    const everyone = sections[0].articles.map((a) => a.slug);
    expect(everyone).toContain("welcome");
    expect(everyone).not.toContain("exam-grading-workflow"); // role-only
    const instructor = sections[1].articles.map((a) => a.slug);
    expect(instructor).toContain("exam-template-outline");
    const ta = sections[2].articles.map((a) => a.slug);
    expect(ta).toContain("exam-grading-workflow"); // TA variant
    const student = sections[3].articles.map((a) => a.slug);
    expect(student).toContain("code-projects-learner");
  });

  it("returns a single section for a role view", () => {
    const sections = helpSectionsForView("ta");
    expect(sections).toHaveLength(1);
    expect(sections[0].id).toBe("ta");
    const slugs = sections[0].articles.map((a) => a.slug);
    expect(slugs).toContain("welcome"); // shared articles included
    expect(slugs).toContain("exam-grading-workflow"); // TA variant
  });

  it("keeps role-view category groups in all-view order", () => {
    const allCategoryOrder = [
      ...new Set(
        helpSectionsForView("all").flatMap((section) =>
          groupHelpArticles(section.articles).map(([category]) => category),
        ),
      ),
    ];
    for (const view of ["instructor", "ta", "student"] as const) {
      const categories = groupHelpArticles(
        helpSectionsForView(view)[0].articles,
      ).map(([category]) => category);
      expect(categories).toEqual(
        allCategoryOrder.filter((category) => categories.includes(category)),
      );
    }
  });
});

describe("searchHelpArticles", () => {
  const articles = HELP_ARTICLES;

  it("returns all articles for an empty query", () => {
    expect(searchHelpArticles("", articles)).toEqual(articles);
    expect(searchHelpArticles("   ", articles)).toEqual(articles);
  });

  it("matches title, description, and body terms case-insensitively", () => {
    const byTitle = searchHelpArticles("lms export", articles);
    expect(byTitle.some((a) => a.slug === "grading-review-export")).toBe(true);
    const byBody = searchHelpArticles("invite code", articles);
    expect(byBody.some((a) => a.slug === "courses-and-roles")).toBe(true);
  });

  it("requires every term to match", () => {
    expect(searchHelpArticles("lms zebra", articles)).toEqual([]);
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
