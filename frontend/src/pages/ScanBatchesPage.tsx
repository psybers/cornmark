import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { pdfjs } from "react-pdf";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

import {
  ApiError,
  batchPageImageUrl,
  deleteScanBatch,
  examPacketFileUrl,
  getCourse,
  listTemplateVersions,
  getScanBatch,
  listScanBatches,
  packetPageImageUrl,
  reorderBatchPages,
  reorderPacketPages,
  setScanBatchVersion,
  uploadScanBatch,
  type ExamPacket,
  type InkVariant,
  type ScanBatch,
  type ScanBatchDetail,
  type TemplateVersion,
} from "../api/client";
import { FilePicker } from "../components/FilePicker";
import { HelpLink } from "../components/HelpLink";
import { InkToggle } from "../components/InkToggle";
import { PdfPageThumb } from "../components/PdfPageThumb";
import { PdfViewerDialog } from "../components/PdfViewerDialog";
import { RetryableImage } from "../components/RetryableImage";
import { StatusText } from "../components/StatusText";
import { formatPageRanges } from "../lib/pageRanges";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { InlineError } from "../components/states";
import { Button } from "../components/Button";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

function formatFileSizeLimit(bytes: number): string {
  const mebibytes = bytes / (1024 * 1024);
  if (Number.isInteger(mebibytes)) {
    return `${mebibytes.toLocaleString()} MiB`;
  }
  if (bytes >= 1024 * 1024) {
    return `${mebibytes.toFixed(1)} MiB`;
  }
  return `${bytes.toLocaleString()} bytes`;
}

function pluralPages(count: number): string {
  return `${count.toLocaleString()} page${count === 1 ? "" : "s"}`;
}

async function countPdfPages(file: File): Promise<number | null> {
  // pdf.js is already part of the scan-review bundle. Counting client-side
  // is a preflight convenience only; corrupt/unreadable files remain the
  // server's authoritative validation path. jsdom tests may not provide
  // either object URLs or the real getDocument implementation.
  if (
    typeof pdfjs.getDocument !== "function" ||
    typeof URL.createObjectURL !== "function"
  ) {
    return null;
  }
  const url = URL.createObjectURL(file);
  let loadingTask: ReturnType<typeof pdfjs.getDocument> | null = null;
  try {
    loadingTask = pdfjs.getDocument({ url });
    const document = await loadingTask.promise;
    return document.numPages;
  } catch {
    return null;
  } finally {
    URL.revokeObjectURL(url);
    if (loadingTask) {
      void loadingTask.destroy().catch(() => undefined);
    }
  }
}

function errorDetail(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    const fieldErrors = err.fieldErrors
      ? Object.entries(err.fieldErrors)
          .map(([field, messages]) => `${field}: ${messages.join(" ")}`)
          .join("; ")
      : "";
    return fieldErrors ? `${err.message} (${fieldErrors})` : err.message;
  }
  return err instanceof Error ? err.message : fallback;
}

function scanUploadErrorMessage(err: unknown): string {
  const rawDetail = errorDetail(err, "Upload failed.");
  const detail = rawDetail.replace(
    /(\d[\d,]*)-byte limit/g,
    (_match, digits: string) =>
      `${formatFileSizeLimit(Number(digits.replace(/,/g, "")))} limit`,
  );
  const lower = detail.toLowerCase();
  const rawLower = rawDetail.toLowerCase();
  if (lower.includes("byte limit") || rawLower.includes("byte limit")) {
    return `${detail} Split the scan into complete-packet-aligned files or reduce the scan resolution, then upload the smaller files.`;
  }
  if (lower.includes("page limit")) {
    return `${detail} Split the scan into smaller files, ending every file at a complete-packet boundary.`;
  }
  if (lower.includes("not a multiple")) {
    return `${detail} Split or rescan the batch so every upload contains only complete fixed-size packets; incomplete packets are rejected.`;
  }
  return detail;
}

export function ScanBatchesPage() {
  usePageTitle("Scan batches");
  const { courseId, assignmentId } = useParams<{
    courseId: string;
    assignmentId: string;
  }>();
  const aid = Number(assignmentId);
  const [isStaff, setIsStaff] = useState(false);

  useEffect(() => {
    if (!courseId) return;
    let cancelled = false;
    getCourse(courseId)
      .then((course) => {
        if (!cancelled) {
          setIsStaff(course.role === "instructor" || course.role === "ta");
        }
      })
      .catch(() => {
        /* role stays false */
      });
    return () => {
      cancelled = true;
    };
  }, [courseId]);

  return (
    <div className="space-y-6">
      <div>
        <div className="flex items-center justify-between">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="mt-2 text-2xl font-bold">Scan batches</h1>
            <HelpLink {...STAFF_HELP.scanBatches} />
          </div>
          <Link
            to={`/courses/${courseId}/exams/${aid}/verify-matches`}
            className="rounded bg-sky-700 px-3 py-1.5 text-sm text-white hover:bg-sky-800"
          >
            Verify matches →
          </Link>
        </div>
        <p className="mt-1 text-sm text-slate-600">
          Upload scanned exam PDFs. Each batch is split into fixed-size
          packets by the template page count; the original scan and page
          order are preserved.
        </p>
      </div>

      {courseId && aid ? (
        <ScanBatchesPanel
          courseId={courseId}
          aid={aid}
          canEdit={isStaff}
          canDelete={isStaff}
        />
      ) : null}
    </div>
  );
}

// --- Scan batches and packets (P03-03) ------------------------------------

function ScanBatchesPanel({
  courseId,
  aid,
  canEdit,
  canDelete,
}: {
  courseId: string;
  aid: number;
  canEdit: boolean;
  canDelete: boolean;
}) {
  const [batches, setBatches] = useState<ScanBatch[]>([]);
  const [detail, setDetail] = useState<ScanBatchDetail | null>(null);
  const [searchParams, setSearchParams] = useSearchParams();
  const batchParam = searchParams.get("batch");
  const requestedBatchId =
    batchParam && /^\d+$/.test(batchParam) && Number(batchParam) > 0
      ? Number(batchParam)
      : null;
  const lastRequestedBatchRef = useRef<string | null>(null);
  const detailRequestRef = useRef(0);
  const [versions, setVersions] = useState<TemplateVersion[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [filePageCount, setFilePageCount] = useState<number | null>(null);
  const [filePageCounting, setFilePageCounting] = useState(false);
  const fileSelectionRef = useRef(0);
  const [limits, setLimits] = useState<{
    maxFileBytes: number;
    maxFilePages: number;
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [res, tpl] = await Promise.all([
        listScanBatches(courseId, aid),
        listTemplateVersions(courseId, aid).catch(() => []),
      ]);
      setBatches(res.results);
      setVersions(tpl);
      setLimits(
        Number.isFinite(res.max_file_bytes) && Number.isFinite(res.max_file_pages)
          ? { maxFileBytes: res.max_file_bytes, maxFilePages: res.max_file_pages }
          : null,
      );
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
      const requestId = detailRequestRef.current + 1;
      detailRequestRef.current = requestId;
      try {
        const nextDetail = await getScanBatch(courseId, aid, batchId);
        if (detailRequestRef.current === requestId) {
          setDetail(nextDetail);
          setDetailError(null);
        }
      } catch (err) {
        if (detailRequestRef.current === requestId) {
          setDetailError(err instanceof ApiError ? err.message : "Failed to load batch.");
        }
      }
    },
    [courseId, aid],
  );

  // Batch details are addressable as ?batch=<database id> so review blockers
  // can link directly to the batch staff need to inspect. Only react when the
  // parameter itself changes; closing the detail removes the parameter and
  // therefore does not immediately reopen it.
  useEffect(() => {
    const raw = batchParam;
    if (raw === lastRequestedBatchRef.current) return;
    lastRequestedBatchRef.current = raw;
    if (raw && /^\d+$/.test(raw) && Number(raw) > 0) {
      // The detail request itself is external synchronization; deferring it
      // keeps the effect from synchronously cascading a detail state update.
      void Promise.resolve().then(() => openBatch(Number(raw)));
    } else {
      // Browser back/forward navigation that removes or invalidates the
      // parameter closes the detail as well as manual close controls.
      detailRequestRef.current += 1;
      void Promise.resolve().then(() => {
        setDetail(null);
        setDetailError(null);
      });
    }
  }, [batchParam, openBatch]);

  const showBatch = (batchId: number) => {
    if (requestedBatchId === batchId) {
      // When a deep-linked detail load failed, the visible URL already names
      // the intended batch. Clicking that row must still issue a real retry.
      void openBatch(batchId);
      return;
    }
    setSearchParams((current) => {
      const next = new URLSearchParams(current);
      next.set("batch", String(batchId));
      return next;
    });
  };

  const closeBatch = useCallback(() => {
    detailRequestRef.current += 1;
    setDetail(null);
    setDetailError(null);
    setSearchParams((current) => {
      if (!current.has("batch")) return current;
      const next = new URLSearchParams(current);
      next.delete("batch");
      return next;
    }, { replace: true });
  }, [setSearchParams]);

  // Only the detail named by the current URL is visible/actionable. A stale
  // previously loaded detail must not remain interactive while its replacement
  // is in flight, because its refresh actions would otherwise invalidate the
  // URL-targeted request.
  const visibleDetail =
    requestedBatchId !== null && detail?.id === requestedBatchId ? detail : null;

  // Poll while any batch is queued/processing so packets appear as the
  // splitter discovers them and the list counts stay current.
  const unresolved =
    batches.some(
      (b) =>
        !b.version_hold && (b.status === "queued" || b.status === "processing"),
    ) ||
    (!visibleDetail?.version_hold &&
      (visibleDetail?.status === "queued" || visibleDetail?.status === "processing"));
  useEffect(() => {
    if (!unresolved) return;
    const timer = setInterval(() => {
      void refresh();
      if (requestedBatchId !== null) void openBatch(requestedBatchId);
    }, 2000);
    return () => clearInterval(timer);
  }, [unresolved, requestedBatchId, refresh, openBatch]);

  const packetVersions = versions
    .map((version) => ({
      label: version.label,
      pages: version.current_revision?.page_count ?? null,
    }))
    .filter(
      (version): version is { label: string; pages: number } =>
        typeof version.pages === "number" && version.pages > 0,
    );
  const packetSizes = Array.from(new Set(packetVersions.map((v) => v.pages)));
  const packetRequirementText = packetVersions.length
    ? packetVersions
        .map((v) => `version ${v.label}: ${pluralPages(v.pages)} per packet`)
        .join("; ")
    : "";

  let fileValidationError: string | null = null;
  if (file && limits && file.size > limits.maxFileBytes) {
    fileValidationError = `This file is ${formatFileSizeLimit(file.size)}; the maximum is ${formatFileSizeLimit(limits.maxFileBytes)}. Reduce the scan resolution or split the scan into complete-packet-aligned files.`;
  } else if (file && limits && filePageCount !== null && filePageCount > limits.maxFilePages) {
    fileValidationError = `This PDF has ${pluralPages(filePageCount)}; the maximum is ${pluralPages(limits.maxFilePages)}. Split the scan into smaller files, ending every file at a complete-packet boundary.`;
  } else if (
    file &&
    filePageCount !== null &&
    packetSizes.length > 0 &&
    !packetSizes.some((size) => filePageCount % size === 0)
  ) {
    fileValidationError = `This PDF has ${pluralPages(filePageCount)}, which cannot make complete packets for ${packetRequirementText}. Split or rescan the batch so every upload ends at a packet boundary.`;
  }

  const chooseFile = (nextFile: File | null) => {
    const selection = fileSelectionRef.current + 1;
    fileSelectionRef.current = selection;
    setFile(nextFile);
    setFilePageCount(null);
    setFilePageCounting(Boolean(nextFile));
    setError(null);
    if (!nextFile) return;
    void countPdfPages(nextFile).then((count) => {
      if (fileSelectionRef.current === selection) {
        setFilePageCount(count);
        setFilePageCounting(false);
      }
    });
  };

  const upload = async () => {
    if (!file || fileValidationError || filePageCounting) return;
    setBusy(true);
    setError(null);
    try {
      const batch = await uploadScanBatch(courseId, aid, file);
      fileSelectionRef.current += 1;
      setFile(null);
      setFilePageCount(null);
      setFilePageCounting(false);
      await refresh();
      showBatch(batch.id);
    } catch (err) {
      setError(scanUploadErrorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="rounded-lg border border-slate-200 bg-white p-4">
      {error ? (
        <InlineError className="mt-2">{error}</InlineError>
      ) : null}
      {detailError ? (
        <InlineError className="mt-2">{detailError}</InlineError>
      ) : null}
      {canEdit ? (
        <div className="mt-3 space-y-3">
          <div
            id="scan-upload-constraints"
            className="max-w-3xl rounded border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-700"
          >
            <p>
              {limits
                ? `Server limits: up to ${formatFileSizeLimit(limits.maxFileBytes)} and ${pluralPages(limits.maxFilePages)} per scan PDF.`
                : "Server upload limits are still loading; the server remains the final validation check."}
            </p>
            {packetRequirementText ? (
              <p className="mt-1">
                Fixed packet size: {packetRequirementText}. Every upload must contain
                complete packets; incomplete packets are rejected.
              </p>
            ) : null}
            <p className="mt-1">
              For large scans, split files at packet boundaries before upload or reduce
              the scan resolution.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <FilePicker
              accept="application/pdf"
              ariaLabel="Scanned exam batch PDF"
              ariaDescribedby={
                fileValidationError
                  ? "scan-upload-constraints scan-upload-file-error"
                  : "scan-upload-constraints"
              }
              ariaInvalid={Boolean(fileValidationError)}
              label="Choose scan PDF"
              disabled={busy}
              fileName={file?.name}
              onChange={(files) => chooseFile(files[0] ?? null)}
            />
            <Button
              variant="primary"
              size="sm"
              type="button"
              disabled={!file || busy || filePageCounting || Boolean(fileValidationError)}
              onClick={() => void upload()}
            >
              {busy ? "Uploading…" : "Upload batch"}
            </Button>
          </div>
          {fileValidationError ? (
            <p id="scan-upload-file-error" role="alert" className="text-sm text-red-700">
              {fileValidationError}
            </p>
          ) : null}
          {file && filePageCount !== null && !fileValidationError ? (
            <p className="text-sm text-slate-600">
              Selected PDF has {pluralPages(filePageCount)}.
            </p>
          ) : null}
          <StatusText tone="polite" className="text-sm text-slate-700 empty:m-0">
            {filePageCounting
              ? "Checking the PDF page count before upload…"
              : busy
                ? `Uploading ${file?.name ?? "the scan"}. Large scans can take several minutes; keep this page open. Validation and packet splitting begin after the upload completes.`
                : ""}
          </StatusText>
          {busy ? (
            <div
              role="progressbar"
              aria-label="Scan upload progress"
              className="h-2 w-full max-w-md overflow-hidden rounded bg-slate-200"
            >
              <div className="h-full w-1/3 animate-pulse rounded bg-sky-700" />
            </div>
          ) : null}
        </div>
      ) : null}
      <ul className="mt-3 space-y-1 text-sm">
        {batches.map((b) => (
          <li key={b.id}>
            <Button variant="text" size="sm"
              type="button"
              onClick={() =>
                visibleDetail?.id === b.id ? closeBatch() : showBatch(b.id)
              }
              aria-expanded={visibleDetail?.id === b.id}
            >
              {b.original_filename || `Batch ${b.id}`}
            </Button>{" "}
            — {b.page_count} pages, {b.packet_count} packets,{" "}
            {b.version_hold
              ? "version needed, "
              : b.version_label
                ? `version ${b.version_label}, `
                : ""}
            <StatusText
              as="span"
              tone={b.status === "failed" ? "assertive" : "polite"}
            >
              {b.status}
              {b.error ? ` (${b.error})` : ""}
            </StatusText>
          </li>
        ))}
        {batches.length === 0 ? (
          <li className="text-slate-600">No batches uploaded yet.</li>
        ) : null}
      </ul>
      {visibleDetail ? (
        <BatchDetail
          key={visibleDetail.id}
          courseId={courseId}
          aid={aid}
          detail={visibleDetail}
          versions={versions}
          canEdit={canEdit}
          canDelete={canDelete}
          onClose={closeBatch}
          onDeleted={() => {
            closeBatch();
            void refresh();
          }}
          onChanged={() => {
            void openBatch(visibleDetail.id);
            void refresh();
          }}
        />
      ) : null}
    </section>
  );
}

function versionDetectionText(detail: ScanBatchDetail): string | null {
  const detection = detail.version_detection;
  if (detail.version_hold) {
    const reason = detection?.detail || "Version detection did not identify a version.";
    return `${reason} Choose a version below to start splitting.`;
  }
  if (detection?.status === "detected") {
    return detection.detail || null;
  }
  return null;
}

function BatchDetail({
  courseId,
  aid,
  detail,
  versions,
  canEdit,
  canDelete,
  onClose,
  onDeleted,
  onChanged,
}: {
  courseId: string;
  aid: number;
  detail: ScanBatchDetail;
  versions: TemplateVersion[];
  canEdit: boolean;
  canDelete: boolean;
  onClose: () => void;
  onDeleted: () => void;
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState<number | null>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [ink, setInk] = useState<InkVariant>("");
  const [versionPick, setVersionPick] = useState<number | null>(null);
  const [versionBusy, setVersionBusy] = useState(false);

  useEffect(() => {
    const target = headingRef.current;
    if (!target) return;
    if (typeof target.scrollIntoView === "function") target.scrollIntoView();
    target.focus({ preventScroll: true });
  }, []);

  // Version may change only while the batch has produced no packets.
  const versionLocked = detail.packets.length > 0;
  const detectionText = versionDetectionText(detail);

  const changeVersion = async () => {
    if (versionPick === null) return;
    setVersionBusy(true);
    setError(null);
    try {
      await setScanBatchVersion(courseId, aid, detail.id, versionPick);
      setVersionPick(null);
      onChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Version change failed.");
    } finally {
      setVersionBusy(false);
    }
  };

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
        <h3
          ref={headingRef}
          tabIndex={-1}
          className="font-medium focus-visible:outline-2 focus-visible:outline-sky-600"
        >
          Batch {detail.id}
          {detail.original_filename ? ` — ${detail.original_filename}` : ""}
          {detail.version_hold ? (
            <span className="ml-2 rounded bg-amber-100 px-1.5 py-0.5 text-xs font-normal text-amber-900">
              version needed
            </span>
          ) : detail.version_label ? (
            <span className="ml-2 rounded bg-sky-100 px-1.5 py-0.5 text-xs font-normal text-sky-900">
              version {detail.version_label}
            </span>
          ) : null}
          <span className="ml-2 inline-block align-middle">
            <InkToggle value={ink} onChange={setInk} />
          </span>
        </h3>
        {canDelete ? (
          confirmDelete ? (
            <span className="flex items-center gap-2 text-sm">
              <span className="text-red-700">Delete this batch and its packets?</span>
              <Button variant="danger" size="xs" className="py-1"
                disabled={deleting}
                onClick={() => void remove()}
              >
                {deleting ? "Deleting…" : "Confirm"}
              </Button>
              <Button
                variant="secondary"
                size="xs"
                className="py-1"
                type="button"
                onClick={() => setConfirmDelete(false)}
              >
                Cancel
              </Button>
            </span>
          ) : (
            <Button variant="secondary" size="xs" className="py-1 border-red-300 text-red-700 hover:bg-red-50"
              onClick={() => setConfirmDelete(true)}
            >
              Delete batch
            </Button>
          )
        ) : null}
        <button
          type="button"
          onClick={onClose}
          aria-label="Close batch preview"
          className="inline-flex min-h-6 min-w-6 items-center justify-center rounded px-2 text-lg leading-none text-slate-600 hover:bg-slate-100 hover:text-slate-800"
        >
          ×
        </button>
      </div>
      {error ? (
        <InlineError className="mt-1">{error}</InlineError>
      ) : null}
      {detectionText ? (
        <StatusText
          className={`mt-1 text-xs ${detail.version_hold ? "text-amber-700" : "text-slate-600"}`}
        >
          {detectionText}
        </StatusText>
      ) : null}
      {canEdit && versions.length > 1 && !versionLocked ? (
        <div className="mt-2 flex items-center gap-2 text-sm">
          <label className="text-slate-600">
            Batch version{" "}
            <select
              value={versionPick ?? detail.version ?? ""}
              onChange={(e) => setVersionPick(Number(e.target.value))}
              className="rounded border border-slate-300 px-2 py-1"
              aria-label="Batch version"
            >
              {detail.version === null ? (
                <option value="" disabled>
                  Choose a version
                </option>
              ) : null}
              {versions.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.label}
                </option>
              ))}
            </select>
          </label>
          <Button
            variant="secondary"
            size="xs"
            className="py-1"
            type="button"
            disabled={versionBusy || versionPick === null || versionPick === detail.version}
            onClick={() => void changeVersion()}
          >
            {versionBusy ? "Saving…" : detail.version_hold ? "Confirm version" : "Change version"}
          </Button>
          <span className="text-xs text-slate-600">
            {detail.version_hold
              ? "Splitting starts after confirmation."
              : "Locked once packets exist."}
          </span>
        </div>
      ) : null}
      <BatchPageOrderStrip
        courseId={courseId}
        aid={aid}
        detail={detail}
        canEdit={canEdit}
        ink={ink}
        onChanged={onChanged}
      />
      <div className="mt-2 grid items-start gap-3 sm:grid-cols-2">
        {detail.packets.map((p) => (
          <PacketCard
            key={p.id}
            courseId={courseId}
            aid={aid}
            packet={p}
            ink={ink}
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
  ink,
  canEdit,
  busy,
  onMove,
}: {
  courseId: string;
  aid: number;
  packet: ExamPacket;
  ink: InkVariant;
  canEdit: boolean;
  busy: boolean;
  onMove: (from: number, to: number) => void;
}) {
  const [open, setOpen] = useState(false);
  const [viewerPage, setViewerPage] = useState<number | null>(null);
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
          <span className="ml-2 text-xs font-normal text-slate-600">
            source pages {formatPageRanges(packet.page_map)}
            {packet.status === "confirmed" && packet.student_name
              ? ` · confirmed as ${packet.student_name}`
              : packet.status !== "candidate"
                ? ` · ${packet.status}`
                : ""}
          </span>
        </span>
        <span aria-hidden="true" data-disclosure-glyph="" className="text-3xl leading-none text-slate-600">
          {open ? "▾" : "▸"}
        </span>
      </button>
      {open ? (
      <div className="mt-2 flex flex-wrap gap-2">
        {packet.page_map.map((srcPage, i) => (
          <figure key={i} className="w-28">
            <PdfPageThumb
              src={packetPageImageUrl(courseId, aid, packet.id, i, packet.page_order_version, ink)}
              label={`Packet ${packet.packet_index + 1} page ${i + 1} (source page ${srcPage + 1})`}
              onOpen={() => setViewerPage(i + 1)}
              imgClassName="h-[145px] w-full object-contain"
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
      {viewerPage !== null ? (
        <PdfViewerDialog
          url={examPacketFileUrl(courseId, aid, packet.id, ink)}
          initialPage={viewerPage}
          pageCount={packet.page_map.length}
          label={`Packet ${packet.packet_index + 1}`}
          onClose={() => setViewerPage(null)}
        />
      ) : null}
    </div>
  );
}


function BatchPageOrderStrip({
  courseId,
  aid,
  detail,
  canEdit,
  ink,
  onChanged,
}: {
  courseId: string;
  aid: number;
  detail: ScanBatchDetail;
  canEdit: boolean;
  ink: InkVariant;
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
          <span className="ml-2 text-xs font-normal text-slate-600">
            packets are fixed-size chunks of this order
          </span>
        </span>
        <span aria-hidden="true" data-disclosure-glyph="" className="text-3xl leading-none text-slate-600">
          {open ? "▾" : "▸"}
        </span>
      </button>
      {error ? (
        <InlineError className="mt-1">{error}</InlineError>
      ) : null}
      {open ? (
      <div className="mt-2 flex flex-wrap gap-2">
        {order.map((srcPage, i) => (
          <figure key={i} className="w-20">
            <RetryableImage
              src={batchPageImageUrl(courseId, aid, detail.id, srcPage, ink)}
              alt={`Batch page position ${i + 1} (source page ${srcPage + 1})`}
              className="h-[104px] w-full rounded border border-slate-200 bg-slate-50 object-contain"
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
