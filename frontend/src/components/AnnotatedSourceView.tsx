import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";

import {
  AnnotationHoverTip,
  useMarkHoverTip,
  type HoverTipAnnotation,
} from "./AnnotationHoverTip";
import { highlightFile, type HighlightSegment } from "../lib/codeHighlight";

// Stored annotation offsets are 0-based character offsets into the
// file; the UI presents them as 1-based line + char-within-line
// positions ("line 2, chars 5–10"). Ranges may span lines.
export function offsetToLineCol(
  text: string,
  offset: number,
): { line: number; col: number } {
  const clamped = Math.max(0, Math.min(offset, text.length));
  const before = text.slice(0, clamped);
  const line = (before.match(/\n/g) ?? []).length + 1;
  const lineStart = before.lastIndexOf("\n") + 1;
  return { line, col: clamped - lineStart + 1 };
}

export function describeCharRange(text: string, start: number, end: number): string {
  const s = offsetToLineCol(text, start);
  // Stored end offsets are exclusive; show the last covered char.
  const e = offsetToLineCol(text, Math.max(start, end - 1));
  if (s.line === e.line) {
    return `line ${s.line}, chars ${s.col}–${e.col}`;
  }
  return `line ${s.line} char ${s.col} → line ${e.line} char ${e.col}`;
}

function mergeIntervals(intervals: [number, number][]): [number, number][] {
  const sorted = intervals
    .filter(([s, e]) => e > s)
    .sort((a, b) => a[0] - b[0]);
  const merged: [number, number][] = [];
  for (const [s, e] of sorted) {
    const last = merged[merged.length - 1];
    if (last && s <= last[1]) last[1] = Math.max(last[1], e);
    else merged.push([s, e]);
  }
  return merged;
}

/**
 * Newline characters separate line spans rather than rendering inside marks.
 * When a range starts on newline boundaries, its first visible fragment can
 * therefore begin after the raw range start; treating that fragment as the
 * range start preserves the single keyboard stop for such annotations.
 */
function isFirstVisibleRangeFragment(
  text: string,
  rangeStart: number,
  fragmentStart: number,
): boolean {
  for (let offset = rangeStart; offset < fragmentStart; offset++) {
    if (text[offset] !== "\n") return false;
  }
  return true;
}

export type SourceAnnotation = HoverTipAnnotation;

interface AnnotatedSourceViewProps {
  filePath: string;
  text: string;
  /** Character ranges to mark (e.g. annotation spans on this file). */
  ranges?: [number, number][];
  /** Annotations on this file, shown in the hover tooltip over marks. */
  annotations?: SourceAnnotation[];
  /** Range rendered in the "selected" color instead of the mark color. */
  selectedRange?: [number, number] | null;
  /** When set, scroll the line containing this file offset into view. */
  jumpOffset?: number | null;
  onJumpComplete?: () => void;
}

/**
 * Read-only syntax-highlighted source view with annotated ranges marked.
 * Mirrors the staff attempt viewer's rendering (per-line spans, token
 * classes, <mark> ranges, data-line anchors) without selection/editing.
 */
export function AnnotatedSourceView({
  filePath,
  text,
  ranges,
  annotations,
  selectedRange,
  jumpOffset,
  onJumpComplete,
}: AnnotatedSourceViewProps) {
  const preRef = useRef<HTMLPreElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const [highlight, setHighlight] = useState<{
    path: string;
    text: string;
    segments: HighlightSegment[] | null;
  } | null>(null);

  useEffect(() => {
    let live = true;
    void highlightFile(text, filePath).then((segments) => {
      if (live) setHighlight({ path: filePath, text, segments });
    });
    return () => {
      live = false;
    };
  }, [text, filePath]);

  // Only trust segments computed for the currently displayed file.
  const segments =
    highlight && highlight.path === filePath && highlight.text === text
      ? highlight.segments
      : null;

  const highlightRanges = useMemo(() => mergeIntervals(ranges ?? []), [ranges]);
  const {
    tip,
    onPreMouseDown,
    onPreMouseMove,
    onMouseOver,
    onMouseOut,
    onFocusIn,
    onFocusOut,
    handleScroll: handleTipScroll,
    tipHandlers,
    tooltipElementRef,
    dismiss: dismissTip,
  } = useMarkHoverTip(preRef, wrapRef, annotations);
  const tipId = useId();

  const sourceContent = useMemo(() => {
    const lines = text.split("\n");
    const starts: number[] = [];
    let acc = 0;
    for (const line of lines) {
      starts.push(acc);
      acc += line.length + 1;
    }
    const segs = segments ?? [];
    return lines.map((line, i) => {
      const start = starts[i];
      const end = start + line.length;
      // Cut points: line bounds plus every annotation and token edge.
      const cuts = new Set<number>([0, line.length]);
      for (const [s, e] of highlightRanges) {
        const cs = Math.max(s, start);
        const ce = Math.min(e, end);
        if (ce > cs) {
          cuts.add(cs - start);
          cuts.add(ce - start);
        }
      }
      if (selectedRange) {
        const cs = Math.max(selectedRange[0], start);
        const ce = Math.min(selectedRange[1], end);
        if (ce > cs) {
          cuts.add(cs - start);
          cuts.add(ce - start);
        }
      }
      // First token segment that may overlap this line (segments are
      // sorted and cover the whole file).
      let lo = 0;
      let hi = segs.length;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (segs[mid].end <= start) lo = mid + 1;
        else hi = mid;
      }
      const lineSegs: HighlightSegment[] = [];
      for (let j = lo; j < segs.length && segs[j].start < end; j++) {
        const s = segs[j];
        if (s.end <= start) continue;
        if (s.className) {
          cuts.add(Math.max(s.start, start) - start);
          cuts.add(Math.min(s.end, end) - start);
        }
        lineSegs.push(s);
      }
      const edges = [...cuts].sort((a, b) => a - b);
      const nodes: ReactNode[] = [];
      let key = 0;
      let segIdx = 0;
      for (let k = 0; k + 1 < edges.length; k++) {
        const ls = edges[k];
        const le = edges[k + 1];
        if (le <= ls) continue;
        const mid = start + ls + (le - ls) / 2;
        const inSelected =
          selectedRange !== null &&
          selectedRange !== undefined &&
          selectedRange[0] <= mid &&
          mid < selectedRange[1];
        const marked =
          inSelected ||
          highlightRanges.some(([s, e]) => s <= mid && mid < e);
        // Edges include every token boundary, so the midpoint lies
        // inside exactly one token segment; lineSegs is sorted.
        while (segIdx < lineSegs.length && lineSegs[segIdx].end <= mid) segIdx++;
        const seg = lineSegs[segIdx];
        const slice = line.slice(ls, le);
        const inner =
          seg && seg.start <= mid && seg.className ? (
            <span key={key++} className={seg.className}>
              {slice}
            </span>
          ) : (
            slice
          );
        const containingRange = highlightRanges.find(
          ([rs, re]) => rs <= mid && mid < re,
        );
        // Only the first fragment of an annotated range is keyboard-focusable:
        // fragments of one annotation share a single tip, so tabbing every
        // token-edge split would multiply stops without adding information.
        const isRangeStart =
          containingRange !== undefined &&
          isFirstVisibleRangeFragment(text, containingRange[0], start + ls);
        nodes.push(
          marked ? (
            <mark
              key={key++}
              className={
                inSelected
                  ? "selected-annotation bg-violet-300"
                  : "bg-amber-200"
              }
              data-s={containingRange?.[0] ?? start + ls}
              data-e={containingRange?.[1] ?? start + le}
              tabIndex={isRangeStart ? 0 : undefined}
              aria-describedby={isRangeStart ? tipId : undefined}
            >
              {inner}
            </mark>
          ) : (
            inner
          ),
        );
      }
      if (i < lines.length - 1) nodes.push("\n");
      return (
        <span key={i} data-line={i + 1}>
          {nodes}
        </span>
      );
    });
  }, [text, highlightRanges, selectedRange, segments, tipId]);

  // Scroll to a pending annotation-jump target, then release it.
  useEffect(() => {
    if (jumpOffset === null || jumpOffset === undefined || !preRef.current) return;
    const line = offsetToLineCol(text, jumpOffset).line;
    preRef.current
      .querySelector(`[data-line="${line}"]`)
      ?.scrollIntoView?.({ block: "center" });
    onJumpComplete?.();
  }, [jumpOffset, text, onJumpComplete]);

  return (
    <div ref={wrapRef} className="relative">
      <pre
        ref={preRef}
        onMouseDown={onPreMouseDown}
        onMouseMove={onPreMouseMove}
        onMouseOver={onMouseOver}
        onMouseOut={onMouseOut}
        onFocus={onFocusIn}
        onBlur={onFocusOut}
        onKeyDown={(e) => {
          if (e.key === "Escape") dismissTip();
        }}
        onScroll={handleTipScroll}
        tabIndex={0}
        role="region"
        aria-label={`Source code: ${filePath}`}
        className="source-viewer max-h-[32rem] overflow-auto rounded border border-slate-200 bg-slate-50 p-3 text-xs leading-5"
      >
        {sourceContent}
      </pre>
      <AnnotationHoverTip
        tip={tip}
        id={tipId}
        tooltipElementRef={tooltipElementRef}
        {...tipHandlers}
      />
    </div>
  );
}
