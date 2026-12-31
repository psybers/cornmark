/**
 * Single-file PDF pane for the grading workspace (P07-01).
 *
 * Renders one page at a time via react-pdf/pdf.js against the
 * authenticated private download endpoint (session cookie). Supports
 * page navigation, zoom, pan-by-drag, and 90-degree rotation. Rotation
 * and saved-view persistence are handled by the parent page through the
 * callbacks; this component stays presentation + interaction only.
 */

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";
import { Document, Page, pdfjs } from "react-pdf";
import "react-pdf/dist/Page/TextLayer.css";
import { NewTabLink } from "./NewTabLink";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { Button } from "./Button";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

export interface PdfPaneProps {
  /** Authenticated URL for the PDF bytes (private endpoint). */
  url: string;
  /** Controlled page number (1-based). */
  page: number;
  onPageChange: (page: number) => void;
  /** Controlled zoom factor. */
  zoom: number;
  onZoomChange: (zoom: number) => void;
  /**
   * Reports the zoom currently on screen, including an in-flight
   * previewed gesture whose commit is still pending. Parents that
   * persist or remember the view should use this rather than `zoom`,
   * which only reflects committed zoom.
   */
  onViewZoom?: (zoom: number) => void;
  /** Controlled rotation in degrees (0/90/180/270). */
  rotation: number;
  onRotate: () => void;
  /** Called after each page render with the rendered page pixel size. */
  onPageSize?: (width: number, height: number) => void;
  /** Controlled pan offset in CSS pixels. */
  pan: { x: number; y: number };
  onPanChange: (pan: { x: number; y: number }) => void;
  /** Normalized viewport anchor (0..1) to restore on next render. */
  restoreAnchor?: { x: number; y: number } | null;
  onAnchorConsumed?: () => void;
  numPages?: number | null;
  onNumPages?: (n: number) => void;
  disabled?: boolean;
  /** Disable only the rotate control (e.g. preference failed to load). */
  rotateDisabled?: boolean;
  /** Normalized page-space rectangles to outline on the current page. */
  regionRects?: readonly (readonly [number, number, number, number])[];
  /**
   * Called when the document fails to load (network error, HTTP error,
   * corrupt PDF). Lets parents react — e.g. fall back to a plain
   * variant — while the pane keeps showing its inline error state.
   */
  onLoadError?: () => void;
  /** Frames the current question region when the viewer receives the 0 key. */
  onZoomQuestion?: () => void;
  /** Extra controls between the zoom controls and Rotate. */
  toolbarActions?: ReactNode;
  /** Extra controls pinned to the right end of the toolbar. */
  toolbarEnd?: ReactNode;
  /**
   * Optional ref receiving the inner PDF viewport element (the area
   * below the toolbar). Parents that centre or fit content must measure
   * this — not the pane wrapper, which includes the toolbar.
   */
  innerViewportRef?: RefObject<HTMLDivElement | null>;
  /** Accessible name for the focusable viewport region. */
  viewerLabel?: string;
}

export const MIN_ZOOM = 0.5;
export const MAX_ZOOM = 4;
const ZOOM_STEP = 0.25;

type RegionRect = readonly [number, number, number, number];

// Region rects are stored in unrotated page space; the page canvas is
// rotated clockwise by pdf.js, so map the normalized rect into the
// displayed (rotated) space. 90/270 also swap width and height.
export function rotateRegionRect(rect: RegionRect, rotation: number): RegionRect {
  const [x, y, w, h] = rect;
  switch (((rotation % 360) + 360) % 360) {
    case 90:
      return [1 - y - h, x, h, w];
    case 180:
      return [1 - x - w, 1 - y - h, w, h];
    case 270:
      return [y, 1 - x - w, h, w];
    default:
      return rect;
  }
}

export function PdfPane({
  url,
  page,
  onPageChange,
  zoom,
  onZoomChange,
  onViewZoom,
  rotation,
  onRotate,
  onPageSize,
  pan,
  onPanChange,
  restoreAnchor,
  onAnchorConsumed,
  numPages,
  onNumPages,
  disabled = false,
  rotateDisabled = false,
  regionRects,
  onLoadError,
  onZoomQuestion,
  toolbarActions,
  toolbarEnd,
  innerViewportRef,
  viewerLabel = "PDF page viewer",
}: PdfPaneProps) {
  const viewportRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<{ startX: number; startY: number; panX: number; panY: number } | null>(
    null,
  );
  // Load failures are keyed to the URL that produced them: a parent
  // switching `url` (e.g. falling back to a plain PDF variant) gets a
  // fresh load attempt instead of the previous URL's error state.
  const [loadError, setLoadError] = useState<{ url: string; message: string } | null>(null);
  const pointersRef = useRef(new Map<number, { x: number; y: number }>());
  // Pinch state: distance ratio drives zoom while the page point under
  // the fingers' midpoint stays fixed, so the view zooms toward the
  // gesture rather than the pane corner.
  const pinchRef = useRef<{
    dist: number;
    zoom: number;
    panX: number;
    panY: number;
    startMidX: number;
    startMidY: number;
    anchorX: number;
    anchorY: number;
    baseW: number;
    baseH: number;
    cx: number;
    cy: number;
  } | null>(null);
  // Pixel size of the rendered page, tagged with the url+page it was
  // measured for so a pending anchor only applies to a fresh render of
  // the current file/page — never stale dimensions from a previous one.
  const renderKey = `${url}#${page}@${zoom}#${rotation}`;
  // Unscaled page size keyed without zoom, so zoom gestures keep working
  // while a re-render for the new zoom is still in flight.
  const baseKey = `${url}#${page}@${rotation}`;
  const pageSizeRef = useRef<{ w: number; h: number } | null>(null);
  const [pageSize, setPageSize] = useState<{
    key: string;
    w: number;
    h: number;
  } | null>(null);
  const [pageBase, setPageBase] = useState<{
    key: string;
    w: number;
    h: number;
  } | null>(null);
  // Viewport size is reactive because surrounding disclosures and responsive
  // layout can resize the pane without any React state changing in PdfPane.
  const [viewportSize, setViewportSize] = useState({ w: 0, h: 0 });
  // CSS-scale preview of an in-progress zoom gesture (wheel pinch or
  // repeated button clicks): gives live feedback without a pdf.js
  // re-render per event; the real zoom commits once the gesture
  // pauses. ox/oy is the page point under the viewport centre, in
  // rendered-page pixels, used as the transform origin.
  const [zoomPreview, setZoomPreview] = useState<{
    s: number;
    z: number;
    ox: number;
    oy: number;
  } | null>(null);
  const zoomGesture = useRef<{
    startZoom: number;
    renderZoom: number;
    wheelDelta: number;
    target: number;
    ox: number;
    oy: number;
    timer: ReturnType<typeof setTimeout> | null;
  } | null>(null);
  // Double-buffered page canvases: the hidden buffer pre-renders a
  // pending zoom so the swap is instant instead of flashing while
  // pdf.js clears and repaints the front canvas. `b` is null until
  // the first zoom gesture engages the second buffer.
  const [bufFront, setBufFront] = useState<"a" | "b">("a");
  const [bufScale, setBufScale] = useState<{ a: number; b: number | null }>({
    a: zoom,
    b: null,
  });
  const pendingCommit = useRef<{
    target: number;
    startZoom: number;
    backId: "a" | "b";
    baseKey: string;
  } | null>(null);
  const bufRenderedRef = useRef<{ a: number | null; b: number | null }>({
    a: null,
    b: null,
  });
  const commitFailsafeRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const bufFrontRef = useRef(bufFront);
  const bufScaleRef = useRef(bufScale);
  const pageBaseRef = useRef(pageBase);
  const baseKeyRef = useRef(baseKey);
  const renderKeyRef = useRef(renderKey);
  const urlRef = useRef(url);
  const pageRef = useRef(page);
  const rotationRef = useRef(rotation);
  const onPanChangeRef = useRef(onPanChange);
  const onZoomChangeRef = useRef(onZoomChange);
  const onViewZoomRef = useRef(onViewZoom);
  const onPageSizeRef = useRef(onPageSize);

  useEffect(() => {
    const vp = viewportRef.current;
    if (!vp) return;
    const measure = () => {
      setViewportSize((prev) =>
        prev.w === vp.clientWidth && prev.h === vp.clientHeight
          ? prev
          : { w: vp.clientWidth, h: vp.clientHeight },
      );
    };
    measure();
    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", measure);
      return () => window.removeEventListener("resize", measure);
    }
    const observer = new ResizeObserver(measure);
    observer.observe(vp);
    return () => observer.disconnect();
  }, []);

  // Apply a normalized anchor once per request: center the saved page
  // point in the viewport regardless of current pane size.
  useEffect(() => {
    if (!restoreAnchor || !pageSize || pageSize.key !== renderKey) return;
    if (!viewportRef.current) return;
    const vp = viewportRef.current;
    onPanChange({
      x: vp.clientWidth / 2 - restoreAnchor.x * pageSize.w,
      y: vp.clientHeight / 2 - restoreAnchor.y * pageSize.h,
    });
    onAnchorConsumed?.();
  }, [restoreAnchor, pageSize, renderKey, onPanChange, onAnchorConsumed]);

  const clampZoom = useCallback(
    (z: number) => Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Math.round(z * 100) / 100)),
    [],
  );

  // Zoom keeping a fixed viewport point stationary: the page content
  // under (vx, vy) — viewport-relative pixels — stays put while the
  // page grows or shrinks around it.
  const zoomAtPoint = useCallback(
    (newZoom: number, vx: number, vy: number) => {
      const z = clampZoom(newZoom);
      const base = pageBase;
      if (base && base.key === baseKey && zoom > 0) {
        const curW = base.w * zoom;
        const curH = base.h * zoom;
        const anchorX = (vx - pan.x) / curW;
        const anchorY = (vy - pan.y) / curH;
        onPanChange({
          x: vx - anchorX * base.w * z,
          y: vy - anchorY * base.h * z,
        });
      }
      // A committed zoom supersedes any in-progress zoom preview.
      const g = zoomGesture.current;
      if (g?.timer) clearTimeout(g.timer);
      zoomGesture.current = null;
      pendingCommit.current = null;
      if (commitFailsafeRef.current) clearTimeout(commitFailsafeRef.current);
      commitFailsafeRef.current = null;
      setZoomPreview(null);
      onZoomChange(z);
    },
    [clampZoom, pageBase, baseKey, zoom, pan, onPanChange, onZoomChange],
  );

  // Latest-value refs so the native wheel listener can stay mounted
  // once instead of resubscribing (and dropping its commit timer) on
  // every pan/zoom change.
  const zoomRef = useRef(zoom);
  const panRef = useRef(pan);
  const disabledRef = useRef(disabled);
  const zoomAtPointRef = useRef(zoomAtPoint);
  useLayoutEffect(() => {
    zoomRef.current = zoom;
    panRef.current = pan;
    disabledRef.current = disabled;
    zoomAtPointRef.current = zoomAtPoint;
    bufFrontRef.current = bufFront;
    bufScaleRef.current = bufScale;
    pageBaseRef.current = pageBase;
    baseKeyRef.current = baseKey;
    renderKeyRef.current = renderKey;
    urlRef.current = url;
    pageRef.current = page;
    rotationRef.current = rotation;
    onPanChangeRef.current = onPanChange;
    onZoomChangeRef.current = onZoomChange;
    onViewZoomRef.current = onViewZoom;
    onPageSizeRef.current = onPageSize;
  });

  useLayoutEffect(() => {
    for (const id of ["a", "b"] as const) {
      const scale = bufScale[id];
      if (
        scale !== null &&
        bufRenderedRef.current[id] !== null &&
        bufRenderedRef.current[id] !== scale
      ) {
        bufRenderedRef.current[id] = null;
      }
    }
  }, [bufScale]);

  const resetBaseKeyRef = useRef(baseKey);
  useLayoutEffect(() => {
    if (resetBaseKeyRef.current === baseKey) return;
    resetBaseKeyRef.current = baseKey;
    pendingCommit.current = null;
    if (commitFailsafeRef.current) clearTimeout(commitFailsafeRef.current);
    commitFailsafeRef.current = null;
    bufRenderedRef.current = { a: null, b: null };
    const g = zoomGesture.current;
    if (g?.timer) clearTimeout(g.timer);
    zoomGesture.current = null;
  }, [baseKey]);

  // A different file/page/rotation invalidates both buffers — drop
  // back to a single canvas rather than carry stale bitmaps across.
  // (Render-phase state adjustment, per React docs.)
  const [prevBaseKey, setPrevBaseKey] = useState(baseKey);
  if (prevBaseKey !== baseKey) {
    setPrevBaseKey(baseKey);
    setZoomPreview(null);
    setBufFront("a");
    setBufScale({ a: zoom, b: null });
  }
  // Zoom changes from outside the gesture path (saved view, Full
  // page, Zoom question) retarget the visible buffer.
  const [prevZoom, setPrevZoom] = useState(zoom);
  if (prevZoom !== zoom) {
    setPrevZoom(zoom);
    setZoomPreview(null);
    setBufScale((prev) =>
      prev[bufFront] === zoom ? prev : { ...prev, [bufFront]: zoom },
    );
  }

  const finishZoomCommit = useCallback(
    (pc: NonNullable<typeof pendingCommit.current>) => {
      if (pendingCommit.current !== pc) return;
      pendingCommit.current = null;
      if (commitFailsafeRef.current) clearTimeout(commitFailsafeRef.current);
      commitFailsafeRef.current = null;
      const target = pc.target;
      const base = pageBaseRef.current;
      const baseOk = base !== null && base.key === baseKeyRef.current;
      // Keep the viewport-centre page point fixed across the swap.
      const vp = viewportRef.current;
      let pan: { x: number; y: number } | null = null;
      if (baseOk && vp && zoomRef.current > 0) {
        const cx = vp.clientWidth / 2;
        const cy = vp.clientHeight / 2;
        const curW = base.w * zoomRef.current;
        const curH = base.h * zoomRef.current;
        const ax = (cx - panRef.current.x) / curW;
        const ay = (cy - panRef.current.y) / curH;
        pan = { x: cx - ax * base.w * target, y: cy - ay * base.h * target };
      }
      // Synthesise the post-commit page size so the region overlay and
      // saved-view anchor stay live without waiting for another render.
      if (baseOk) {
        const nw = base.w * target;
        const nh = base.h * target;
        setPageSize({
          key: `${urlRef.current}#${pageRef.current}@${target}#${rotationRef.current}`,
          w: nw,
          h: nh,
        });
        onPageSizeRef.current?.(nw, nh);
      }
      setBufFront(pc.backId);
      if (pan) onPanChangeRef.current(pan);
      onZoomChangeRef.current(target);

      const g = zoomGesture.current;
      if (g) {
        const ratio = target / g.renderZoom;
        g.ox *= ratio;
        g.oy *= ratio;
        g.renderZoom = target;
        const previewTarget = clampZoom(g.target);
        setZoomPreview(
          previewTarget === target
            ? null
            : { s: previewTarget / target, z: previewTarget, ox: g.ox, oy: g.oy },
        );
      } else {
        setZoomPreview(null);
      }
    },
    [clampZoom],
  );

  const commitZoomGesture = useCallback(() => {
    const g = zoomGesture.current;
    zoomGesture.current = null;
    if (!g) return;
    const priorPending = pendingCommit.current;
    // If the zoom changed through another path (saved view, Full
    // page, Zoom question, pinch) while previewing, that wins.
    if (!priorPending && g.startZoom !== zoomRef.current) {
      setZoomPreview(null);
      return;
    }
    const target = clampZoom(g.target);
    // Hand the target to the hidden buffer: it renders offscreen while
    // the CSS preview keeps the view looking zoomed, and the swap
    // happens in its render callback — no flash and no snap-back.
    const back: "a" | "b" =
      priorPending?.backId ?? (bufFrontRef.current === "a" ? "b" : "a");
    const pc = {
      target,
      startZoom: priorPending?.startZoom ?? g.startZoom,
      backId: back,
      baseKey: baseKeyRef.current,
    };
    pendingCommit.current = pc;
    if (
      bufScaleRef.current[back] === target &&
      bufRenderedRef.current[back] === target
    ) {
      finishZoomCommit(pc);
      return;
    }
    bufScaleRef.current = { ...bufScaleRef.current, [back]: target };
    setBufScale((prev) => ({ ...prev, [back]: target }));
    // Failsafe: if the back render never completes, commit directly.
    if (commitFailsafeRef.current) clearTimeout(commitFailsafeRef.current);
    commitFailsafeRef.current = setTimeout(() => {
      if (pendingCommit.current !== pc || pc.baseKey !== baseKeyRef.current) return;
      commitFailsafeRef.current = null;
      pendingCommit.current = null;
      setZoomPreview(null);
      const vp = viewportRef.current;
      zoomAtPointRef.current(
        target,
        vp ? vp.clientWidth / 2 : 0,
        vp ? vp.clientHeight / 2 : 0,
      );
    }, 2500);
  }, [clampZoom, finishZoomCommit]);

  const showZoomPreview = useCallback(
    (g: NonNullable<typeof zoomGesture.current>) => {
      const t = clampZoom(g.target);
      setZoomPreview({ s: t / g.renderZoom, z: t, ox: g.ox, oy: g.oy });
      if (g.timer) clearTimeout(g.timer);
      g.timer = setTimeout(commitZoomGesture, 120);
    },
    [clampZoom, commitZoomGesture],
  );

  // Begin a centre-anchored zoom gesture if none is in flight,
  // returning it for the caller to update. The gesture anchors on the
  // page point under the viewport centre at gesture start.
  const beginZoomGesture = useCallback(() => {
    const vp = viewportRef.current;
    if (!vp) return null;
    let g = zoomGesture.current;
    const logicalZoom = pendingCommit.current?.target ?? zoomRef.current;
    if (!g || g.startZoom !== logicalZoom) {
      g = {
        startZoom: logicalZoom,
        renderZoom: zoomRef.current,
        wheelDelta: 0,
        target: logicalZoom,
        ox: vp.clientWidth / 2 - panRef.current.x,
        oy: vp.clientHeight / 2 - panRef.current.y,
        timer: null,
      };
      zoomGesture.current = g;
    }
    return g;
  }, []);

  // Step zoom keeping the viewport centre stationary — the page
  // content under the middle of the screen stays put while the page
  // grows or shrinks around it. Rapid clicks accumulate into one
  // previewed gesture instead of re-rendering per click.
  const zoomStep = useCallback(
    (delta: number) => {
      const g = beginZoomGesture();
      if (!g) {
        const vp = viewportRef.current;
        zoomAtPointRef.current(
          zoomRef.current + delta,
          vp ? vp.clientWidth / 2 : 0,
          vp ? vp.clientHeight / 2 : 0,
        );
        return;
      }
      g.target += delta;
      showZoomPreview(g);
    },
    [beginZoomGesture, showZoomPreview],
  );

  // Trackpad pinch arrives as Ctrl+wheel, which the browser would
  // otherwise treat as page zoom. React's synthetic onWheel is passive
  // and cannot preventDefault, so listen natively. Zoom anchors on the
  // viewport centre. During the gesture only a CSS-scale preview is
  // shown — committing every wheel event would trigger a pdf.js
  // re-render per event and flicker — and the real zoom is applied
  // once the events pause.
  useEffect(() => {
    const el = viewportRef.current?.closest<HTMLElement>('[data-testid="pdf-pane"]');
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault();
        // Trackpad pinch → zoom gesture (see comment above).
        const g = beginZoomGesture();
        if (!g) return;
        g.wheelDelta += e.deltaY;
        g.target = g.startZoom * Math.exp(-g.wheelDelta * 0.01);
        showZoomPreview(g);
        return;
      }
      if (disabledRef.current) return;
      // When the whole page already fits inside the viewport there is
      // nothing to pan: leave the event alone so normal browser scrolling
      // keeps working instead of trapping the user (WCAG 2.1.1 no-keyboard-
      // trap companion to the pointer behavior).
      const vp = viewportRef.current;
      const size = pageSizeRef.current;
      if (
        vp &&
        !zoomGesture.current &&
        size &&
        size.w <= vp.clientWidth &&
        size.h <= vp.clientHeight
      ) {
        return;
      }
      e.preventDefault();
      // Plain wheel / two-finger trackpad scroll pans the page. The
      // delta already encodes scroll direction, so subtract it: content
      // follows the fingers on macOS natural scrolling and wheel-down
      // reveals lower content elsewhere.
      const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 800 : 1;
      onPanChangeRef.current({
        x: panRef.current.x - e.deltaX * unit,
        y: panRef.current.y - e.deltaY * unit,
      });
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => {
      el.removeEventListener("wheel", onWheel);
      const g = zoomGesture.current;
      if (g?.timer) clearTimeout(g.timer);
    };
    // Mount-once: all mutable inputs are read through refs or stable
    // callbacks.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    // Only trust measurements for the current render key — dimensions
    // from a previous page/document/rotation must not drive the wheel
    // pass-through decision while the new render is pending or failed.
    pageSizeRef.current =
      pageSize && pageSize.key === renderKey
        ? { w: pageSize.w, h: pageSize.h }
        : null;
  }, [pageSize, renderKey]);

  // Render callback shared by both buffers. The front buffer reports
  // page geometry as before; the back buffer's render completing means
  // the pending zoom bitmap is ready, so it is promoted to front and
  // the zoom/pan commit lands in the same frame — no repaint flash.
  const handlePageRender = useCallback(
    (
      id: "a" | "b",
      pageObj: { width: number; height: number },
      renderedScale: number,
      renderedBaseKey: string,
    ) => {
      if (renderedBaseKey !== baseKeyRef.current) return;
      if (bufScaleRef.current[id] === renderedScale) {
        bufRenderedRef.current[id] = renderedScale;
      }
      // react-pdf's page callback reports viewport dimensions already
      // scaled by the scale prop — do not multiply by zoom again.
      let w = pageObj.width;
      let h = pageObj.height;
      if (rotation % 180 !== 0) {
        [w, h] = [h, w];
      }
      if (id === bufFrontRef.current) {
        setPageSize({ key: renderKey, w, h });
        setPageBase({ key: baseKey, w: w / zoom, h: h / zoom });
        onPageSize?.(w, h);
        return;
      }
      const p = pendingCommit.current;
      if (!p || p.backId !== id || p.startZoom !== zoomRef.current) return;
      if (renderedScale !== p.target) return;
      finishZoomCommit(p);
    },
    [rotation, renderKey, baseKey, zoom, onPageSize, finishZoomCommit],
  );
  const onRenderA = useCallback(
    (pageObj: { width: number; height: number }) =>
      handlePageRender("a", pageObj, bufScale.a, baseKey),
    [handlePageRender, bufScale.a, baseKey],
  );
  const onRenderB = useCallback(
    (pageObj: { width: number; height: number }) =>
      handlePageRender("b", pageObj, bufScale.b ?? 0, baseKey),
    [handlePageRender, bufScale.b, baseKey],
  );

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (disabled || e.button !== 0) return;
    // Interactive overlays inside the viewport (the single-pointer pan
    // pad) must not start a drag — pointer capture would retarget their
    // click away and a slight movement would double-pan.
    if (e.target instanceof HTMLElement && e.target.closest("button, a, input, select, textarea")) {
      return;
    }
    // Actual text spans (never the layer container, which covers the
    // whole page): let the browser select text instead of panning.
    // The container itself is pointer-events:none (see index.css), so
    // scans without embedded text pan exactly as before. Keyboard and
    // pan-pad panning remain available regardless.
    if (
      e.target instanceof HTMLElement &&
      e.target.tagName === "SPAN" &&
      e.target.closest(".react-pdf__Page__textContent")
    ) {
      return;
    }
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      // Synthetic or already-released pointers have nothing to capture.
    }
    pointersRef.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointersRef.current.size === 1) {
      dragRef.current = {
        startX: e.clientX,
        startY: e.clientY,
        panX: pan.x,
        panY: pan.y,
      };
      return;
    }
    if (pointersRef.current.size !== 2) return;
    dragRef.current = null;
    const [a, b] = [...pointersRef.current.values()];
    const rect = viewportRef.current?.getBoundingClientRect();
    const midX = (a.x + b.x) / 2 - (rect?.left ?? 0);
    const midY = (a.y + b.y) / 2 - (rect?.top ?? 0);
    // Zoom anchors on the viewport centre so the content under the
    // middle of the screen stays put; the midpoint delta still pans.
    const cx = rect ? rect.width / 2 : 0;
    const cy = rect ? rect.height / 2 : 0;
    const dist = Math.hypot(a.x - b.x, a.y - b.y);
    let anchorX = 0.5;
    let anchorY = 0.5;
    let baseW = 0;
    let baseH = 0;
    if (pageBase && pageBase.key === baseKey && zoom > 0) {
      baseW = pageBase.w;
      baseH = pageBase.h;
      anchorX = (cx - pan.x) / (baseW * zoom);
      anchorY = (cy - pan.y) / (baseH * zoom);
    }
    pinchRef.current = {
      dist,
      zoom,
      panX: pan.x,
      panY: pan.y,
      startMidX: midX,
      startMidY: midY,
      anchorX,
      anchorY,
      baseW,
      baseH,
      cx,
      cy,
    };
  };
  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const ptr = pointersRef.current.get(e.pointerId);
    if (ptr) {
      ptr.x = e.clientX;
      ptr.y = e.clientY;
    }
    const pinch = pinchRef.current;
    if (pinch && pointersRef.current.size >= 2) {
      const [a, b] = [...pointersRef.current.values()];
      const dist = Math.hypot(a.x - b.x, a.y - b.y);
      if (dist <= 0 || pinch.dist <= 0) return;
      const newZoom = clampZoom(pinch.zoom * (dist / pinch.dist));
      const rect = viewportRef.current?.getBoundingClientRect();
      const midX = (a.x + b.x) / 2 - (rect?.left ?? 0);
      const midY = (a.y + b.y) / 2 - (rect?.top ?? 0);
      if (pinch.baseW > 0 && pinch.baseH > 0) {
        onPanChange({
          x:
            pinch.cx -
            pinch.anchorX * pinch.baseW * newZoom +
            (midX - pinch.startMidX),
          y:
            pinch.cy -
            pinch.anchorY * pinch.baseH * newZoom +
            (midY - pinch.startMidY),
        });
      } else {
        onPanChange({
          x: pinch.panX + (midX - pinch.startMidX),
          y: pinch.panY + (midY - pinch.startMidY),
        });
      }
      const pending = zoomGesture.current;
      if (pending?.timer) clearTimeout(pending.timer);
      zoomGesture.current = null;
      pendingCommit.current = null;
      if (commitFailsafeRef.current) clearTimeout(commitFailsafeRef.current);
      commitFailsafeRef.current = null;
      setZoomPreview(null);
      onZoomChange(newZoom);
      return;
    }
    const d = dragRef.current;
    if (!d) return;
    onPanChange({ x: d.panX + (e.clientX - d.startX), y: d.panY + (e.clientY - d.startY) });
  };
  const onPointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    pointersRef.current.delete(e.pointerId);
    if (pointersRef.current.size < 2) pinchRef.current = null;
    if (pointersRef.current.size === 1) {
      // Resume panning with the remaining finger from the current view.
      const [, remaining] = [...pointersRef.current.entries()][0];
      dragRef.current = {
        startX: remaining.x,
        startY: remaining.y,
        panX: pan.x,
        panY: pan.y,
      };
    } else if (pointersRef.current.size === 0) {
      dragRef.current = null;
    }
  };

  const pages = numPages ?? null;
  const canPrev = pages === null || page > 1;
  const canNext = pages === null || page < pages;

  // Clip the transformed page in its own box as well as through the
  // viewport's overflow. The two are visually equivalent, but the explicit
  // clip lets accessibility inspection tools model the real painted bounds
  // of the large panned page instead of treating its clipped off-viewport
  // geometry as overlapping neighboring controls. Negative/out-of-range
  // insets are clamped away: the page has no painted content outside its own
  // box. During a transient CSS zoom preview the transform origin makes the
  // inverse mapping non-linear; viewport overflow remains the visual clip
  // for that brief gesture state.
  let pdfClipPath: string | undefined;
  if (
    !zoomPreview &&
    pageSize &&
    pageSize.key === renderKey &&
    viewportSize.w > 0 &&
    viewportSize.h > 0
  ) {
    const top = Math.max(0, -pan.y);
    const right = Math.max(0, pageSize.w - (viewportSize.w - pan.x));
    const bottom = Math.max(0, pageSize.h - (viewportSize.h - pan.y));
    const left = Math.max(0, -pan.x);
    pdfClipPath = `inset(${top}px ${right}px ${bottom}px ${left}px)`;
  }
  // During a previewed zoom gesture the label and button states track
  // the preview target; only the PDF re-render waits for the debounce.
  const viewZoom = zoomPreview?.z ?? zoom;

  // Keep the parent apprised of the on-screen zoom: a previewed gesture
  // shows its target before the commit lands, and consumers persisting
  // or remembering the view must not read the stale committed value.
  useEffect(() => {
    onViewZoomRef.current?.(viewZoom);
  }, [viewZoom]);

  // Keyboard operation (WCAG 2.1.1): the viewport is focusable and pans
  // with arrows — small steps plain, large steps with Shift — plus
  // PageUp/PageDown; Home resets the pan offset to the page origin,
  // +/- zoom, and 0 frames the question when that action is available.
  // Handled keys stop propagating so workspace shortcuts
  // (e.g. grading's ArrowRight = next submission) do not fire while the
  // learner or staff member is panning inside the viewer.
  const PAN_STEP = 40;
  const PAN_STEP_LARGE = 200;
  const onViewerKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (disabled) return;
    // Never hijack browser/system shortcuts (Ctrl/⌘+± zoom, Alt+arrows
    // history navigation, Ctrl/⌘+Home). Shift alone is allowed: it is
    // the intentional large-step modifier and is inherent in +/_.
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const large = e.shiftKey;
    const step = large ? PAN_STEP_LARGE : PAN_STEP;
    let dx = 0;
    let dy = 0;
    switch (e.key) {
      case "ArrowLeft":
        dx = step;
        break;
      case "ArrowRight":
        dx = -step;
        break;
      case "ArrowUp":
        dy = step;
        break;
      case "ArrowDown":
      case "PageDown":
        dy = -(e.key === "PageDown" ? PAN_STEP_LARGE : step);
        break;
      case "PageUp":
        dy = PAN_STEP_LARGE;
        break;
      case "Home":
        e.preventDefault();
        e.stopPropagation();
        onPanChange({ x: 0, y: 0 });
        return;
      case "+":
      case "=":
        e.preventDefault();
        e.stopPropagation();
        zoomStep(ZOOM_STEP);
        return;
      case "-":
      case "_":
        e.preventDefault();
        e.stopPropagation();
        zoomStep(-ZOOM_STEP);
        return;
      case "0":
        if (!onZoomQuestion) return;
        e.preventDefault();
        e.stopPropagation();
        onZoomQuestion();
        return;
      default:
        return;
    }
    e.preventDefault();
    e.stopPropagation();
    onPanChange({ x: panRef.current.x + dx, y: panRef.current.y + dy });
  };

  // Single-pointer pan controls (WCAG 2.5.7): dragging must not be the
  // only way to pan. A compact directional pad floats over the viewport.
  const panBy = (dx: number, dy: number) =>
    onPanChange({ x: panRef.current.x + dx, y: panRef.current.y + dy });
  // WCAG 2.5.8 / 1.4.11: fixed 28×28px hit targets (above the 24×24
  // minimum, larger because these are repetitive precision controls)
  // with a solid, full-contrast surface in every state — never
  // dependent on hover/focus opacity.
  const panPadClass =
    "flex h-7 w-7 items-center justify-center border-slate-400 bg-white px-0 py-0 text-sm leading-none text-slate-900 shadow-sm hover:bg-slate-100";
  const [helpOpen, setHelpOpen] = useState(false);

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="pdf-pane">
      <div
        className="flex flex-wrap items-center gap-2 border-b border-slate-200 bg-white px-3 py-2 text-sm"
        role="toolbar"
        aria-label="PDF controls"
      >
        <Button
          variant="secondary"
          size="sm"
          aria-label="Previous page"
          disabled={disabled || !canPrev}
          onClick={() => onPageChange(page - 1)}
        >
          ‹
        </Button>
        <label className="flex items-center gap-1">
          <span className="sr-only">Page</span>
          <input
            type="number"
            aria-label="Page number"
            min={1}
            max={pages ?? undefined}
            value={page}
            disabled={disabled}
            onChange={(e) => {
              const n = Number(e.target.value);
              if (Number.isInteger(n) && n >= 1 && (pages === null || n <= pages)) {
                onPageChange(n);
              }
            }}
            className="w-14 rounded border border-slate-300 px-1 py-1 text-center focus-visible:outline-2 focus-visible:outline-sky-600"
          />
          {pages !== null && <span className="text-slate-600">/ {pages}</span>}
        </label>
        <Button
          variant="secondary"
          size="sm"
          aria-label="Next page"
          disabled={disabled || !canNext}
          onClick={() => onPageChange(page + 1)}
        >
          ›
        </Button>
        <span className="mx-1 h-5 w-px bg-slate-200" aria-hidden="true" />
        <Button
          variant="secondary"
          size="sm"
          aria-label="Zoom out"
          disabled={disabled || viewZoom <= MIN_ZOOM}
          onClick={() => zoomStep(-ZOOM_STEP)}
        >
          −
        </Button>
        <span className="w-12 text-center text-slate-600" aria-live="polite">
          {Math.round(viewZoom * 100)}%
        </span>
        <Button
          variant="secondary"
          size="sm"
          aria-label="Zoom in"
          disabled={disabled || viewZoom >= MAX_ZOOM}
          onClick={() => zoomStep(ZOOM_STEP)}
        >
          +
        </Button>
        {toolbarActions}
        <Button
          variant="secondary"
          size="sm"
          aria-label="Rotate 90 degrees"
          disabled={disabled || rotateDisabled}
          onClick={onRotate}
        >
          Rotate
        </Button>
        <NewTabLink
          href={url}
          aria-label="Open PDF in a new tab — your browser's built-in viewer may be more accessible for reading document text"
          className="text-xs"
        >
          Open PDF
        </NewTabLink>
        {toolbarEnd ? (
          <div className="ml-auto flex min-w-0 flex-wrap items-center gap-2">
            {toolbarEnd}
          </div>
        ) : null}
      </div>

      {/* The min-height floor must live on this viewport, not the embedder
          shell: below lg the embedders' shells are auto-height, so the
          percentage chain down to h-full is indefinite and flex-1 min-h-0
          collapses to zero. Intrinsic min-height sizes bottom-up regardless.
          lg:min-h-0 preserves the dense shell's shrink behavior at lg, where
          the shell height is definite. Coupled to the lg-gated embedder
          shells in GradingPage/LearnerExamPage. */}
      <div
        ref={(el) => {
          viewportRef.current = el;
          if (innerViewportRef) innerViewportRef.current = el;
        }}
        className="relative min-h-[24rem] flex-1 touch-none overflow-hidden bg-slate-100 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-sky-600 lg:min-h-0"
        tabIndex={0}
        role="group"
        aria-label={viewerLabel}
        onKeyDown={onViewerKeyDown}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        data-testid="pdf-viewport"
        data-render-complete={pageSize?.key === renderKey ? "true" : undefined}
      >
        {loadError && loadError.url === url ? (
          <div className="flex h-full items-center justify-center p-6 text-center text-sm text-red-700">
            {loadError.message}
          </div>
        ) : (
          <Document
            file={url}
            // suspense=false keeps pdf.js load failures inside the
            // component (error prop + onLoadError); with the default
            // suspense mode react-pdf rethrows the rejection during
            // render and it escapes to the route error boundary.
            suspense={false}
            onLoadSuccess={(doc) => {
              setLoadError(null);
              onNumPages?.(doc.numPages);
            }}
            onLoadError={() => {
              setLoadError({
                url,
                message: "The PDF could not be loaded. It may be missing or corrupt.",
              });
              onLoadError?.();
            }}
            loading={
              <div className="flex h-full items-center justify-center text-sm text-slate-600">
                Loading PDF…
              </div>
            }
            error={
              <div className="flex h-full items-center justify-center p-6 text-center text-sm text-red-700">
                The PDF could not be loaded. It may be missing or corrupt.
              </div>
            }
          >
            <div
              className="absolute left-0 top-0 will-change-transform"
              data-testid="pdf-transform"
              style={{
                transform: `translate(${pan.x}px, ${pan.y}px)${
                  zoomPreview ? ` scale(${zoomPreview.s})` : ""
                }`,
                transformOrigin: zoomPreview
                  ? `${zoomPreview.ox}px ${zoomPreview.oy}px`
                  : undefined,
                clipPath: pdfClipPath,
              }}
            >
              {(["a", "b"] as const).map((id) => {
                const scale = id === "a" ? bufScale.a : bufScale.b;
                if (scale === null) return null;
                const front = bufFront === id;
                return (
                  <Page
                    key={id}
                    {...{ bufferId: id }}
                    pageNumber={page}
                    scale={scale}
                    rotate={rotation}
                    renderAnnotationLayer={false}
                    // The text layer is the document's screen-reader
                    // representation for PDFs with embedded text.
                    // Rendered only in the front buffer: the hidden
                    // buffer is display:none yet shares pdf.js
                    // marked-content IDs that aria-owns references
                    // could resolve to hidden content. Scanned
                    // handwriting has no embedded text, so nothing
                    // extra renders there.
                    renderTextLayer={front}
                    onRenderSuccess={id === "a" ? onRenderA : onRenderB}
                    className={front ? undefined : "hidden"}
                    loading={
                      front ? (
                        <div className="flex h-40 w-64 items-center justify-center text-sm text-slate-600">
                          Rendering page…
                        </div>
                      ) : null
                    }
                    error={
                      front ? (
                        <div className="flex h-40 w-64 items-center justify-center p-4 text-center text-sm text-red-700">
                          This page could not be rendered.
                        </div>
                      ) : null
                    }
                  />
                );
              })}
              {regionRects && regionRects.length > 0 && pageSize && pageSize.key === renderKey
                ? regionRects.map((rect, i) => {
                    const [rx, ry, rw, rh] = rotateRegionRect(rect, rotation);
                    return (
                      <div
                        key={i}
                        data-testid="region-rect"
                        className="pointer-events-none absolute border-2 border-dashed border-sky-500 bg-sky-400/10"
                        style={{
                          left: rx * pageSize.w,
                          top: ry * pageSize.h,
                          width: rw * pageSize.w,
                          height: rh * pageSize.h,
                        }}
                      />
                    );
                  })
                : null}
            </div>
          </Document>
        )}
        {disabled ? null : (
          <div className="absolute bottom-2 left-2 grid grid-cols-3 gap-0.5">
            <span />
            <Button
              variant="secondary"
              size="xs"
              aria-label="Pan up"
              disabled={disabled}
              onClick={() => panBy(0, PAN_STEP)}
              className={panPadClass}
            >
              ↑
            </Button>
            <span />
            <Button
              variant="secondary"
              size="xs"
              aria-label="Pan left"
              disabled={disabled}
              onClick={() => panBy(PAN_STEP, 0)}
              className={panPadClass}
            >
              ←
            </Button>
            <Button
              variant="secondary"
              size="xs"
              aria-label="Pan down"
              disabled={disabled}
              onClick={() => panBy(0, -PAN_STEP)}
              className={panPadClass}
            >
              ↓
            </Button>
            <Button
              variant="secondary"
              size="xs"
              aria-label="Pan right"
              disabled={disabled}
              onClick={() => panBy(-PAN_STEP, 0)}
              className={panPadClass}
            >
              →
            </Button>
          </div>
        )}
        <p className="sr-only">
          Keyboard: arrow keys pan the page, Shift plus arrow keys pan
          faster, Page Up and Page Down move vertically, Home resets the
          view to the page origin, plus and minus zoom
          {onZoomQuestion ? ", and zero zooms to the question" : ""}.
        </p>
        {disabled ? null : (
          <div className="absolute bottom-2 right-2 flex max-w-[calc(100%-7rem)] flex-col items-end gap-1.5">
            {helpOpen ? (
              <div
                id="pdf-pane-keyboard-help"
                className="max-w-xs rounded border border-slate-300 bg-white p-2.5 text-xs text-slate-700 shadow-md"
              >
                <p className="font-medium text-slate-900">Keyboard controls</p>
                <ul className="mt-1 list-disc space-y-0.5 pl-4">
                  <li>Arrow keys pan the page; hold Shift to pan faster.</li>
                  <li>Page Up and Page Down move vertically.</li>
                  <li>Home resets the view to the page origin.</li>
                  <li>Plus and minus zoom in and out.</li>
                  {onZoomQuestion ? (
                    <li>Zero zooms to the current question.</li>
                  ) : null}
                </ul>
              </div>
            ) : null}
            <div className="flex items-center gap-1.5">
              <p className="pointer-events-none rounded border border-slate-300 bg-white px-2 py-1 text-xs text-slate-700 shadow-sm">
                Focus viewer, then arrows pan · +/− zoom
                {onZoomQuestion ? " · 0 question" : ""}
              </p>
              <Button
                variant="secondary"
                size="sm"
                aria-expanded={helpOpen}
                aria-controls="pdf-pane-keyboard-help"
                onClick={() => setHelpOpen((open) => !open)}
                className="bg-white text-xs shadow-sm"
              >
                Keyboard help
              </Button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export default PdfPane;