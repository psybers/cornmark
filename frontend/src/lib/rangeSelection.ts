/**
 * Shift+click range toggling for ordered checkbox lists (answer-group
 * split/member selection, loose-answer selection).
 *
 * A plain click toggles one item and makes it the anchor. A shift+click
 * applies the clicked item's toggled state to every item in the
 * inclusive anchor..clicked range, so the same gesture that selects a
 * range deselects it when repeated while the clicked item is selected.
 */

export interface RangeToggle {
  next: Set<number>;
  /** Anchor to use for the next shift+click; null when `id` is not in
   * `orderedIds` and the previous anchor should be kept. */
  anchor: number | null;
}

export function applyRangeToggle(
  orderedIds: readonly number[],
  current: ReadonlySet<number>,
  anchorId: number | null,
  id: number,
  shiftKey: boolean,
): RangeToggle {
  const index = orderedIds.indexOf(id);
  if (index === -1) {
    return { next: new Set(current), anchor: anchorId };
  }
  const anchorIndex = anchorId === null ? -1 : orderedIds.indexOf(anchorId);
  if (!shiftKey || anchorIndex === -1) {
    const next = new Set(current);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return { next, anchor: id };
  }
  const next = new Set(current);
  const select = !next.has(id);
  const lo = Math.min(anchorIndex, index);
  const hi = Math.max(anchorIndex, index);
  for (let i = lo; i <= hi; i += 1) {
    const memberId = orderedIds[i];
    if (select) next.add(memberId);
    else next.delete(memberId);
  }
  return { next, anchor: anchorId };
}
