/**
 * Stable heading anchors for bundled help articles. The syntax is close to
 * GitHub's heading anchors but collapses punctuation as a separator so the
 * anchors stay readable (`Review, release, and export` →
 * `review-release-and-export`).
 */
export function helpHeadingSlug(text: string): string {
  return text
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, "-")
    .replace(/^-+|-+$/g, "");
}

function plainMarkdownHeading(text: string): string {
  return text
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/[`*_]/g, "")
    .trim();
}

/** Heading ids present in a Markdown document, in document order. */
export function helpHeadingIds(markdown: string): string[] {
  const ids: string[] = [];
  for (const line of markdown.split(/\r?\n/)) {
    const match = /^#{1,6}\s+(.+?)\s*#*\s*$/.exec(line);
    if (!match) continue;
    const id = helpHeadingSlug(plainMarkdownHeading(match[1]));
    if (id) ids.push(id);
  }
  return ids;
}
