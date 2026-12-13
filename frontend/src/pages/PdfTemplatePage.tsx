import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  getCourse,
  getOutline,
  getPdfAssignment,
  getPdfTemplate,
  pdfTemplateFileUrl,
  pdfTemplatePageImageUrl,
  updatePdfTemplateRevision,
  uploadPdfTemplate,
  type OutlineQuestion,
  type PdfTemplate,
  type PdfTemplateRegion,
} from "../api/client";
import { FilePicker } from "../components/FilePicker";
import {
  applyResize,
  clamp01,
  MIN_REGION,
  MIN_ZOOM,
  MAX_ZOOM,
  ZOOM_STEP,
  RegionBox,
  useZoomedPageImage,
  type Edge,
  type Gesture,
  type Point,
  type Rect,
} from "../components/templateRegionEditor";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";

type RegionDraft = PdfTemplateRegion & { id: number };

/** Fixed-length PDF assignment template markup (M9, ADR 0119). Unlike
 * exam templates there are no versions, no identity/marker regions, and
 * no crop preview — only per-question answer regions, since learners
 * upload their own PDFs and identity needs no matching. */
export function PdfTemplatePage() {
  usePageTitle("PDF template");
  const { courseId, pdfId } = useParams<{ courseId: string; pdfId: string }>();
  const pid = Number(pdfId);
  const [canEdit, setCanEdit] = useState(false);
  const [template, setTemplate] = useState<PdfTemplate | null>(null);
  const [missing, setMissing] = useState(false);
  const [notFixed, setNotFixed] = useState(false);
  const [forbidden, setForbidden] = useState(false);
  const [assignmentTitle, setAssignmentTitle] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || !pid) return;
    try {
      const [course, pdf] = await Promise.all([
        getCourse(courseId),
        getPdfAssignment(courseId, pid),
      ]);
      setCanEdit(course.role === "instructor");
      setAssignmentTitle(pdf.assignment_name);
      if (pdf.submission_format !== "fixed") {
        setNotFixed(true);
        return;
      }
      setNotFixed(false);
      try {
        const tpl = await getPdfTemplate(courseId, pid);
        setTemplate(tpl);
        setMissing(false);
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) {
          setMissing(true);
          setTemplate(null);
        } else if (e instanceof ApiError && e.status === 403) {
          setForbidden(true);
          setTemplate(null);
        } else {
          throw e;
        }
      }
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load template.");
    }
  }, [courseId, pid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  if (error && !template && !missing) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!error && !template && !missing && !notFixed && !forbidden) {
    return <LoadingState label="Loading PDF template…" />;
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="mt-2 text-2xl font-bold">PDF template</h1>
        <p className="mt-1 text-sm text-slate-600">
          Upload the blank template PDF for{" "}
          <Link
            to={`/courses/${courseId}/pdf-assignments/${pid}`}
            className="text-sky-700 underline underline-offset-2"
          >
            {assignmentTitle || "this assignment"}
          </Link>{" "}
          and mark where each question's answer appears. Student uploads
          must match the template's page count and page sizes exactly.
          Each save creates a new immutable revision.
        </p>
      </div>

      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}

      {notFixed ? (
        <EmptyState
          title="Not a fixed-length assignment"
          description="Templates only apply to fixed-length PDF assignments. The submission length is chosen at creation time and cannot be changed."
        />
      ) : forbidden ? (
        <EmptyState
          title="Instructors only"
          description="Only course instructors can manage PDF templates, matching exam template management."
        />
      ) : missing ? (
        <UploadPanel
          courseId={courseId!}
          pid={pid}
          canEdit={canEdit}
          onUploaded={() => void load()}
        />
      ) : template?.current_revision ? (
        <TemplateEditor
          courseId={courseId!}
          pid={pid}
          template={template}
          canEdit={canEdit}
          onChanged={() => void load()}
        />
      ) : null}
    </div>
  );
}

function UploadPanel({
  courseId,
  pid,
  canEdit,
  onUploaded,
}: {
  courseId: string;
  pid: number;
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
      await uploadPdfTemplate(courseId, pid, file);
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
          description="An instructor must upload the blank template PDF before students can submit. Students cannot upload until the template is configured."
        />
      )}
    </section>
  );
}

function TemplateEditor({
  courseId,
  pid,
  template,
  canEdit,
  onChanged,
}: {
  courseId: string;
  pid: number;
  template: PdfTemplate;
  canEdit: boolean;
  onChanged: () => void;
}) {
  const rev = template.current_revision!;
  const revRegions = (rev.regions ?? []) as PdfTemplateRegion[];
  const revSettings = (rev.settings ?? {}) as { rotation_degrees?: number };
  const [page, setPage] = useState(0);
  const [regions, setRegions] = useState<RegionDraft[]>(() =>
    revRegions.map((r, i) => ({ ...r, id: i })),
  );
  // Leaf questions eligible for question regions (only leaves are graded).
  const [leafQuestions, setLeafQuestions] = useState<OutlineQuestion[]>([]);
  const [regionQuestionId, setRegionQuestionId] = useState<number | null>(null);
  const [rotation, setRotation] = useState(revSettings.rotation_degrees ?? 0);
  const nextIdRef = useRef(regions.length);
  const [newPdf, setNewPdf] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const gestureRef = useRef<Gesture | null>(null);
  const [draftRect, setDraftRect] = useState<Rect | null>(null);

  const imageUrl = pdfTemplatePageImageUrl(courseId, pid, rev.id, page);
  const {
    imgRef,
    scrollRef,
    zoom,
    zoomStep,
    resetZoom,
    measureBase,
    baseSize,
  } = useZoomedPageImage(imageUrl);

  useEffect(() => {
    if (!courseId) return;
    let cancelled = false;
    const aid = template.assignment_id;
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
        /* Question regions require an outline; drawing is meaningless without one. */
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, template.assignment_id]);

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
    if (regionQuestionId === null) return;
    const id = nextIdRef.current;
    nextIdRef.current += 1;
    setRegions((rs) => [
      ...rs,
      {
        id,
        kind: "question",
        page,
        rect: [x, y, w, h],
        question_id: regionQuestionId,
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
      const clean: PdfTemplateRegion[] = regions.map((r) => ({
        kind: "question",
        page: r.page,
        rect: r.rect,
        question_id: r.question_id,
      }));
      await updatePdfTemplateRevision(
        courseId,
        pid,
        rev.id,
        { regions: clean, settings: { rotation_degrees: rotation } },
        newPdf,
      );
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Save failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <p className="text-slate-600">
          Revision {rev.revision} · {rev.page_count} pages
        </p>
        <a
          href={pdfTemplateFileUrl(courseId, pid)}
          className="text-sky-700 underline underline-offset-2"
        >
          Download template PDF
        </a>
      </div>

      <div className="flex flex-wrap items-center gap-3 text-sm">
        <label>
          Page{" "}
          <select
            value={page}
            onChange={(e) => {
              setPage(Number(e.target.value));
              resetZoom();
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
          Drag on the page to mark a region for{" "}
          {questionTitle(regionQuestionId ?? undefined)}; drag a region's
          edges or corners to resize it. Pinch or Ctrl/⌘-scroll to zoom
          and two-finger scroll to pan. Regions are stored in normalized
          coordinates and saved as a new revision.
        </p>
      ) : null}

      {regions.length > 0 ? (
        <ul className="space-y-1 text-sm">
          {regions.map((r) => (
            <li key={r.id} className="flex items-center gap-2">
              <span className="rounded bg-slate-100 px-2 py-0.5">
                {questionTitle(r.question_id)} · page {r.page + 1}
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
    </div>
  );
}
