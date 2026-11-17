import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  examTemplatePageImageUrl,
  getCourse,
  getExamTemplate,
  previewExamTemplateCrops,
  updateExamTemplateRevisionForm,
  uploadExamTemplate,
  type CropPreviewResponse,
  type ExamRegion,
  type ExamTemplate,
} from "../api/client";
import { EmptyState, ErrorState, LoadingState } from "../components/states";

type RegionDraft = ExamRegion & { id: number };

export function ExamTemplatePage() {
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
        <h1 className="mt-2 text-2xl font-bold">Exam template</h1>
        <p className="mt-1 text-sm text-slate-600">
          Configure the blank exam PDF, identity regions, and crop alignment
          for uploaded scans. Each save creates a new immutable revision.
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
          <input
            type="file"
            accept="application/pdf,.pdf"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            className="block text-sm"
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
  const [kind, setKind] = useState<"name" | "id">("name");
  const [rotation, setRotation] = useState(revSettings.rotation_degrees ?? 0);
  const [nextId, setNextId] = useState(regions.length);
  const [newPdf, setNewPdf] = useState<File | null>(null);
  const [scanFile, setScanFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<CropPreviewResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const dragStart = useRef<{ x: number; y: number } | null>(null);

  const imageUrl = examTemplatePageImageUrl(courseId, aid, rev.id, page);

  function toNorm(e: React.MouseEvent): { x: number; y: number } {
    const img = imgRef.current!;
    const r = img.getBoundingClientRect();
    return {
      x: Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)),
      y: Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)),
    };
  }

  function onMouseDown(e: React.MouseEvent) {
    if (!canEdit) return;
    dragStart.current = toNorm(e);
  }

  function onMouseUp(e: React.MouseEvent) {
    if (!canEdit || !dragStart.current) return;
    const end = toNorm(e);
    const x = Math.min(dragStart.current.x, end.x);
    const y = Math.min(dragStart.current.y, end.y);
    const w = Math.abs(end.x - dragStart.current.x);
    const h = Math.abs(end.y - dragStart.current.y);
    dragStart.current = null;
    if (w < 0.005 || h < 0.005) return;
    setRegions((rs) => [...rs, { id: nextId, kind, page, rect: [x, y, w, h] }]);
    setNextId((n) => n + 1);
  }

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const clean: ExamRegion[] = regions.map(({ kind: k, page: p, rect }) => ({
        kind: k,
        page: p,
        rect,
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
        Revision {rev.revision} · {rev.page_count} pages · processing{" "}
        {rev.processing_version}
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
              onChange={(e) => setKind(e.target.value as "name" | "id")}
              className="rounded border border-slate-300 px-2 py-1"
            >
              <option value="name">Name</option>
              <option value="id">ID</option>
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
          onMouseDown={onMouseDown}
          onMouseUp={onMouseUp}
          className={canEdit ? "block max-w-full cursor-crosshair select-none" : "block max-w-full"}
        />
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
            />
          ))}
      </div>
      {canEdit ? (
        <p className="text-xs text-slate-500">
          Drag on the page to mark a {kind} region. Regions are stored in
          normalized coordinates and saved as a new revision.
        </p>
      ) : null}

      {regions.length > 0 ? (
        <ul className="space-y-1 text-sm">
          {regions.map((r) => (
            <li key={r.id} className="flex items-center gap-2">
              <span className="rounded bg-slate-100 px-2 py-0.5">
                {r.kind.toUpperCase()} · page {r.page + 1}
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
        <p className="text-sm text-slate-500">No identity regions marked yet.</p>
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

function RegionBox({
  region,
  canEdit,
  onRemove,
}: {
  region: RegionDraft;
  canEdit: boolean;
  onRemove: () => void;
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
        <button
          type="button"
          onClick={onRemove}
          className="pointer-events-auto absolute -right-2 -top-2 rounded-full bg-red-600 px-1.5 text-xs text-white"
          aria-label={`Remove ${region.kind} region`}
        >
          ×
        </button>
      ) : null}
    </div>
  );
}
