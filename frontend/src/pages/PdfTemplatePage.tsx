import { useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "react-router";

import {
  ApiError,
  getCourse,
  getOutline,
  getPdfAssignmentByAssignmentId,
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
  RegionNumericRow,
  pageSizeText,
  useZoomedPageImage,
  type Edge,
  type Gesture,
  type Point,
  type Rect,
} from "../components/templateRegionEditor";
import {
  PoliteLiveRegion,
  REGION_KEYBOARD_INSTRUCTIONS,
  describeRect,
  usePoliteAnnouncer,
} from "../lib/regionKeyboard";
import { HelpLink } from "../components/HelpLink";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { templatePageAlt } from "../lib/imageAlt";
import { Button } from "../components/Button";
import { InlineLink, InlineRouterLink } from "../components/InlineLink";
import { useScrollableFocus } from "../components/ScrollRegion";

type RegionDraft = PdfTemplateRegion & { id: number };

/** Fixed-length PDF assignment template markup (M9, ADR 0119). Unlike
 * exam templates there are no versions, no identity/marker regions, and
 * no crop preview — only per-question answer regions, since learners
 * upload their own PDFs and identity needs no matching. */
export function PdfTemplatePage() {
  usePageTitle("PDF template");
  const { courseId, assignmentId } = useParams<{ courseId: string; assignmentId: string }>();
  const aid = Number(assignmentId);
  const [canEdit, setCanEdit] = useState(false);
  const [template, setTemplate] = useState<PdfTemplate | null>(null);
  const [missing, setMissing] = useState(false);
  const [notFixed, setNotFixed] = useState(false);
  const [forbidden, setForbidden] = useState(false);
  const [assignmentTitle, setAssignmentTitle] = useState("");
  const [pdfProfileId, setPdfProfileId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || !aid) return;
    try {
      const [course, pdf] = await Promise.all([
        getCourse(courseId),
        getPdfAssignmentByAssignmentId(courseId, aid),
      ]);
      setCanEdit(course.role === "instructor");
      setAssignmentTitle(pdf.assignment_name);
      setPdfProfileId(pdf.id);
      if (pdf.submission_format !== "fixed") {
        setNotFixed(true);
        return;
      }
      setNotFixed(false);
      try {
        const tpl = await getPdfTemplate(courseId, pdf.id);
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
  }, [courseId, aid]);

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
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="mt-2 text-2xl font-bold">PDF template</h1>
          <HelpLink {...STAFF_HELP.pdfTemplate} />
        </div>
        <p className="mt-1 text-sm text-slate-600">
          Upload the blank template PDF for{" "}
          <InlineRouterLink
            to={`/courses/${courseId}/assignments/${aid}`}
          >
            {assignmentTitle || "this assignment"}
          </InlineRouterLink>{" "}
          and mark where each question's answer appears. Student uploads
          must match the template's page count and page sizes exactly.
          Each save creates a new immutable revision.
        </p>
      </div>

      {error ? (
        <InlineError>{error}</InlineError>
      ) : null}

      {notFixed ? (
        <EmptyState
          title="Not a fixed-length assignment"
          description="Templates only apply to fixed-length assignments. The submission length is chosen at creation time and cannot be changed."
        />
      ) : forbidden ? (
        <EmptyState
          title="Instructors only"
          description="Only course instructors can manage PDF templates, matching exam template management."
        />
      ) : missing && pdfProfileId !== null ? (
        <UploadPanel
          courseId={courseId!}
          pid={pdfProfileId}
          canEdit={canEdit}
          onUploaded={() => void load()}
        />
      ) : template?.current_revision && pdfProfileId !== null ? (
        <TemplateEditor
          courseId={courseId!}
          pid={pdfProfileId}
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
          <Button variant="primary" size="lg"
            disabled={!file || busy}
            onClick={() => void submit()}
          >
            {busy ? "Uploading…" : "Upload template"}
          </Button>
          {error ? (
            <InlineError>{error}</InlineError>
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
  // A11Y-03: polite announcements for keyboard/pointer region editing,
  // and focus placement for keyboard-created regions.
  const { announce, announceSettled, announcement } = usePoliteAnnouncer();
  // Focus placement after creation/removal: a region id, or "add" for
  // the Add region button. Removal never abandons focus to <body>.
  const pendingFocusRef = useRef<number | "add" | null>(null);
  const addButtonRef = useRef<HTMLButtonElement | null>(null);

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
  // A11Y-20: the zoomed template image clips inside this scroll area; the
  // region becomes keyboard-focusable only while content actually overflows.
  const { ref: viewerScrollRef, scrollable: viewerScrollable } =
    useScrollableFocus<HTMLDivElement>([scrollRef]);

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

  function regionLabel(r: { question_id?: number; page: number }): string {
    return `Question ${questionTitle(r.question_id)} region on page ${r.page + 1}`;
  }

  // Focus placement for created/removed regions once they render.
  // Region targets prefer the on-canvas box (present when the region is
  // on the visible page) and fall back to the region's numeric x input,
  // which always exists for every region in the list.
  useEffect(() => {
    const pending = pendingFocusRef.current;
    if (pending === null) return;
    let el: HTMLElement | null;
    if (pending === "add") {
      el = addButtonRef.current;
    } else {
      el = document.querySelector<HTMLElement>(`[data-region-id="${pending}"]`);
      if (!el) el = document.getElementById(`region-${pending}-x`);
    }
    if (el) {
      el.focus();
      pendingFocusRef.current = null;
    }
  }, [regions]);

  /** Keyboard/pointer-independent creation path (A11Y-03): inserts a
   * default-sized region for the selected question on the current
   * page, focused and immediately keyboard-editable. The region
   * cascades slightly per existing region so repeated adds do not
   * stack exactly on top of each other. */
  function addRegion() {
    if (regionQuestionId === null) return;
    const cascade = (regions.length % 5) * 0.03;
    const rect: Rect = [0.05 + cascade, 0.05 + cascade, 0.3, 0.15];
    const id = nextIdRef.current;
    nextIdRef.current += 1;
    const draft: RegionDraft = {
      id,
      kind: "question",
      page,
      rect,
      question_id: regionQuestionId,
    };
    pendingFocusRef.current = id;
    setRegions((rs) => [...rs, draft]);
    announce(`${regionLabel(draft)} created — ${describeRect(rect)}.`);
  }

  function changeRegionGeometry(id: number, rect: Rect) {
    setRegions((rs) => rs.map((x) => (x.id === id ? { ...x, rect } : x)));
  }

  function removeRegion(id: number) {
    const target = regions.find((x) => x.id === id);
    if (target) announce(`${regionLabel(target)} removed.`);
    // Focus the survivor that shifts into the removed region's position
    // (else the previous one), or the Add region button when none
    // remain — same placement for the keyboard, overlay-×, and
    // list-remove paths (lib/regionKeyboard.tsx contract).
    const index = regions.findIndex((x) => x.id === id);
    const survivors = regions.filter((x) => x.id !== id);
    const survivor = survivors[index] ?? survivors[index - 1] ?? null;
    pendingFocusRef.current = survivor ? survivor.id : "add";
    setRegions(survivors);
  }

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
    const draft: RegionDraft = {
      id,
      kind: "question",
      page,
      rect: [x, y, w, h],
      question_id: regionQuestionId,
    };
    setRegions((rs) => [...rs, draft]);
    announce(`${regionLabel(draft)} created — ${describeRect(draft.rect)}.`);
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
          {pageSizeText(rev, page)}
          {" "}· rotation {rotation}°
        </p>
        <InlineLink
          href={pdfTemplateFileUrl(courseId, pid)}
        >
          Download template PDF
        </InlineLink>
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
          <Button
            variant="secondary"
            size="sm"
            type="button"
            ref={addButtonRef}
            disabled={regionQuestionId === null}
            onClick={addRegion}
          >
            Add region
          </Button>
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
        <Button variant="secondary" size="sm" className="px-2"
          aria-label="Zoom out"
          disabled={zoom <= MIN_ZOOM}
          onClick={() => zoomStep(-ZOOM_STEP)}
        >
          −
        </Button>
        <span className="w-12 text-center text-slate-600" aria-live="polite">
          {Math.round(zoom * 100)}%
        </span>
        <Button variant="secondary" size="sm" className="px-2"
          aria-label="Zoom in"
          disabled={zoom >= MAX_ZOOM}
          onClick={() => zoomStep(ZOOM_STEP)}
        >
          +
        </Button>
      </div>

      <div
        ref={viewerScrollRef}
        role="region"
        aria-label="Template page viewer"
        data-scroll-region=""
        tabIndex={viewerScrollable ? 0 : undefined}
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
            alt={templatePageAlt(
              page,
              rev.page_count,
              regions.map((r) => ({
                kind: r.kind,
                page: r.page,
                label: questionTitle(r.question_id),
              })),
            )}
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
                label={regionLabel(r)}
                displayLabel={questionTitle(r.question_id)}
                instructionsId="template-keyboard-instructions"
                onRemove={() => removeRegion(r.id)}
                onResizeStart={onRegionResizeStart}
                onGeometryChange={(rect) => changeRegionGeometry(r.id, rect)}
                announce={announce}
                announceSettled={announceSettled}
                onEscapeKey={() => addButtonRef.current?.focus()}
              />
            ))}
        </div>
      </div>
      {canEdit ? (
        <div className="space-y-1 text-xs text-slate-600">
          <p>
            Drag on the page to mark a region for{" "}
            {questionTitle(regionQuestionId ?? undefined)}, or use the
            Add region button to create one without dragging; drag a
            region's edges or corners to resize it. Pinch or
            Ctrl/⌘-scroll to zoom and two-finger scroll to pan. Regions
            are stored in normalized coordinates and saved as a new
            revision.
          </p>
          <p id="template-keyboard-instructions">
            {REGION_KEYBOARD_INSTRUCTIONS}
          </p>
        </div>
      ) : null}
      <PoliteLiveRegion announcement={announcement} />

      {regions.length > 0 ? (
        <ul className="space-y-2 text-sm">
          {regions.map((r) => (
            <RegionNumericRow
              key={r.id}
              region={r}
              title={`Question: ${questionTitle(r.question_id)}`}
              pageCount={rev.page_count}
              canEdit={canEdit}
              onChange={(id, update) =>
                setRegions((rs) =>
                  rs.map((x) =>
                    x.id === id
                      ? {
                          ...x,
                          ...(update.page !== undefined ? { page: update.page } : {}),
                          ...(update.rect !== undefined ? { rect: update.rect } : {}),
                        }
                      : x,
                  ),
                )
              }
              onRemove={removeRegion}
              announce={announce}
            />
          ))}
        </ul>
      ) : (
        <p className="text-sm text-slate-600">No regions marked yet.</p>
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
          <Button variant="primary" size="lg"
            disabled={busy}
            onClick={() => void save()}
          >
            {busy ? "Saving…" : "Save as new revision"}
          </Button>
        </div>
      ) : null}
      {error ? (
        <InlineError>{error}</InlineError>
      ) : null}
    </div>
  );
}
