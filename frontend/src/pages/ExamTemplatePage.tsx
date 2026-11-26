import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  examTemplatePageImageUrl,
  getCourse,
  getExamTemplate,
  getOutline,
  previewExamTemplateCrops,
  updateExamTemplateRevisionForm,
  uploadExamTemplate,
  type CropPreviewResponse,
  type ExamRegion,
  type InkVariant,
  type ExamTemplate,
  type OutlineQuestion,
} from "../api/client";
import { FilePicker } from "../components/FilePicker";
import { InkToggle } from "../components/InkToggle";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";

type RegionDraft = ExamRegion & { id: number };
type Rect = [number, number, number, number];
type Point = { x: number; y: number };
type Edge = "n" | "s" | "e" | "w" | "ne" | "nw" | "se" | "sw";
type Gesture =
  | { mode: "draw"; start: Point }
  | { mode: "resize"; id: number; edge: Edge; start: Point; orig: Rect };

const MIN_REGION = 0.005;

// Zoom bounds mirror the grading PDF viewer (PdfPane), except the
// floor is 100% — the template page never renders smaller than fit.
const MIN_ZOOM = 1;
const MAX_ZOOM = 4;
const ZOOM_STEP = 0.25;

function clampZoom(z: number): number {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Math.round(z * 100) / 100));
}

function clamp01(v: number): number {
  return Math.min(1, Math.max(0, v));
}

/** Resize ``orig`` by dragging ``edge``; ``dx``/``dy`` are normalized deltas. */
function applyResize(orig: Rect, edge: Edge, dx: number, dy: number): Rect {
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

export function ExamTemplatePage() {
  usePageTitle("Exam template");
  const { courseId, assignmentId } = useParams<{
    courseId: string;
    assignmentId: string;
  }>();
  const aid = Number(assignmentId);
  const [isInstructor, setIsInstructor] = useState(false);
  const [template, setTemplate] = useState<ExamTemplate | null>(null);
  const [missing, setMissing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || !aid) return;
    try {
      const [course, tpl] = await Promise.all([
        getCourse(courseId),
        getExamTemplate(courseId, aid),
      ]);
      setIsInstructor(course.role === "instructor");
      setTemplate(tpl);
      setMissing(false);
      setError(null);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        setMissing(true);
        try {
          const course = await getCourse(courseId);
          setIsInstructor(course.role === "instructor");
        } catch {
          /* role stays false */
        }
        setError(null);
        return;
      }
      if (e instanceof ApiError && e.status === 403) {
        setIsInstructor(false);
        setError("Only course instructors can manage exam templates.");
        return;
      }
      setError(e instanceof Error ? e.message : "Failed to load template.");
    }
  }, [courseId, aid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  if (error && !missing && !template) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!missing && !template && !error) {
    return <LoadingState label="Loading exam template…" />;
  }

  return (
    <div className="space-y-6">
      <div>
        <Link
          to={`/courses/${courseId}`}
          className="text-sm text-sky-700 hover:underline"
        >
          ← Assignments
        </Link>
        <div className="flex items-center justify-between">
          <h1 className="mt-2 text-2xl font-bold">Exam template</h1>
          <Link
            to={`/courses/${courseId}/assignments/${aid}/scan-batches`}
            className="rounded bg-sky-600 px-3 py-1.5 text-sm text-white hover:bg-sky-700"
          >
            Scan batches →
          </Link>
        </div>
        <p className="mt-1 text-sm text-slate-600">
          Configure the blank exam PDF, identity and per-question regions,
          and crop alignment for uploaded scans. Each save creates a new
          immutable revision.
        </p>
      </div>

      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}

      {missing ? (
        <UploadPanel
          courseId={courseId!}
          aid={aid}
          canEdit={isInstructor}
          onUploaded={() => void load()}
        />
      ) : template ? (
        <TemplateEditor
          courseId={courseId!}
          aid={aid}
          template={template}
          canEdit={isInstructor}
          onChanged={(t) => {
            setTemplate(t);
            void load();
          }}
        />
      ) : null}
    </div>
  );
}

function UploadPanel({
  courseId,
  aid,
  canEdit,
  onUploaded,
}: {
  courseId: string;
  aid: number;
  canEdit: boolean;
  onUploaded: () => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      await uploadExamTemplate(courseId, aid, file);
      onUploaded();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Upload failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="max-w-xl space-y-3 rounded-lg border border-slate-200 bg-white p-4">
      <h2 className="font-semibold">Upload blank template</h2>
      {canEdit ? (
        <>
          <FilePicker
            accept="application/pdf,.pdf"
            ariaLabel="Blank template PDF"
            label="Choose blank template PDF"
            fileName={file?.name}
            onChange={(files) => setFile(files[0] ?? null)}
          />
          <button
            type="button"
            disabled={!file || busy}
            onClick={() => void submit()}
            className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
          >
            {busy ? "Uploading…" : "Upload template"}
          </button>
          {error ? (
            <p role="alert" className="text-sm text-red-700">
              {error}
            </p>
          ) : null}
        </>
      ) : (
        <EmptyState
          title="No template configured"
          description="An instructor must upload a blank exam PDF before uploaded scans can be matched."
        />
      )}
    </section>
  );
}

function TemplateEditor({
  courseId,
  aid,
  template,
  canEdit,
  onChanged,
}: {
  courseId: string;
  aid: number;
  template: ExamTemplate;
  canEdit: boolean;
  onChanged: (t: ExamTemplate) => void;
}) {
  const rev = template.current_revision!;
  const revRegions = (rev.regions ?? []) as ExamRegion[];
  const revSettings = (rev.settings ?? {}) as { rotation_degrees?: number };
  const [page, setPage] = useState(0);
  const [regions, setRegions] = useState<RegionDraft[]>(() =>
    revRegions.map((r, i) => ({ ...r, id: i })),
  );
  const [kind, setKind] = useState<ExamRegion["kind"]>("name");
  // Leaf questions eligible for question regions (only leaves are graded).
  const [leafQuestions, setLeafQuestions] = useState<OutlineQuestion[]>([]);
  const [regionQuestionId, setRegionQuestionId] = useState<number | null>(null);
  const [rotation, setRotation] = useState(revSettings.rotation_degrees ?? 0);
  const nextIdRef = useRef(regions.length);
  const [newPdf, setNewPdf] = useState<File | null>(null);
  const [scanFile, setScanFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<CropPreviewResponse | null>(null);
  const [previewInk, setPreviewInk] = useState<InkVariant>("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const gestureRef = useRef<Gesture | null>(null);
  const [draftRect, setDraftRect] = useState<Rect | null>(null);
  const [zoom, setZoom] = useState(1);
  // Each page image's rendered size at zoom 1, measured from the
  // natural pixel size capped at the scroll container's content width
  // (what `max-w-full` produces). Keyed by image URL so revisiting a
  // page restores its size instantly and a page change never applies
  // stale dimensions to a different page's image.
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

  const imageUrl = examTemplatePageImageUrl(courseId, aid, rev.id, page);

  useEffect(() => {
    if (!canEdit || !courseId || !aid) return;
    let cancelled = false;
    getOutline(courseId, aid)
      .then((outline) => {
        if (cancelled) return;
        const all = outline.questions;
        const leaves = all.filter(
          (q) => !all.some((c) => c.parent_id === q.id),
        );
        setLeafQuestions(leaves);
        setRegionQuestionId((cur) => cur ?? leaves[0]?.id ?? null);
      })
      .catch(() => {
        /* Question regions are optional; drawing name/ID still works. */
      });
    return () => {
      cancelled = true;
    };
  }, [canEdit, courseId, aid]);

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

  const questionTitle = (id: number | undefined) =>
    leafQuestions.find((q) => q.id === id)?.title ?? `Q${id ?? "?"}`;

  function toNormPoint(clientX: number, clientY: number): Point {
    const img = imgRef.current!;
    const r = img.getBoundingClientRect();
    return {
      x: clamp01((clientX - r.left) / r.width),
      y: clamp01((clientY - r.top) / r.height),
    };
  }

  function onGestureMove(e: MouseEvent) {
    const g = gestureRef.current;
    if (!g || !imgRef.current) return;
    const cur = toNormPoint(e.clientX, e.clientY);
    if (g.mode === "draw") {
      const x = Math.min(g.start.x, cur.x);
      const y = Math.min(g.start.y, cur.y);
      setDraftRect([x, y, Math.abs(cur.x - g.start.x), Math.abs(cur.y - g.start.y)]);
    } else {
      const dx = cur.x - g.start.x;
      const dy = cur.y - g.start.y;
      const id = g.id;
      const orig = g.orig;
      const edge = g.edge;
      setRegions((rs) =>
        rs.map((r) =>
          r.id === id ? { ...r, rect: applyResize(orig, edge, dx, dy) } : r,
        ),
      );
    }
  }

  function onGestureUp(e: MouseEvent) {
    const g = gestureRef.current;
    gestureRef.current = null;
    window.removeEventListener("mousemove", onGestureMove);
    window.removeEventListener("mouseup", onGestureUp);
    document.body.style.userSelect = "";
    if (!g || g.mode !== "draw" || !imgRef.current) {
      setDraftRect(null);
      return;
    }
    const cur = toNormPoint(e.clientX, e.clientY);
    const x = Math.min(g.start.x, cur.x);
    const y = Math.min(g.start.y, cur.y);
    const w = Math.abs(cur.x - g.start.x);
    const h = Math.abs(cur.y - g.start.y);
    setDraftRect(null);
    if (w < MIN_REGION || h < MIN_REGION) return;
    if (kind === "question" && regionQuestionId === null) return;
    const id = nextIdRef.current;
    nextIdRef.current += 1;
    setRegions((rs) => [
      ...rs,
      {
        id,
        kind,
        page,
        rect: [x, y, w, h],
        ...(kind === "question" ? { question_id: regionQuestionId! } : {}),
      },
    ]);
  }

  function beginGesture(g: Gesture, e: React.MouseEvent) {
    if (!canEdit || gestureRef.current) return;
    e.preventDefault();
    e.stopPropagation();
    gestureRef.current = g;
    document.body.style.userSelect = "none";
    window.addEventListener("mousemove", onGestureMove);
    window.addEventListener("mouseup", onGestureUp);
  }

  function onImageMouseDown(e: React.MouseEvent) {
    beginGesture({ mode: "draw", start: toNormPoint(e.clientX, e.clientY) }, e);
  }

  function onRegionResizeStart(region: RegionDraft, edge: Edge, e: React.MouseEvent) {
    beginGesture(
      {
        mode: "resize",
        id: region.id,
        edge,
        start: toNormPoint(e.clientX, e.clientY),
        orig: region.rect,
      },
      e,
    );
  }

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const clean: ExamRegion[] = regions.map((r) => ({
        kind: r.kind,
        page: r.page,
        rect: r.rect,
        ...(r.question_id !== undefined ? { question_id: r.question_id } : {}),
      }));
      await updateExamTemplateRevisionForm(
        courseId,
        aid,
        rev.id,
        { regions: clean, settings: { rotation_degrees: rotation } },
        newPdf,
      );
      onChanged(template);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Save failed.");
    } finally {
      setBusy(false);
    }
  }

  async function runPreview() {
    if (!scanFile) return;
    setBusy(true);
    setError(null);
    try {
      const result = await previewExamTemplateCrops(
        courseId,
        aid,
        rev.id,
        scanFile,
        page,
        // "both" returns plain + enhanced per crop so the toggle below
        // switches instantly without re-uploading the scan.
        "both",
      );
      setPreview(result);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Preview failed.");
    } finally {
      setBusy(false);
    }
  }

  const baseSize = baseSizes[imageUrl];

  return (
    <div className="space-y-4">
      <p className="text-sm text-slate-600">
        Revision {rev.revision} · {rev.page_count} pages
      </p>

      <div className="flex flex-wrap items-center gap-3 text-sm">
        <label>
          Page{" "}
          <select
            value={page}
            onChange={(e) => {
              setPage(Number(e.target.value));
              zoomAnchorRef.current = null;
              setZoom(1);
            }}
            className="rounded border border-slate-300 px-2 py-1"
          >
            {Array.from({ length: rev.page_count }, (_, i) => (
              <option key={i} value={i}>
                {i + 1}
              </option>
            ))}
          </select>
        </label>
        {canEdit ? (
          <label>
            New region kind{" "}
            <select
              value={kind}
              onChange={(e) => setKind(e.target.value as ExamRegion["kind"])}
              className="rounded border border-slate-300 px-2 py-1"
            >
              <option value="name">Name</option>
              <option value="id">ID</option>
              {leafQuestions.length > 0 ? (
                <option value="question">Question</option>
              ) : null}
            </select>
          </label>
        ) : null}
        {canEdit && kind === "question" ? (
          <label>
            Question{" "}
            <select
              value={regionQuestionId ?? ""}
              onChange={(e) => setRegionQuestionId(Number(e.target.value))}
              className="rounded border border-slate-300 px-2 py-1"
            >
              {leafQuestions.map((q) => (
                <option key={q.id} value={q.id}>
                  {q.title}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        {canEdit ? (
          <label>
            Rotation (°){" "}
            <input
              type="number"
              min={-10}
              max={10}
              step={0.5}
              value={rotation}
              onChange={(e) => setRotation(Number(e.target.value))}
              className="w-20 rounded border border-slate-300 px-2 py-1"
            />
          </label>
        ) : null}
        <span className="mx-1 h-5 w-px bg-slate-200" aria-hidden="true" />
        <button
          type="button"
          aria-label="Zoom out"
          disabled={zoom <= MIN_ZOOM}
          onClick={() => zoomStep(-ZOOM_STEP)}
          className="rounded border border-slate-300 px-2 py-1 hover:bg-slate-50 disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-sky-600"
        >
          −
        </button>
        <span className="w-12 text-center text-slate-600" aria-live="polite">
          {Math.round(zoom * 100)}%
        </span>
        <button
          type="button"
          aria-label="Zoom in"
          disabled={zoom >= MAX_ZOOM}
          onClick={() => zoomStep(ZOOM_STEP)}
          className="rounded border border-slate-300 px-2 py-1 hover:bg-slate-50 disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-sky-600"
        >
          +
        </button>
      </div>

      <div
        ref={scrollRef}
        className="overflow-auto rounded-lg border border-slate-200 bg-white p-2"
        data-testid="template-page-viewer"
      >
        <div
          className="relative"
          style={
            baseSize
              ? { width: baseSize.w * zoom, height: baseSize.h * zoom }
              : undefined
          }
        >
          <img
            ref={imgRef}
            key={imageUrl}
            src={imageUrl}
            alt={`Template page ${page + 1}`}
            draggable={false}
            onMouseDown={onImageMouseDown}
            onLoad={measureBase}
            className={
              canEdit ? "block cursor-crosshair select-none" : "block"
            }
            style={
              baseSize
                ? { width: "100%", height: "100%" }
                : { maxWidth: "100%" }
            }
          />
          {draftRect ? (
            <div
              className="pointer-events-none absolute border-2 border-dashed border-sky-400 bg-sky-100/30"
              style={{
                left: `${draftRect[0] * 100}%`,
                top: `${draftRect[1] * 100}%`,
                width: `${draftRect[2] * 100}%`,
                height: `${draftRect[3] * 100}%`,
              }}
            />
          ) : null}
          {regions
            .filter((r) => r.page === page)
            .map((r) => (
              <RegionBox
                key={r.id}
                region={r}
                canEdit={canEdit}
                onRemove={() =>
                  setRegions((rs) => rs.filter((x) => x.id !== r.id))
                }
                onResizeStart={onRegionResizeStart}
              />
            ))}
        </div>
      </div>
      {canEdit ? (
        <p className="text-xs text-slate-500">
          Drag on the page to mark{" "}
          {kind === "question"
            ? `a region for ${questionTitle(regionQuestionId ?? undefined)}`
            : `a ${kind} region`}
          ; drag a region's edges or corners to resize it. Pinch or
          Ctrl/⌘-scroll to zoom and two-finger scroll to pan. Regions are
          stored in normalized coordinates and saved as a new revision.
        </p>
      ) : null}

      {regions.length > 0 ? (
        <ul className="space-y-1 text-sm">
          {regions.map((r) => (
            <li key={r.id} className="flex items-center gap-2">
              <span className="rounded bg-slate-100 px-2 py-0.5">
                {r.kind === "question"
                  ? questionTitle(r.question_id)
                  : r.kind.toUpperCase()}{" "}
                · page {r.page + 1}
              </span>
              <span className="text-slate-500">
                x={r.rect[0].toFixed(3)} y={r.rect[1].toFixed(3)} w=
                {r.rect[2].toFixed(3)} h={r.rect[3].toFixed(3)}
              </span>
              {canEdit ? (
                <button
                  type="button"
                  onClick={() => setRegions((rs) => rs.filter((x) => x.id !== r.id))}
                  className="text-red-700 hover:underline"
                >
                  remove
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-slate-500">No regions marked yet.</p>
      )}

      {canEdit ? (
        <div className="flex flex-wrap items-center gap-3">
          <FilePicker
            accept="application/pdf,.pdf"
            ariaLabel="Replace blank template PDF"
            label="Choose replacement PDF"
            fileName={newPdf?.name}
            onChange={(files) => setNewPdf(files[0] ?? null)}
          />
          <button
            type="button"
            disabled={busy}
            onClick={() => void save()}
            className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
          >
            {busy ? "Saving…" : "Save as new revision"}
          </button>
        </div>
      ) : null}
      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}

      <section className="max-w-xl space-y-3 rounded-lg border border-slate-200 bg-white p-4">
        <h2 className="font-semibold">Preview crops against a scan</h2>
        <p className="text-sm text-slate-600">
          Upload a sample scan PDF to preview the identity crops for page{" "}
          {page + 1} using this revision's regions and rotation.
        </p>
        <FilePicker
          accept="application/pdf,.pdf"
          ariaLabel="Sample scan PDF for crop preview"
          label="Choose sample scan PDF"
          fileName={scanFile?.name}
          onChange={(files) => setScanFile(files[0] ?? null)}
        />
        <div className="flex items-center gap-3">
          <button
            type="button"
            disabled={!scanFile || busy}
            onClick={() => void runPreview()}
            className="rounded bg-slate-700 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            {busy ? "Working…" : "Preview crops"}
          </button>
          {preview ? (
            <InkToggle value={previewInk} onChange={setPreviewInk} />
          ) : null}
        </div>
        {preview ? (
          <div className="flex flex-wrap gap-3">
            {preview.crops.map((c, i) => (
              <figure key={i} className="space-y-1">
                <img
                  src={
                    previewInk === "enhance" && c.image_enhanced
                      ? c.image_enhanced
                      : c.image
                  }
                  alt={`${c.kind} crop`}
                  className="rounded border border-slate-300"
                />
                <figcaption className="text-xs text-slate-500">{c.kind}</figcaption>
              </figure>
            ))}
            {preview.crops.length === 0 ? (
              <p className="text-sm text-slate-500">
                No regions marked on this page.
              </p>
            ) : null}
          </div>
        ) : null}
      </section>
    </div>
  );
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

function RegionBox({
  region,
  canEdit,
  onRemove,
  onResizeStart,
}: {
  region: RegionDraft;
  canEdit: boolean;
  onRemove: () => void;
  onResizeStart: (region: RegionDraft, edge: Edge, e: React.MouseEvent) => void;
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
          <button
            type="button"
            onClick={onRemove}
            className="pointer-events-auto absolute -right-6 -top-6 rounded-full bg-red-600 px-1.5 text-xs text-white"
            aria-label={`Remove ${region.kind} region`}
          >
            ×
          </button>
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
