import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
} from "react";

import { highlightFile, type HighlightSegment } from "../lib/codeHighlight";
import { AnnotationMarkdown } from "./AnnotationMarkdown";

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

export interface SourceAnnotation {
  id: number;
  start_offset: number;
  end_offset: number;
  body: string;
}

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
  const [tip, setTip] = useState<{
    left: number;
    top: number;
    below: boolean;
    items: SourceAnnotation[];
  } | null>(null);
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
        nodes.push(
          marked ? (
            <mark
              key={key++}
              className={
                inSelected
                  ? "bg-violet-300"
                  : "bg-amber-200"
              }
              data-s={start + ls}
              data-e={start + le}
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
  }, [text, highlightRanges, selectedRange, segments]);

  // Scroll to a pending annotation-jump target, then release it.
  useEffect(() => {
    if (jumpOffset === null || jumpOffset === undefined || !preRef.current) return;
    const line = offsetToLineCol(text, jumpOffset).line;
    preRef.current
      .querySelector(`[data-line="${line}"]`)
      ?.scrollIntoView?.({ block: "center" });
    onJumpComplete?.();
  }, [jumpOffset, text, onJumpComplete]);

  // Hovering an annotated mark shows a tooltip with the covering
  // annotations' bodies, positioned above the mark (below near the top).
  function handleCodeOver(e: ReactMouseEvent<HTMLElement>) {
    const pre = preRef.current;
    const wrap = wrapRef.current;
    const mark = (e.target as HTMLElement).closest?.("mark");
    if (!pre || !wrap || !mark || !pre.contains(mark)) return;
    const s = Number(mark.dataset.s);
    const en = Number(mark.dataset.e);
    if (!Number.isFinite(s) || !Number.isFinite(en)) return;
    const items = (annotations ?? []).filter(
      (a) => a.start_offset < en && a.end_offset > s,
    );
    if (items.length === 0) {
      setTip(null);
      return;
    }
    const wrapRect = wrap.getBoundingClientRect();
    const markRect = mark.getBoundingClientRect();
    // Position is locked at first show; moving between marks updates the
    // contents but never moves the tooltip. It hides only when the mouse
    // leaves highlighted regions entirely (see handleCodeOut).
    setTip((prev) =>
      prev
        ? { ...prev, items }
        : {
            left: Math.min(
              Math.max(markRect.left - wrapRect.left, 4),
              Math.max(4, wrapRect.width - 296),
            ),
            top:
              markRect.top - wrapRect.top <= 140
                ? markRect.bottom - wrapRect.top + 8
                : markRect.top - wrapRect.top - 8,
            below: markRect.top - wrapRect.top <= 140,
            items,
          },
    );
  }

  function handleCodeOut(e: ReactMouseEvent<HTMLElement>) {
    const next = e.relatedTarget;
    if (
      next instanceof Element &&
      next.closest("mark") &&
      preRef.current?.contains(next)
    ) {
      return; // moving into another mark; onMouseOver updates the tip
    }
    setTip(null);
  }

  return (
    <div ref={wrapRef} className="relative">
      <pre
        ref={preRef}
        onMouseOver={handleCodeOver}
        onMouseOut={handleCodeOut}
        className="source-viewer max-h-[32rem] overflow-auto rounded border border-slate-200 bg-slate-50 p-3 text-xs leading-5"
      >
        {sourceContent}
      </pre>
      {tip ? (
        <div
          className="pointer-events-none absolute z-20 w-72 overflow-hidden rounded-md border border-slate-200 bg-white text-xs shadow-lg"
          style={{
            left: tip.left,
            top: tip.top,
            transform: tip.below ? undefined : "translateY(-100%)",
          }}
        >
          {tip.items.map((a, i) => (
            <div key={a.id} className={i > 0 ? "border-t border-slate-200" : ""}>
              <div className="p-2.5 text-slate-800">
                <AnnotationMarkdown text={a.body} />
              </div>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}
