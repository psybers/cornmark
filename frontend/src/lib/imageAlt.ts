/**
 * Text-alternative helpers for document images (A11Y-15).
 *
 * Template/page/crop renders are content-bearing document images: a bare
 * "Template page 1" or "name crop" does not convey what a user needs when
 * the image itself is the content. These helpers compose alternatives
 * from the meaningful information available — page numbers, region labels,
 * and region positions — and stay honest when no text equivalent exists.
 */

export interface AltRegion {
  kind: string;
  page: number;
  /** Display label for question regions, e.g. the question title. */
  label?: string;
}

/**
 * Alt text for a blank-template page render inside the region editors.
 * Names the page within the document and summarizes which regions are
 * marked on it; full numeric region details sit in the region list below
 * the viewer, so the alt stays a concise summary rather than a transcript.
 */
/** Beyond this length the enumeration stops being a concise accessible
 * name and duplicates the adjacent region rows — fall back to a count. */
const ENUMERATION_CAP = 100;

export function templatePageAlt(
  page: number,
  pageCount: number,
  regions: AltRegion[],
): string {
  const base = `Template page ${page + 1} of ${pageCount}`;
  const onPage = regions.filter((r) => r.page === page);
  if (onPage.length === 0) return `${base} — no regions marked`;
  const countSummary = `${base} — ${onPage.length} region${
    onPage.length === 1 ? "" : "s"
  } marked; details follow in the region list`;
  const names = onPage.map((r) =>
    r.kind === "question" && r.label ? `question ${r.label}` : r.kind,
  );
  const enumeration = `regions: ${names.join(", ")}`;
  if (enumeration.length > ENUMERATION_CAP) return countSummary;
  return `${base} — ${enumeration}`;
}
