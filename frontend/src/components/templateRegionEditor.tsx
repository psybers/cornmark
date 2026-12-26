import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { Button } from "./Button";
import {
  FULL_GLYPH_PX,
  hitSlopVars,
  planRegionHandles,
  regionHandleStyle,
  useRenderedSize,
} from "../lib/regionHandles";
import {
  arrowKeyDelta,
  describeRect,
  nudgeRect,
  resizeRectSE,
} from "../lib/regionKeyboard";

// Shared region-marking machinery for the exam template editor and the
// fixed-length PDF assignment template editor (ADR 0119): normalized
// rect math, edge-resize handles, and the zoom/pan page viewer.

export type Rect = [number, number, number, number];
export type Point = { x: number; y: number };
export type Edge = "n" | "s" | "e" | "w" | "ne" | "nw" | "se" | "sw";
export type Gesture =
  | { mode: "draw"; start: Point }
  | { mode: "resize"; id: number; edge: Edge; start: Point; orig: Rect };

export const MIN_REGION = 0.005;

// Zoom bounds mirror the grading PDF viewer (PdfPane), except the
// floor is 100% — the template page never renders smaller than fit.
export const MIN_ZOOM = 1;
export const MAX_ZOOM = 4;
export const ZOOM_STEP = 0.25;

export function clampZoom(z: number): number {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Math.round(z * 100) / 100));
}

export function clamp01(v: number): number {
  return Math.min(1, Math.max(0, v));
}

/** Resize ``orig`` by dragging ``edge``; ``dx``/``dy`` are normalized deltas. */
export function applyResize(orig: Rect, edge: Edge, dx: number, dy: number): Rect {
  const [x, y, w, h] = orig;
  const x2 = x + w;
  const y2 = y + h;
  let nx = x;
  let ny = y;
  let nw = w;
  let nh = h;
  if (edge.includes("w")) {
    nx = clamp01(orig[0] + dx);
    nx = Math.min(nx, x2 - MIN_REGION);
    nw = x2 - nx;
  }
  if (edge.includes("e")) {
    const ex = clamp01(x2 + dx);
    nw = Math.max(MIN_REGION, Math.min(ex, 1) - x);
  }
  if (edge.includes("n")) {
    ny = clamp01(orig[1] + dy);
    ny = Math.min(ny, y2 - MIN_REGION);
    nh = y2 - ny;
  }
  if (edge.includes("s")) {
    const sy = clamp01(y2 + dy);
    nh = Math.max(MIN_REGION, Math.min(sy, 1) - y);
  }
  return [nx, ny, nw, nh];
}

/** Zoom/pan state for one scrollable page-image viewer. The caller
 * renders ``imgRef`` on the <img> and ``scrollRef`` on the scrolling
 * container; ``imageUrl`` keys per-page measurements so revisiting a
 * page restores its size instantly. */
export function useZoomedPageImage(imageUrl: string) {
  const imgRef = useRef<HTMLImageElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState(1);
  // Each page image's rendered size at zoom 1, measured from the
  // natural pixel size capped at the scroll container's content width
  // (what `max-w-full` produces).
  const [baseSizes, setBaseSizes] = useState<
    Record<string, { w: number; h: number }>
  >({});
  // Image-space anchor (fraction + client point) for the next zoom
  // commit, so the content under the cursor/viewport centre stays put.
  const zoomAnchorRef = useRef<{
    clientX: number;
    clientY: number;
    fx: number;
    fy: number;
  } | null>(null);

  // Recompute the zoom-1 rendered size when the image loads or the
  // scroll container's width changes. The image keeps its aspect ratio
  // and is only width-capped, matching the previous `max-w-full` fit.
  const measureBase = useCallback(() => {
    const img = imgRef.current;
    const sc = scrollRef.current;
    if (!img || !sc || img.naturalWidth === 0) return;
    const cs = getComputedStyle(sc);
    const avail =
      sc.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    if (!(avail > 0)) return;
    const w = Math.min(img.naturalWidth, avail);
    setBaseSizes((prev) => ({
      ...prev,
      [imageUrl]: {
        w,
        h: (w * img.naturalHeight) / img.naturalWidth,
      },
    }));
  }, [imageUrl]);

  useEffect(() => {
    const sc = scrollRef.current;
    if (!sc || typeof ResizeObserver === "undefined") return;
    // Border-box: scrollbar appearance must not retrigger measurement
    // (it would shrink the fit width and can oscillate at the edge).
    const ro = new ResizeObserver(measureBase);
    ro.observe(sc, { box: "border-box" });
    return () => ro.disconnect();
  }, [measureBase]);

  function storeZoomAnchor(clientX: number, clientY: number) {
    const img = imgRef.current;
    if (!img) return;
    const r = img.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return;
    zoomAnchorRef.current = {
      clientX,
      clientY,
      fx: clamp01((clientX - r.left) / r.width),
      fy: clamp01((clientY - r.top) / r.height),
    };
  }

  function zoomStep(delta: number) {
    const sc = scrollRef.current;
    if (sc) {
      const sr = sc.getBoundingClientRect();
      storeZoomAnchor(sr.left + sr.width / 2, sr.top + sr.height / 2);
    }
    setZoom((z) => clampZoom(z + delta));
  }

  // Trackpad pinch arrives as Ctrl/Cmd+wheel, which the browser would
  // otherwise treat as page zoom; React's synthetic onWheel is passive
  // so listen natively. Plain wheel / two-finger trackpad scroll is
  // left to the container's native overflow scrolling.
  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      storeZoomAnchor(e.clientX, e.clientY);
      setZoom((z) => clampZoom(z * Math.exp(-e.deltaY * 0.01)));
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
    // Mount-once: all mutable inputs are read through refs or stable
    // setters, matching the PdfPane wheel-listener convention.
  }, []);

  // After a zoom commit, shift the scroll offset so the image point
  // that was under the cursor (pinch) or viewport centre (buttons)
  // stays under it. The image's top-left does not move when its size
  // changes, so the post-zoom rect already reflects the unadjusted
  // scroll position.
  useLayoutEffect(() => {
    const a = zoomAnchorRef.current;
    if (!a) return;
    zoomAnchorRef.current = null;
    const img = imgRef.current;
    const sc = scrollRef.current;
    if (!img || !sc) return;
    const r = img.getBoundingClientRect();
    sc.scrollLeft += r.left + a.fx * r.width - a.clientX;
    sc.scrollTop += r.top + a.fy * r.height - a.clientY;
  }, [zoom]);

  function resetZoom() {
    zoomAnchorRef.current = null;
    setZoom(1);
  }

  return {
    imgRef,
    scrollRef,
    zoom,
    zoomStep,
    resetZoom,
    measureBase,
    baseSize: baseSizes[imageUrl],
  };
}

// Handle count, glyph size, and hit-slop adapt to the region's rendered
// CSS-pixel size (lib/regionHandles.ts): small regions drop crowding
// edge-midpoint handles and shrink glyphs/slop so overlapping hit areas
// can't swallow each other. Normal-sized regions render exactly the 8
// fixed 12px handles with 24px slop they always had.

export function RegionBox<R extends { id: number; kind: string; rect: Rect }>({
  region,
  canEdit,
  label,
  displayLabel,
  instructionsId,
  onRemove,
  onResizeStart,
  onGeometryChange,
  announce,
  announceSettled,
  onEscapeKey,
}: {
  region: R;
  canEdit: boolean;
  /** Accessible name including kind/question association and page, e.g.
   * "NAME region on page 1". Coordinates/dimensions are appended. */
  label?: string;
  /** Concise visible text inside the shaded box, e.g. "Name" or "P2". */
  displayLabel?: string;
  /** id of the visible keyboard-instructions element. */
  instructionsId?: string;
  onRemove: () => void;
  onResizeStart: (region: R, edge: Edge, e: React.MouseEvent) => void;
  /** Commit a replacement rect from keyboard move/resize. Required for
   * the region body to be keyboard-operable. */
  onGeometryChange?: (rect: Rect) => void;
  announce?: (text: string) => void;
  /** Debounced announcer for continuous keyboard move/resize streams. */
  announceSettled?: (text: string) => void;
  /** Escape target: moves focus to the editor's documented landmark
   * (the Add region button) instead of dropping to the document body. */
  onEscapeKey?: () => void;
}) {
  const [x, y, w, h] = region.rect;
  const { ref: boxRef, size } = useRenderedSize<HTMLDivElement>();
  const plan = planRegionHandles(size?.width ?? 0, size?.height ?? 0);
  const name = `${label ?? `${region.kind} region`}, ${describeRect(region.rect)}`;

  // Shared spatial-editing keyboard contract (lib/regionKeyboard.tsx):
  // arrows move, Shift+arrows resize the se corner, Delete/Backspace
  // removes, Escape deselects. Edits flow through the same state the
  // pointer gestures and numeric inputs mutate; every consequential
  // change is announced through the editor's polite live region.
  function onKeyDown(e: React.KeyboardEvent) {
    if (!canEdit || !onGeometryChange) return;
    if (e.key === "Delete" || e.key === "Backspace") {
      e.preventDefault();
      // The removal announcement is the caller's job: onRemove is the
      // same path the overlay/list remove buttons take, so announcing
      // there covers every removal entry point exactly once.
      onRemove();
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      onEscapeKey?.();
      return;
    }
    const d = arrowKeyDelta(e.key);
    if (!d) return;
    e.preventDefault();
    const next = (e.shiftKey
      ? resizeRectSE(region.rect, d[0], d[1], MIN_REGION)
      : nudgeRect(region.rect, d[0], d[1])) as Rect;
    onGeometryChange(next);
    // Coalesced: only the settled final geometry is announced, never a
    // per-keystroke flood (lib/regionKeyboard.tsx).
    (announceSettled ?? announce)?.(
      `${label ?? `${region.kind} region`} ${e.shiftKey ? "resized" : "moved"} — ${describeRect(next)}.`,
    );
  }

  return (
    <div
      ref={boxRef}
      role={canEdit ? "group" : undefined}
      aria-roledescription={canEdit ? "editable region" : undefined}
      tabIndex={canEdit && onGeometryChange ? 0 : undefined}
      aria-label={canEdit ? name : undefined}
      aria-describedby={canEdit ? instructionsId : undefined}
      data-region-id={region.id}
      onKeyDown={onKeyDown}
      className="pointer-events-none absolute border-2 border-dashed border-sky-500 bg-sky-300/20 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-700"
      style={{
        left: `${x * 100}%`,
        top: `${y * 100}%`,
        width: `${w * 100}%`,
        height: `${h * 100}%`,
      }}
    >
      {displayLabel ? (
        <div
          aria-hidden="true"
          className="absolute inset-0 flex items-center justify-center overflow-hidden p-0.5"
        >
          <span className="max-w-full overflow-hidden text-ellipsis whitespace-nowrap bg-white/80 px-1 text-sm font-medium leading-5 text-sky-950">
            {displayLabel}
          </span>
        </div>
      ) : null}
      {canEdit ? (
        <>
          <Button
            variant="danger"
            size="xs"
            onClick={onRemove}
            className="pointer-events-auto absolute -right-9 -top-9 rounded-full px-1.5"
            aria-label={`Remove ${region.kind} region`}
          >
            ×
          </Button>
          {plan.edges.map((edge) => (
            <div
              key={edge}
              onMouseDown={(e) => onResizeStart(region, edge, e)}
              className="hit-slop pointer-events-auto absolute h-3 w-3 border border-sky-600 bg-white"
              style={{
                ...regionHandleStyle(edge, plan.glyph),
                ...(plan.glyph !== FULL_GLYPH_PX
                  ? { width: `${plan.glyph}px`, height: `${plan.glyph}px` }
                  : {}),
                ...hitSlopVars(plan),
              }}
            />
          ))}
        </>
      ) : null}
    </div>
  );
}

// --- Numeric region editing (A11Y-01 item 4) -------------------------------
//
// Drag create/resize is pointer-only, so every region also exposes its
// geometry as editable numeric form fields: page number, x, y, width,
// and height in the same normalized 0–1 coordinate system the API
// stores (fractions of the page width/height, origin at the top-left).
// Edits mutate the same in-progress region state the drag gestures
// update, so they ride the same immutable-revision save flow. Invalid
// input never commits and never destroys the typed text: the field
// reports the problem through aria-describedby error text and keeps
// what the user wrote for correction. Width/height below MIN_REGION
// clamp up to the minimum, matching the drag resize behavior.

/** Validate one candidate rect against the normalized page bounds.
 * Returns the clamped rect, or an error string when the geometry cannot
 * fit the page. Width/height below MIN_REGION clamp up; anything that
 * would push the region outside the page is an error, never a silent
 * resize. */
export function validateRegionRect(rect: Rect): { rect: Rect } | { error: string } {
  const [x, y, w, h] = rect;
  if (![x, y, w, h].every((v) => Number.isFinite(v))) {
    return { error: "Coordinates must be finite numbers." };
  }
  if (x < 0 || x > 1 || y < 0 || y > 1) {
    return { error: "X and Y must be between 0 and 1." };
  }
  if (w <= 0 || w > 1 || h <= 0 || h > 1) {
    return { error: "Width and height must be greater than 0 and at most 1." };
  }
  const cw = Math.max(w, MIN_REGION);
  const ch = Math.max(h, MIN_REGION);
  if (x + cw > 1) {
    return { error: "X + width must not exceed 1 — the region would leave the page." };
  }
  if (y + ch > 1) {
    return { error: "Y + height must not exceed 1 — the region would leave the page." };
  }
  return { rect: [x, y, cw, ch] };
}

function formatCoord(v: number): string {
  return String(Math.round(v * 10000) / 10000);
}

/** One labelled numeric input with commit-on-blur/Enter semantics.
 * Invalid input is surfaced through linked error text without losing
 * the typed draft; valid input commits and the field resyncs to the
 * canonical value. */
export function CoordinateInput({
  id,
  label,
  value,
  disabled,
  integer = false,
  min,
  max,
  validate,
  onCommit,
  onValidationError,
}: {
  id: string;
  label: string;
  value: number;
  disabled: boolean;
  integer?: boolean;
  min?: number;
  max?: number;
  /** Extra cross-field validation: return an error string or null. */
  validate?: (v: number) => string | null;
  onCommit: (v: number) => void;
  /** Optional hook so editors can also announce validation failures
   * through their polite live region (the inline error text is always
   * shown and linked regardless). */
  onValidationError?: (message: string) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const errorId = `${id}-error`;

  function commit() {
    if (draft === null) return;
    const trimmed = draft.trim();
    const parsed = integer ? Number(trimmed) : Number.parseFloat(trimmed);
    let problem: string | null = null;
    if (trimmed === "" || !Number.isFinite(parsed)) {
      problem = "Enter a number.";
    } else if (integer && !Number.isInteger(parsed)) {
      problem = "Enter a whole number.";
    } else if (min !== undefined && parsed < min) {
      problem = `Must be at least ${min}.`;
    } else if (max !== undefined && parsed > max) {
      problem = `Must be at most ${max}.`;
    } else if (validate) {
      problem = validate(parsed);
    }
    if (problem !== null) {
      setError(problem);
      onValidationError?.(problem);
      // The draft stays in place: the user corrects rather than retypes.
      return;
    }
    setError(null);
    setDraft(null);
    onCommit(parsed);
  }

  return (
    <span className="inline-flex flex-col">
      <label htmlFor={id} className="text-xs text-slate-600">
        {label}
      </label>
      <input
        id={id}
        type="number"
        inputMode="decimal"
        disabled={disabled}
        step={integer ? 1 : 0.001}
        value={draft ?? formatCoord(value)}
        aria-invalid={error !== null || undefined}
        aria-describedby={error !== null ? errorId : undefined}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            commit();
          } else if (e.key === "Escape") {
            setDraft(null);
            setError(null);
          }
        }}
        className="w-24 rounded border border-slate-300 px-1.5 py-1 text-sm focus-visible:outline-2 focus-visible:outline-sky-600"
      />
      {error !== null ? (
        <span id={errorId} className="mt-0.5 max-w-48 text-xs text-red-700">
          {error}
        </span>
      ) : null}
    </span>
  );
}

export type RegionGeometryUpdate = { page?: number; rect?: Rect };

/** Accessible numeric editing row for one template region: exposes the
 * region type/question association and page as readable text, plus
 * editable numeric inputs for page/x/y/width/height. Edits flow into
 * the same region state the pointer gestures mutate. */
export function RegionNumericRow<R extends { id: number; page: number; rect: Rect }>({
  region,
  title,
  pageCount,
  canEdit,
  onChange,
  onRemove,
  announce,
}: {
  region: R;
  /** Type + question association summary, e.g. "Question: Q1 — Matrix". */
  title: string;
  pageCount: number;
  canEdit: boolean;
  onChange: (id: number, update: RegionGeometryUpdate) => void;
  onRemove: (id: number) => void;
  /** Optional live-region announcer for validation errors (A11Y-03). */
  announce?: (text: string) => void;
}) {
  const [x, y, w, h] = region.rect;
  const prefix = `region-${region.id}`;

  function commitRect(index: 0 | 1 | 2 | 3) {
    return (v: number) => {
      const candidate = [...region.rect] as Rect;
      candidate[index] = v;
      const result = validateRegionRect(candidate);
      if ("error" in result) {
        // Cross-field failures cannot arise here: the per-field
        // validator checks them before commit. Guard anyway by
        // ignoring the impossible commit.
        return;
      }
      onChange(region.id, { rect: result.rect });
    };
  }

  function validateRectWith(index: 0 | 1 | 2 | 3) {
    return (v: number): string | null => {
      const candidate = [...region.rect] as Rect;
      candidate[index] = v;
      const result = validateRegionRect(candidate);
      return "error" in result ? result.error : null;
    };
  }

  const announceError = (msg: string) =>
    announce?.(`${title} region on page ${region.page + 1}: ${msg}`);

  return (
    <li className="rounded border border-slate-200 px-3 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded bg-slate-100 px-2 py-0.5 text-sm">
          {title} · page {region.page + 1}
        </span>
        {canEdit ? (
          <Button variant="textDanger" size="sm"
            type="button"
            onClick={() => onRemove(region.id)}
          >
            remove
          </Button>
        ) : null}
      </div>
      {canEdit ? (
        <fieldset className="mt-2">
          <legend className="sr-only">
            Numeric geometry for {title} region on page {region.page + 1}
          </legend>
          <div className="flex flex-wrap items-start gap-3">
            <CoordinateInput
              id={`${prefix}-page`}
              label={`Page (1–${pageCount})`}
              value={region.page + 1}
              disabled={!canEdit}
              integer
              min={1}
              max={pageCount}
              onCommit={(v) => onChange(region.id, { page: v - 1 })}
              onValidationError={announceError}
            />
            <CoordinateInput
              id={`${prefix}-x`}
              label="X (0–1 of page width)"
              value={x}
              disabled={!canEdit}
              validate={validateRectWith(0)}
              onCommit={commitRect(0)}
              onValidationError={announceError}
            />
            <CoordinateInput
              id={`${prefix}-y`}
              label="Y (0–1 of page height)"
              value={y}
              disabled={!canEdit}
              validate={validateRectWith(1)}
              onCommit={commitRect(1)}
              onValidationError={announceError}
            />
            <CoordinateInput
              id={`${prefix}-w`}
              label="Width (0–1)"
              value={w}
              disabled={!canEdit}
              validate={validateRectWith(2)}
              onCommit={commitRect(2)}
              onValidationError={announceError}
            />
            <CoordinateInput
              id={`${prefix}-h`}
              label="Height (0–1)"
              value={h}
              disabled={!canEdit}
              validate={validateRectWith(3)}
              onCommit={commitRect(3)}
              onValidationError={announceError}
            />
          </div>
          <p className="mt-1 text-xs text-slate-600">
            Coordinates are normalized fractions of the page: x/y locate
            the region&apos;s top-left corner from the page&apos;s
            top-left, width/height its size. Values smaller than the
            minimum region size ({MIN_REGION}) round up to it.
          </p>
        </fieldset>
      ) : (
        <p className="mt-1 text-sm text-slate-600">
          x={x.toFixed(3)} y={y.toFixed(3)} w={w.toFixed(3)} h={h.toFixed(3)}
          {" — normalized fractions of the page"}
        </p>
      )}
    </li>
  );
}

/** Human-readable page geometry for one template page, from the
 * revision's stored PDF MediaBox dimensions (points). */
export function pageSizeText(
  rev: { page_dimensions?: unknown },
  page: number,
): string | null {
  const dims = rev.page_dimensions;
  if (!Array.isArray(dims)) return null;
  const entry = dims[page] as { width_pt?: unknown; height_pt?: unknown } | undefined;
  if (
    entry == null ||
    typeof entry.width_pt !== "number" ||
    typeof entry.height_pt !== "number"
  ) {
    return null;
  }
  return ` · page ${page + 1} size ${Math.round(entry.width_pt)} × ${Math.round(entry.height_pt)} pt`;
}
