/** "pt" for a single point (incl. -1.00), "pts" otherwise. */
export function pointsLabel(points: string): string {
  return Math.abs(Number(points)) === 1 ? "pt" : "pts";
}
