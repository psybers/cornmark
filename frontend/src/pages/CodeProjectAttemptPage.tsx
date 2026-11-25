import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
} from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  createAttemptAnnotation,
  deleteAttemptAnnotation,
  getAttemptFiles,
  getAttemptResults,
  getCourse,
  getProjectAttempt,
  getProjectReview,
  listAttemptAnnotations,
  listAttemptScores,
  retryProjectAttempt,
  staffAttemptSourceUrl,
  updateAttemptAnnotation,
  upsertManualScore,
  type Annotation,
  type SourceFilesDocument,
  type StaffAttempt,
  type StaffAttemptResults,
  type StaffCriterionScore,
} from "../api/client";
import { AnnotationMarkdown } from "../components/AnnotationMarkdown";
import { AttemptDebugDialog } from "../components/AttemptDebugDialog";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import {
  highlightFile,
  type HighlightSegment,
} from "../lib/codeHighlight";
import { usePageTitle } from "../lib/usePageTitle";

function errorDetail(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    const fieldErrors = e.fieldErrors
      ? Object.entries(e.fieldErrors)
          .map(([field, msgs]) => `${field}: ${msgs.join(" ")}`)
          .join("; ")
      : "";
    return fieldErrors ? `${e.message} (${fieldErrors})` : e.message;
  }
  return e instanceof Error ? e.message : fallback;
}

const ATTEMPT_STATE_CLASS: Record<string, string> = {
  pending: "bg-amber-100 text-amber-800",
  completed: "bg-emerald-100 text-emerald-800",
  failed: "bg-red-100 text-red-800",
  cancelled: "bg-slate-200 text-slate-700",
};

// Failure kinds the backend accepts for staff retry (refunded failures).
const RETRYABLE_FAILURE_KINDS = new Set(["infrastructure", "dependency_resolution"]);

interface RunDetails {
  exit_code?: number | null;
  stdout?: string;
  stderr?: string;
  truncated?: boolean;
  cases?: unknown[];
}

function runDetails(run: { details: unknown }): RunDetails {
  return run.details && typeof run.details === "object"
    ? (run.details as RunDetails)
    : {};
}

function ManualScoreRow({
  courseId,
  projectId,
  attemptId,
  criterion,
  onSaved,
}: {
  courseId: string;
  projectId: number;
  attemptId: number;
  criterion: StaffCriterionScore;
  onSaved: () => void;
}) {
  const [score, setScore] = useState(criterion.score ?? "");
  const [comment, setComment] = useState(criterion.comment ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  async function save() {
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await upsertManualScore(courseId, projectId, attemptId, criterion.stable_key, {
        score: score === "" ? null : score,
        comment,
        expected_revision: criterion.score_revision,
      });
      setSaved(true);
      onSaved();
    } catch (e) {
      setError(errorDetail(e, "Failed to save score."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <tr className="border-t border-slate-100 align-top">
      <td className="px-3 py-2">
        <div className="font-medium">{criterion.name}</div>
        <div className="text-xs text-slate-500">
          max {criterion.max_points}
          {criterion.graded_by_email ? ` · graded by ${criterion.graded_by_email}` : ""}
          {criterion.graded_at
            ? ` · ${new Date(criterion.graded_at).toLocaleString()}`
            : ""}
          {criterion.needs_regrade ? (
            <span className="ml-2 rounded bg-amber-100 px-1.5 py-0.5 text-amber-800">
              regrade pending
            </span>
          ) : null}
        </div>
        {error ? (
          <p role="alert" className="mt-1 text-xs text-red-700">
            {error}
          </p>
        ) : null}
        {saved ? <p className="mt-1 text-xs text-emerald-700">Saved.</p> : null}
      </td>
      <td className="px-3 py-2">
        <input
          type="text"
          inputMode="decimal"
          value={score}
          onChange={(e) => setScore(e.target.value)}
          placeholder="score"
          aria-label={`Score for ${criterion.name}`}
          className="w-24 rounded border border-slate-300 px-2 py-1 text-sm"
        />
      </td>
      <td className="px-3 py-2">
        <input
          type="text"
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          placeholder="comment"
          aria-label={`Comment for ${criterion.name}`}
          className="w-full min-w-48 rounded border border-slate-300 px-2 py-1 text-sm"
        />
      </td>
      <td className="px-3 py-2">
        <button
          type="button"
          disabled={busy}
          onClick={() => void save()}
          className="rounded bg-sky-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          Save
        </button>
      </td>
    </tr>
  );
}

// Stored annotation offsets are 0-based character offsets into the
// file; the UI presents them as 1-based line + char-within-line
// positions instead ("line 2, chars 5–10"). Ranges may span lines.
function offsetToLineCol(
  text: string,
  offset: number,
): { line: number; col: number } {
  const clamped = Math.max(0, Math.min(offset, text.length));
  const before = text.slice(0, clamped);
  const line = (before.match(/\n/g) ?? []).length + 1;
  const lineStart = before.lastIndexOf("\n") + 1;
  return { line, col: clamped - lineStart + 1 };
}

function describeCharRange(text: string, start: number, end: number): string {
  const s = offsetToLineCol(text, start);
  // DOM selection end offsets are exclusive; show the last covered char.
  const e = offsetToLineCol(text, Math.max(start, end - 1));
  if (s.line === e.line) {
    return `line ${s.line}, chars ${s.col}–${e.col}`;
  }
  return `line ${s.line} char ${s.col} → line ${e.line} char ${e.col}`;
}

// --- Annotation highlight rendering ------------------------------------
// The source <pre> renders one <span> per line with <mark> segments for
// annotated ranges, so textContent still equals the file text exactly.
// Selection offsets are therefore computed by walking text nodes in
// document order (see domPointToOffset) rather than assuming a single
// text node.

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

/** File offset of the first text position inside (or at) `target`. */
function offsetOfTarget(pre: HTMLElement, target: Node): number | null {
  const walker = document.createTreeWalker(pre, NodeFilter.SHOW_TEXT);
  let pos = 0;
  for (let cur = walker.nextNode(); cur; cur = walker.nextNode()) {
    if (
      cur === target ||
      (target.nodeType === Node.ELEMENT_NODE && target.contains(cur))
    ) {
      return pos;
    }
    pos += cur.textContent?.length ?? 0;
  }
  return null;
}

// Locate the DOM point for a file offset by walking text nodes in
// document order (mirrors domPointToOffset).
function domPointForOffset(
  pre: HTMLElement,
  offset: number,
): { node: Node; offset: number } | null {
  const walker = document.createTreeWalker(pre, NodeFilter.SHOW_TEXT);
  let acc = 0;
  let node = walker.nextNode();
  while (node) {
    const len = node.textContent?.length ?? 0;
    if (acc + len >= offset) return { node, offset: offset - acc };
    acc += len;
    node = walker.nextNode();
  }
  return null;
}

/** Convert a DOM boundary point to a file character offset. */
function domPointToOffset(
  pre: HTMLElement,
  node: Node,
  offset: number,
): number | null {
  if (node.nodeType === Node.TEXT_NODE) {
    const base = offsetOfTarget(pre, node);
    return base === null ? null : base + offset;
  }
  if (node.nodeType !== Node.ELEMENT_NODE || !pre.contains(node)) return null;
  const child = node.childNodes[offset];
  if (!child) {
    const base = offsetOfTarget(pre, node);
    return base === null ? null : base + (node.textContent?.length ?? 0);
  }
  return offsetOfTarget(pre, child);
}

function SourceFileView({
  courseId,
  projectId,
  attemptId,
  filePath,
  text,
  annotations,
  fileTexts,
  onAnnotationsChanged,
  onJumpAnnotation,
  jumpOffset,
  onJumpComplete,
}: {
  courseId: string;
  projectId: number;
  attemptId: number;
  filePath: string;
  text: string;
  annotations: Annotation[];
  /** file path → text for every source file (null for binary). */
  fileTexts: Record<string, string | null>;
  onAnnotationsChanged: () => void;
  onJumpAnnotation: (filePath: string, offset: number) => void;
  /** Pending scroll target (file char offset) set by the parent. */
  jumpOffset: number | null;
  onJumpComplete: () => void;
}) {
  const preRef = useRef<HTMLPreElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const [activeIds, setActiveIds] = useState<ReadonlySet<number>>(new Set());
  const [tip, setTip] = useState<{
    left: number;
    top: number;
    below: boolean;
    items: Annotation[];
  } | null>(null);
  const [selection, setSelection] = useState<{ start: number; end: number } | null>(null);
  const [anchor, setAnchor] = useState<{
    left: number;
    top: number;
    above: boolean;
  } | null>(null);
  const [body, setBody] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editBody, setEditBody] = useState("");
  const [busy, setBusy] = useState(false);
  // Annotations deleted this session fade/collapse out, then leave the
  // list. Older `deleted` records keep the static strikethrough style.
  const [removingIds, setRemovingIds] = useState<ReadonlySet<number>>(new Set());
  const [removedIds, setRemovedIds] = useState<ReadonlySet<number>>(new Set());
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

  const highlightRanges = useMemo(
    () =>
      mergeIntervals(
        annotations
          .filter((a) => a.file_path === filePath && !a.deleted)
          .map((a) => [a.start_offset, a.end_offset] as [number, number]),
      ),
    [annotations, filePath],
  );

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
        const marked = highlightRanges.some(([s, e]) => s <= mid && mid < e);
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
              className="cursor-pointer bg-amber-200"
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
  }, [text, highlightRanges, segments]);

  // Wrapper-relative position for the floating annotation box, anchored
  // just below the start of the selection (above when near the bottom).
  function computeAnchor(rect: DOMRect) {
    const wrap = wrapRef.current;
    if (!wrap) return null;
    const wrapRect = wrap.getBoundingClientRect();
    const left = Math.min(
      Math.max(rect.left - wrapRect.left, 4),
      Math.max(4, wrapRect.width - 660),
    );
    const belowTop = rect.bottom - wrapRect.top + 6;
    const above = belowTop + 180 > wrapRect.height;
    return {
      left,
      top: above ? rect.top - wrapRect.top - 6 : belowTop,
      above,
    };
  }

  function captureSelection() {
    const pre = preRef.current;
    const sel = window.getSelection();
    if (!pre || !sel || sel.rangeCount === 0 || sel.isCollapsed) {
      setSelection(null);
      setAnchor(null);
      return;
    }
    const range = sel.getRangeAt(0);
    if (!pre.contains(range.commonAncestorContainer)) {
      setSelection(null);
      setAnchor(null);
      return;
    }
    const start = domPointToOffset(pre, range.startContainer, range.startOffset);
    const end = domPointToOffset(pre, range.endContainer, range.endOffset);
    if (start === null || end === null || end <= start) {
      setSelection(null);
      setAnchor(null);
      return;
    }
    setSelection({ start: Math.min(start, end), end: Math.max(start, end) });
    const caret = range.cloneRange();
    caret.collapse(true);
    setAnchor(computeAnchor(caret.getBoundingClientRect()));
  }

  // Keep the floating box glued to the selection while the code scrolls.
  function handlePreScroll() {
    setTip(null);
    if (!selection) return;
    const pre = preRef.current;
    if (!pre) return;
    const point = domPointForOffset(pre, selection.start);
    if (!point) return;
    const range = document.createRange();
    range.setStart(point.node, point.offset);
    range.collapse(true);
    setAnchor(computeAnchor(range.getBoundingClientRect()));
  }

  // Clicking the source resolves the caret position to a file offset and
  // emphasizes every annotation covering it (marks merge overlapping
  // ranges, so a click can legitimately match more than one).
  function handleCodeClick(e: ReactMouseEvent<HTMLElement>) {
    const pre = preRef.current;
    if (!pre) return;
    const doc = document as Document & {
      caretRangeFromPoint?: (x: number, y: number) => Range | null;
      caretPositionFromPoint?: (
        x: number,
        y: number,
      ) => { offsetNode: Node; offset: number } | null;
    };
    let container: Node | null = null;
    let nodeOffset = 0;
    if (doc.caretRangeFromPoint) {
      const range = doc.caretRangeFromPoint(e.clientX, e.clientY);
      container = range?.startContainer ?? null;
      nodeOffset = range?.startOffset ?? 0;
    } else if (doc.caretPositionFromPoint) {
      const pos = doc.caretPositionFromPoint(e.clientX, e.clientY);
      container = pos?.offsetNode ?? null;
      nodeOffset = pos?.offset ?? 0;
    }
    if (!container || !pre.contains(container)) {
      setActiveIds(new Set());
      return;
    }
    const offset = domPointToOffset(pre, container, nodeOffset);
    if (offset === null) {
      setActiveIds(new Set());
      return;
    }
    setActiveIds(
      new Set(
        annotations
          .filter(
            (a) =>
              a.file_path === filePath &&
              !a.deleted &&
              a.start_offset <= offset &&
              offset < a.end_offset,
          )
          .map((a) => a.id),
      ),
    );
  }

  // Hovering an annotated mark shows a tooltip with the covering
  // annotations' comments and authors, positioned above the mark.
  function handleCodeOver(e: ReactMouseEvent<HTMLElement>) {
    const pre = preRef.current;
    const wrap = wrapRef.current;
    const mark = (e.target as HTMLElement).closest?.("mark");
    if (!pre || !wrap || !mark || !pre.contains(mark)) return;
    const s = Number(mark.dataset.s);
    const en = Number(mark.dataset.e);
    if (!Number.isFinite(s) || !Number.isFinite(en)) return;
    const items = annotations.filter(
      (a) =>
        a.file_path === filePath &&
        !a.deleted &&
        a.start_offset < en &&
        a.end_offset > s,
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

  // Scroll the first emphasized annotation card into view.
  useEffect(() => {
    const id = activeIds.values().next().value;
    if (id == null || !listRef.current) return;
    listRef.current
      .querySelector(`[data-annotation-id="${id}"]`)
      ?.scrollIntoView({ block: "nearest" });
  }, [activeIds]);

  // Scroll to a pending annotation-jump target, then release it.
  useEffect(() => {
    if (jumpOffset === null || !preRef.current) return;
    const line = offsetToLineCol(text, jumpOffset).line;
    preRef.current
      .querySelector(`[data-line="${line}"]`)
      ?.scrollIntoView({ block: "center" });
    onJumpComplete();
  }, [jumpOffset, text, onJumpComplete]);

  // Focus the annotation input as soon as a selection spawns the box.
  useEffect(() => {
    if (selection) inputRef.current?.focus();
  }, [selection]);

  // Re-apply the native DOM selection from the stored offsets so the
  // browser paints the real selection highlight (correct color and
  // line-break extents) even after the input takes focus. Re-runs when
  // the rendered tokens change, since that rebuilds the text nodes.
  const appliedSel = useRef(false);
  useEffect(() => {
    const pre = preRef.current;
    if (!selection || !pre) {
      if (appliedSel.current) {
        window.getSelection()?.removeAllRanges();
        appliedSel.current = false;
      }
      return;
    }
    const s = domPointForOffset(pre, selection.start);
    const e = domPointForOffset(pre, selection.end);
    if (!s || !e) return;
    try {
      const range = document.createRange();
      range.setStart(s.node, s.offset);
      range.setEnd(e.node, e.offset);
      const domSel = window.getSelection();
      domSel?.removeAllRanges();
      domSel?.addRange(range);
      appliedSel.current = true;
    } catch {
      appliedSel.current = false;
    }
  }, [selection, text, segments, highlightRanges]);

  function cancelAnnotation() {
    setSelection(null);
    setAnchor(null);
    setBody("");
  }

  // Dismiss the floating box on any mousedown outside it.
  useEffect(() => {
    if (!selection) return;
    function onDown(e: globalThis.MouseEvent) {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) {
        cancelAnnotation();
      }
    }
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [selection]);

  // Markdown toolbar tools: `before`/`after` wrap the selection (or a
  // placeholder); `linePrefix` prefixes the cursor's line instead.
  const MD_TOOLS: {
    label: string;
    title: string;
    before?: string;
    after?: string;
    placeholder?: string;
    linePrefix?: string;
  }[] = [
    { label: "B", title: "Bold", before: "**", after: "**", placeholder: "bold" },
    { label: "I", title: "Italic", before: "*", after: "*", placeholder: "italic" },
    { label: "</>", title: "Inline code", before: "`", after: "`", placeholder: "code" },
    { label: "{ }", title: "Code block", before: "```\n", after: "\n```", placeholder: "code" },
    { label: "link", title: "Link", before: "[", after: "](https://)", placeholder: "link text" },
    { label: "•", title: "Bulleted list", linePrefix: "- " },
    { label: "1.", title: "Numbered list", linePrefix: "1. " },
  ];

  function runMdTool(tool: (typeof MD_TOOLS)[number]) {
    if (tool.linePrefix != null) {
      prefixLine(tool.linePrefix);
    } else {
      applyInline(tool.before ?? "", tool.after ?? "", tool.placeholder ?? "text");
    }
  }

  // Wrap the textarea selection (or a placeholder) in inline Markdown
  // markers, then restore focus and select the inserted content.
  function applyInline(before: string, after: string, placeholder: string) {
    const ta = inputRef.current;
    const start = ta?.selectionStart ?? body.length;
    const end = ta?.selectionEnd ?? body.length;
    const selected = body.slice(start, end) || placeholder;
    setBody(`${body.slice(0, start)}${before}${selected}${after}${body.slice(end)}`);
    requestAnimationFrame(() => {
      const t = inputRef.current;
      t?.focus();
      t?.setSelectionRange(
        start + before.length,
        start + before.length + selected.length,
      );
    });
  }

  // Prefix the line containing the cursor (used for list buttons).
  function prefixLine(prefix: string) {
    const ta = inputRef.current;
    const pos = ta?.selectionStart ?? body.length;
    const lineStart = body.lastIndexOf("\n", pos - 1) + 1;
    setBody(body.slice(0, lineStart) + prefix + body.slice(lineStart));
    requestAnimationFrame(() => {
      const t = inputRef.current;
      t?.focus();
      t?.setSelectionRange(pos + prefix.length, pos + prefix.length);
    });
  }

  async function addAnnotation() {
    if (!selection || !body.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await createAttemptAnnotation(courseId, projectId, attemptId, {
        file_path: filePath,
        start_offset: selection.start,
        end_offset: selection.end,
        body: body.trim(),
      });
      setBody("");
      setSelection(null);
      setAnchor(null);
      onAnnotationsChanged();
    } catch (e) {
      setError(errorDetail(e, "Failed to add annotation."));
    } finally {
      setBusy(false);
    }
  }

  async function saveEdit(annotation: Annotation) {
    setBusy(true);
    setError(null);
    try {
      await updateAttemptAnnotation(courseId, projectId, attemptId, annotation.id, {
        body: editBody,
        expected_revision: annotation.revision,
      });
      setEditingId(null);
      onAnnotationsChanged();
    } catch (e) {
      setError(errorDetail(e, "Failed to update annotation."));
    } finally {
      setBusy(false);
    }
  }

  async function removeAnnotation(annotation: Annotation) {
    setBusy(true);
    setError(null);
    try {
      await deleteAttemptAnnotation(
        courseId,
        projectId,
        attemptId,
        annotation.id,
        annotation.revision,
      );
      setRemovingIds((prev) => new Set(prev).add(annotation.id));
      window.setTimeout(() => {
        setRemovingIds((prev) => {
          const next = new Set(prev);
          next.delete(annotation.id);
          return next;
        });
        setRemovedIds((prev) => new Set(prev).add(annotation.id));
      }, 500);
      onAnnotationsChanged();
    } catch (e) {
      setError(errorDetail(e, "Failed to delete annotation."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3">
      <div ref={wrapRef} className="relative">
        <pre
          ref={preRef}
          onMouseUp={captureSelection}
          onClick={handleCodeClick}
          onMouseOver={handleCodeOver}
          onMouseOut={handleCodeOut}
          onScroll={handlePreScroll}
          className="source-viewer max-h-96 overflow-auto rounded border border-slate-200 bg-slate-50 p-3 text-xs leading-5"
        >
          {sourceContent}
        </pre>
        {selection && anchor ? (
          <div
            ref={boxRef}
            className="absolute z-20 w-[40rem] max-w-[calc(100vw-2rem)] rounded-lg border border-slate-200 bg-white p-3 shadow-xl"
            style={{
              left: anchor.left,
              top: anchor.top,
              transform: anchor.above ? "translateY(-100%)" : undefined,
            }}
            onKeyDown={(e) => {
              if (e.key === "Escape") cancelAnnotation();
            }}
          >
            <button
              type="button"
              onClick={cancelAnnotation}
              aria-label="Cancel annotation"
              className="absolute top-1.5 right-1.5 rounded px-1.5 py-0.5 text-sm leading-none text-slate-500 hover:bg-slate-100 hover:text-slate-700"
            >
              ×
            </button>
            <p className="mb-2 pr-6 text-xs text-sky-800">
              Annotating {describeCharRange(text, selection.start, selection.end)} of{" "}
              {filePath}
            </p>
            <div className="mb-1.5 flex flex-wrap gap-1">
              {MD_TOOLS.map((tool) => (
                <button
                  key={tool.title}
                  type="button"
                  title={tool.title}
                  onClick={() => runMdTool(tool)}
                  className="rounded border border-slate-200 px-1.5 py-0.5 font-mono text-[11px] text-slate-600 hover:bg-slate-100"
                >
                  {tool.label}
                </button>
              ))}
            </div>
            <div className="flex items-start gap-2">
              <textarea
                ref={inputRef}
                rows={3}
                value={body}
                onChange={(e) => setBody(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    void addAnnotation();
                  }
                }}
                placeholder="Annotation comment"
                className="w-full flex-1 resize-y rounded border border-slate-300 px-2 py-1 text-sm"
              />
              <button
                type="button"
                disabled={busy || !body.trim()}
                onClick={() => void addAnnotation()}
                className="shrink-0 rounded bg-sky-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-800 disabled:opacity-50"
              >
                Add annotation
              </button>
            </div>
            <p className="mt-1.5 text-[11px] text-slate-400">
              Press enter to add, or SHIFT+enter for a new line.
            </p>
          </div>
        ) : null}
        {tip ? (
          <div
            className="pointer-events-none absolute z-20 w-72 rounded-md border border-slate-200 bg-white p-2.5 text-xs shadow-lg"
            style={{
              left: tip.left,
              top: tip.top,
              transform: tip.below ? undefined : "translateY(-100%)",
            }}
          >
            {tip.items.map((a, i) => (
              <div key={a.id} className={i > 0 ? "mt-2 border-t border-slate-100 pt-2" : ""}>
                <p className="mb-0.5 text-[11px] font-medium text-slate-500">
                  {a.author_email ?? "Unknown author"}
                </p>
                <div className="text-slate-800">
                  <AnnotationMarkdown text={a.body} />
                </div>
              </div>
            ))}
          </div>
        ) : null}
      </div>
      <p className="text-xs text-slate-500">
        Select text in the file above to attach an annotation.
      </p>
      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}
      {(() => {
        // `deleted` records only remain visible while their delete
        // animation runs this session; on reload they never appear.
        const visible = annotations.filter(
          (a) => !removedIds.has(a.id) && (!a.deleted || removingIds.has(a.id)),
        );
        return visible.length > 0 ? (
        <div className="border-t border-slate-100 pt-3">
          <p className="mb-2 text-xs font-semibold text-slate-600">
            Annotations ({visible.length})
          </p>
          <ul ref={listRef} className="space-y-2">
            {visible
              .map((a) => {
              const isRemoving = removingIds.has(a.id);
              const isGone = a.deleted || isRemoving;
              const isActive = activeIds.has(a.id);
              const fileText = fileTexts[a.file_path];
              const location =
                fileText != null
                  ? describeCharRange(fileText, a.start_offset, a.end_offset)
                  : `chars ${a.start_offset}–${a.end_offset}`;
              return (
            <li
              key={a.id}
              data-annotation-id={a.id}
              className={`rounded border border-slate-200 bg-white p-3 text-sm ${
                editingId === a.id ? "" : "cursor-pointer hover:bg-slate-50"
              } ${isActive ? "ring-2 ring-sky-400 bg-sky-50" : ""}`}
              onClick={
                editingId === a.id
                  ? undefined
                  : () => onJumpAnnotation(a.file_path, a.start_offset)
              }
              style={{
                transition:
                  "opacity .45s ease, max-height .45s ease, padding .45s ease",
                maxHeight: isRemoving ? 0 : 1200,
                opacity: isRemoving ? 0 : 1,
                padding: isRemoving ? 0 : undefined,
                overflow: isRemoving ? "hidden" : undefined,
              }}
            >
              {isGone ? (
                <div className="text-slate-400 line-through">
                  <AnnotationMarkdown text={a.body} />
                </div>
              ) : editingId === a.id ? (
                <div className="flex gap-2">
                  <textarea
                    rows={2}
                    value={editBody}
                    onChange={(e) => setEditBody(e.target.value)}
                    className="w-full flex-1 resize-y rounded border border-slate-300 px-2 py-1 text-sm"
                  />
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void saveEdit(a)}
                    className="rounded bg-sky-700 px-3 py-1 text-xs font-medium text-white"
                  >
                    Save
                  </button>
                  <button
                    type="button"
                    onClick={() => setEditingId(null)}
                    className="rounded bg-slate-200 px-3 py-1 text-xs font-medium text-slate-700"
                  >
                    Cancel
                  </button>
                </div>
              ) : (
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <p className="font-mono text-xs text-slate-500">
                      {a.file_path} · {location}
                      {a.author_email ? ` · ${a.author_email}` : ""}
                    </p>
                    <div className="mt-0.5">
                      <AnnotationMarkdown text={a.body} />
                    </div>
                  </div>
                  <div
                    className="flex shrink-0 gap-1"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => {
                        setEditingId(a.id);
                        setEditBody(a.body);
                      }}
                      className="rounded bg-slate-200 px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-300"
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void removeAnnotation(a)}
                      className="rounded bg-red-100 px-2 py-1 text-xs font-medium text-red-700 hover:bg-red-200"
                    >
                      Delete
                    </button>
                  </div>
                </div>
              )}
            </li>
              );
            })}
          </ul>
        </div>
        ) : null;
      })()}
    </div>
  );
}

export function CodeProjectAttemptPage() {
  usePageTitle("Attempt inspection");
  const { courseId, projectId, attemptId } = useParams<{
    courseId: string;
    projectId: string;
    attemptId: string;
  }>();
  const pid = projectId ? Number(projectId) : NaN;
  const aid = attemptId ? Number(attemptId) : NaN;

  const [attempt, setAttempt] = useState<StaffAttempt | null>(null);
  const [results, setResults] = useState<StaffAttemptResults | null>(null);
  const [scores, setScores] = useState<StaffCriterionScore[] | null>(null);
  const [files, setFiles] = useState<SourceFilesDocument | null>(null);
  const [annotations, setAnnotations] = useState<Annotation[] | null>(null);
  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const [pendingJump, setPendingJump] = useState<{
    path: string;
    offset: number;
  } | null>(null);
  const [expandedRuns, setExpandedRuns] = useState<Set<number>>(new Set());
  const [courseName, setCourseName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [debugOpen, setDebugOpen] = useState(false);

  const load = useCallback(async () => {
    if (!courseId || !Number.isInteger(pid) || !Number.isInteger(aid)) return;
    try {
      const [att, res, scr, fil, ann, course] = await Promise.all([
        getProjectAttempt(courseId, pid, aid),
        getAttemptResults(courseId, pid, aid),
        listAttemptScores(courseId, pid, aid).catch(() => [] as StaffCriterionScore[]),
        getAttemptFiles(courseId, pid, aid).catch(() => ({ files: [] }) as SourceFilesDocument),
        listAttemptAnnotations(courseId, pid, aid).catch(() => [] as Annotation[]),
        getCourse(courseId).catch(() => null),
      ]);
      setAttempt(att);
      setResults(res);
      setScores(scr);
      setFiles(fil);
      setAnnotations(ann);
      if (course) setCourseName(course.name);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load attempt."));
    }
  }, [courseId, pid, aid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  // Refresh review selection context (which attempt is selected) for the header.
  const [selectedElsewhere, setSelectedElsewhere] = useState<number | null>(null);
  useEffect(() => {
    if (!courseId || !Number.isInteger(pid)) return;
    let cancelled = false;
    void getProjectReview(courseId, pid)
      .then((rev) => {
        if (cancelled) return;
        const student = rev.students.find((s) => s.selected_attempt_id === aid);
        setSelectedElsewhere(student ? student.enrollment_id : null);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [courseId, pid, aid, results]);

  function refreshAnnotations() {
    if (!courseId || !Number.isInteger(pid) || !Number.isInteger(aid)) return;
    void listAttemptAnnotations(courseId, pid, aid)
      .then(setAnnotations)
      .catch(() => undefined);
  }

  async function retryAttempt() {
    if (!courseId || !Number.isInteger(pid) || !Number.isInteger(aid)) return;
    setRetrying(true);
    setActionError(null);
    try {
      await retryProjectAttempt(courseId, pid, aid);
      await load();
    } catch (e) {
      setActionError(errorDetail(e, "Failed to retry attempt."));
    } finally {
      setRetrying(false);
    }
  }

  if (error && !attempt) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!attempt || !results || scores === null || files === null || annotations === null) {
    return <LoadingState label="Loading attempt…" />;
  }

  const currentFile = files.files.find((f) => f.path === selectedFile) ?? files.files[0];
  const fileTexts = Object.fromEntries(files.files.map((f) => [f.path, f.text]));

  function jumpToAnnotation(path: string, offset: number) {
    setSelectedFile(path);
    setPendingJump({ path, offset });
  }

  return (
    <div className="space-y-8">
      <div>
        <Link
          to={`/courses/${courseId}/code-projects/${pid}/submissions`}
          className="text-sm text-sky-700 hover:underline"
        >
          ← Submissions &amp; review
        </Link>
        <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h1 className="text-2xl font-bold">
              {attempt.student_name} — attempt {attempt.attempt_number}
            </h1>
            <p className="text-sm text-slate-600">
              {courseName ? `${courseName} · ` : ""}
              <span
                className={`rounded px-2 py-0.5 text-xs font-medium ${ATTEMPT_STATE_CLASS[attempt.state] ?? "bg-slate-200 text-slate-700"}`}
              >
                {attempt.state}
                {attempt.failure_kind ? ` (${attempt.failure_kind.replaceAll("_", " ")})` : ""}
              </span>
              {selectedElsewhere !== null ? " · selected for review" : ""}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setDebugOpen(true)}
              className="rounded bg-slate-700 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
            >
              Debug
            </button>
            {attempt.state === "failed" &&
            attempt.failure_kind !== null &&
            RETRYABLE_FAILURE_KINDS.has(attempt.failure_kind) ? (
              <button
                type="button"
                disabled={retrying}
                onClick={() => void retryAttempt()}
                className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
              >
                {retrying ? "Retrying…" : "Retry attempt"}
              </button>
            ) : null}
            <a
              href={staffAttemptSourceUrl(courseId!, pid, aid)}
              className="rounded bg-slate-700 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
              download
            >
              Download source archive
            </a>
          </div>
        </div>
        {actionError ? (
          <p
            role="alert"
            className="mt-2 rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800"
          >
            {actionError}
          </p>
        ) : null}
        {attempt.failure_detail ? (
          <p className="mt-2 rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
            {attempt.failure_detail}
          </p>
        ) : null}
      </div>

      <section
        aria-labelledby="results-heading"
        className="rounded-lg border border-slate-200 bg-white p-6"
      >
        <h2 id="results-heading" className="text-lg font-semibold">
          Automated results
        </h2>
        <p className="mt-1 text-sm text-slate-600">
          Automated {results.totals.automated_total} · manual{" "}
          {results.totals.manual_total}
          {results.totals.complete ? "" : " · incomplete"}
        </p>
        {results.tests.length === 0 ? (
          <p className="mt-3 text-sm text-slate-500">No test runs recorded.</p>
        ) : (
          <ul className="mt-3 space-y-2">
            {results.tests.map((run) => {
              const expanded = expandedRuns.has(run.id);
              const details = runDetails(run);
              return (
                <li key={run.id} className="rounded border border-slate-200">
                  <button
                    type="button"
                    onClick={() =>
                      setExpandedRuns((prev) => {
                        const next = new Set(prev);
                        if (next.has(run.id)) next.delete(run.id);
                        else next.add(run.id);
                        return next;
                      })
                    }
                    className="flex w-full flex-wrap items-center justify-between gap-2 px-3 py-2 text-left text-sm"
                    aria-expanded={expanded}
                  >
                    <span className="font-medium">{run.name}</span>
                    <span className="text-xs text-slate-600">
                      <span
                        className={`mr-2 rounded px-1.5 py-0.5 font-medium ${
                          run.status === "passed"
                            ? "bg-emerald-100 text-emerald-800"
                            : run.status === "failed"
                              ? "bg-red-100 text-red-800"
                              : "bg-amber-100 text-amber-800"
                        }`}
                      >
                        {run.status}
                      </span>
                      score {run.score}
                      {run.points !== null ? ` / ${run.points}` : ""}
                      {details.exit_code !== null && details.exit_code !== undefined
                        ? ` · exit ${details.exit_code}`
                        : ""}
                    </span>
                  </button>
                  {expanded ? (
                    <div className="border-t border-slate-100 px-3 py-2 text-xs">
                      {details.stdout ? (
                        <div>
                          <p className="font-semibold text-slate-600">
                            stdout{details.truncated ? " (truncated)" : ""}
                          </p>
                          <pre className="mt-1 max-h-40 overflow-auto rounded bg-slate-50 p-2 whitespace-pre-wrap">
                            {details.stdout}
                          </pre>
                        </div>
                      ) : null}
                      {details.stderr ? (
                        <div className="mt-2">
                          <p className="font-semibold text-slate-600">stderr</p>
                          <pre className="mt-1 max-h-40 overflow-auto rounded bg-slate-50 p-2 whitespace-pre-wrap">
                            {details.stderr}
                          </pre>
                        </div>
                      ) : null}
                      {details.cases && details.cases.length > 0 ? (
                        <div className="mt-2">
                          <p className="font-semibold text-slate-600">cases</p>
                          <ul className="mt-1 list-disc pl-5">
                            {details.cases.map((c, j) => (
                              <li key={j}>
                                {typeof c === "string" ? c : JSON.stringify(c)}
                              </li>
                            ))}
                          </ul>
                        </div>
                      ) : null}
                      {!details.stdout && !details.stderr &&
                      !(details.cases && details.cases.length > 0) ? (
                        <pre className="max-h-40 overflow-auto rounded bg-slate-50 p-2 whitespace-pre-wrap">
                          {JSON.stringify(run.details, null, 2)}
                        </pre>
                      ) : null}
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section
        aria-labelledby="manual-heading"
        className="rounded-lg border border-slate-200 bg-white p-6"
      >
        <h2 id="manual-heading" className="text-lg font-semibold">
          Manual criteria
        </h2>
        {scores.length === 0 ? (
          <p className="mt-3 text-sm text-slate-500">
            No manual criteria configured for this project version.
          </p>
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 bg-slate-50 text-slate-600">
                <tr>
                  <th className="px-3 py-2">Criterion</th>
                  <th className="px-3 py-2">Score</th>
                  <th className="px-3 py-2">Comment</th>
                  <th className="px-3 py-2" />
                </tr>
              </thead>
              <tbody>
                {scores.map((criterion) => (
                  <ManualScoreRow
                    // Remount when the persisted score revision changes so
                    // fields reflect the latest saved values.
                    key={`${criterion.stable_key}:${criterion.score_revision}`}
                    courseId={courseId!}
                    projectId={pid}
                    attemptId={aid}
                    criterion={criterion}
                    onSaved={() => void load()}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section
        aria-labelledby="source-heading"
        className="rounded-lg border border-slate-200 bg-white p-6"
      >
        <h2 id="source-heading" className="text-lg font-semibold">
          Source &amp; annotations
        </h2>
        {files.files.length === 0 ? (
          <p className="mt-3 text-sm text-slate-500">
            No source files available for this attempt.
          </p>
        ) : (
          <div className="mt-3 grid gap-4 md:grid-cols-[16rem_1fr]">
            <ul className="max-h-96 space-y-1 overflow-auto rounded border border-slate-200 p-2">
              {files.files.map((f) => (
                <li key={f.path}>
                  <button
                    type="button"
                    onClick={() => setSelectedFile(f.path)}
                    className={`w-full rounded px-2 py-1 text-left font-mono text-xs hover:bg-slate-100 ${
                      currentFile?.path === f.path ? "bg-sky-100 text-sky-900" : "text-slate-700"
                    }`}
                  >
                    {f.path}
                    {f.text === null ? " (binary)" : ""}
                  </button>
                </li>
              ))}
            </ul>
            <div>
              {currentFile ? (
                currentFile.text === null ? (
                  <p className="text-sm text-slate-500">
                    {currentFile.path} is binary ({currentFile.size} bytes) and cannot be
                    displayed.
                  </p>
                ) : (
                  <SourceFileView
                    courseId={courseId!}
                    projectId={pid}
                    attemptId={aid}
                    filePath={currentFile.path}
                    text={currentFile.text}
                    annotations={annotations}
                    fileTexts={fileTexts}
                    onAnnotationsChanged={refreshAnnotations}
                    onJumpAnnotation={jumpToAnnotation}
                    jumpOffset={
                      pendingJump?.path === currentFile.path ? pendingJump.offset : null
                    }
                    onJumpComplete={() => setPendingJump(null)}
                  />
                )
              ) : (
                <EmptyState title="Select a file" />
              )}
            </div>
          </div>
        )}
        {attempt.requirements_text ? (
          <details className="mt-4 text-sm">
            <summary className="cursor-pointer text-sky-700">Requirements text</summary>
            <pre className="mt-2 max-h-48 overflow-auto rounded bg-slate-50 p-3 text-xs">
              {attempt.requirements_text}
            </pre>
          </details>
        ) : null}
      </section>

      {debugOpen ? (
        <AttemptDebugDialog
          courseId={courseId!}
          projectId={pid}
          attemptId={aid}
          onClose={() => setDebugOpen(false)}
        />
      ) : null}
    </div>
  );
}
