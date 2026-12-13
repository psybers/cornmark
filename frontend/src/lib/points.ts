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

/** Count noun with correct singular/plural inflection. */
export function formatCount(count: number, singular: string, plural = `${singular}s`): string {
  return `${count} ${count === 1 ? singular : plural}`;
}

/** Attempt count with correct singular/plural inflection. */
export function formatAttempts(count: number): string {
  return formatCount(count, "attempt");
}
