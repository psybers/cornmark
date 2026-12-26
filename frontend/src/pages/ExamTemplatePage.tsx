import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  createReorderedTemplateVersion,
  createUploadedTemplateVersion,
  examTemplatePageImageUrl,
  getCourse,
  getExamTemplate,
  getOutline,
  previewExamTemplateCrops,
  updateExamTemplateRevisionForm,
  updateTemplateVersion,
  updateVersionQuestions,
  uploadExamTemplate,
  type CropPreviewResponse,
  type ExamRegion,
  type InkVariant,
  type ExamTemplate,
  type OutlineQuestion,
  type TemplateVersion,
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
import { InkToggle } from "../components/InkToggle";
import { ModalDialog } from "../components/ModalDialog";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import { STAFF_HELP } from "../lib/helpTargets";
import { templatePageAlt } from "../lib/imageAlt";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { useScrollableFocus } from "../components/ScrollRegion";

type RegionDraft = ExamRegion & { id: number };

export function ExamTemplatePage() {
  usePageTitle("Exam template");
  const { courseId, assignmentId } = useParams<{
    courseId: string;
    assignmentId: string;
  }>();
  const aid = Number(assignmentId);
  const [isInstructor, setIsInstructor] = useState(false);
  const [isStaff, setIsStaff] = useState(false);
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
      setIsStaff(course.role === "instructor" || course.role === "ta");
      setTemplate(tpl);
      setMissing(false);
      setError(null);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        setMissing(true);
        try {
          const course = await getCourse(courseId);
          setIsInstructor(course.role === "instructor");
          setIsStaff(course.role === "instructor" || course.role === "ta");
        } catch {
          /* role stays false */
        }
        setError(null);
        return;
      }
      if (e instanceof ApiError && e.status === 403) {
        setIsInstructor(false);
        setIsStaff(false);
        setError("Only course instructors can manage later exam-template structure.");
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
        <div className="flex items-center justify-between">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="mt-2 text-2xl font-bold">Exam template</h1>
            <HelpLink {...STAFF_HELP.examTemplate} />
          </div>
          <Link
            to={`/courses/${courseId}/exams/${aid}/scan-batches`}
            className="rounded bg-sky-700 px-3 py-1.5 text-sm text-white hover:bg-sky-800"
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
        <InlineError>{error}</InlineError>
      ) : null}

      {missing ? (
        <UploadPanel
          courseId={courseId!}
          aid={aid}
          canEdit={isStaff}
          onUploaded={() => void load()}
        />
      ) : template && !isInstructor ? (
        <EmptyState
          title="Template managed by instructors"
          description="You can upload and match scans from Scan batches; exam template management is instructor-only."
        />
      ) : template ? (
        <TemplateEditor
          courseId={courseId!}
          aid={aid}
          template={template}
          canEdit={isInstructor}
          onChanged={() => void load()}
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
          <Button
            variant="primary"
            size="lg"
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
          description="An instructor or TA must upload a blank exam PDF before uploaded scans can be matched."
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
  onChanged: () => void;
}) {
  const versions = template.versions ?? [];
  const [versionId, setVersionId] = useState<number | null>(
    versions[0]?.id ?? null,
  );
  const [openIds, setOpenIds] = useState<Set<number>>(new Set());
  const [wizardOpen, setWizardOpen] = useState(false);
  const version =
    versions.find((v) => v.id === versionId) ?? versions[0] ?? null;

  function toggleVersion(id: number) {
    setOpenIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <label className="text-sm text-slate-600">
          Exam version{" "}
          <select
            value={version?.id ?? ""}
            onChange={(e) => setVersionId(Number(e.target.value))}
            className="rounded border border-slate-300 px-2 py-1"
            aria-label="Exam version"
          >
            {versions.map((v) => (
              <option key={v.id} value={v.id}>
                {v.label}
                {v.has_marker ? "" : " (no marker)"}
              </option>
            ))}
          </select>
        </label>
        {canEdit && versions.length > 0 ? (
          <Button
            variant="secondary"
            size="sm"
            className="border-sky-300 text-sky-800 hover:bg-sky-50"
            onClick={() => setWizardOpen(true)}
          >
            Add version
          </Button>
        ) : null}
      </div>

      {canEdit && versions.length > 0 ? (
        <div className="grid items-start gap-4 md:grid-cols-2">
          {versions.map((v) => (
            <VersionCard
              key={v.id}
              version={v}
              open={openIds.has(v.id)}
              onToggle={() => toggleVersion(v.id)}
            >
              <VersionMetaPanel
                key={v.id}
                courseId={courseId}
                aid={aid}
                version={v}
                onChanged={onChanged}
              />
            </VersionCard>
          ))}
        </div>
      ) : null}

      {version ? (
        <VersionEditor
          key={version.id}
          courseId={courseId}
          aid={aid}
          version={version}
          canEdit={canEdit}
          onChanged={onChanged}
        />
      ) : null}

      {wizardOpen ? (
        <NewVersionDialog
          courseId={courseId}
          aid={aid}
          versions={versions}
          onClose={() => setWizardOpen(false)}
          onCreated={(v) => {
            setWizardOpen(false);
            setVersionId(v.id);
            setOpenIds((prev) => new Set(prev).add(v.id));
            onChanged();
          }}
        />
      ) : null}
    </div>
  );
}

/** Collapsible per-version settings box (ADR 0058): the header
 * summarizes the version; the body holds its label / marker /
 * applicable-question settings. Boxes are collapsed by default and lay
 * out two per row on wider screens. */
function VersionCard({
  version,
  open,
  onToggle,
  children,
}: {
  version: TemplateVersion;
  open: boolean;
  onToggle: () => void;
  children: ReactNode;
}) {
  return (
    <section className="rounded-lg border border-slate-200 bg-white">
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        className="flex w-full items-center justify-between gap-2 px-4 py-3 text-left"
      >
        <span className="min-w-0">
          <span className="font-semibold">Version {version.label}</span>
          <span className="ml-2 text-xs font-normal text-slate-600">
            {version.applicable_questions
              ? `${(version.applicable_questions as number[]).length} applicable questions`
              : ""}
            {(version.marker_texts as string[] | undefined)?.length
              ? ` · marker “${(version.marker_texts as string[]).join("”, “")}”`
              : ""}
          </span>
        </span>
        <span aria-hidden="true" data-disclosure-glyph="" className="text-3xl leading-none text-slate-600">
          {open ? "▾" : "▸"}
        </span>
      </button>
      {open ? (
        <div className="space-y-4 border-t border-slate-200 p-4">
          {children}
        </div>
      ) : null}
    </section>
  );
}

/** Label / expected marker text / applicable-question set for one
 * exam version (ADR 0058). Rendered inside its VersionCard. */
function VersionMetaPanel({
  courseId,
  aid,
  version,
  onChanged,
}: {
  courseId: string;
  aid: number;
  version: TemplateVersion;
  onChanged: () => void;
}) {
  const [label, setLabel] = useState(version.label);
  const [markerText, setMarkerText] = useState(
    ((version.marker_texts as string[] | undefined) ?? []).join(", "),
  );
  const [leafQuestions, setLeafQuestions] = useState<OutlineQuestion[]>([]);
  const [selected, setSelected] = useState<Set<number>>(
    () => new Set((version.applicable_questions as number[] | undefined) ?? []),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    let cancelled = false;
    getOutline(courseId, aid)
      .then((outline) => {
        if (cancelled) return;
        const all = outline.questions;
        setLeafQuestions(all.filter((q) => !all.some((c) => c.parent_id === q.id)));
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [courseId, aid]);

  const applicable = (version.applicable_questions as number[] | undefined) ?? [];

  async function saveMeta() {
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await updateTemplateVersion(courseId, aid, version.id, {
        label: label.trim() || undefined,
        markerTexts: markerText
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
        expectedRevision: version.revision,
      });
      setSaved(true);
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Save failed.");
    } finally {
      setBusy(false);
    }
  }

  async function saveQuestions() {
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await updateVersionQuestions(
        courseId,
        aid,
        version.id,
        [...selected],
        version.revision,
      );
      setSaved(true);
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Save failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-3 text-sm">
        <label>
          Label{" "}
          <input
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            className="w-24 rounded border border-slate-300 px-2 py-1"
          />
        </label>
        <label>
          Expected marker texts{" "}
          <input
            value={markerText}
            onChange={(e) => setMarkerText(e.target.value)}
            placeholder="e.g. Version A, Version C"
            className="w-56 rounded border border-slate-300 px-2 py-1"
          />
        </label>
        <Button
          variant="primary"
          size="md"
          type="button"
          disabled={busy}
          onClick={() => void saveMeta()}
        >
          {busy ? "Saving…" : "Save version info"}
        </Button>
        {saved ? <span className="text-xs text-emerald-700">Saved.</span> : null}
      </div>
      <p className="text-xs text-slate-600">
        The marker region (marked below, kind “marker”) plus these texts
        let CornMark suggest the version when a scan batch is uploaded —
        list every printed variant (e.g. “Version A, Version C”) when
        identical forms share this version. Markers are required once the
        exam has more than one version.
      </p>
      {leafQuestions.length > 0 ? (
        <fieldset>
          <legend className="text-sm font-medium">
            Applicable questions ({selected.size}/{leafQuestions.length})
          </legend>
          <p className="text-xs text-slate-600">
            Questions not on this version are excluded from those students'
            grading totals (shown as N/A).
          </p>
          <div className="mt-1 grid max-h-40 grid-cols-1 gap-1 overflow-y-auto sm:grid-cols-2">
            {leafQuestions.map((q) => (
              <label key={q.id} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={selected.has(q.id)}
                  onChange={(e) => {
                    setSelected((prev) => {
                      const next = new Set(prev);
                      if (e.target.checked) next.add(q.id);
                      else next.delete(q.id);
                      return next;
                    });
                  }}
                />
                {q.title}
              </label>
            ))}
          </div>
          <Button
            variant="secondary"
            size="sm"
            className="mt-2"
            disabled={busy}
            onClick={() => void saveQuestions()}
          >
            Save applicable questions
          </Button>
          {applicable.length !== selected.size ? (
            <span className="ml-2 text-xs text-amber-700">
              Unsaved changes.
            </span>
          ) : null}
        </fieldset>
      ) : null}
      {error ? (
        <InlineError>{error}</InlineError>
      ) : null}
    </div>
  );
}

/** Mirror of the backend's ``_next_version_label`` (services.py): first
 * unused A–Z, then A2, B2, ... */
function nextVersionLabel(versions: TemplateVersion[]): string {
  const used = new Set(versions.map((v) => v.label));
  for (const letter of "ABCDEFGHIJKLMNOPQRSTUVWXYZ") {
    if (!used.has(letter)) return letter;
  }
  for (let n = 2; ; n += 1) {
    for (const letter of "ABCDEFGHIJKLMNOPQRSTUVWXYZ") {
      const candidate = `${letter}${n}`;
      if (!used.has(candidate)) return candidate;
    }
  }
}

/** Parse the permutation-mode input: 1-based source page numbers listed
 * in the new version's page order → the API's 0-based ``page_order``. */
export function parsePagePermutation(text: string, pageCount: number): number[] {
  const tokens = text.split(",").map((s) => s.trim()).filter(Boolean);
  const pages = tokens.map(Number);
  if (tokens.length === 0 || pages.some((n) => !Number.isInteger(n))) {
    throw new Error(
      "Enter the page permutation (comma-separated source page numbers, 1-based).",
    );
  }
  if (pages.some((n) => n < 1 || n > pageCount)) {
    throw new Error(`Source page numbers must be between 1 and ${pageCount}.`);
  }
  if (new Set(pages).size !== pages.length) {
    throw new Error("Source page numbers must not repeat.");
  }
  return pages.map((n) => n - 1);
}

/** Tri-modal version-creation wizard (ADR 0058): pure page reorder
 * (auto-remapped regions), upload + copy regions (by page index or by a
 * declared page permutation), or upload blank. */
function NewVersionDialog({
  courseId,
  aid,
  versions,
  onClose,
  onCreated,
}: {
  courseId: string;
  aid: number;
  versions: TemplateVersion[];
  onClose: () => void;
  onCreated: (v: TemplateVersion) => void;
}) {
  const [mode, setMode] = useState<
    "reorder" | "index" | "permutation" | "blank"
  >("reorder");
  const [sourceId, setSourceId] = useState<number>(versions[0]?.id ?? 0);
  const source = versions.find((v) => v.id === sourceId) ?? versions[0];
  const sourcePageCount = source?.current_revision?.page_count ?? 0;
  // reorder/permutation page orders: position → source page index.
  const [order, setOrder] = useState<number[]>(() =>
    Array.from({ length: sourcePageCount }, (_, i) => i),
  );
  const [permText, setPermText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  // Mirror of the backend's ``_next_version_label``: first unused
  // A–Z, then A2, B2, ... The field is pre-filled so the mapping rows
  // below can show the new version's label before submit.
  const suggestedLabel = nextVersionLabel(versions);
  const [label, setLabel] = useState(suggestedLabel);
  const newLabel = label.trim() || suggestedLabel;
  const [markerText, setMarkerText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);
  function pickSource(id: number) {
    setSourceId(id);
    const v = versions.find((x) => x.id === id);
    const n = v?.current_revision?.page_count ?? 0;
    setOrder(Array.from({ length: n }, (_, i) => i));
    setPermText("");
    setError(null);
    setWarnings([]);
  }

  const needsFile = mode !== "reorder";
  const needsSource = mode === "reorder" || mode === "index" || mode === "permutation";
  const orderValid =
    mode !== "reorder" ||
    (order.length === sourcePageCount &&
      [...order].sort((a, b) => a - b).every((p, i) => p === i));

  async function submit() {
    if (!label.trim()) {
      setError("Enter a version label.");
      return;
    }
    setBusy(true);
    setError(null);
    setWarnings([]);
    try {
      const markerTexts = markerText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      let result;
      if (mode === "reorder") {
        result = await createReorderedTemplateVersion(courseId, aid, {
          sourceVersionId: sourceId,
          pageOrder: order,
          label: label.trim() || undefined,
          markerTexts,
        });
      } else {
        if (!file) throw new Error("Choose a PDF file.");
        let pageOrder: number[] | undefined;
        if (mode === "permutation") {
          pageOrder = parsePagePermutation(permText, sourcePageCount);
        }
        result = await createUploadedTemplateVersion(courseId, aid, file, {
          mode,
          sourceVersionId: needsSource ? sourceId : undefined,
          pageOrder,
          label: label.trim() || undefined,
          markerTexts,
        });
      }
      setWarnings(result.warnings ?? []);
      onCreated(result.version);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to create version.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <ModalDialog
      ariaLabelledBy="new-version-dialog-title"
      onClose={onClose}
      className="max-h-[90vh] w-full max-w-2xl p-5"
    >
      <div className="flex items-start justify-between">
        <h2 id="new-version-dialog-title" className="text-lg font-semibold">Add exam version</h2>
        <Button
          variant="subtle"
          size="xs"
          onClick={onClose}
          aria-label="Close"
          className="px-2 text-xl leading-none"
        >
          ×
        </Button>
      </div>
      <div className="mt-3 space-y-4 text-sm">
        <label className="block">
          How does this version differ?{" "}
          <select
            value={mode}
            onChange={(e) => setMode(e.target.value as typeof mode)}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5"
          >
            <option value="reorder">Same pages, reordered (auto-maps regions)</option>
            <option value="index">New PDF — copy regions by page</option>
            <option value="permutation">New PDF — copy regions via page order</option>
            <option value="blank">New PDF — mark everything from scratch</option>
          </select>
        </label>

        {needsSource ? (
          <label className="block">
            Copy regions from version{" "}
            <select
              value={sourceId}
              onChange={(e) => pickSource(Number(e.target.value))}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5"
            >
              {versions.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.label}
                </option>
              ))}
            </select>
          </label>
        ) : null}

        {mode === "reorder" ? (
          <fieldset>
            <legend className="font-medium">New page order</legend>
            <p className="mt-1 text-xs text-slate-600">
              For each page of {newLabel}, pick the page of{" "}
              {source?.label ?? "the source version"} it copies.
            </p>
            <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1">
              {order.map((src, i) => (
                <div key={i} className="flex items-center gap-1">
                  <span className="text-slate-600">{source?.label}</span>
                  <select
                    value={src}
                    onChange={(e) =>
                      setOrder((o) =>
                        o.map((p, j) => (j === i ? Number(e.target.value) : p)),
                      )
                    }
                    className="rounded border border-slate-300 px-1.5 py-1"
                    aria-label={`${newLabel} page ${i + 1} source page`}
                  >
                    {Array.from({ length: sourcePageCount }, (_, p) => (
                      <option key={p} value={p}>
                        {p + 1}
                      </option>
                    ))}
                  </select>
                  <span className="text-slate-600">
                    → {newLabel} {i + 1}
                  </span>
                </div>
              ))}
            </div>
            {!orderValid ? (
              <p className="mt-1 text-xs text-red-700">
                Page order must use each source page exactly once.
              </p>
            ) : null}
          </fieldset>
        ) : null}

        {mode === "permutation" ? (
          <label className="block">
            Page permutation (comma-separated source page numbers, 1-based,
            listed in the new version&apos;s page order){" "}
            <input
              value={permText}
              onChange={(e) => setPermText(e.target.value)}
              placeholder="3,1,2"
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5"
            />
          </label>
        ) : null}

        {needsFile ? (
          <FilePicker
            accept="application/pdf,.pdf"
            ariaLabel="Version PDF"
            label="Choose version PDF"
            fileName={file?.name}
            onChange={(files) => setFile(files[0] ?? null)}
          />
        ) : null}

        <div className="flex flex-wrap gap-3">
          <label>
            Label{" "}
            <input
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              required
              className="ml-1 w-24 rounded border border-slate-300 px-2 py-1"
            />
          </label>
          <label>
            Expected marker texts{" "}
            <input
              value={markerText}
              onChange={(e) => setMarkerText(e.target.value)}
              placeholder="e.g. Version A, Version C"
              className="ml-1 w-48 rounded border border-slate-300 px-2 py-1"
            />
          </label>
        </div>
        <p className="text-xs text-slate-600">
          Marker texts are required once the exam has multiple versions —
          comma-separate every printed variant when identical forms share
          this version. They are OCR-matched against the marker region
          when scans are uploaded. Draw the marker region on the new
          version's page afterwards.
        </p>

        {warnings.length > 0 ? (
          <ul className="list-disc pl-5 text-xs text-amber-700">
            {warnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        ) : null}
        {error ? (
          <InlineError>{error}</InlineError>
        ) : null}
        <div className="flex justify-end gap-2 pt-1">
          <Button variant="secondary" size="md" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            size="md"
            disabled={busy || (mode === "reorder" && !orderValid) || (needsFile && !file)}
            onClick={() => void submit()}
          >
            {busy ? "Creating…" : "Create version"}
          </Button>
        </div>
      </div>
    </ModalDialog>
  );
}

function VersionEditor({
  courseId,
  aid,
  version,
  canEdit,
  onChanged,
}: {
  courseId: string;
  aid: number;
  version: TemplateVersion;
  canEdit: boolean;
  onChanged: () => void;
}) {
  const rev = version.current_revision!;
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
  const [previewScanPage, setPreviewScanPage] = useState<number | null>(null);
  const previewCaptionBase = useId();
  const [previewInk, setPreviewInk] = useState<InkVariant>("");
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

  const imageUrl = examTemplatePageImageUrl(courseId, aid, rev.id, page);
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

  function regionLabel(r: { kind: string; question_id?: number; page: number }): string {
    const what =
      r.kind === "question"
        ? `Question ${questionTitle(r.question_id)} region`
        : `${r.kind.toUpperCase()} region`;
    return `${what} on page ${r.page + 1}`;
  }

  function regionDisplayLabel(r: { kind: string; question_id?: number }): string {
    if (r.kind === "question") return questionTitle(r.question_id);
    if (r.kind === "name") return "Name";
    if (r.kind === "id") return "ID";
    if (r.kind === "marker") return "Marker";
    return r.kind;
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
   * default-sized region of the currently selected kind/question on the
   * current page, focused and immediately keyboard-editable. The region
   * cascades slightly per existing region so repeated adds do not stack
   * exactly on top of each other. */
  function addRegion() {
    if (kind === "question" && regionQuestionId === null) return;
    const cascade = (regions.length % 5) * 0.03;
    const rect: Rect = [0.05 + cascade, 0.05 + cascade, 0.3, 0.15];
    const id = nextIdRef.current;
    nextIdRef.current += 1;
    const draft: RegionDraft = {
      id,
      kind,
      page,
      rect,
      ...(kind === "question" ? { question_id: regionQuestionId! } : {}),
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
    if (kind === "question" && regionQuestionId === null) return;
    const id = nextIdRef.current;
    nextIdRef.current += 1;
    const draft: RegionDraft = {
      id,
      kind,
      page,
      rect: [x, y, w, h],
      ...(kind === "question" ? { question_id: regionQuestionId! } : {}),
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
      onChanged();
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
      setPreviewScanPage(page);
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
        {pageSizeText(rev, page)}
        {" "}· rotation {rotation}°
      </p>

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
            New region kind{" "}
            <select
              value={kind}
              onChange={(e) => setKind(e.target.value as ExamRegion["kind"])}
              className="rounded border border-slate-300 px-2 py-1"
            >
              <option value="name">Name</option>
              <option value="id">ID</option>
              <option value="marker">Version marker</option>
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
          <Button
            variant="secondary"
            size="sm"
            type="button"
            ref={addButtonRef}
            disabled={kind === "question" && regionQuestionId === null}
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
        <Button
          variant="secondary"
          size="sm"
          aria-label="Zoom out"
          disabled={zoom <= MIN_ZOOM}
          onClick={() => zoomStep(-ZOOM_STEP)}
        >
          −
        </Button>
        <span className="w-12 text-center text-slate-600" aria-live="polite">
          {Math.round(zoom * 100)}%
        </span>
        <Button
          variant="secondary"
          size="sm"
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
                label:
                  r.kind === "question" ? questionTitle(r.question_id) : undefined,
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
                displayLabel={regionDisplayLabel(r)}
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
            Drag on the page to mark{" "}
            {kind === "question"
              ? `a region for ${questionTitle(regionQuestionId ?? undefined)}`
              : `a ${kind} region`}
            , or use the Add region button to create one without
            dragging; drag a region's edges or corners to resize it.
            Pinch or Ctrl/⌘-scroll to zoom and two-finger scroll to pan.
            Regions are stored in normalized coordinates and saved as a
            new revision.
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
              title={
                r.kind === "question"
                  ? `Question: ${questionTitle(r.question_id)}`
                  : `${r.kind.toUpperCase()} region`
              }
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
          <Button
            variant="primary"
            size="lg"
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

      {canEdit ? (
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
            <Button
              variant="primary"
              size="lg"
              disabled={!scanFile || busy}
              onClick={() => void runPreview()}
            >
              {busy ? "Working…" : "Preview crops"}
            </Button>
            {preview ? (
              <InkToggle value={previewInk} onChange={setPreviewInk} />
            ) : null}
          </div>
          {preview ? (
            <div className="flex flex-wrap gap-3">
              {preview.crops.map((c, i) => (
                <figure key={i} className="space-y-1">
                  {/* No alt: the visible figcaption labels the image via
                      aria-labelledby — one programmatic source (A11Y-15). */}
                  <img
                    src={
                      previewInk === "enhance" && c.image_enhanced
                        ? c.image_enhanced
                        : c.image
                    }
                    aria-labelledby={`${previewCaptionBase}-crop-${i}`}
                    className="rounded border border-slate-300"
                  />
                  <figcaption
                    id={`${previewCaptionBase}-crop-${i}`}
                    className="text-xs text-slate-600"
                  >
                    {c.kind} identity crop — sample scan page{" "}
                    {(previewScanPage ?? page) + 1}
                  </figcaption>
                </figure>
              ))}
              {preview.crops.length === 0 ? (
                <p className="text-sm text-slate-600">
                  No regions marked on this page.
                </p>
              ) : null}
            </div>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
