import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
} from "react";
import { useParams, useSearchParams } from "react-router";

import {
  ApiError,
  createAttemptAnnotation,
  deleteAttemptAnnotation,
  getAttemptFiles,
  getAttemptResults,
  getCodeProject,
  getCourse,
  getProjectAttempt,
  getProjectRegradeRequest,
  getProjectReview,
  listAttemptAnnotations,
  listAttemptScores,
  retryProjectAttempt,
  staffAttemptSourceUrl,
  updateAttemptAnnotation,
  upsertManualScore,
  type Annotation,
  type SourceFilesDocument,
  type ProjectRegradeRequestDetail,
  type StaffAttempt,
  type StaffAttemptResults,
  type StaffCriterionScore,
} from "../api/client";
import {
  MarkdownEditor,
  type EditorAnchor,
} from "../components/MarkdownEditor";
import { AnnotationMarkdown } from "../components/AnnotationMarkdown";
import {
  AnnotationHoverTip,
  useMarkHoverTip,
} from "../components/AnnotationHoverTip";
import { AttemptDebugDialog } from "../components/AttemptDebugDialog";
import { FileTree } from "../components/FileTree";
import { ProjectRegradeResolveControls } from "../components/ProjectRegradeResolve";
import { RegradeRequestContext } from "../components/RegradeRequestContext";
import { AttemptStateBadge } from "../components/StatusBadge";
import { StatusText } from "../components/StatusText";
import { HelpLink } from "../components/HelpLink";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import {
  highlightFile,
  type HighlightSegment,
} from "../lib/codeHighlight";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { formatPoints } from "../lib/points";
import { isInsideScrollRegion, ScrollablePre, ScrollRegion, useScrollableFocus } from "../components/ScrollRegion";
import { useCharacterShortcutsEnabled } from "../lib/shortcutPreferences";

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
  timeZone = null,
  disputed = false,
  onSaved,
}: {
  courseId: string;
  projectId: number;
  attemptId: number;
  criterion: StaffCriterionScore;
  timeZone?: string | null;
  disputed?: boolean;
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
    <tr className="border-t border-slate-100 align-top max-sm:block max-sm:space-y-2 max-sm:px-2 max-sm:py-3">
      <th scope="row" className="px-3 py-2 text-left font-normal max-sm:block max-sm:p-0">
        <div className="font-medium">{criterion.name}</div>
        <div className="text-xs text-slate-600">
          max {formatPoints(criterion.max_points)}
          {criterion.graded_by_name ?? criterion.graded_by_email
            ? ` · graded by ${criterion.graded_by_name ?? criterion.graded_by_email}`
            : ""}
          {criterion.graded_at
            ? ` · ${formatDateTimeInTimeZone(criterion.graded_at, timeZone)}`
            : ""}
          {criterion.needs_regrade ? (
            <span className="ml-2 rounded bg-amber-100 px-1.5 py-0.5 text-amber-800">
              regrade pending
            </span>
          ) : null}
          {disputed ? (
            <span className="ml-2 rounded bg-sky-100 px-1.5 py-0.5 text-sky-800">
              regrade request
            </span>
          ) : null}
        </div>
        {error ? (
          <InlineError size="xs" className="mt-1">{error}</InlineError>
        ) : null}
        {saved ? (
          <StatusText className="mt-1 text-xs text-emerald-700">Saved.</StatusText>
        ) : null}
      </th>
      <td className="px-3 py-2 max-sm:block max-sm:p-0">
        <label
          htmlFor={`score-${criterion.stable_key}`}
          className="mb-1 block text-xs font-semibold text-slate-600 sm:hidden"
        >
          Manual score
        </label>
        <input
          id={`score-${criterion.stable_key}`}
          type="text"
          inputMode="decimal"
          value={score}
          onChange={(e) => setScore(e.target.value)}
          placeholder="score"
          aria-label={`Manual score for ${criterion.name}`}
          className="w-20 rounded border border-slate-300 px-2 py-1 text-sm sm:w-24"
        />
      </td>
      <td className="px-3 py-2 max-sm:block max-sm:p-0">
        <label
          htmlFor={`comment-${criterion.stable_key}`}
          className="mb-1 block text-xs font-semibold text-slate-600 sm:hidden"
        >
          Manual comment
        </label>
        <input
          id={`comment-${criterion.stable_key}`}
          type="text"
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          placeholder="comment"
          aria-label={`Manual comment for ${criterion.name}`}
          className="w-full min-w-0 rounded border border-slate-300 px-2 py-1 text-sm"
        />
      </td>
      <td className="px-3 py-2 max-sm:block max-sm:p-0">
        <Button
          variant="primary"
          size="sm"
          type="button"
          disabled={busy}
          onClick={() => void save()}
        >
          Save
        </Button>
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

function sourceContextExcerpt(
  text: string,
  start: number,
  end: number,
  maxLength = 180,
): string {
  const raw = text.slice(start, end);
  const normalized = raw.replace(/\s+/g, " ").trim();
  const excerpt =
    normalized ||
    `${raw.length} whitespace character${raw.length === 1 ? "" : "s"}`;
  if (excerpt.length <= maxLength) return excerpt;
  return `${excerpt.slice(0, maxLength - 1).trimEnd()}…`;
}

type RangeField = "startLine" | "startCol" | "endLine" | "endCol";

const RANGE_FIELDS: readonly RangeField[] = [
  "startLine",
  "startCol",
  "endLine",
  "endCol",
];

const EMPTY_RANGE_FIELDS: Record<RangeField, string> = {
  startLine: "",
  startCol: "",
  endLine: "",
  endCol: "",
};

function positiveIntegerInput(value: string): number | null {
  if (!/^\d+$/.test(value)) return null;
  const parsed = Number(value);
  return Number.isSafeInteger(parsed) && parsed >= 1 ? parsed : null;
}

function rangeFromLineColumns(
  text: string,
  startLineInput: string,
  startColInput: string,
  endLineInput: string,
  endColInput: string,
):
  | { start: number; end: number }
  | { error: string; invalidFields: readonly RangeField[] } {
  const inputs = [startLineInput, startColInput, endLineInput, endColInput];
  const parsed = inputs.map(positiveIntegerInput);
  const unparsedFields = RANGE_FIELDS.filter((_, index) => parsed[index] === null);
  if (unparsedFields.length > 0) {
    return {
      error: "Enter whole line and character numbers of 1 or greater.",
      invalidFields: unparsedFields,
    };
  }
  const [startLine, startCol, endLine, endCol] = parsed as number[];
  const lines = text.split("\n");
  if (lines.length === 1 && lines[0].length === 0) {
    return { error: "This file has no text to annotate.", invalidFields: [] };
  }
  for (const [label, line, field] of [
    ["Start", startLine, "startLine"],
    ["End", endLine, "endLine"],
  ] as const) {
    if (line > lines.length) {
      return {
        error: `${label} line ${line} is beyond the end of the file (${lines.length} lines).`,
        invalidFields: [field],
      };
    }
  }
  for (const [label, line, col, field] of [
    ["Start", startLine, startCol, "startCol"],
    ["End", endLine, endCol, "endCol"],
  ] as const) {
    const length = lines[line - 1].length;
    if (length === 0) {
      return {
        error: `${label} line ${line} has no characters to annotate.`,
        invalidFields: [field],
      };
    }
    if (col > length) {
      return {
        error: `${label} character ${col} is outside line ${line} (${length} characters).`,
        invalidFields: [field],
      };
    }
  }

  const starts: number[] = [];
  let acc = 0;
  for (const line of lines) {
    starts.push(acc);
    acc += line.length + 1;
  }
  const start = starts[startLine - 1] + startCol - 1;
  const end = starts[endLine - 1] + endCol;
  if (end <= start) {
    return {
      error: "The end position must be at or after the start position.",
      invalidFields: ["endLine", "endCol"],
    };
  }
  return { start, end };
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

/** See the matching AnnotatedSourceView helper: newline-only range prefixes
 * do not render mark fragments, so the first visible fragment may begin
 * after the raw merged-range start. */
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

// jsdom lacks Range.getBoundingClientRect; fall back to a zero rect.
function rangeRect(range: Range): DOMRect {
  const rect =
    typeof range.getBoundingClientRect === "function"
      ? range.getBoundingClientRect()
      : typeof range.getClientRects === "function"
        ? range.getClientRects()[0]
        : undefined;
  return (
    rect ??
    ({
      x: 0,
      y: 0,
      left: 0,
      top: 0,
      right: 0,
      bottom: 0,
      width: 0,
      height: 0,
      toJSON: () => ({}),
    } as DOMRect)
  );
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
  onAnnotationsChanged: () => Promise<void>;
  onJumpAnnotation: (filePath: string, offset: number) => void;
  /** Pending scroll target (file char offset) set by the parent. */
  jumpOffset: number | null;
  onJumpComplete: () => void;
}) {
  const preRef = useRef<HTMLPreElement>(null);
  // A11Y-20: dynamic overflow-dependent keyboard focus for the source
  // viewer, composing the existing preRef used for annotation geometry.
  const { ref: preScrollRef, scrollable: preScrollable } =
    useScrollableFocus<HTMLPreElement>([preRef]);
  const boxRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const annotationsHeadingRef = useRef<HTMLHeadingElement>(null);
  const rangeFieldRefs = useRef<Partial<Record<RangeField, HTMLInputElement | null>>>({});
  const editorInvokerRef = useRef<HTMLElement | null>(null);
  const tipId = useId();
  const sourceHelpId = useId();
  const rangeHintId = useId();
  const rangeErrorId = useId();
  const [activeIds, setActiveIds] = useState<ReadonlySet<number>>(new Set());
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [selection, setSelection] = useState<{
    filePath: string;
    start: number;
    end: number;
  } | null>(null);
  const [anchor, setAnchor] = useState<EditorAnchor | null>(null);
  const [body, setBody] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [actionStatus, setActionStatus] = useState("");
  const [editing, setEditing] = useState<Annotation | null>(null);
  const [busy, setBusy] = useState(false);
  const [rangeFieldDraft, setRangeFieldDraft] = useState<{
    filePath: string;
    values: Record<RangeField, string>;
  }>({ filePath, values: EMPTY_RANGE_FIELDS });
  // Like the floating editor, exact-range input is bound to its originating
  // file. A mismatched render immediately sees empty values rather than
  // offering stale line numbers for submission against the newly shown file.
  const rangeFields =
    rangeFieldDraft.filePath === filePath
      ? rangeFieldDraft.values
      : EMPTY_RANGE_FIELDS;
  const [rangeError, setRangeError] = useState<string | null>(null);
  const [rangeInvalidFields, setRangeInvalidFields] = useState<ReadonlySet<RangeField>>(
    new Set(),
  );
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

  const fileAnnotations = useMemo(
    () => annotations.filter((a) => a.file_path === filePath && !a.deleted),
    [annotations, filePath],
  );
  const highlightRanges = useMemo(
    () =>
      mergeIntervals(
        fileAnnotations.map(
          (a) => [a.start_offset, a.end_offset] as [number, number],
        ),
      ),
    [fileAnnotations],
  );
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
  } = useMarkHoverTip(preRef, wrapRef, fileAnnotations);

  // The list-selected annotation (ignored once deleted), and its range on
  // this file if any. Its mark segments render in the selection color.
  const selectedAnnotation = useMemo(
    () => annotations.find((a) => a.id === selectedId && !a.deleted) ?? null,
    [annotations, selectedId],
  );
  const selectedRange = useMemo(
    () =>
      selectedAnnotation && selectedAnnotation.file_path === filePath
        ? ([selectedAnnotation.start_offset, selectedAnnotation.end_offset] as [
            number,
            number,
          ])
        : null,
    [selectedAnnotation, filePath],
  );
  // A draft belongs to the file where it was created. File-tree keyboard
  // activation does not emit the outside-mousedown cancellation path, so
  // never let offsets captured in one file become submittable in another.
  const activeSelection = selection?.filePath === filePath ? selection : null;
  const draftRange = useMemo(
    () =>
      activeSelection
        ? ([activeSelection.start, activeSelection.end] as [number, number])
        : null,
    [activeSelection],
  );

  // `deleted` records only remain visible while their delete animation
  // runs this session; on reload they never appear.
  const visibleAnnotations = useMemo(
    () =>
      annotations.filter(
        (a) => !removedIds.has(a.id) && (!a.deleted || removingIds.has(a.id)),
      ),
    [annotations, removedIds, removingIds],
  );
  // Keyboard navigation skips items mid-delete-animation too.
  const navAnnotations = useMemo(
    () =>
      visibleAnnotations.filter((a) => !a.deleted && !removingIds.has(a.id)),
    [visibleAnnotations, removingIds],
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
      for (const range of [selectedRange, draftRange]) {
        if (!range) continue;
        const cs = Math.max(range[0], start);
        const ce = Math.min(range[1], end);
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
          selectedRange[0] <= mid &&
          mid < selectedRange[1];
        const inDraft =
          draftRange !== null &&
          draftRange[0] <= mid &&
          mid < draftRange[1];
        const marked =
          inDraft ||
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
          ([rangeStart, rangeEnd]) => rangeStart <= mid && mid < rangeEnd,
        );
        const isRangeStart =
          !inDraft &&
          containingRange !== undefined &&
          isFirstVisibleRangeFragment(text, containingRange[0], start + ls);
        nodes.push(
          marked ? (
            <mark
              key={key++}
              className={
                inDraft
                  ? "draft-selection"
                  : inSelected
                    ? "cursor-pointer selected-annotation bg-violet-300"
                    : "cursor-pointer bg-amber-200"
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
  }, [text, highlightRanges, selectedRange, draftRange, segments, tipId]);

  // Wrapper-relative position for the floating annotation box, anchored
  // just below the start of the selection (above when near the bottom).
  const computeAnchor = useCallback((rect: DOMRect) => {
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
  }, []);

  const focusAfterRender = useCallback(
    (
      target: () => HTMLElement | null,
      fallback?: () => HTMLElement | null,
    ) => {
      let attempts = 0;
      const tryFocus = () => {
        attempts += 1;
        const element = target();
        if (element) {
          element.focus();
          return;
        }
        if (attempts < 6) {
          window.requestAnimationFrame(tryFocus);
        } else {
          fallback?.()?.focus();
        }
      };
      window.requestAnimationFrame(tryFocus);
    },
    [],
  );

  function rememberEditorInvoker() {
    const active = document.activeElement;
    editorInvokerRef.current =
      active instanceof HTMLElement && active !== document.body ? active : null;
  }

  const focusEditorInvoker = useCallback(() => {
    const invoker = editorInvokerRef.current;
    focusAfterRender(() =>
      invoker?.isConnected ? invoker : preRef.current,
    );
  }, [focusAfterRender]);

  const focusAnnotationAction = useCallback(
    (id: number, action: "jump" | "edit") => {
      const invoker = editorInvokerRef.current;
      focusAfterRender(
        () =>
          document.querySelector<HTMLElement>(`[data-annotation-${action}="${id}"]`),
        () => (invoker?.isConnected ? invoker : preRef.current),
      );
    },
    [focusAfterRender],
  );

  const focusAnnotationsHeading = useCallback(() => {
    focusAfterRender(() => annotationsHeadingRef.current);
  }, [focusAfterRender]);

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
    const caret = range.cloneRange();
    caret.collapse(true);
    const nextAnchor = computeAnchor(rangeRect(caret));
    sel.removeAllRanges();
    rememberEditorInvoker();
    setEditing(null);
    setBody("");
    setSelection({
      filePath,
      start: Math.min(start, end),
      end: Math.max(start, end),
    });
    setAnchor(nextAnchor);
  }

  const anchorEditorAtOffset = useCallback((offset: number) => {
    const pre = preRef.current;
    if (!pre) return;
    const point = domPointForOffset(pre, offset);
    if (!point) return;
    const range = document.createRange();
    range.setStart(point.node, point.offset);
    range.collapse(true);
    setAnchor(computeAnchor(rangeRect(range)));
  }, [computeAnchor]);

  // Keep the floating box glued to its anchor while the code scrolls.
  function handlePreScroll() {
    handleTipScroll();
    const offset = activeSelection
      ? activeSelection.start
      : editing && editing.file_path === filePath
        ? editing.start_offset
        : null;
    if (offset !== null) anchorEditorAtOffset(offset);
  }

  // Anchor the edit popover at the annotation's location once its file
  // is the one on screen (cross-file edits jump first via startEdit).
  useEffect(() => {
    if (!editing || editing.file_path !== filePath) return;
    const raf = requestAnimationFrame(() => {
      anchorEditorAtOffset(editing.start_offset);
    });
    return () => cancelAnimationFrame(raf);
  }, [editing, filePath, text, segments, anchorEditorAtOffset]);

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

  // Scroll the first emphasized annotation card into view.
  useEffect(() => {
    const id = activeIds.values().next().value;
    if (id == null || !listRef.current) return;
    listRef.current
      .querySelector(`[data-annotation-id="${id}"]`)
      ?.scrollIntoView?.({ block: "nearest" });
  }, [activeIds]);

  // Scroll to a pending annotation-jump target, then release it.
  useEffect(() => {
    if (jumpOffset === null || !preRef.current) return;
    const line = offsetToLineCol(text, jumpOffset).line;
    preRef.current
      .querySelector(`[data-line="${line}"]`)
      ?.scrollIntoView?.({ block: "center" });
    onJumpComplete();
  }, [jumpOffset, text, onJumpComplete]);

  function updateRangeField(field: RangeField, value: string) {
    setRangeFieldDraft({
      filePath,
      values: { ...rangeFields, [field]: value },
    });
    setRangeError(null);
    setRangeInvalidFields(new Set());
  }

  function beginRangeAnnotation(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const result = rangeFromLineColumns(
      text,
      rangeFields.startLine,
      rangeFields.startCol,
      rangeFields.endLine,
      rangeFields.endCol,
    );
    if ("error" in result) {
      setRangeError(result.error);
      setRangeInvalidFields(new Set(result.invalidFields));
      const firstInvalid = result.invalidFields[0];
      if (firstInvalid) {
        focusAfterRender(() => rangeFieldRefs.current[firstInvalid] ?? null);
      }
      return;
    }
    setRangeError(null);
    setRangeInvalidFields(new Set());
    setError(null);
    setActionStatus("");
    rememberEditorInvoker();
    setEditing(null);
    setBody("");
    setSelection({ filePath, start: result.start, end: result.end });
    setAnchor(null);
    const line = offsetToLineCol(text, result.start).line;
    preRef.current
      ?.querySelector(`[data-line="${line}"]`)
      ?.scrollIntoView?.({ block: "center" });
    window.requestAnimationFrame(() => anchorEditorAtOffset(result.start));
  }

  const cancelAnnotation = useCallback(
    (restoreFocus = true) => {
      setSelection(null);
      setAnchor(null);
      setBody("");
      if (restoreFocus) focusEditorInvoker();
    },
    [focusEditorInvoker],
  );

  const cancelEdit = useCallback(
    (restoreFocus = true) => {
      setEditing(null);
      setBody("");
      setAnchor(null);
      if (restoreFocus) focusEditorInvoker();
    },
    [focusEditorInvoker],
  );

  // Cancel file-bound editor state when the displayed file changes. Pointer
  // dismissal already cancels before a file-tree click, but keyboard file
  // activation emits click without mousedown; this effect is the reliable
  // cancellation path. Focus deliberately remains on the file-tree control
  // (or other invoking control), while the status region explains the loss
  // of transient state. Cross-file edit jumps are allowed because the edit
  // target matches the newly displayed file.
  const previousFilePathRef = useRef(filePath);
  useEffect(() => {
    if (previousFilePathRef.current === filePath) return;
    previousFilePathRef.current = filePath;
    const hadOpenDraft = selection !== null;
    const hadRangeInput =
      Object.values(rangeFieldDraft.values).some((value) => value !== "") ||
      rangeError !== null ||
      rangeInvalidFields.size > 0;
    const editIsElsewhere = editing !== null && editing.file_path !== filePath;
    if (!hadOpenDraft && !hadRangeInput && !editIsElsewhere) return;

    // Deferred a microtask so the state update does not run synchronously
    // in the effect body (react-hooks/set-state-in-effect). Rendering already
    // hides mismatched drafts immediately, so submission cannot race this.
    void Promise.resolve().then(() => {
      setSelection(null);
      if (editIsElsewhere) setEditing(null);
      setAnchor(null);
      setBody("");
      editorInvokerRef.current = null;
      if (hadRangeInput) {
        setRangeFieldDraft({ filePath, values: EMPTY_RANGE_FIELDS });
        setRangeError(null);
        setRangeInvalidFields(new Set());
      }
      setActionStatus(
        editIsElsewhere
          ? "Annotation edit canceled because the file changed."
          : hadOpenDraft
            ? "Annotation draft canceled because the file changed."
            : "Exact-range input cleared because the file changed.",
      );
    });
  }, [filePath, selection, editing, rangeFieldDraft, rangeError, rangeInvalidFields]);

  // WCAG 2.1.4 turn-off preference for the bare j/k character keys.
  const characterShortcutsEnabled = useCharacterShortcutsEnabled();

  // Deselect the list-selected annotation on outside mousedown or Escape;
  // j/k and arrow keys move the selection through the annotation list.
  useEffect(() => {
    if (selectedId === null) return;
    function onDown(e: globalThis.MouseEvent) {
      if (!(e.target as Element).closest?.("[data-annotation-id]")) {
        setSelectedId(null);
      }
    }
    function onKey(e: KeyboardEvent) {
      // Keys inside a modal dialog belong to the dialog — never move the
      // annotation selection or deselect behind it.
      if ((e.target as HTMLElement).closest?.('[role="dialog"]')) {
        return;
      }
      // Never hijack browser/system shortcuts (Ctrl+J downloads etc.).
      if (e.ctrlKey || e.metaKey || e.altKey) {
        return;
      }
      if (e.key === "Escape") {
        setSelectedId(null);
        return;
      }
      // Don't hijack typing/caret movement inside form fields.
      if (
        (e.target as HTMLElement).closest?.(
          "input, textarea, select, [contenteditable=true]",
        )
      ) {
        return;
      }
      // A11Y-20: arrow keys inside a keyboard-focused scroll region must
      // scroll the region — never move the annotation selection (the
      // preventDefault here would defeat the region's keyboard scrolling).
      if (isInsideScrollRegion(e.target)) {
        return;
      }
      // WCAG 2.1.4: j/k are bare printable characters governed by the
      // user's keyboard-shortcut preference; the arrow-key equivalents
      // are non-printable and always active.
      const characterKeys = characterShortcutsEnabled;
      const dir =
        (characterKeys && e.key === "j") || e.key === "ArrowDown"
          ? 1
          : (characterKeys && e.key === "k") || e.key === "ArrowUp"
            ? -1
            : 0;
      if (dir === 0 || navAnnotations.length === 0) return;
      e.preventDefault();
      const idx = navAnnotations.findIndex((a) => a.id === selectedId);
      const next =
        navAnnotations[Math.min(Math.max(idx + dir, 0), navAnnotations.length - 1)];
      if (!next || next.id === selectedId) return;
      setSelectedId(next.id);
      onJumpAnnotation(next.file_path, next.start_offset);
      document
        .querySelector(`[data-annotation-id="${next.id}"]`)
        ?.scrollIntoView?.({ block: "nearest" });
    }
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [selectedId, navAnnotations, onJumpAnnotation, characterShortcutsEnabled]);

  // Dismiss the floating box on any mousedown outside it.
  useEffect(() => {
    if (!selection && !editing) return;
    function onDown(e: globalThis.MouseEvent) {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) {
        if (selection) cancelAnnotation(false);
        else cancelEdit(false);
      }
    }
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [selection, editing, cancelAnnotation, cancelEdit]);

  async function addAnnotation() {
    const draft = activeSelection;
    if (!draft || !body.trim()) return;
    setBusy(true);
    setError(null);
    setActionStatus("");
    try {
      const created = await createAttemptAnnotation(courseId, projectId, attemptId, {
        file_path: draft.filePath,
        start_offset: draft.start,
        end_offset: draft.end,
        body: body.trim(),
      });
      setBody("");
      setSelection(null);
      setAnchor(null);
      await onAnnotationsChanged();
      setActionStatus("Annotation added.");
      focusAnnotationAction(created.id, "jump");
    } catch (e) {
      setError(errorDetail(e, "Failed to add annotation."));
    } finally {
      setBusy(false);
    }
  }

  async function saveEdit(annotation: Annotation) {
    setBusy(true);
    setError(null);
    setActionStatus("");
    try {
      await updateAttemptAnnotation(courseId, projectId, attemptId, annotation.id, {
        body,
        expected_revision: annotation.revision,
      });
      setEditing(null);
      setBody("");
      setAnchor(null);
      await onAnnotationsChanged();
      setActionStatus("Annotation updated.");
      focusAnnotationAction(annotation.id, "edit");
    } catch (e) {
      setError(errorDetail(e, "Failed to update annotation."));
    } finally {
      setBusy(false);
    }
  }

  function startEdit(annotation: Annotation) {
    rememberEditorInvoker();
    setSelection(null);
    setEditing(annotation);
    setBody(annotation.body);
    setAnchor(null);
    setActionStatus("");
    onJumpAnnotation(annotation.file_path, annotation.start_offset);
  }

  async function removeAnnotation(annotation: Annotation) {
    setBusy(true);
    setError(null);
    setActionStatus("");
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
      void onAnnotationsChanged();
      setActionStatus("Annotation deleted.");
      focusAnnotationsHeading();
    } catch (e) {
      setError(errorDetail(e, "Failed to delete annotation."));
    } finally {
      setBusy(false);
    }
  }

  const editLocation = editing
    ? (() => {
        const t = fileTexts[editing.file_path];
        return t != null
          ? describeCharRange(t, editing.start_offset, editing.end_offset)
          : `chars ${editing.start_offset}–${editing.end_offset}`;
      })()
    : null;
  const editingText = editing ? fileTexts[editing.file_path] : null;
  const editorSourceContext = activeSelection
    ? sourceContextExcerpt(text, activeSelection.start, activeSelection.end)
    : editing && editingText != null
      ? sourceContextExcerpt(editingText, editing.start_offset, editing.end_offset)
      : undefined;
  return (
    <div className="space-y-3">
      <div ref={wrapRef} className="relative">
        <pre
          ref={preScrollRef}
          onMouseDown={onPreMouseDown}
          onMouseMove={onPreMouseMove}
          onMouseUp={captureSelection}
          onClick={handleCodeClick}
          onMouseOver={onMouseOver}
          onMouseOut={onMouseOut}
          onFocus={onFocusIn}
          onBlur={onFocusOut}
          onKeyDown={(e) => {
            if (e.key === "Escape" && tip) {
              e.stopPropagation();
              dismissTip();
            }
          }}
          onScroll={handlePreScroll}
          tabIndex={preScrollable ? 0 : undefined}
          role="region"
          aria-label={`Source code: ${filePath}`}
          aria-describedby={sourceHelpId}
          data-scroll-region=""
          className="source-viewer max-h-96 overflow-auto rounded border border-slate-200 bg-slate-50 p-3 text-xs leading-5"
        >
          {sourceContent}
        </pre>
        {anchor && (activeSelection || (editing && editing.file_path === filePath)) ? (
          <MarkdownEditor
            boxRef={boxRef}
            anchor={anchor}
            title={
              activeSelection ? (
                <>
                  Annotating{" "}
                  {describeCharRange(text, activeSelection.start, activeSelection.end)} of{" "}
                  {activeSelection.filePath}
                </>
              ) : (
                <>Editing annotation · {editLocation}</>
              )
            }
            sourceContext={editorSourceContext}
            value={body}
            onChange={setBody}
            busy={busy}
            submitLabel={activeSelection ? "Add annotation" : "Save"}
            onSubmit={() => {
              if (activeSelection) void addAnnotation();
              else if (editing) void saveEdit(editing);
            }}
            onCancel={activeSelection ? cancelAnnotation : cancelEdit}
          />
        ) : null}
        <AnnotationHoverTip
          tip={tip}
          authorOf={(a) => a.author_name ?? a.author_email}
          id={tipId}
          tooltipElementRef={tooltipElementRef}
          {...tipHandlers}
        />
      </div>
      <p id={sourceHelpId} className="text-xs text-slate-600">
        Select text in the file above to attach an annotation, or use the exact-range
        form. The source view is keyboard-focusable and can be scrolled with the
        keyboard; annotated ranges expose their details on focus as well as hover.
      </p>
      <details className="rounded border border-slate-200 bg-white px-3 py-2 text-sm">
        <summary className="cursor-pointer py-1 font-medium text-slate-700">
          Add annotation by exact range
        </summary>
        <form className="mt-3 space-y-3" onSubmit={beginRangeAnnotation} noValidate>
          <p id={rangeHintId} className="text-xs text-slate-600">
            This range applies to {filePath}. Line and character numbers are 1-based;
            the end character is included in the annotation. Changing files clears
            unfinished input and cancels an open annotation draft or edit.
          </p>
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
            {(
              [
                ["startLine", "Start line", rangeFields.startLine],
                ["startCol", "Start character", rangeFields.startCol],
                ["endLine", "End line", rangeFields.endLine],
                ["endCol", "End character", rangeFields.endCol],
              ] as const
            ).map(([field, label, value]) => {
              const invalid = rangeInvalidFields.has(field);
              return (
                <label key={field} className="text-xs font-medium text-slate-700">
                  {label}
                  <input
                    ref={(input) => {
                      rangeFieldRefs.current[field] = input;
                    }}
                    type="number"
                    min={1}
                    inputMode="numeric"
                    value={value}
                    onChange={(e) => updateRangeField(field, e.target.value)}
                    aria-invalid={invalid ? true : undefined}
                    aria-describedby={[
                      rangeHintId,
                      invalid && rangeError ? rangeErrorId : null,
                    ]
                      .filter(Boolean)
                      .join(" ")}
                    className="mt-1 w-full rounded border border-slate-300 px-2 py-1 text-sm font-normal"
                  />
                </label>
              );
            })}
          </div>
          {rangeError ? (
            <p id={rangeErrorId} role="alert" className="text-sm text-red-700">
              {rangeError}
            </p>
          ) : null}
          <Button type="submit" size="sm" disabled={busy}>
            Annotate range
          </Button>
        </form>
      </details>
      {error ? <InlineError>{error}</InlineError> : null}
      <StatusText className="min-h-4 text-xs text-emerald-700">
        {actionStatus}
      </StatusText>
      <div className="border-t border-slate-100 pt-3">
        <h3
          ref={annotationsHeadingRef}
          tabIndex={-1}
          className="mb-2 text-xs font-semibold text-slate-600 focus:outline-2 focus:outline-sky-600"
        >
          Annotations ({visibleAnnotations.length})
        </h3>
        {visibleAnnotations.length > 0 ? (
          <ul ref={listRef} className="space-y-2" aria-label="Source annotations">
            {visibleAnnotations.map((a) => {
              const isRemoving = removingIds.has(a.id);
              const isGone = a.deleted || isRemoving;
              const isActive = activeIds.has(a.id);
              const isSelected = selectedAnnotation?.id === a.id;
              const fileText = fileTexts[a.file_path];
              const location =
                fileText != null
                  ? describeCharRange(fileText, a.start_offset, a.end_offset)
                  : `chars ${a.start_offset}–${a.end_offset}`;
              const author = a.author_name ?? a.author_email;
              const selectAndJump = () => {
                if (!isGone) {
                  setSelectedId((prev) => (prev === a.id ? null : a.id));
                }
                onJumpAnnotation(a.file_path, a.start_offset);
              };
              return (
                <li
                  key={a.id}
                  data-annotation-id={a.id}
                  className={`rounded border border-slate-200 bg-white p-3 text-sm ${
                    editing?.id === a.id ? "" : "cursor-pointer hover:bg-slate-50"
                  } ${
                    isSelected
                      ? "ring-2 ring-violet-400 bg-violet-50"
                      : isActive
                        ? "ring-2 ring-sky-400 bg-sky-50"
                        : ""
                  }`}
                  onClick={editing?.id === a.id ? undefined : selectAndJump}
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
                    <div className="text-slate-600 line-through">
                      <AnnotationMarkdown text={a.body} />
                    </div>
                  ) : (
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0 flex-1">
                        <p className="break-words font-mono text-xs text-slate-600">
                          <button
                            type="button"
                            data-annotation-jump={a.id}
                            aria-pressed={isSelected}
                            onClick={(e) => {
                              e.stopPropagation();
                              selectAndJump();
                            }}
                            className="break-words rounded text-left font-mono text-xs text-slate-600 hover:bg-slate-100"
                          >
                            <span className="sr-only">Show annotation at</span>{" "}
                            {a.file_path} · {location}
                          </button>
                          {author ? ` · ${author}` : ""}
                        </p>
                        <div
                          className="mt-0.5"
                          onClick={(e) => {
                            if ((e.target as Element).closest("a")) e.stopPropagation();
                          }}
                        >
                          <AnnotationMarkdown text={a.body} />
                        </div>
                      </div>
                      <div
                        className="flex shrink-0 gap-1"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <Button
                          variant="secondary"
                          size="xs"
                          className="py-1"
                          data-annotation-edit={a.id}
                          aria-label={`Edit annotation at ${a.file_path} ${location}`}
                          disabled={busy}
                          onClick={() => startEdit(a)}
                        >
                          Edit
                        </Button>
                        <Button
                          variant="secondary"
                          size="xs"
                          className="py-1 border-transparent bg-red-100 text-red-700 hover:bg-red-200"
                          aria-label={`Delete annotation at ${a.file_path} ${location}`}
                          disabled={busy}
                          onClick={() => void removeAnnotation(a)}
                        >
                          Delete
                        </Button>
                      </div>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="text-sm text-slate-600">No annotations yet.</p>
        )}
      </div>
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
  const [searchParams] = useSearchParams();
  const regradeRequestParam = searchParams.get("regrade_request");
  const regradeRequestId =
    regradeRequestParam !== null && /^\d+$/.test(regradeRequestParam)
      ? Number(regradeRequestParam)
      : null;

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
  const [projectName, setProjectName] = useState("");
  const [timeZone, setTimeZone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [debugOpen, setDebugOpen] = useState(false);
  const [regradeRequest, setRegradeRequest] =
    useState<ProjectRegradeRequestDetail | null>(null);
  const [regradeRequestError, setRegradeRequestError] = useState<string | null>(
    null,
  );

  const load = useCallback(async () => {
    if (!courseId || !Number.isInteger(pid) || !Number.isInteger(aid)) return;
    try {
      const [att, res, scr, fil, ann, proj, course] = await Promise.all([
        getProjectAttempt(courseId, pid, aid),
        getAttemptResults(courseId, pid, aid),
        listAttemptScores(courseId, pid, aid).catch(() => [] as StaffCriterionScore[]),
        getAttemptFiles(courseId, pid, aid).catch(() => ({ files: [] }) as SourceFilesDocument),
        listAttemptAnnotations(courseId, pid, aid).catch(() => [] as Annotation[]),
        getCodeProject(courseId, pid).catch(() => null),
        getCourse(courseId).catch(() => null),
      ]);
      setAttempt(att);
      setResults(res);
      setScores(scr);
      setFiles(fil);
      setAnnotations(ann);
      if (proj) setProjectName(proj.assignment_name);
      setTimeZone(course?.lms_time_zone ?? null);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load attempt."));
    }
  }, [courseId, pid, aid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const refreshRegradeRequest = useCallback(() => {
    if (
      !courseId ||
      !Number.isInteger(pid) ||
      !Number.isInteger(aid) ||
      regradeRequestId === null ||
      !Number.isSafeInteger(regradeRequestId)
    ) {
      return;
    }
    getProjectRegradeRequest(courseId, pid, regradeRequestId)
      .then((detail) => {
        if (detail.id === regradeRequestId && detail.attempt.id === aid) {
          setRegradeRequest(detail);
        }
      })
      .catch(() => undefined);
  }, [courseId, pid, aid, regradeRequestId]);

  useEffect(() => {
    let cancelled = false;
    void Promise.resolve().then(() => {
      if (cancelled) return;
      setRegradeRequest(null);
      setRegradeRequestError(null);
      if (
        !courseId ||
        !Number.isInteger(pid) ||
        !Number.isInteger(aid) ||
        regradeRequestId === null ||
        !Number.isSafeInteger(regradeRequestId)
      ) {
        return;
      }
      getProjectRegradeRequest(courseId, pid, regradeRequestId)
        .then((detail) => {
          if (cancelled) return;
          if (detail.id !== regradeRequestId || detail.attempt.id !== aid) {
            setRegradeRequestError(
              "This regrade request belongs to a different attempt.",
            );
            return;
          }
          setRegradeRequest(detail);
        })
        .catch((e) => {
          if (!cancelled)
            setRegradeRequestError(
              errorDetail(e, "Could not load the regrade request."),
            );
        });
    });
    return () => {
      cancelled = true;
    };
  }, [courseId, pid, aid, regradeRequestId]);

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

  function refreshAnnotations(): Promise<void> {
    if (!courseId || !Number.isInteger(pid) || !Number.isInteger(aid)) {
      return Promise.resolve();
    }
    return listAttemptAnnotations(courseId, pid, aid)
      .then((items) => {
        setAnnotations(items);
      })
      .catch(() => undefined);
  }

  async function retryAttempt() {
    if (!courseId || !Number.isInteger(pid) || !Number.isInteger(aid)) return;
    setRetrying(true);
    setActionError(null);
    try {
      await retryProjectAttempt(courseId, pid, aid);
      await load();
      refreshRegradeRequest();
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
  const visibleRegradeRequest =
    regradeRequest !== null &&
    regradeRequestId !== null &&
    regradeRequest.id === regradeRequestId &&
    regradeRequest.attempt.id === aid
      ? regradeRequest
      : null;

  function jumpToAnnotation(path: string, offset: number) {
    setSelectedFile(path);
    setPendingJump({ path, offset });
  }

  return (
    <div className="space-y-8">
      <div>
        <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="break-words text-2xl font-bold">
                {attempt.student_name} — attempt {attempt.attempt_number}
              </h1>
              <HelpLink {...STAFF_HELP.projectAttempt} />
            </div>
            <p className="break-words text-sm text-slate-600">
              {projectName ? `${projectName} · ` : ""}
              <StatusText
                as="span"
                tone={attempt.state === "failed" ? "assertive" : "polite"}
              >
                <AttemptStateBadge state={attempt.state}>
                  {attempt.state}
                  {attempt.failure_kind ? ` (${attempt.failure_kind.replaceAll("_", " ")})` : ""}
                </AttemptStateBadge>
              </StatusText>
              {selectedElsewhere !== null ? " · selected for review" : ""}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="emphasis" size="lg"
              onClick={() => setDebugOpen(true)}
            >
              Debug
            </Button>
            {attempt.state === "failed" &&
            attempt.failure_kind !== null &&
            RETRYABLE_FAILURE_KINDS.has(attempt.failure_kind) ? (
              <Button variant="primary" size="lg"
                disabled={retrying}
                onClick={() => void retryAttempt()}
              >
                {retrying ? "Retrying…" : "Retry attempt"}
              </Button>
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
          <StatusText
            tone="assertive"
            className="mt-2 rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800"
          >
            {actionError}
          </StatusText>
        ) : null}
        {attempt.failure_detail ? (
          <StatusText tone="assertive" className="mt-2 rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
            {attempt.failure_detail}
          </StatusText>
        ) : null}
      </div>

      {visibleRegradeRequest ? (
        <RegradeRequestContext
          request={visibleRegradeRequest}
          itemLabel={`${visibleRegradeRequest.target_kind === "test" ? "Test" : "Criterion"}: ${
            visibleRegradeRequest.target_label || visibleRegradeRequest.target_ref
          }`}
          timeZone={timeZone}
        >
          <div className="mt-3 text-sm text-slate-700">
            {visibleRegradeRequest.target.superseded ? (
              <p className="text-amber-800">
                Filed on a superseded results version; resolution applies to
                the current version.
                {visibleRegradeRequest.target_kind === "test" &&
                !visibleRegradeRequest.target.test_present
                  ? " This test is no longer present."
                  : ""}
                {visibleRegradeRequest.target_kind === "criterion" &&
                !visibleRegradeRequest.target.criterion_present
                  ? " This criterion is no longer present."
                  : ""}
              </p>
            ) : null}
            {visibleRegradeRequest.rerun_item_status ? (
              <StatusText
                tone={visibleRegradeRequest.rerun_item_status === "failed" ? "assertive" : "polite"}
                className="mt-1 text-xs text-slate-600"
              >
                Forced re-run: {visibleRegradeRequest.rerun_item_status}
              </StatusText>
            ) : visibleRegradeRequest.events.some((e) => e.kind === "rerun") ? (
              <StatusText className="mt-1 text-xs text-slate-600">
                Forced re-run queued — this request settles when the new
                run lands.
              </StatusText>
            ) : null}
            <div className="mt-3">
              <ProjectRegradeResolveControls
                courseId={courseId!}
                projectId={pid}
                detail={visibleRegradeRequest}
                showResolutionNote={false}
                onResolved={(updated) => {
                  setRegradeRequest(updated);
                  void load();
                }}
                onStale={refreshRegradeRequest}
              />
            </div>
          </div>
        </RegradeRequestContext>
      ) : regradeRequestError ? (
        <InlineError>{regradeRequestError}</InlineError>
      ) : null}

      <section
        aria-labelledby="results-heading"
        className="rounded-lg border border-slate-200 bg-white p-3 sm:p-6"
      >
        <h2 id="results-heading" className="text-lg font-semibold">
          Automated results
        </h2>
        <p className="mt-1 text-sm text-slate-600">
          Automated {formatPoints(results.totals.automated_total)} · manual{" "}
          {results.totals.manual_total === null ? "—" : formatPoints(results.totals.manual_total)}
          {results.totals.complete ? "" : " · incomplete"}
        </p>
        {results.tests.length === 0 ? (
          <p className="mt-3 text-sm text-slate-600">No test runs recorded.</p>
        ) : (
          <ul className="mt-3 space-y-2">
            {results.tests.map((run) => {
              const expanded = expandedRuns.has(run.id);
              const details = runDetails(run);
              const disputed =
                visibleRegradeRequest?.target_kind === "test" &&
                run.test_ref === visibleRegradeRequest.target_ref;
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
                    <span className="min-w-0 break-words font-medium">
                      {run.name}
                      {disputed ? (
                        <span className="ml-2 rounded bg-sky-100 px-1.5 py-0.5 text-xs font-medium text-sky-800">
                          regrade request
                        </span>
                      ) : null}
                    </span>
                    <span className="min-w-0 break-words text-xs text-slate-600">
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
                      {run.points !== null ? ` / ${formatPoints(run.points)}` : ""}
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
                          <ScrollablePre
                            label="Standard output"
                            className="mt-1 max-h-40 overflow-auto rounded bg-slate-50 p-2 whitespace-pre-wrap"
                          >
                            {details.stdout}
                          </ScrollablePre>
                        </div>
                      ) : null}
                      {details.stderr ? (
                        <div className="mt-2">
                          <p className="font-semibold text-slate-600">stderr</p>
                          <ScrollablePre
                            label="Standard error"
                            className="mt-1 max-h-40 overflow-auto rounded bg-slate-50 p-2 whitespace-pre-wrap"
                          >
                            {details.stderr}
                          </ScrollablePre>
                        </div>
                      ) : null}
                      {details.cases && details.cases.length > 0 ? (
                        <div className="mt-2">
                          <p className="font-semibold text-slate-600">cases</p>
                          <ul className="mt-1 list-disc pl-5">
                            {details.cases.map((c, j) => {
                              const rec =
                                c !== null && typeof c === "object"
                                  ? (c as Record<string, unknown>)
                                  : null;
                              if (!rec) {
                                return <li key={j}>{String(c)}</li>;
                              }
                              const { name, index, status, error_code, ...rest } = rec;
                              const title =
                                [
                                  typeof name === "string" && name
                                    ? name
                                    : null,
                                  typeof index === "number"
                                    ? `case ${index + 1}`
                                    : null,
                                ]
                                  .filter(Boolean)
                                  .join(" · ") || `case ${j + 1}`;
                              const statusClass =
                                status === "passed"
                                  ? "text-emerald-700"
                                  : status === "failed" || status === "error"
                                    ? "text-red-700"
                                    : "text-slate-600";
                              return (
                                <li key={j} className="mt-1">
                                  <span className={statusClass}>
                                    {title}
                                    {typeof status === "string"
                                      ? ` — ${status}`
                                      : ""}
                                    {typeof error_code === "string" &&
                                    error_code
                                      ? ` (${error_code})`
                                      : ""}
                                  </span>
                                  {Object.keys(rest).length > 0 ? (
                                    <ScrollablePre
                                      label="Test case details"
                                      className="mt-1 max-h-32 overflow-auto rounded bg-slate-50 p-2 whitespace-pre-wrap"
                                    >
                                      {JSON.stringify(rest, null, 2)}
                                    </ScrollablePre>
                                  ) : null}
                                </li>
                              );
                            })}
                          </ul>
                        </div>
                      ) : null}
                      {!details.stdout && !details.stderr &&
                      !(details.cases && details.cases.length > 0) ? (
                        <ScrollablePre
                          label="Run details"
                          className="max-h-40 overflow-auto rounded bg-slate-50 p-2 whitespace-pre-wrap"
                        >
                          {JSON.stringify(run.details, null, 2)}
                        </ScrollablePre>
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
        className="rounded-lg border border-slate-200 bg-white p-3 sm:p-6"
      >
        <h2 id="manual-heading" className="text-lg font-semibold">
          Manual criteria
        </h2>
        {scores.length === 0 ? (
          <p className="mt-3 text-sm text-slate-600">
            No manual criteria configured for this project version.
          </p>
        ) : (
          <ScrollRegion label="Manual criteria table" className="mt-3 overflow-x-auto">
            <table className="w-full text-left text-sm tabular-nums max-sm:block">
              <thead className="border-b border-slate-200 bg-slate-50 max-sm:hidden">
                <tr>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Criterion</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Score</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Comment</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody className="max-sm:block">
                {scores.map((criterion) => (
                  <ManualScoreRow
                    // Remount when the persisted score revision changes so
                    // fields reflect the latest saved values.
                    key={`${criterion.stable_key}:${criterion.score_revision}`}
                    courseId={courseId!}
                    projectId={pid}
                    attemptId={aid}
                    criterion={criterion}
                    timeZone={timeZone}
                    disputed={
                      visibleRegradeRequest?.target_kind === "criterion" &&
                      criterion.stable_key === visibleRegradeRequest.target_ref
                    }
                    onSaved={() => {
                      void load();
                      refreshRegradeRequest();
                    }}
                  />
                ))}
              </tbody>
            </table>
          </ScrollRegion>
        )}
      </section>

      <section
        aria-labelledby="source-heading"
        className="rounded-lg border border-slate-200 bg-white p-3 sm:p-6"
      >
        <h2 id="source-heading" className="text-lg font-semibold">
          Source &amp; annotations
        </h2>
        {files.files.length === 0 ? (
          <p className="mt-3 text-sm text-slate-600">
            No source files available for this attempt.
          </p>
        ) : (
          <div className="mt-3 grid gap-4 md:grid-cols-[16rem_minmax(0,1fr)]">
            <FileTree
              className="max-h-96 min-w-0 overflow-auto rounded border border-slate-200 p-2"
              items={files.files.map((f) => ({
                path: f.path,
                selected: currentFile?.path === f.path,
                label: f.text === null ? "(binary)" : undefined,
              }))}
              onSelect={setSelectedFile}
            />
            <div className="min-w-0">
              {currentFile ? (
                currentFile.text === null ? (
                  <p className="text-sm text-slate-600">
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
            <summary className="cursor-pointer py-1 text-sky-700 underline underline-offset-2 hover:text-sky-900 focus-visible:outline-2 focus-visible:outline-sky-600">Requirements text</summary>
            <ScrollablePre
              label="Requirements text"
              className="mt-2 max-h-48 overflow-auto rounded bg-slate-50 p-3 text-xs"
            >
              {attempt.requirements_text}
            </ScrollablePre>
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
