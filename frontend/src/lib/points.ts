/** "pt" for a single point (incl. -1.00), "pts" otherwise. */
export function pointsLabel(points: string | number): string {
  return Math.abs(Number(points)) === 1 ? "pt" : "pts";
}

/** Compact point value with correct singular/plural units. */
export function formatPoints(points: string | number): string {
  return `${points} ${pointsLabel(points)}`;
}

/** Score as `earned / available pt(s)`; items without a maximum show only the score. */
export function formatScoreOutOf(score: string | number, maxPoints: string | number | null): string {
  return maxPoints === null ? String(score) : `${score} / ${formatPoints(maxPoints)}`;
}

/** Compact decimal text for dense matrix cells: trailing fractional zeros are omitted. */
export function formatCompactPointValue(points: string | number): string {
  return String(points)
    .replace(/(\.\d*?)0+$/, "$1")
    .replace(/\.$/, "");
}

/** Dense score as `earned/available`, compacting trailing fractional zeros. */
export function formatCompactScoreOutOf(
  score: string | number,
  maxPoints: string | number | null,
): string {
  const formattedScore = formatCompactPointValue(score);
  return maxPoints === null
    ? formattedScore
    : `${formattedScore}/${formatCompactPointValue(maxPoints)}`;
}

/** Count noun with correct singular/plural inflection. */
export function formatCount(count: number, singular: string, plural = `${singular}s`): string {
  return `${count} ${count === 1 ? singular : plural}`;
}

/** Attempt count with correct singular/plural inflection. */
export function formatAttempts(count: number): string {
  return formatCount(count, "attempt");
}

/** Sum two-decimal point values without binary floating-point artifacts. */
export function sumPoints(values: Array<string | number | null | undefined>): string {
  const cents = values.reduce<number>((acc, value) => {
    const n = Number(value ?? 0);
    return acc + (Number.isFinite(n) ? Math.round(n * 100) : 0);
  }, 0);
  return (cents / 100).toFixed(2);
}
