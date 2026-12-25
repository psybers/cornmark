import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router";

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
  const [versions, setVersions] = useState<TemplateVersion[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [res, tpl] = await Promise.all([
        listScanBatches(courseId, aid),
        listTemplateVersions(courseId, aid).catch(() => []),
      ]);
      setBatches(res.results);
      setVersions(tpl);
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

  // Poll while any batch is queued/processing so packets appear as the
  // splitter discovers them and the list counts stay current.
  const detailId = detail?.id ?? null;
  const unresolved =
    batches.some(
      (b) =>
        !b.version_hold && (b.status === "queued" || b.status === "processing"),
    ) ||
    (!detail?.version_hold &&
      (detail?.status === "queued" || detail?.status === "processing"));
  useEffect(() => {
    if (!unresolved) return;
    const timer = setInterval(() => {
      void refresh();
      if (detailId !== null) void openBatch(detailId);
    }, 2000);
    return () => clearInterval(timer);
  }, [unresolved, detailId, refresh, openBatch]);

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
      {error ? (
        <InlineError className="mt-2">{error}</InlineError>
      ) : null}
      {canEdit ? (
        <div className="mt-3 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <FilePicker
              accept="application/pdf"
              ariaLabel="Scanned exam batch PDF"
              label="Choose scan PDF"
              fileName={file?.name}
              onChange={(files) => setFile(files[0] ?? null)}
            />
            <Button
              variant="primary"
              size="sm"
              type="button"
              disabled={!file || busy}
              onClick={() => void upload()}
            >
              {busy ? "Uploading…" : "Upload batch"}
            </Button>
          </div>
        </div>
      ) : null}
      <ul className="mt-3 space-y-1 text-sm">
        {batches.map((b) => (
          <li key={b.id}>
            <Button variant="text" size="sm"
              type="button"
              onClick={() =>
                detail?.id === b.id ? setDetail(null) : void openBatch(b.id)
              }
              aria-expanded={detail?.id === b.id}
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
      {detail ? (
        <BatchDetail
          key={detail.id}
          courseId={courseId}
          aid={aid}
          detail={detail}
          versions={versions}
          canEdit={canEdit}
          canDelete={canDelete}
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
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [ink, setInk] = useState<InkVariant>("");
  const [versionPick, setVersionPick] = useState<number | null>(null);
  const [versionBusy, setVersionBusy] = useState(false);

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
        <h3 className="font-medium">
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
