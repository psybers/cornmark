import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { Button } from "./Button";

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
  useEffect(() => {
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

const EDGE_HANDLES: { edge: Edge; style: React.CSSProperties }[] = [
  { edge: "nw", style: { left: "-5px", top: "-5px", cursor: "nwse-resize" } },
  { edge: "n", style: { left: "50%", top: "-5px", transform: "translateX(-50%)", cursor: "ns-resize" } },
  { edge: "ne", style: { right: "-5px", top: "-5px", cursor: "nesw-resize" } },
  { edge: "e", style: { right: "-5px", top: "50%", transform: "translateY(-50%)", cursor: "ew-resize" } },
  { edge: "se", style: { right: "-5px", bottom: "-5px", cursor: "nwse-resize" } },
  { edge: "s", style: { left: "50%", bottom: "-5px", transform: "translateX(-50%)", cursor: "ns-resize" } },
  { edge: "sw", style: { left: "-5px", bottom: "-5px", cursor: "nesw-resize" } },
  { edge: "w", style: { left: "-5px", top: "50%", transform: "translateY(-50%)", cursor: "ew-resize" } },
];

export function RegionBox<R extends { id: number; kind: string; rect: Rect }>({
  region,
  canEdit,
  onRemove,
  onResizeStart,
}: {
  region: R;
  canEdit: boolean;
  onRemove: () => void;
  onResizeStart: (region: R, edge: Edge, e: React.MouseEvent) => void;
}) {
  const [x, y, w, h] = region.rect;
  return (
    <div
      className="pointer-events-none absolute border-2 border-dashed border-sky-500"
      style={{
        left: `${x * 100}%`,
        top: `${y * 100}%`,
        width: `${w * 100}%`,
        height: `${h * 100}%`,
      }}
    >
      {canEdit ? (
        <>
          <Button
            variant="danger"
            size="xs"
            onClick={onRemove}
            className="pointer-events-auto absolute -right-6 -top-6 rounded-full px-1.5"
            aria-label={`Remove ${region.kind} region`}
          >
            ×
          </Button>
          {EDGE_HANDLES.map(({ edge, style }) => (
            <div
              key={edge}
              onMouseDown={(e) => onResizeStart(region, edge, e)}
              className="pointer-events-auto absolute h-3 w-3 border border-sky-600 bg-white"
              style={style}
            />
          ))}
        </>
      ) : null}
    </div>
  );
}
