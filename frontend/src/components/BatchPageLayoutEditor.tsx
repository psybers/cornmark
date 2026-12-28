import { useEffect, useMemo, useRef, useState } from "react";

import {
  ApiError,
  batchPageImageUrl,
  saveScanBatchPageLayout,
  type InkVariant,
  type ScanBatchDetail,
} from "../api/client";
import { BatchScanViewerDialog } from "./BatchScanViewerDialog";
import { Button } from "./Button";
import { PdfPageThumb } from "./PdfPageThumb";
import { StatusText } from "./StatusText";
import { InlineError } from "./states";

function sameNumbers(a: number[], b: number[]): boolean {
  return a.length === b.length && a.every((value, index) => value === b[index]);
}

function identityOrder(count: number): number[] {
  return Array.from({ length: count }, (_, index) => index);
}

function layoutFromDetail(detail: ScanBatchDetail): { included: number[]; ignored: number[] } {
  const full =
    detail.page_order?.length === detail.page_count
      ? detail.page_order
      : identityOrder(detail.page_count);
  const ignoredSet = new Set(detail.ignored_pages ?? []);
  return {
    included: full.filter((page) => !ignoredSet.has(page)),
    ignored: full.filter((page) => ignoredSet.has(page)),
  };
}

/**
 * Reinsert unignored pages at their original scan positions: each page
 * lands after the nearest currently included page with a lower source
 * page index, so pages return to their original scan neighbors instead
 * of the end of the packet sequence. Ranking by committed layout order
 * would be wrong here — saves append ignored pages at the end of the
 * stored permutation, discarding their pre-ignore positions. Pages
 * restored together keep their original relative order.
 */
function reinsertInScanOrder(included: number[], pages: number[]): number[] {
  const result = [...included];
  const sorted = [...pages].sort((a, b) => a - b);
  for (const page of sorted) {
    // Anchor to the nearest scan neighbor, not the last smaller page in
    // list order: once staff have deliberately moved a block of
    // lower-numbered pages later in the sequence, those pages must not
    // drag the restored page to the end with them. The restored page
    // belongs immediately after its closest included scan predecessor
    // (or before its closest successor when no predecessor is included).
    const predecessors = result.filter((candidate) => candidate < page);
    let insertAt = result.length;
    if (predecessors.length > 0) {
      insertAt = result.indexOf(Math.max(...predecessors)) + 1;
    } else {
      const successors = result.filter((candidate) => candidate > page);
      if (successors.length > 0) {
        insertAt = result.indexOf(Math.min(...successors));
      }
    }
    result.splice(insertAt, 0, page);
  }
  return result;
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const fields = error.fieldErrors
      ? Object.entries(error.fieldErrors)
          .map(([field, messages]) => `${field}: ${messages.join(" ")}`)
          .join("; ")
      : "";
    return fields ? `${error.message} (${fields})` : error.message;
  }
  return error instanceof Error ? error.message : "Save failed.";
}

function shiftRangeVerb(selected: Set<number>, page: number): string {
  return selected.has(page) ? "Deselected" : "Selected";
}

function toggleInSet(values: Set<number>, page: number): Set<number> {
  const next = new Set(values);
  if (next.has(page)) next.delete(page);
  else next.add(page);
  return next;
}

interface EditorPageCardProps {
  courseId: string;
  aid: number;
  batchId: number;
  pageOrderVersion: number;
  ink: InkVariant;
  page: number;
  position: number | null;
  selected: boolean;
  disabled: boolean;
  onToggle: (page: number, shiftKey: boolean) => void;
  onOpen: (page: number) => void;
}

function EditorPageCard({
  courseId,
  aid,
  batchId,
  pageOrderVersion,
  ink,
  page,
  position,
  selected,
  disabled,
  onToggle,
  onOpen,
}: EditorPageCardProps) {
  const imageUrl = batchPageImageUrl(courseId, aid, batchId, page, ink, pageOrderVersion);
  const label =
    position === null
      ? `Ignored source page ${page + 1}`
      : `Included position ${position + 1}, source page ${page + 1}`;
  const selectText =
    position === null
      ? `Select ignored source page ${page + 1}`
      : `Select included position ${position + 1}`;
  return (
    <figure
      className={`w-30 rounded border p-1 ${
        selected ? "border-sky-600 bg-sky-50" : "border-slate-200 bg-white"
      }`}
    >
      <PdfPageThumb
        src={imageUrl}
        label={`batch scan ${label}`}
        viewerName="scan viewer"
        onOpen={() => onOpen(page)}
        imgClassName="h-36 w-full object-contain"
      />
      <figcaption className="mt-1 space-y-1 text-xs text-slate-700">
        <div className="font-medium">
          {position === null ? "Ignored" : `Position ${position + 1}`} · source {page + 1}
        </div>
        <label className="flex min-h-6 items-center gap-1.5">
          <input
            type="checkbox"
            checked={selected}
            disabled={disabled}
            onChange={(event) => onToggle(page, (event.nativeEvent as MouseEvent).shiftKey === true)}
          />
          <span>{selectText}</span>
        </label>
      </figcaption>
    </figure>
  );
}

export interface BatchPageLayoutEditorProps {
  courseId: string;
  aid: number;
  detail: ScanBatchDetail;
  canEdit: boolean;
  ink: InkVariant;
  onChanged: () => void;
}

/**
 * Staged whole-batch correction editor (ADR 0146). Staff arrange the
 * included source pages and explicitly set aside ignored pages locally;
 * one Save sends the complete permutation, ignored-page list, and CAS
 * version to the server, which validates and re-splits fixed packets.
 */
export function BatchPageLayoutEditor({
  courseId,
  aid,
  detail,
  canEdit,
  ink,
  onChanged,
}: BatchPageLayoutEditorProps) {
  const baseline = useMemo(() => layoutFromDetail(detail), [detail]);
  const disclosureRef = useRef<HTMLButtonElement>(null);
  const includedAnchorRef = useRef<number | null>(null);
  const ignoredAnchorRef = useRef<number | null>(null);
  const layoutVersionRef = useRef(detail.page_order_version);
  const [open, setOpen] = useState(detail.page_correction_hold);
  const [included, setIncluded] = useState<number[]>(baseline.included);
  const [ignored, setIgnored] = useState<number[]>(baseline.ignored);
  const [selectedIncluded, setSelectedIncluded] = useState<Set<number>>(new Set());
  const [selectedIgnored, setSelectedIgnored] = useState<Set<number>>(new Set());
  const [rangeStart, setRangeStart] = useState("");
  const [rangeEnd, setRangeEnd] = useState("");
  const [targetPosition, setTargetPosition] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState("");
  const [viewerPage, setViewerPage] = useState<number | null>(null);

  useEffect(() => {
    if (layoutVersionRef.current === detail.page_order_version) return;
    layoutVersionRef.current = detail.page_order_version;
    setIncluded(baseline.included);
    setIgnored(baseline.ignored);
    setSelectedIncluded(new Set());
    setSelectedIgnored(new Set());
    setError(null);
    includedAnchorRef.current = null;
    ignoredAnchorRef.current = null;
  }, [baseline, detail.page_order_version]);

  const packetSize =
    detail.packet_size ?? detail.packets.find((packet) => packet.page_map.length > 0)?.page_map.length ?? null;
  const dirty = !sameNumbers(included, baseline.included) || !sameNumbers(ignored, baseline.ignored);
  const validLayout =
    packetSize !== null && packetSize > 0 && included.length > 0 && included.length % packetSize === 0;
  const packetCount = validLayout && packetSize ? included.length / packetSize : null;
  const selectedIncludedPages = included.filter((page) => selectedIncluded.has(page));
  const selectedIgnoredPages = ignored.filter((page) => selectedIgnored.has(page));

  const togglePageSelection = (
    page: number,
    shiftKey: boolean,
    list: number[],
    selected: Set<number>,
    setSelected: (next: Set<number>) => void,
    anchorRef: { current: number | null },
    describe: (lo: number, hi: number) => string,
  ) => {
    if (shiftKey && anchorRef.current !== null) {
      const anchorIndex = list.indexOf(anchorRef.current);
      const pageIndex = list.indexOf(page);
      if (anchorIndex !== -1 && pageIndex !== -1 && anchorIndex !== pageIndex) {
        const lo = Math.min(anchorIndex, pageIndex);
        const hi = Math.max(anchorIndex, pageIndex);
        const target = !selected.has(page);
        const next = new Set(selected);
        for (const rangePage of list.slice(lo, hi + 1)) {
          if (target) next.add(rangePage);
          else next.delete(rangePage);
        }
        setSelected(next);
        setStatus(describe(lo, hi));
        return;
      }
    }
    setSelected(toggleInSet(selected, page));
    anchorRef.current = page;
  };

  const toggleIncludedSelection = (page: number, shiftKey: boolean) =>
    togglePageSelection(
      page,
      shiftKey,
      included,
      selectedIncluded,
      setSelectedIncluded,
      includedAnchorRef,
      (lo, hi) =>
        `${shiftRangeVerb(selectedIncluded, page)} included positions ${lo + 1} through ${hi + 1}.`,
    );

  const toggleIgnoredSelection = (page: number, shiftKey: boolean) =>
    togglePageSelection(
      page,
      shiftKey,
      ignored,
      selectedIgnored,
      setSelectedIgnored,
      ignoredAnchorRef,
      (lo, hi) =>
        `${shiftRangeVerb(selectedIgnored, page)} ignored list entries ${lo + 1} through ${hi + 1}.`,
    );

  const reset = () => {
    setIncluded(baseline.included);
    setIgnored(baseline.ignored);
    setSelectedIncluded(new Set());
    setSelectedIgnored(new Set());
    setError(null);
    setStatus("Unsaved batch layout changes discarded.");
  };

  const selectRange = () => {
    const start = Number(rangeStart);
    const end = Number(rangeEnd);
    if (!Number.isInteger(start) || !Number.isInteger(end) || start < 1 || end < start || end > included.length) {
      setError(`Choose a range between 1 and ${included.length}.`);
      return;
    }
    setError(null);
    const next = new Set(selectedIncluded);
    for (const page of included.slice(start - 1, end)) next.add(page);
    setSelectedIncluded(next);
    setStatus(`Selected included positions ${start} through ${end}.`);
  };

  const moveSelected = () => {
    if (selectedIncludedPages.length === 0) return;
    const target = Number(targetPosition);
    const maxStart = included.length - selectedIncludedPages.length + 1;
    if (!Number.isInteger(target) || target < 1 || target > maxStart) {
      setError(`Choose a target position between 1 and ${maxStart}.`);
      return;
    }
    setError(null);
    const remaining = included.filter((page) => !selectedIncluded.has(page));
    const insertion = target - 1;
    const next = [
      ...remaining.slice(0, insertion),
      ...selectedIncludedPages,
      ...remaining.slice(insertion),
    ];
    setIncluded(next);
    setStatus(
      `Staged ${selectedIncludedPages.length} page${selectedIncludedPages.length === 1 ? "" : "s"} at position ${target}. Save the layout to apply the change.`,
    );
  };

  const ignoreSelected = () => {
    if (selectedIncludedPages.length === 0) return;
    setIncluded(included.filter((page) => !selectedIncluded.has(page)));
    setIgnored([...ignored, ...selectedIncludedPages]);
    setSelectedIncluded(new Set());
    setStatus(
      `Staged ${selectedIncludedPages.length} page${selectedIncludedPages.length === 1 ? "" : "s"} as ignored. Save the layout to apply the change.`,
    );
  };

  const restorePages = (pages: number[]) => {
    if (pages.length === 0) return;
    setIgnored(ignored.filter((page) => !pages.includes(page)));
    setIncluded(reinsertInScanOrder(included, pages));
    setSelectedIgnored(new Set());
    setStatus(
      `Staged ${pages.length} page${pages.length === 1 ? "" : "s"} back in original order among the included pages. Save the layout to apply the change.`,
    );
  };

  const restoreSelected = () => restorePages(selectedIgnoredPages);

  const toggleIgnorePage = (page: number) => {
    if (ignored.includes(page)) {
      restorePages([page]);
      return;
    }
    setIncluded(included.filter((includedPage) => includedPage !== page));
    setIgnored([...ignored, page]);
    setStatus(`Staged source page ${page + 1} as ignored. Save the layout to apply the change.`);
  };

  const save = async () => {
    if (!dirty || !validLayout) return;
    setBusy(true);
    setError(null);
    try {
      await saveScanBatchPageLayout(courseId, aid, detail.id, {
        pageOrder: [...included, ...ignored],
        ignoredPages: ignored,
        expectedPageOrderVersion: detail.page_order_version,
      });
      setStatus("Batch layout saved. Packet splitting is being refreshed.");
      setOpen(false);
      disclosureRef.current?.focus();
      onChanged();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-3 rounded border border-sky-200 bg-sky-50/40 p-3">
      <button
        ref={disclosureRef}
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        className="flex w-full items-center justify-between gap-2 rounded text-left focus-visible:outline-2 focus-visible:outline-sky-600"
      >
        <span className="text-sm font-medium">
          Batch PDF correction
          <span className="ml-2 text-xs font-normal text-slate-600">
            stage reordering and ignored pages, then save once
          </span>
        </span>
        <span aria-hidden="true" data-disclosure-glyph="" className="text-3xl leading-none text-slate-600">
          {open ? "▾" : "▸"}
        </span>
      </button>
      {detail.page_correction_hold ? (
        <StatusText tone="polite" className="mt-1 text-sm text-amber-800">
          This batch is waiting for page correction before it can split. Ignore or reorder pages so
          the included count forms complete packets, then save.
        </StatusText>
      ) : null}
      <StatusText tone="polite" className="mt-1 text-sm text-slate-700 empty:m-0">
        {status}
      </StatusText>
      {open ? (
        <div className="mt-3 space-y-3">
          <div className="rounded border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700">
            <p>
              {included.length.toLocaleString()} included page{included.length === 1 ? "" : "s"}
              {packetSize ? ` of ${packetSize} per packet` : ""}
              {packetCount !== null
                ? ` → ${packetCount.toLocaleString()} complete packet${packetCount === 1 ? "" : "s"}`
                : ""}
              ; {ignored.length.toLocaleString()} ignored page{ignored.length === 1 ? "" : "s"}.
            </p>
            {!validLayout && packetSize ? (
              <p className="mt-1 text-amber-800" role="alert">
                {included.length} included page{included.length === 1 ? "" : "s"} is not a positive
                multiple of the packet size ({packetSize}). Save stays disabled until only complete
                packets remain.
              </p>
            ) : null}
            {dirty ? <p className="mt-1 font-medium text-sky-800">Unsaved batch layout changes.</p> : null}
          </div>
          {error ? <InlineError>{error}</InlineError> : null}

          {canEdit ? (
            <div className="space-y-3 rounded border border-slate-200 bg-white p-3">
              <div className="flex flex-wrap items-center gap-2">
                <Button variant="primary" size="sm" disabled={busy || !dirty || !validLayout} onClick={() => void save()}>
                  {busy ? "Saving…" : detail.page_correction_hold ? "Save layout and split batch" : "Save layout and re-split batch"}
                </Button>
                <Button variant="secondary" size="sm" disabled={busy || !dirty} onClick={reset}>
                  Discard changes
                </Button>
              </div>
            </div>
          ) : null}

          <section aria-labelledby={`included-pages-${detail.id}`}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 id={`included-pages-${detail.id}`} className="text-sm font-medium">
                Included pages in split order
              </h4>
              {canEdit ? (
                <div className="flex items-center gap-2">
                  <span className="text-sm text-slate-600" aria-live="polite">
                    {selectedIncluded.size} selected
                  </span>
                  <Button size="xs" variant="secondary" disabled={busy || included.length === 0}
                    onClick={() => setSelectedIncluded(new Set(included))}
                  >
                    Select all included
                  </Button>
                  <Button size="xs" variant="secondary" disabled={busy || selectedIncluded.size === 0}
                    onClick={() => setSelectedIncluded(new Set())}
                  >
                    Clear included selection
                  </Button>
                </div>
              ) : null}
            </div>
            {canEdit ? (
              <div className="mt-2 space-y-2">
                <div className="flex flex-wrap items-end gap-2">
                  <label className="text-sm">
                    Selection range start position{" "}
                    <input
                      value={rangeStart}
                      onChange={(event) => setRangeStart(event.target.value)}
                      inputMode="numeric"
                      className="w-16 rounded border border-slate-300 px-1.5 py-1"
                    />
                  </label>
                  <label className="text-sm">
                    Selection range end position{" "}
                    <input
                      value={rangeEnd}
                      onChange={(event) => setRangeEnd(event.target.value)}
                      inputMode="numeric"
                      className="w-16 rounded border border-slate-300 px-1.5 py-1"
                    />
                  </label>
                  <Button size="xs" variant="secondary" disabled={busy || included.length === 0} onClick={selectRange}>
                    Select range
                  </Button>
                </div>
                <div className="flex flex-wrap items-end gap-2">
                  <label className="text-sm">
                    Target position for selected pages{" "}
                    <input
                      value={targetPosition}
                      onChange={(event) => setTargetPosition(event.target.value)}
                      inputMode="numeric"
                      className="w-16 rounded border border-slate-300 px-1.5 py-1"
                    />
                  </label>
                  <Button size="xs" variant="secondary" disabled={busy || selectedIncludedPages.length === 0} onClick={moveSelected}>
                    Move selected as a block
                  </Button>
                  <Button size="xs" variant="secondary" disabled={busy || selectedIncludedPages.length === 0} onClick={ignoreSelected}>
                    Ignore selected pages
                  </Button>
                </div>
              </div>
            ) : null}
            <div className="mt-2 flex flex-wrap gap-2">
              {included.map((page, index) => (
                <EditorPageCard
                  key={page}
                  courseId={courseId}
                  aid={aid}
                  batchId={detail.id}
                  pageOrderVersion={detail.page_order_version}
                  ink={ink}
                  page={page}
                  position={index}
                  selected={selectedIncluded.has(page)}
                  disabled={busy || !canEdit}
                  onToggle={toggleIncludedSelection}
                  onOpen={setViewerPage}
                />
              ))}
              {included.length === 0 ? <p className="text-sm text-slate-600">No included pages.</p> : null}
            </div>
          </section>

          <section aria-labelledby={`ignored-pages-${detail.id}`}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 id={`ignored-pages-${detail.id}`} className="text-sm font-medium">
                Ignored source pages
              </h4>
              {canEdit ? (
                <div className="flex items-center gap-2">
                  <span className="text-sm text-slate-600" aria-live="polite">
                    {selectedIgnored.size} ignored selected
                  </span>
                  <Button size="xs" variant="secondary" disabled={busy || ignored.length === 0}
                    onClick={() => setSelectedIgnored(new Set(ignored))}
                  >
                    Select all ignored
                  </Button>
                  <Button size="xs" variant="secondary" disabled={busy || selectedIgnored.size === 0}
                    onClick={() => setSelectedIgnored(new Set())}
                  >
                    Clear ignored selection
                  </Button>
                </div>
              ) : null}
            </div>
            {canEdit ? (
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <Button size="xs" variant="secondary" disabled={busy || selectedIgnoredPages.length === 0} onClick={restoreSelected}>
                  Restore selected in original order
                </Button>
              </div>
            ) : null}
            <p className="mt-1 text-xs text-slate-600">
              Ignored pages remain preserved in the original batch PDF but are omitted when packets are split.
            </p>
            <div className="mt-2 flex flex-wrap gap-2">
              {ignored.map((page) => (
                <EditorPageCard
                  key={page}
                  courseId={courseId}
                  aid={aid}
                  batchId={detail.id}
                  pageOrderVersion={detail.page_order_version}
                  ink={ink}
                  page={page}
                  position={null}
                  selected={selectedIgnored.has(page)}
                  disabled={busy || !canEdit}
                  onToggle={toggleIgnoredSelection}
                  onOpen={setViewerPage}
                />
              ))}
              {ignored.length === 0 ? <p className="text-sm text-slate-600">No ignored pages.</p> : null}
            </div>
          </section>
        </div>
      ) : null}
      {viewerPage !== null ? (
        <BatchScanViewerDialog
          courseId={courseId}
          aid={aid}
          batchId={detail.id}
          pageCount={detail.page_count}
          initialPage={viewerPage}
          ink={ink}
          pageOrderVersion={detail.page_order_version}
          label={`Batch ${detail.id}`}
          ignoredPages={ignored}
          onToggleIgnore={toggleIgnorePage}
          ignoreDisabled={busy || !canEdit}
          onClose={() => setViewerPage(null)}
        />
      ) : null}
    </div>
  );
}
