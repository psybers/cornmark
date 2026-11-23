/**
 * Condense a packet's 0-based source page indices into a compact 1-based
 * range list for display, e.g. [4,5,6,7,8,13] -> "5-9, 14".
 */
export function formatPageRanges(pageMap: number[]): string {
  const pages = [...new Set(pageMap.map((p) => p + 1))].sort((a, b) => a - b);
  if (pages.length === 0) return "";
  const parts: string[] = [];
  let start = pages[0];
  let prev = pages[0];
  for (const page of pages.slice(1)) {
    if (page === prev + 1) {
      prev = page;
      continue;
    }
    parts.push(start === prev ? `${start}` : `${start}-${prev}`);
    start = page;
    prev = page;
  }
  parts.push(start === prev ? `${start}` : `${start}-${prev}`);
  return parts.join(", ");
}
