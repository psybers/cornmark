/**
 * Programmatic equivalent of the dashed question-region rectangles
 * drawn over the PDF page (WCAG 1.1.1/1.3.1 — the visual outline must
 * not be the only representation). Screen-reader users get the page
 * number and bounds of each answer region for the current question;
 * the visual rects remain purely decorative.
 */
export function QuestionRegionDescription({
  questionTitle,
  regions,
}: {
  questionTitle: string;
  regions: readonly { page: number; rect: readonly number[] }[] | undefined;
}) {
  if (!regions || regions.length === 0) return null;
  const pct = (v: number) => Math.round(v * 100);
  return (
    <div className="sr-only" data-testid="question-region-description">
      {regions.map((r, i) => {
        const [x, y, w, h] = r.rect;
        return (
          <p key={i}>
            {`Answer region for "${questionTitle}" on page ${r.page + 1}: positioned ${pct(x)}% across and ${pct(y)}% down the page, spanning ${pct(w)}% of the page width and ${pct(h)}% of the page height.`}
          </p>
        );
      })}
    </div>
  );
}
