import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import { AxeBuilder } from "@axe-core/playwright";
import { expect, type Page, type TestInfo } from "@playwright/test";

/**
 * Shared WCAG tag set and enforcement policy for API-mocked axe scans —
 * the single scan harness for every surface (staff axe-scans.spec.ts and
 * learner-axe-scans.spec.ts).
 *
 * Policy (mirrors TESTING.md):
 *  - serious/critical VIOLATIONS fail the scan — they are compliance
 *    bugs in already-remediated work.
 *  - serious/critical INCOMPLETE results also fail by default. Incomplete
 *    means axe could not finish evaluating the node — the confirmed
 *    grading-matrix prohibited-ARIA defect (ADA-01) appeared in exactly
 *    this bucket, so discarding incomplete results would silently drop
 *    real violations. An incomplete node may only be suppressed per-rule
 *    with a documented reason AND a narrowing mechanism (see
 *    IncompleteSuppression below); suppressed nodes are reported loudly
 *    in the test output, annotations, and the JSON report on every run.
 *  - moderate/minor violations are reported explicitly (test output +
 *    attached JSON report + annotations) without failing, so regressions
 *    in the serious tier are never masked by the noise floor.
 *  - Every scan attaches a route-level JSON report (`axe-<surface>.json`)
 *    to the Playwright result, so CI retains per-route evidence for staff
 *    and learner workflows.
 */
const WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

export interface IncompleteSuppression {
  /** axe rule id, e.g. "color-contrast". */
  rule: string;
  /** Why this incomplete result is a verified false positive or genuinely
   * indeterminate for the matched nodes. Required — a suppression without
   * a reason is never acceptable. */
  reason: string;
  /** CSS selector narrowing the suppression: a node is suppressed only
   * when its element matches. REQUIRED — a suppression must never apply
   * to a whole rule surface-wide, so the rule keeps failing for every
   * other node. */
  selector: string;
  /** Optional ADDITIONAL narrowing constraint: when true, the node is
   * suppressed only when the element's own rendered text contains no
   * letters or digits — i.e. it is genuinely a non-text glyph control
   * ("?", "×", "+", "−", arrow/triangle symbols). This keeps the
   * suppression honest if a matched control later gains real visible
   * text: the suppression simply stops applying and the scan fails
   * instead of silently masking a label-in-name or contrast problem. */
  glyphOnly?: boolean;
}

/**
 * PDF viewer / workspace icon-button selector list shared by the
 * suppression entries below: the pan pad, zoom, and page/submission
 * navigation buttons whose visible content is a single non-text glyph
 * ("+", "−", "‹", "›", arrows). Matched by their stable aria-labels.
 */
const PDF_GLYPH_BUTTONS =
  'button[aria-label="Previous submission"], button[aria-label="Next submission"], ' +
  'button[aria-label="Previous page"], button[aria-label="Next page"], ' +
  'button[aria-label="Previous question"], button[aria-label="Next question"], ' +
  'button[aria-label="Zoom out"], button[aria-label="Zoom in"], button[aria-label^="Pan "]';

/**
 * Suppressions applied to every scan. Every entry is scoped — by selector
 * AND by the glyph-only constraint — to the specific non-text glyph
 * controls the independent accessibility audit manually reviewed — its
 * manual token review found adequate contrast and no violation in
 * exactly these inconclusive glyph cases. They can never suppress a
 * control carrying
 * real visible text, and they only affect the INCOMPLETE bucket — a
 * measurable violation of the same rule on the same control would still
 * fail the scan.
 */
const REVIEWED_GLYPH_CONTROL_SUPPRESSIONS: IncompleteSuppression[] = [
  {
    rule: "label-content-name-mismatch",
    selector:
      'button[data-md-tool][aria-label="Bold"], ' +
      'button[data-md-tool][aria-label="Italic"], ' +
      'button[data-md-tool][aria-label="Inline code"], ' +
      'button[data-md-tool][aria-label="Code block"], ' +
      'button[data-md-tool][aria-label="Bulleted list"], ' +
      'button[data-md-tool][aria-label="Horizontal rule"]',
    reason:
      "These exact markdown toolbar buttons use compact symbolic visible labels ('B', 'I', '</>', " +
      "'{ }', '\\u2022', '---'). axe's is-human-interpretable heuristic cannot classify single " +
      "characters or punctuation-only strings as visible text labels, so these controls are " +
      "INHERENTLY indeterminate for this rule — no aria-label change can make them determinate. " +
      "The accessible names do contain the visible alphanumeric text where one exists (enforced " +
      "by mdToolName), and the audit manually reviewed this glyph/symbol toolbar family. " +
      "Multi-character alphanumeric tools are deliberately outside this suppression; a measurable " +
      "violation still fails.",
  },

  {
    rule: "label-content-name-mismatch",
    selector: 'a[aria-label^="Help:"]',
    glyphOnly: true,
    reason:
      "Contextual-help links render a single '?' punctuation glyph — there is no visible TEXT " +
      "label, so WCAG 2.5.3 label-in-name does not apply; axe flags them incomplete only because " +
      "it cannot determine whether punctuation is a text label. The audit manually reviewed " +
      "these glyph cases and confirmed no violation.",
  },
  {
    rule: "label-content-name-mismatch",
    selector: PDF_GLYPH_BUTTONS,
    glyphOnly: true,
    reason:
      "PDF viewer/workspace navigation, zoom, and pan buttons carry only arrow or '+/−' glyph " +
      "symbols — no visible TEXT label exists, so WCAG 2.5.3 does not apply; axe cannot tell " +
      "symbols from text and buckets them as incomplete. Audit-reviewed glyph cases.",
  },
  {
    rule: "label-content-name-mismatch",
    selector: 'button[aria-label="Close"], button[aria-label^="Remove "], ' +
    'button[aria-label="Cancel regrade request"]',
    glyphOnly: true,
    reason:
      "Close/region-removal buttons render a single '×' multiplication glyph — no visible TEXT " +
      "label, so WCAG 2.5.3 does not apply; the incomplete bucket only reflects axe's inability " +
      "to classify punctuation. Audit-reviewed glyph cases.",
  },
  {
    rule: "color-contrast",
    selector: PDF_GLYPH_BUTTONS,
    glyphOnly: true,
    reason:
      "Glyph-only navigation/pan/zoom buttons in the shared secondary-button treatment " +
      "(text-slate-700 #334155 on white — manually computed ~10.4:1). The audit's manual token " +
      "review of exactly these PDF-pane controls confirmed adequate contrast; axe cannot " +
      "determine the effective background for them because they sit in chrome layered over " +
      "the canvas-rendered PDF page, so the evaluation is indeterminate. A measurable " +
      "low-contrast element would still surface as a completed violation and fail.",
  },
  {
    rule: "color-contrast",
    selector: "[data-disclosure-glyph]",
    glyphOnly: true,
    reason:
      "Manually reviewed disclosure triangles (▸/▾ glyphs) on exam-template version cards and " +
      "scan-batch packet/order disclosures: non-text symbols in slate-600 (#475569) on white — " +
      "manually computed ≈7.5:1. The result is indeterminate only because axe cannot measure " +
      "symbol-only decorative content. The dedicated hook keeps the suppression limited to the " +
      "reviewed disclosure glyph family.",
  },
];

export interface ScanOptions {
  configure?: (builder: AxeBuilder) => AxeBuilder;
  suppressions?: IncompleteSuppression[];
}

interface FindingSummary {
  id: string;
  impact: string;
  nodes: number;
  help: string;
  selectors: string[];
}

function summarizeViolations(
  items: { id: string; impact?: string | null; help: string; nodes: { target: unknown }[] }[],
  impact: string[],
): FindingSummary[] {
  return items
    .filter((v) => impact.includes(v.impact ?? ""))
    .map((v) => ({
      id: v.id,
      impact: v.impact ?? "",
      nodes: v.nodes.length,
      help: v.help,
      selectors: v.nodes
        .slice(0, 5)
        .map((n) => (Array.isArray(n.target) ? n.target.join(" ") : String(n.target))),
    }));
}

function formatFindings(findings: FindingSummary[]): string {
  return findings
    .map(
      (v) =>
        `- ${v.id} (${v.impact}, ${v.nodes} nodes): ${v.help}\n  ${v.selectors.join("\n  ")}`,
    )
    .join("\n");
}

export async function scanAxeWcagAA(
  page: Page,
  surface: string,
  info: TestInfo,
  opts: ScanOptions = {},
): Promise<void> {
  let builder = new AxeBuilder({ page }).withTags(WCAG_TAGS);
  if (opts.configure) builder = opts.configure(builder);
  const results = await builder.analyze();

  const serious = summarizeViolations(results.violations, ["serious", "critical"]);
  const moderate = summarizeViolations(results.violations, ["moderate", "minor"]);

  const suppressions = [...REVIEWED_GLYPH_CONTROL_SUPPRESSIONS, ...(opts.suppressions ?? [])];
  for (const s of suppressions) {
    if (!s.reason.trim()) {
      throw new Error(`axe suppression for rule ${s.rule} on ${surface} has no reason`);
    }
    if (!s.selector.trim()) {
      throw new Error(
        `axe suppression for rule ${s.rule} on ${surface} has no selector — suppressions ` +
          `must be narrowed to specific reviewed elements, never applied rule-wide`,
      );
    }
  }

  // Node-level suppression evaluation: every serious/critical incomplete
  // node fails unless at least one suppression matches its rule AND its
  // element. Selector/glyph checks resolve against the live DOM, never
  // against axe's generated target string, so matching cannot be tricked
  // by incidental class overlap. Unresolvable nodes are never suppressed.
  const seriousIncompleteRules = results.incomplete.filter((v) =>
    ["serious", "critical"].includes(v.impact ?? ""),
  );
  const nodeRefs: { rule: string; target: string }[] = [];
  for (const rule of seriousIncompleteRules) {
    for (const node of rule.nodes) {
      const target = Array.isArray(node.target) ? node.target.join(" ") : String(node.target);
      nodeRefs.push({ rule: rule.id, target });
    }
  }
  const nodeVerdicts = await page.evaluate(
    ({ nodes, supps }) => {
      return nodes.map((n) => {
        // axe targets for same-document nodes are plain CSS selectors
        // (iframe path arrays do not occur in these SPA scans).
        let el: Element | null;
        try {
          el = document.querySelector(n.target);
        } catch {
          el = null;
        }
        if (!el) return -1;
        const text =
          el instanceof HTMLElement ? (el.innerText ?? "") : (el.textContent ?? "");
        const glyphOnly = !/[A-Za-z0-9]/.test(text);
        for (const si of n.suppressions) {
          const s = supps[si];
          if (!s) continue;
          if (!el.matches(s.selector)) continue;
          if (s.glyphOnly && !glyphOnly) continue;
          return si;
        }
        return -1;
      });
    },
    {
      nodes: nodeRefs.map((n) => ({
        target: n.target,
        suppressions: suppressions
          .map((s, si) => ({ s, si }))
          .filter(({ s }) => s.rule === n.rule)
          .map(({ si }) => si),
      })),
      supps: suppressions.map((s) => ({
        selector: s.selector,
        glyphOnly: Boolean(s.glyphOnly),
      })),
    },
  );

  const incompleteSerious: FindingSummary[] = [];
  const suppressedIncomplete: (FindingSummary & { reason: string })[] = [];
  {
    let idx = 0;
    for (const rule of seriousIncompleteRules) {
      const failing: string[] = [];
      const suppressed: string[] = [];
      const reasons = new Set<string>();
      for (const node of rule.nodes) {
        const target = Array.isArray(node.target) ? node.target.join(" ") : String(node.target);
        const verdict = nodeVerdicts[idx];
        if (verdict >= 0) {
          suppressed.push(target);
          reasons.add(suppressions[verdict].reason);
        } else {
          failing.push(target);
        }
        idx += 1;
      }
      if (failing.length > 0) {
        incompleteSerious.push({
          id: rule.id,
          impact: rule.impact ?? "",
          nodes: failing.length,
          help: rule.help,
          selectors: failing.slice(0, 5),
        });
      }
      if (suppressed.length > 0) {
        suppressedIncomplete.push({
          id: rule.id,
          impact: rule.impact ?? "",
          nodes: suppressed.length,
          help: rule.help,
          selectors: suppressed.slice(0, 5),
          reason: [...reasons].join(" | "),
        });
      }
    }
  }

  const reportJson = JSON.stringify(
    {
      surface,
      url: page.url(),
      serious,
      moderate,
      incompleteSerious,
      suppressedIncomplete,
      incompleteOther: results.incomplete
        .filter((v) => !["serious", "critical"].includes(v.impact ?? ""))
        .map((v) => v.id),
    },
    null,
    2,
  );
  await info.attach(`axe-${surface}.json`, {
    body: reportJson,
    contentType: "application/json",
  });
  // Durable copy outside Playwright's per-test output lifecycle: passing
  // tests delete their output directories (attachments included), so the
  // CI evidence artifact is collected from axe-reports/ instead. Written
  // per scan, never wiped between specs.
  const reportsDir = join(process.cwd(), "axe-reports");
  mkdirSync(reportsDir, { recursive: true });
  writeFileSync(join(reportsDir, `axe-${surface}.json`), reportJson);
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
  if (suppressedIncomplete.length > 0) {
    // Suppression is never silent: the count and the documented reason
    // land in the test output, the annotations, and the JSON report.
    console.warn(
      `[axe ${surface}] serious/critical incomplete results suppressed with documented reasons: ` +
        suppressedIncomplete.map((m) => `${m.id}×${m.nodes}`).join(", "),
    );
    info.annotations.push({
      type: "axe-incomplete-suppressed",
      description: suppressedIncomplete.map((m) => `${m.id}: ${m.reason}`).join("; "),
    });
  }
  expect(
    serious,
    `axe serious/critical WCAG A/AA violations on ${surface}:\n${formatFindings(serious)}`,
  ).toEqual([]);
  expect(
    incompleteSerious,
    `axe serious/critical INCOMPLETE results on ${surface} require review ` +
      `(incomplete means axe could not finish the evaluation — the ADA-01 ` +
      `prohibited-ARIA defect appeared in this bucket). Either fix the ` +
      `underlying issue or suppress the specific nodes with a documented ` +
      `narrowly-scoped reason:\n${formatFindings(incompleteSerious)}`,
  ).toEqual([]);
}
