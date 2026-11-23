import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  batchPageImageUrl,
  deleteScanBatch,
  examTemplatePageImageUrl,
  getCourse,
  getExamTemplate,
  getOutline,
  getScanBatch,
  listScanBatches,
  packetPageImageUrl,
  previewExamTemplateCrops,
  reorderBatchPages,
  reorderPacketPages,
  updateExamTemplateRevisionForm,
  uploadExamTemplate,
  uploadScanBatch,
  type CropPreviewResponse,
  type ExamPacket,
  type ExamRegion,
  type ExamTemplate,
  type OutlineQuestion,
  type ScanBatch,
  type ScanBatchDetail,
} from "../api/client";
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
            to={`/courses/${courseId}/assignments/${aid}/verify-matches`}
            className="rounded bg-sky-600 px-3 py-1.5 text-sm text-white hover:bg-sky-700"
          >
            Verify matches →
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
        <>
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
          <ScanBatchesPanel
            courseId={courseId!}
            aid={aid}
            canEdit={isInstructor}
          />
        </>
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
          <input
            type="file"
            accept="application/pdf,.pdf"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            className="block text-sm"
            aria-label="Blank template PDF"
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
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const gestureRef = useRef<Gesture | null>(null);
  const [draftRect, setDraftRect] = useState<Rect | null>(null);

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
      );
      setPreview(result);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Preview failed.");
    } finally {
      setBusy(false);
    }
  }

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
            onChange={(e) => setPage(Number(e.target.value))}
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
      </div>

      <div className="relative overflow-auto rounded-lg border border-slate-200 bg-white p-2">
        <img
          ref={imgRef}
          key={imageUrl}
          src={imageUrl}
          alt={`Template page ${page + 1}`}
          draggable={false}
          onMouseDown={onImageMouseDown}
          className={canEdit ? "block max-w-full cursor-crosshair select-none" : "block max-w-full"}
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
      {canEdit ? (
        <p className="text-xs text-slate-500">
          Drag on the page to mark{" "}
          {kind === "question"
            ? `a region for ${questionTitle(regionQuestionId ?? undefined)}`
            : `a ${kind} region`}
          ; drag a region's edges or corners to resize it. Regions are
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
          <input
            type="file"
            accept="application/pdf,.pdf"
            onChange={(e) => setNewPdf(e.target.files?.[0] ?? null)}
            className="text-sm"
            aria-label="Replace blank template PDF"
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
        <input
          type="file"
          accept="application/pdf,.pdf"
          onChange={(e) => setScanFile(e.target.files?.[0] ?? null)}
          className="block text-sm"
          aria-label="Sample scan PDF for crop preview"
        />
        <button
          type="button"
          disabled={!scanFile || busy}
          onClick={() => void runPreview()}
          className="rounded bg-slate-700 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
        >
          {busy ? "Working…" : "Preview crops"}
        </button>
        {preview ? (
          <div className="flex flex-wrap gap-3">
            {preview.crops.map((c, i) => (
              <figure key={i} className="space-y-1">
                <img
                  src={c.image}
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


// --- Scan batches and packets (P03-03) ------------------------------------

function ScanBatchesPanel({
  courseId,
  aid,
  canEdit,
}: {
  courseId: string;
  aid: number;
  canEdit: boolean;
}) {
  const [batches, setBatches] = useState<ScanBatch[]>([]);
  const [detail, setDetail] = useState<ScanBatchDetail | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const res = await listScanBatches(courseId, aid);
      setBatches(res.results);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load batches.");
    }
  }, [courseId, aid]);

  useEffect(() => {
    void Promise.resolve().then(refresh);
  }, [refresh]);

  const openBatch = useCallback(
    async (batchId: number) => {
      try {
        setDetail(await getScanBatch(courseId, aid, batchId));
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "Failed to load batch.");
      }
    },
    [courseId, aid],
  );

  const upload = async () => {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const batch = await uploadScanBatch(courseId, aid, file);
      setFile(null);
      await refresh();
      await openBatch(batch.id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Upload failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="rounded-lg border border-slate-200 bg-white p-4">
      <h2 className="text-lg font-semibold">Scan batches</h2>
      <p className="mt-1 text-sm text-slate-600">
        Upload a scanned exam PDF. It is split into fixed-size packets by the
        template page count; the original scan and page order are preserved.
      </p>
      {error ? (
        <p role="alert" className="mt-2 text-sm text-red-700">
          {error}
        </p>
      ) : null}
      {canEdit ? (
        <div className="mt-3 flex items-center gap-2">
          <input
            type="file"
            accept="application/pdf"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            aria-label="Scanned exam batch PDF"
          />
          <button
            type="button"
            disabled={!file || busy}
            onClick={() => void upload()}
            className="rounded bg-sky-600 px-3 py-1 text-sm text-white disabled:opacity-50"
          >
            {busy ? "Uploading…" : "Upload batch"}
          </button>
        </div>
      ) : null}
      <ul className="mt-3 space-y-1 text-sm">
        {batches.map((b) => (
          <li key={b.id}>
            <button
              type="button"
              onClick={() =>
                detail?.id === b.id ? setDetail(null) : void openBatch(b.id)
              }
              aria-expanded={detail?.id === b.id}
              className="text-sky-700 hover:underline"
            >
              {b.original_filename || `Batch ${b.id}`}
            </button>{" "}
            — {b.page_count} pages, {b.packet_count} packets, {b.status}
            {b.error ? ` (${b.error})` : ""}
          </li>
        ))}
        {batches.length === 0 ? (
          <li className="text-slate-500">No batches uploaded yet.</li>
        ) : null}
      </ul>
      {detail ? (
        <BatchDetail
          courseId={courseId}
          aid={aid}
          detail={detail}
          canEdit={canEdit}
          onClose={() => setDetail(null)}
          onDeleted={() => {
            setDetail(null);
            void refresh();
          }}
          onChanged={() => {
            void openBatch(detail.id);
            void refresh();
          }}
        />
      ) : null}
    </section>
  );
}

function BatchDetail({
  courseId,
  aid,
  detail,
  canEdit,
  onClose,
  onDeleted,
  onChanged,
}: {
  courseId: string;
  aid: number;
  detail: ScanBatchDetail;
  canEdit: boolean;
  onClose: () => void;
  onDeleted: () => void;
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState<number | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const remove = async () => {
    setDeleting(true);
    setError(null);
    try {
      await deleteScanBatch(courseId, aid, detail.id);
      onDeleted();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Delete failed.");
      setConfirmDelete(false);
    } finally {
      setDeleting(false);
    }
  };

  const move = async (packet: ExamPacket, from: number, to: number) => {
    const map = [...packet.page_map];
    const [item] = map.splice(from, 1);
    map.splice(to, 0, item);
    setBusy(packet.id);
    setError(null);
    try {
      await reorderPacketPages(courseId, aid, packet.id, map);
      onChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Reorder failed.");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="mt-4 rounded border border-slate-200 p-3">
      <div className="flex items-start justify-between gap-2">
        <h3 className="font-medium">
          Batch {detail.id}
          {detail.original_filename ? ` — ${detail.original_filename}` : ""}
        </h3>
        {canEdit ? (
          confirmDelete ? (
            <span className="flex items-center gap-2 text-sm">
              <span className="text-red-700">Delete this batch and its packets?</span>
              <button
                type="button"
                disabled={deleting}
                onClick={() => void remove()}
                className="rounded bg-red-600 px-2 py-1 text-xs text-white hover:bg-red-700 disabled:opacity-50"
              >
                {deleting ? "Deleting…" : "Confirm"}
              </button>
              <button
                type="button"
                onClick={() => setConfirmDelete(false)}
                className="rounded border border-slate-300 px-2 py-1 text-xs text-slate-600 hover:bg-slate-50"
              >
                Cancel
              </button>
            </span>
          ) : (
            <button
              type="button"
              onClick={() => setConfirmDelete(true)}
              className="rounded border border-red-300 px-2 py-1 text-xs text-red-700 hover:bg-red-50"
            >
              Delete batch
            </button>
          )
        ) : null}
        <button
          type="button"
          onClick={onClose}
          aria-label="Close batch preview"
          className="rounded px-2 text-lg leading-none text-slate-500 hover:bg-slate-100 hover:text-slate-800"
        >
          ×
        </button>
      </div>
      {error ? (
        <p role="alert" className="mt-1 text-sm text-red-700">
          {error}
        </p>
      ) : null}
      <BatchPageOrderStrip
        courseId={courseId}
        aid={aid}
        detail={detail}
        canEdit={canEdit}
        onChanged={onChanged}
      />
      <div className="mt-2 grid gap-3 sm:grid-cols-2">
        {detail.packets.map((p) => (
          <PacketCard
            key={p.id}
            courseId={courseId}
            aid={aid}
            packet={p}
            canEdit={canEdit}
            busy={busy === p.id}
            onMove={(from, to) => void move(p, from, to)}
          />
        ))}
      </div>
    </div>
  );
}

function PacketCard({
  courseId,
  aid,
  packet,
  canEdit,
  busy,
  onMove,
}: {
  courseId: string;
  aid: number;
  packet: ExamPacket;
  canEdit: boolean;
  busy: boolean;
  onMove: (from: number, to: number) => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="rounded border border-slate-200 p-2">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center justify-between gap-2 text-left"
      >
        <span className="text-sm font-medium">
          Packet {packet.packet_index + 1}
          <span className="ml-2 text-xs font-normal text-slate-500">
            source pages {packet.page_map.map((p) => p + 1).join(", ")} · v
            {packet.page_order_version}
            {packet.status !== "candidate" ? ` · ${packet.status}` : ""}
          </span>
        </span>
        <span aria-hidden="true" className="text-3xl leading-none text-slate-500">
          {open ? "▾" : "▸"}
        </span>
      </button>
      {open ? (
      <div className="mt-2 flex flex-wrap gap-2">
        {packet.page_map.map((srcPage, i) => (
          <figure key={i} className="w-28">
            <img
              src={packetPageImageUrl(courseId, aid, packet.id, i, packet.page_order_version)}
              alt={`Packet ${packet.packet_index + 1} page ${i + 1} (source page ${srcPage + 1})`}
              className="w-full rounded border border-slate-200"
            />
            <figcaption className="mt-1 flex items-center justify-between text-xs text-slate-600">
              <span>src {srcPage + 1}</span>
              {canEdit ? (
                <span className="flex gap-1">
                  <button
                    type="button"
                    disabled={busy || i === 0}
                    onClick={() => onMove(i, i - 1)}
                    aria-label="Move page earlier"
                    className="rounded border px-1 disabled:opacity-40"
                  >
                    ←
                  </button>
                  <button
                    type="button"
                    disabled={busy || i === packet.page_map.length - 1}
                    onClick={() => onMove(i, i + 1)}
                    aria-label="Move page later"
                    className="rounded border px-1 disabled:opacity-40"
                  >
                    →
                  </button>
                </span>
              ) : null}
            </figcaption>
          </figure>
        ))}
      </div>
      ) : null}
    </div>
  );
}


function BatchPageOrderStrip({
  courseId,
  aid,
  detail,
  canEdit,
  onChanged,
}: {
  courseId: string;
  aid: number;
  detail: ScanBatchDetail;
  canEdit: boolean;
  onChanged: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const order =
    detail.page_order.length === detail.page_count
      ? detail.page_order
      : Array.from({ length: detail.page_count }, (_, i) => i);

  const move = async (from: number, to: number) => {
    const next = [...order];
    const [item] = next.splice(from, 1);
    next.splice(to, 0, item);
    setBusy(true);
    setError(null);
    try {
      await reorderBatchPages(courseId, aid, detail.id, next);
      onChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Reorder failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-3 rounded border border-slate-200 p-2">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center justify-between gap-2 text-left"
      >
        <span className="text-sm font-medium">
          Batch page order
          <span className="ml-2 text-xs font-normal text-slate-500">
            packets are fixed-size chunks of this order · v
            {detail.page_order_version}
          </span>
        </span>
        <span aria-hidden="true" className="text-3xl leading-none text-slate-500">
          {open ? "▾" : "▸"}
        </span>
      </button>
      {error ? (
        <p role="alert" className="mt-1 text-sm text-red-700">
          {error}
        </p>
      ) : null}
      {open ? (
      <div className="mt-2 flex flex-wrap gap-2">
        {order.map((srcPage, i) => (
          <figure key={i} className="w-20">
            <img
              src={batchPageImageUrl(courseId, aid, detail.id, srcPage)}
              alt={`Batch page position ${i + 1} (source page ${srcPage + 1})`}
              className="w-full rounded border border-slate-200"
            />
            <figcaption className="mt-1 flex items-center justify-between text-xs text-slate-600">
              <span>src {srcPage + 1}</span>
              {canEdit ? (
                <span className="flex gap-1">
                  <button
                    type="button"
                    disabled={busy || i === 0}
                    onClick={() => void move(i, i - 1)}
                    aria-label="Move page earlier"
                    className="rounded border px-1 disabled:opacity-40"
                  >
                    ←
                  </button>
                  <button
                    type="button"
                    disabled={busy || i === order.length - 1}
                    onClick={() => void move(i, i + 1)}
                    aria-label="Move page later"
                    className="rounded border px-1 disabled:opacity-40"
                  >
                    →
                  </button>
                </span>
              ) : null}
            </figcaption>
          </figure>
        ))}
      </div>
      ) : null}
    </div>
  );
}
