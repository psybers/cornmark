import { AxeBuilder } from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

/** Shared WCAG tag set and enforcement policy for API-mocked axe scans. */
const WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

export async function scanAxeWcagAA(
  page: Page,
  surface: string,
  info: import("@playwright/test").TestInfo,
  configure?: (builder: AxeBuilder) => AxeBuilder,
): Promise<void> {
  let builder = new AxeBuilder({ page }).withTags(WCAG_TAGS);
  if (configure) builder = configure(builder);
  const results = await builder.analyze();

  const summarize = (impact: string[]) =>
    results.violations
      .filter((v) => impact.includes(v.impact ?? ""))
      .map((v) => ({
        id: v.id,
        impact: v.impact ?? "",
        nodes: v.nodes.length,
        help: v.help,
        selectors: v.nodes.slice(0, 5).map((n) => n.target.join(" ")),
      }));

  const serious = summarize(["serious", "critical"]);
  const moderate = summarize(["moderate", "minor"]);
  await info.attach(`axe-${surface}.json`, {
    body: JSON.stringify(
      {
        surface,
        serious,
        moderate,
        incomplete: results.incomplete.map((v) => v.id),
      },
      null,
      2,
    ),
    contentType: "application/json",
  });
  if (moderate.length > 0) {
    // Explicitly tracked, not silently tolerated: the counts land in
    // the test output and the attached report on every run.
    console.warn(
      `[axe ${surface}] moderate/minor findings (tracked, non-failing): ` +
        moderate.map((m) => `${m.id}×${m.nodes}`).join(", "),
    );
    info.annotations.push({
      type: "axe-moderate",
      description: moderate.map((m) => `${m.id} (${m.nodes} nodes)`).join("; "),
    });
  }
  expect(
    serious,
    `axe serious/critical WCAG A/AA violations on ${surface}:\n` +
      serious
        .map((v) => `- ${v.id} (${v.impact}, ${v.nodes} nodes): ${v.help}\n  ${(v as { selectors?: string[] }).selectors?.join("\n  ")}`)
        .join("\n"),
  ).toEqual([]);
}
