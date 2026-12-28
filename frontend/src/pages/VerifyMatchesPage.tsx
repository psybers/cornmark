import { useCallback, useEffect, useId, useRef, useState } from "react";
import { Link, useNavigationType, useParams, useSearchParams } from "react-router";

import {
  ApiError,
  bulkExamMatch,
  confirmExamPacket,
  examPacketCrops,
  examPacketFileUrl,
  getCourse,
  getExamVerification,
  getPacketMatchSuggestion,
  listExamPackets,
  listScanBatches,
  packetPageImageUrl,
  searchRoster,
  unconfirmExamPacket,
  type BulkMatchItem,
  type BulkMatchResponse,
  type ExamPacketMatch,
  type ExamVerification,
  type IdentityCrop,
  type InkVariant,
  type PacketMatchSuggestion,
  type RosterEnrollment,
  type ScanBatch,
} from "../api/client";
import { HelpLink } from "../components/HelpLink";
import { MatrixPagination } from "../components/MatrixPagination";
import { InkToggle } from "../components/InkToggle";
import { NewTabLink } from "../components/NewTabLink";
import { PdfPageThumb } from "../components/PdfPageThumb";
import { PdfViewerDialog } from "../components/PdfViewerDialog";
import { StatusBadge } from "../components/StatusBadge";
import { StatusText } from "../components/StatusText";
import { EmptyState, InlineError, InlineLoading, LoadingState } from "../components/states";
import { formatPageRanges } from "../lib/pageRanges";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";

function hasConfirmableSuggestion(packet: ExamPacketMatch): boolean {
  return (
    packet.suggestion?.status === "suggested" &&
    packet.suggested_enrollment_id != null
  );
}

type ViewerTarget = {
  page: number;
  initialZoom?: number;
  highlight?: {
    page: number;
    rect: readonly [number, number, number, number];
  };
};

function comparePackets(a: ExamPacketMatch, b: ExamPacketMatch): number {
  return a.batch_id - b.batch_id || a.packet_index - b.packet_index;
}

function presentIdentifier(value: string | null | undefined): string {
  return value?.trim() || "not recorded";
}

function rosterIdentifierText(enrollment: RosterEnrollment): string {
  return [
    `login ID ${presentIdentifier(enrollment.login_id)}`,
    `SIS ID ${presentIdentifier(enrollment.sis_user_id)}`,
    `provider ID ${presentIdentifier(enrollment.provider_user_id)}`,
    `section ${presentIdentifier(enrollment.section)}`,
    enrollment.manually_added ? "manual" : "provider",
    enrollment.state,
  ].join(" · ");
}

function suggestionBasisLabel(basis: ExamPacketMatch["suggestion"]["basis"]): string {
  if (basis === "id") return "institutional ID evidence";
  if (basis === "name") return "name evidence";
  if (basis === "approximate") return "approximate OCR evidence";
  return "OCR evidence";
}

const STATUS_FILTERS = [
  { value: "", label: "All" },
  { value: "candidate", label: "Unmatched" },
  { value: "confirmed", label: "Confirmed" },
] as const;

const SUGGESTION_FILTERS = [
  { value: "", label: "Any OCR" },
  { value: "suggested", label: "Suggested" },
  { value: "ambiguous", label: "Ambiguous" },
  { value: "unresolved", label: "Unresolved" },
  { value: "pending", label: "OCR pending" },
] as const;

export function VerifyMatchesPage() {
  usePageTitle("Verify matches");
  const { courseId, assignmentId } = useParams<{
    courseId: string;
    assignmentId: string;
  }>();
  const aid = Number(assignmentId);
  const [isStaff, setIsStaff] = useState(false);
  const [packets, setPackets] = useState<ExamPacketMatch[]>([]);
  const [count, setCount] = useState(0);
  const [searchParams, setSearchParams] = useSearchParams();
  const status = STATUS_FILTERS.some((f) => f.value === searchParams.get("status"))
    ? searchParams.get("status") ?? ""
    : "";
  const suggestion = SUGGESTION_FILTERS.some(
    (f) => f.value === searchParams.get("suggestion"),
  )
    ? searchParams.get("suggestion") ?? ""
    : "";
  const q = searchParams.get("q") ?? "";
  const [queryInput, setQueryInput] = useState(q);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const batchParam = searchParams.get("batch") ?? "";
  const batch = /^\d+$/.test(batchParam) && Number(batchParam) > 0
    ? Number(batchParam)
    : null;
  const packetNumberParam = searchParams.get("packet_number") ?? "";
  const packetNumber = /^\d+$/.test(packetNumberParam) && Number(packetNumberParam) > 0
    ? Number(packetNumberParam)
    : null;
  const pageParam = searchParams.get("page") ?? "";
  const page = /^\d+$/.test(pageParam) && Number(pageParam) > 0
    ? Number(pageParam)
    : 1;
  const packetNumberText = packetNumber === null ? "" : String(packetNumber);
  const [packetInput, setPacketInput] = useState(packetNumberText);
  const packetInputRef = useRef<HTMLInputElement>(null);
  const navigationType = useNavigationType();
  const [batches, setBatches] = useState<ScanBatch[]>([]);
  const [verification, setVerification] = useState<ExamVerification | null>(
    null,
  );
  const [verificationError, setVerificationError] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedPacketsById, setSelectedPacketsById] = useState<
    Map<number, ExamPacketMatch>
  >(new Map());
  const [bulkMode, setBulkMode] = useState<"confirm" | null>(null);
  const [bulkPicks, setBulkPicks] = useState<Map<number, RosterEnrollment>>(
    new Map(),
  );
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkResult, setBulkResult] = useState<{ text: string; ok: boolean } | null>(null);
  const [ink, setInk] = useState<InkVariant>("");
  const [bulkDetails, setBulkDetails] = useState<
    BulkMatchResponse["results"] | null
  >(null);
  const packetLoadRequestRef = useRef(0);

  const load = useCallback(
    async (silent = false) => {
      if (!courseId || !aid) return;
      const requestId = packetLoadRequestRef.current + 1;
      packetLoadRequestRef.current = requestId;
      if (!silent) setLoading(true);
      try {
        const [res, ver] = await Promise.all([
          listExamPackets(courseId, aid, {
            status: status || undefined,
            batch: batch ?? undefined,
            packetNumber: packetNumber ?? undefined,
            suggestion: suggestion || undefined,
            q: q || undefined,
            page,
          }),
          getExamVerification(courseId, aid).then(
            (v) => ({ ok: true as const, v }),
            () => ({ ok: false as const, v: null }),
          ),
        ]);
        if (packetLoadRequestRef.current !== requestId) return;
        setVerification(ver.ok ? ver.v : null);
        setVerificationError(!ver.ok);
        setPackets(res.results);
        setCount(res.count);
        setError(null);
      } catch (e) {
        if (packetLoadRequestRef.current === requestId) {
          setError(e instanceof ApiError ? e.message : "Failed to load packets.");
        }
      } finally {
        // A silent poll that supersedes a visible load still fetches the same
        // current filter state, so it must clear that load's pending state;
        // otherwise the superseded visible request could leave loading stuck.
        if (packetLoadRequestRef.current === requestId) setLoading(false);
      }
    },
    [courseId, aid, status, batch, packetNumber, suggestion, q, page],
  );

  useEffect(() => {
    void Promise.resolve().then(() => load());
  }, [load]);

  // OCR runs automatically after each batch splits; poll quietly while
  // any listed packet still lacks a suggestion so evidence appears
  // without a manual refresh.
  const ocrPending = packets.some((p) => p.suggestion?.status == null);
  useEffect(() => {
    if (!ocrPending) return;
    const timer = setInterval(() => void load(true), 3000);
    return () => clearInterval(timer);
  }, [ocrPending, load]);

  useEffect(() => {
    void Promise.resolve().then(async () => {
      if (!courseId) return;
      try {
        const course = await getCourse(courseId);
        setIsStaff(course.role === "instructor" || course.role === "ta");
      } catch {
        /* role stays false */
      }
    });
  }, [courseId]);

  useEffect(() => {
    // Keep the controlled jump input synchronized for deep links, clearing,
    // and browser navigation without overwriting text while it is focused.
    if (navigationType === "POP" || document.activeElement !== packetInputRef.current) {
      setPacketInput(packetNumberText);
    }
  }, [navigationType, packetNumberText]);

  useEffect(() => {
    // The visible draft must stay responsive while replace-only router
    // navigations catch up; synchronize external URL/history changes without
    // overwriting focused multi-character keyboard input.
    if (navigationType === "POP" || document.activeElement !== searchInputRef.current) {
      setQueryInput(q);
    }
  }, [navigationType, q]);

  useEffect(() => {
    if (!courseId || !aid) return;
    let cancelled = false;
    listScanBatches(courseId, aid)
      .then((res) => {
        if (!cancelled) setBatches(res.results);
      })
      .catch(() => {
        // Batch filtering remains available by URL even if the auxiliary
        // batch-name list cannot load.
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, aid]);

  const updateFilterParams = (updates: Record<string, string | null>) => {
    setSearchParams((current) => {
      const next = new URLSearchParams(current);
      for (const [key, value] of Object.entries(updates)) {
        if (value === null || value === "") next.delete(key);
        else next.set(key, value);
      }
      // A changed filter set is a new result list, so deep links and local
      // filter edits both start at its first page.
      next.delete("page");
      return next;
    }, { replace: true });
  };

  const updatePage = (nextPage: number) => {
    setSearchParams((current) => {
      const next = new URLSearchParams(current);
      if (nextPage <= 1) next.delete("page");
      else next.set("page", String(nextPage));
      return next;
    });
  };

  const changeFilter = (nextStatus: string, nextQ: string) => {
    updateFilterParams({ status: nextStatus, q: nextQ });
  };

  const submitPacketJump = (form: HTMLFormElement) => {
    const data = new FormData(form);
    const raw = String(data.get("packet_number") ?? "").trim();
    updateFilterParams({ packet_number: /^\d+$/.test(raw) && Number(raw) > 0 ? raw : null });
  };

  const visiblePacketsById = new Map(packets.map((p) => [p.id, p]));
  const selectedPackets = [...selectedPacketsById.values()]
    .map((stored) => visiblePacketsById.get(stored.id) ?? stored)
    .sort(comparePackets);
  const visibleSelectedCount = packets.filter((p) =>
    selectedPacketsById.has(p.id),
  ).length;
  const visibleSuggestedCount = packets.filter(hasConfirmableSuggestion).length;
  const suggestedPicks = selectedPackets.filter(hasConfirmableSuggestion);

  const setPacketSelected = (packet: ExamPacketMatch, on: boolean) => {
    setSelectedPacketsById((prev) => {
      const next = new Map(prev);
      if (on) next.set(packet.id, packet);
      else next.delete(packet.id);
      return next;
    });
    if (!on) {
      setBulkPicks((prev) => {
        if (!prev.has(packet.id)) return prev;
        const next = new Map(prev);
        next.delete(packet.id);
        return next;
      });
    }
  };

  const selectVisiblePackets = (onlySuggested: boolean) => {
    setSelectedPacketsById((prev) => {
      const next = new Map(prev);
      for (const packet of packets) {
        if (!onlySuggested || hasConfirmableSuggestion(packet)) {
          next.set(packet.id, packet);
        }
      }
      return next;
    });
  };

  const clearSelection = () => {
    setSelectedPacketsById(new Map());
    setBulkPicks(new Map());
    setBulkMode(null);
    setBulkResult(null);
    setBulkDetails(null);
  };

  const runBulk = async (items: BulkMatchItem[]) => {
    setBulkBusy(true);
    setBulkResult(null);
    setBulkDetails(null);
    try {
      const res = await bulkExamMatch(courseId!, aid, items);
      setBulkResult({
        text: `Applied ${res.applied}, failed ${res.failed}.`,
        ok: res.failed === 0,
      });
      setBulkDetails(res.results);
      const failedIds = new Set(
        res.results.filter((r) => !r.ok).map((r) => r.packet_id),
      );
      setSelectedPacketsById((prev) => {
        const next = new Map(prev);
        for (const item of items) {
          if (!failedIds.has(item.packet_id)) next.delete(item.packet_id);
        }
        return next;
      });
      if (failedIds.size > 0) {
        setBulkPicks(
          (m) => new Map([...m].filter(([id]) => failedIds.has(id))),
        );
      } else {
        setBulkPicks(new Map());
        setBulkMode(null);
      }
      await load();
    } catch (e) {
      setBulkResult({
        text: e instanceof ApiError ? e.message : "Bulk action failed.",
        ok: false,
      });
    } finally {
      setBulkBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="mt-2 text-2xl font-bold">Verify matches</h1>
              <HelpLink {...STAFF_HELP.verifyMatches} />
            </div>
            <p className="mt-1 text-sm text-slate-600">
              Review every exam packet across all batches. Confirm each packet
              to a roster student — unconfirmed packets cannot be graded.
            </p>
          </div>
          {verification && verification.confirmed > 0 ? (
            <Link
              to={`/courses/${courseId}/exams/${aid}/grading-matrix`}
              className="rounded bg-sky-700 px-3 py-1.5 text-sm text-white hover:bg-sky-800"
            >
              Grading →
            </Link>
          ) : null}
        </div>
      </div>

      {verification ? (
        verification.complete ? (
          <StatusText className="rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">
            Verification complete — {verification.confirmed} confirmed
            {verification.candidate > 0
              ? `, ${verification.candidate} unconfirmed packet${
                  verification.candidate === 1 ? "" : "s"
                } ignored`
              : ", no candidates remaining"}
            .
          </StatusText>
        ) : verification.confirmed === 0 ? (
          verification.all_candidates_resolved ? (
            <StatusText className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
              No packets scanned yet — upload a scan batch, then confirm at
              least one packet to start grading.
            </StatusText>
          ) : (
            <StatusText className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
              Verification incomplete — no packets confirmed yet (
              {verification.candidate} of {verification.total} packets
              unconfirmed). Confirm at least one packet to start grading;
              the rest are ignored.
            </StatusText>
          )
        ) : (
          <StatusText className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
            Verification incomplete — a scan batch is still processing or
            failed; grading is paused until it resolves.
          </StatusText>
        )
      ) : null}
      {verificationError ? (
        <StatusText tone="assertive" className="rounded border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-600">
          Verification status unavailable — the rollup request failed.
          Packet list below may be current; reload to retry.
        </StatusText>
      ) : null}

      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex flex-wrap gap-1" role="group" aria-label="Status filter">
            {STATUS_FILTERS.map((f) => (
              <button
                key={f.value}
                type="button"
                aria-pressed={status === f.value}
                onClick={() => changeFilter(f.value, queryInput)}
                className={`rounded px-3 py-1 text-sm ${
                  status === f.value
                    ? "bg-sky-700 text-white"
                    : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                }`}
              >
                {f.label}
              </button>
            ))}
          </div>
          <label className="flex items-center gap-1 text-sm text-slate-700">
            Batch
            <select
              value={batch === null ? "" : String(batch)}
              onChange={(e) => updateFilterParams({ batch: e.target.value || null })}
              className="max-w-56 rounded border border-slate-300 px-2 py-1 text-sm"
            >
              <option value="">All batches</option>
              {batches.map((b) => (
                <option key={b.id} value={String(b.id)}>
                  Batch {b.id}
                  {b.original_filename ? ` — ${b.original_filename}` : ""}
                </option>
              ))}
              {batch !== null && !batches.some((b) => b.id === batch) ? (
                <option value={String(batch)}>Batch {batch}</option>
              ) : null}
            </select>
          </label>
          <form
            className="flex flex-wrap items-center gap-1"
            onSubmit={(e) => {
              e.preventDefault();
              submitPacketJump(e.currentTarget);
            }}
          >
            <label className="flex items-center gap-1 text-sm text-slate-700">
              Packet number
              <input
                ref={packetInputRef}
                type="number"
                name="packet_number"
                min="1"
                inputMode="numeric"
                value={packetInput}
                onChange={(e) => setPacketInput(e.target.value)}
                className="w-24 rounded border border-slate-300 px-2 py-1 text-sm"
              />
            </label>
            <Button variant="secondary" size="sm" type="submit">
              Jump to packet
            </Button>
          </form>
          <input
            type="search"
            placeholder="Search confirmed student…"
            ref={searchInputRef}
            value={queryInput}
            onChange={(e) => {
              setQueryInput(e.target.value);
              changeFilter(status, e.target.value);
            }}
            className="rounded border border-slate-300 px-2 py-1 text-sm"
            aria-label="Search confirmed student"
          />
          <select
            value={suggestion}
            onChange={(e) => updateFilterParams({ suggestion: e.target.value || null })}
            className="rounded border border-slate-300 px-2 py-1 text-sm"
            aria-label="OCR suggestion filter"
          >
            {SUGGESTION_FILTERS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </select>
          {status || suggestion || q || batch !== null || packetNumber !== null ? (
            <Button
              variant="secondary"
              size="sm"
              type="button"
              onClick={() => {
                setQueryInput("");
                setPacketInput("");
                updateFilterParams({
                  status: null,
                  suggestion: null,
                  q: null,
                  batch: null,
                  packet_number: null,
                });
              }}
            >
              Clear filters
            </Button>
          ) : null}
          <span className="text-sm text-slate-600">{count} packets</span>
          <InkToggle value={ink} onChange={setInk} />
        </div>
        <p className="text-xs text-slate-600">
          Filters and the current page are encoded in this page's URL so they
          can be shared. Batch numbers are system record identifiers
          (database IDs), not upload-order positions; packet numbers are the
          one-based positions within their batch.
        </p>
      </div>

      {isStaff ? (
        <div className="space-y-1 rounded border border-slate-200 bg-slate-50 p-2 text-sm">
          <div
            className="flex flex-wrap items-center gap-2"
            role="group"
            aria-label="Packet selection controls"
          >
            <Button
              variant="secondary"
              size="sm"
              disabled={
                packets.length === 0 ||
                packets.every((p) => selectedPacketsById.has(p.id))
              }
              onClick={() => selectVisiblePackets(false)}
            >
              Select visible packets
            </Button>
            <Button
              variant="secondary"
              size="sm"
              disabled={
                visibleSuggestedCount === 0 ||
                packets
                  .filter(hasConfirmableSuggestion)
                  .every((p) => selectedPacketsById.has(p.id))
              }
              onClick={() => selectVisiblePackets(true)}
            >
              Select visible packets with suggestions
            </Button>
            <StatusText as="span" className="text-xs text-slate-600">
              {selectedPackets.length} selected across pages ·{" "}
              {visibleSelectedCount} on this page
            </StatusText>
          </div>
          <p className="text-xs text-slate-600">
            Selections persist across pages and filters until removed or
            successfully applied. Selecting packets only stages them for review;
            it never confirms a match by itself.
          </p>
        </div>
      ) : null}

      {error ? (
        <InlineError>{error}</InlineError>
      ) : null}
      {loading ? <LoadingState /> : null}
      {!loading && packets.length === 0 && !error ? (
        <EmptyState title="No packets" description="No packets match this filter." />
      ) : null}

      {selectedPackets.length > 0 && isStaff ? (
        <div className="fixed inset-x-4 bottom-3 z-20 mx-auto max-h-[60vh] max-w-6xl space-y-2 overflow-y-auto rounded-lg border border-slate-200 bg-white p-3 text-sm shadow-lg">
          <div className="flex flex-wrap items-center gap-2">
            <span>
              {selectedPackets.length} selected across pages
              <span className="ml-1 text-xs text-slate-600">
                ({visibleSelectedCount} on this page)
              </span>
            </span>
            <Button variant="success" size="sm"
              disabled={bulkBusy || suggestedPicks.length === 0}
              onClick={() => {
                void runBulk(
                  suggestedPicks.map((p) => ({
                    packet_id: p.id,
                    action: "confirm" as const,
                    enrollment_id: p.suggested_enrollment_id!,
                    expected_match_version: p.match_version,
                  })),
                );
              }}
            >
              Confirm {suggestedPicks.length} suggestion
              {suggestedPicks.length === 1 ? "" : "s"}
            </Button>
            {suggestedPicks.length === 0 ? (
              <span className="text-xs text-slate-600">
                No selected packet has an OCR suggestion to confirm.
              </span>
            ) : null}
            <Button variant="primary" size="sm"
              onClick={() => {
                setBulkMode("confirm");
                setBulkResult(null);
              }}
            >
              Confirm selected…
            </Button>
            <Button variant="secondary" size="sm" onClick={clearSelection}>
              Clear selection
            </Button>
            {bulkMode ? (
              <Button variant="secondary" size="sm"
                onClick={() => {
                  setBulkMode(null);
                  setBulkPicks(new Map());
                }}
              >
                Cancel
              </Button>
            ) : null}
            {bulkResult ? (
              <StatusText
                as="span"
                tone={bulkResult.ok ? "polite" : "assertive"}
                className="text-slate-600"
              >
                {bulkResult.text}
              </StatusText>
            ) : null}
          </div>

          <details className="rounded border border-slate-200 bg-slate-50 px-2 py-1">
            <summary className="cursor-pointer py-1 text-xs font-medium text-slate-700">
              Review selected packets and remove mistakes
            </summary>
            <ul className="mt-1 space-y-1">
              {selectedPackets.map((p) => (
                <li key={p.id} className="flex flex-wrap items-center gap-2">
                  <span>
                    Packet {p.packet_index + 1} · batch {p.batch_id}
                    {p.version_label ? ` · v${p.version_label}` : ""}
                    {p.status !== "candidate" ? ` · ${p.status}` : ""}
                  </span>
                  <Button
                    variant="secondary"
                    size="xs"
                    type="button"
                    aria-label={`Remove packet ${p.packet_index + 1} in batch ${p.batch_id} from selection`}
                    onClick={() => setPacketSelected(p, false)}
                  >
                    Remove
                  </Button>
                </li>
              ))}
            </ul>
          </details>

          {bulkMode === "confirm" ? (
            <div className="space-y-2">
              {selectedPackets.map((p) => {
                const pick = bulkPicks.get(p.id);
                return (
                  <div key={p.id} className="rounded border border-slate-200 p-2">
                    <p className="font-medium">
                      Packet {p.packet_index + 1}
                      <span className="ml-2 text-xs font-normal text-slate-600">
                        batch {p.batch_id}
                        {p.version_label ? ` · v${p.version_label}` : ""}
                        {p.status !== "candidate" ? ` · currently ${p.status}` : ""}
                      </span>
                    </p>
                    {pick ? (
                      <p className="mt-1 flex items-center gap-2">
                        <span>
                          → <strong>{pick.student_name}</strong>
                        </span>
                        <Button
                          variant="text"
                          size="xs"
                          type="button"
                          onClick={() =>
                            setBulkPicks((m) => {
                              const next = new Map(m);
                              next.delete(p.id);
                              return next;
                            })
                          }
                        >
                          change
                        </Button>
                      </p>
                    ) : (
                      <div className="mt-1">
                        <RosterPicker
                          courseId={courseId!}
                          actionLabel="Assign"
                          onPick={(e) =>
                            setBulkPicks((m) => new Map(m).set(p.id, e))
                          }
                        />
                      </div>
                    )}
                  </div>
                );
              })}
              <Button variant="primary" size="sm"
                disabled={
                  bulkBusy || bulkPicks.size !== selectedPackets.length
                }
                onClick={() => {
                  void runBulk(
                    selectedPackets.map((p) => ({
                      packet_id: p.id,
                      action: "confirm" as const,
                      enrollment_id: Number(bulkPicks.get(p.id)!.id),
                      expected_match_version: p.match_version,
                    })),
                  );
                }}
              >
                Confirm {selectedPackets.length} packet{selectedPackets.length === 1 ? "" : "s"}
              </Button>
              {bulkPicks.size !== selectedPackets.length ? (
                <span className="ml-2 text-xs text-slate-600">
                  Assign a student to every selected packet to confirm.
                </span>
              ) : null}
            </div>
          ) : null}

        </div>
      ) : null}

      {bulkDetails && bulkDetails.some((r) => !r.ok) ? (
        <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm">
          <StatusText tone="assertive" className="font-medium text-red-800">
            {bulkDetails.filter((r) => !r.ok).length} packet
            {bulkDetails.filter((r) => !r.ok).length === 1 ? "" : "s"} failed
            — still selected for retry:
          </StatusText>
          <ul className="mt-1 space-y-1">
            {bulkDetails
              .filter((r) => !r.ok)
              .map((r) => {
                const p = selectedPackets.find((x) => x.id === r.packet_id);
                return (
                  <li key={r.packet_id}>
                    <strong>
                      Packet {p ? p.packet_index + 1 : `#${r.packet_id}`}
                    </strong>
                    {p ? ` (batch ${p.batch_id})` : ""}:{" "}
                    {r.conflict
                      ? "conflict — the packet changed since it was loaded; reload and retry."
                      : (r.error ?? "failed.")}
                  </li>
                );
              })}
          </ul>
        </div>
      ) : null}

      <div className="grid items-start gap-4 lg:grid-cols-2">
        {packets.map((p) => (
          <PacketCard
            key={p.id}
            courseId={courseId!}
            aid={aid}
            packet={p}
            canEdit={isStaff}
            ink={ink}
            selected={selectedPacketsById.has(p.id)}
            onToggleSelect={setPacketSelected}
            onChanged={() => {
              setPacketSelected(p, false);
              void load();
            }}
          />
        ))}
      </div>


      <MatrixPagination
        page={page}
        count={count}
        itemLabel="packets"
        onPageChange={updatePage}
      />
      {selectedPackets.length > 0 && isStaff ? <div className="h-40" /> : null}
    </div>
  );
}

function RosterPicker({
  courseId,
  onPick,
  actionLabel,
  disabled = false,
}: {
  courseId: string;
  onPick: (enrollment: RosterEnrollment) => void;
  actionLabel: string;
  disabled?: boolean;
}) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<RosterEnrollment[]>([]);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [resultMessage, setResultMessage] = useState<string | null>(null);
  const searchRequestRef = useRef(0);

  const search = useCallback(
    async (value: string) => {
      const requestId = searchRequestRef.current + 1;
      searchRequestRef.current = requestId;
      setSearching(true);
      setError(null);
      try {
        const res = await searchRoster(courseId, value);
        if (searchRequestRef.current !== requestId) return;
        const rows = res.results.slice(0, 10);
        setResults(rows);
        setResultMessage(
          rows.length === 0
            ? "No roster results found."
            : `Showing ${rows.length} roster result${rows.length === 1 ? "" : "s"}.`,
        );
      } catch (e) {
        if (searchRequestRef.current === requestId) {
          setError(e instanceof ApiError ? e.message : "Roster search failed.");
          setResultMessage(null);
        }
      } finally {
        if (searchRequestRef.current === requestId) setSearching(false);
      }
    },
    [courseId],
  );

  useEffect(() => {
    const value = query.trim();
    if (!value) return;
    const timeout = setTimeout(() => void search(value), 300);
    return () => clearTimeout(timeout);
  }, [query, search]);

  const updateQuery = (value: string) => {
    setQuery(value);
    if (!value.trim()) {
      searchRequestRef.current += 1;
      setResults([]);
      setResultMessage(null);
      setError(null);
      setSearching(false);
    }
  };

  return (
    <div className="space-y-1">
      <div className="flex gap-2">
        <input
          type="search"
          placeholder="Search roster…"
          value={query}
          onChange={(e) => updateQuery(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && void search(query.trim())}
          className="min-w-0 flex-1 rounded border border-slate-300 px-2 py-1 text-sm"
          aria-label="Search roster"
        />
        <Button variant="secondary" size="sm"
          onClick={() => void search(query.trim())}
          disabled={searching || !query.trim()}
        >
          {searching ? "Searching…" : "Search"}
        </Button>
      </div>
      <p className="text-xs text-slate-600" role="status" aria-live="polite">
        {searching
          ? "Searching roster…"
          : (resultMessage ?? "Results update automatically as you type.")}
      </p>
      {error ? (
        <InlineError size="xs">{error}</InlineError>
      ) : null}
      {results.length > 0 ? (
        <ul className="max-h-40 overflow-y-auto rounded border border-slate-200 text-sm">
          {results.map((r) => (
            <li
              key={r.id}
              className="flex items-start justify-between gap-2 px-2 py-1"
            >
              <div className="min-w-0">
                <div className="font-medium text-slate-900">{r.student_name}</div>
                <div className="mt-0.5 text-xs text-slate-600">
                  {rosterIdentifierText(r)}
                </div>
              </div>
              <Button
                variant="primary"
                size="xs"
                type="button"
                className="shrink-0"
                disabled={disabled}
                onClick={() => onPick(r)}
              >
                {actionLabel}
              </Button>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function PacketCard({
  courseId,
  aid,
  packet,
  canEdit,
  ink,
  selected,
  onToggleSelect,
  onChanged,
}: {
  courseId: string;
  aid: number;
  packet: ExamPacketMatch;
  canEdit: boolean;
  ink: InkVariant;
  selected: boolean;
  onToggleSelect: (packet: ExamPacketMatch, on: boolean) => void;
  onChanged: () => void;
}) {
  const [crops, setCrops] = useState<IdentityCrop[] | null>(null);
  const [showPages, setShowPages] = useState(false);
  const [showOcr, setShowOcr] = useState(false);
  const [ocrDetail, setOcrDetail] = useState<PacketMatchSuggestion | null>(null);
  const [ocrDetailLoading, setOcrDetailLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmUnconfirm, setConfirmUnconfirm] = useState(false);
  const [viewerTarget, setViewerTarget] = useState<ViewerTarget | null>(null);
  const cropCaptionBase = useId();

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const res = await examPacketCrops(courseId, aid, packet.id, ink);
        if (!cancelled) setCrops(res.crops);
      } catch (e) {
        if (!cancelled) {
          setError(e instanceof ApiError ? e.message : "Failed to load crops.");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [courseId, aid, packet.id, ink]);

  const toggleOcrDetail = async () => {
    if (ocrDetail !== null) {
      setOcrDetail(null);
      return;
    }
    setOcrDetailLoading(true);
    try {
      setOcrDetail(await getPacketMatchSuggestion(courseId, aid, packet.id));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Failed to load OCR detail.");
    } finally {
      setOcrDetailLoading(false);
    }
  };

  const confirm = async (enrollmentId: number) => {
    setBusy(true);
    setError(null);
    try {
      await confirmExamPacket(
        courseId,
        aid,
        packet.id,
        enrollmentId,
        packet.match_version,
      );
      onChanged();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Confirm failed.");
    } finally {
      setBusy(false);
    }
  };

  const unconfirm = async () => {
    setBusy(true);
    setError(null);
    try {
      await unconfirmExamPacket(courseId, aid, packet.id, packet.match_version);
      onChanged();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Unconfirm failed.");
    } finally {
      setBusy(false);
    }
  };

  const showDirectSuggestion =
    canEdit &&
    hasConfirmableSuggestion(packet) &&
    packet.enrollment_id !== packet.suggested_enrollment_id;
  const suggestedEnrollmentInactive =
    packet.suggested_enrollment_state != null &&
    packet.suggested_enrollment_state !== "active";
  const directSuggestionAction =
    packet.status === "confirmed"
      ? "Override to suggested match"
      : "Confirm suggested match";

  return (
    <section className="min-w-0 rounded-lg border border-slate-200 bg-white p-3">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <input
            type="checkbox"
            checked={selected}
            onChange={(e) => onToggleSelect(packet, e.target.checked)}
            aria-label={`Select packet ${packet.packet_index + 1} from batch ${packet.batch_id}`}
          />
          <h2 className="font-medium">
            Packet {packet.packet_index + 1}
            <span className="ml-2 text-xs font-normal text-slate-600">
              batch {packet.batch_id}
              {packet.version_label ? ` · v${packet.version_label}` : ""} · pages{" "}
              {formatPageRanges(packet.page_map)}
            </span>
          </h2>
        </div>
        <StatusText as="span">
          <StatusBadge
            state={packet.status}
            tone={packet.status === "confirmed" ? "success" : "warning"}
          >
            {packet.status}
          </StatusBadge>
        </StatusText>
      </header>

      {packet.status === "confirmed" && packet.student_name ? (
        <p className="mt-1 text-sm">
          <span className="text-slate-600">Matched to:</span>{" "}
          <strong>{packet.student_name}</strong>
          {canEdit ? (
            <span className="ml-1 text-xs text-slate-600">(override below)</span>
          ) : null}
        </p>
      ) : null}

      {showDirectSuggestion ? (
        <div
          className="mt-2 rounded border border-sky-200 bg-sky-50 p-2 text-sm"
          role="group"
          aria-label={`Suggested roster match for packet ${packet.packet_index + 1}`}
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0">
              <p>
                <span className="font-medium">Suggested roster match:</span>{" "}
                <strong>
                  {packet.suggested_student_name ??
                    `enrollment #${packet.suggested_enrollment_id}`}
                </strong>
              </p>
              <p className="mt-1 text-xs text-slate-700">
                login ID {presentIdentifier(packet.suggested_login_id)} · SIS ID{" "}
                {presentIdentifier(packet.suggested_sis_user_id)} · provider ID{" "}
                {presentIdentifier(packet.suggested_provider_user_id)} · section{" "}
                {presentIdentifier(packet.suggested_section)} ·{" "}
                {packet.suggested_manually_added ? "manual" : "provider"}
                {packet.suggested_enrollment_state
                  ? ` · ${packet.suggested_enrollment_state}`
                  : ""}
              </p>
              <p className="mt-1 text-xs text-slate-700">
                Match basis: {suggestionBasisLabel(packet.suggestion.basis)}.
                OCR is advisory — compare the available identity evidence before confirming.
              </p>
              {suggestedEnrollmentInactive ? (
                <p className="mt-1 text-xs text-amber-700">
                  This enrollment is inactive; choose another active roster row.
                </p>
              ) : null}
            </div>
            <Button
              variant="success"
              size="sm"
              type="button"
              className="shrink-0"
              disabled={busy || suggestedEnrollmentInactive}
              aria-label={`${directSuggestionAction} for packet ${packet.packet_index + 1}`}
              onClick={() => void confirm(packet.suggested_enrollment_id!)}
            >
              {busy ? "Working…" : directSuggestionAction}
            </Button>
          </div>
        </div>
      ) : null}

      {packet.suggestion?.status && !showOcr ? (
        <Button variant="text" size="sm"
          type="button"
          onClick={() => setShowOcr(true)}
          aria-expanded={false}
              className="mt-2 text-violet-700 hover:bg-violet-100">
          OCR suggestion: {packet.suggestion.status}
          {packet.suggestion.basis
            ? ` (${packet.suggestion.basis}-based)`
            : ""}
          {packet.suggested_student_name
            ? ` → ${packet.suggested_student_name}`
            : ""}{" "}
          — show
        </Button>
      ) : null}

      {packet.suggestion?.status && showOcr ? (
        <div className="mt-2 rounded border border-violet-200 bg-violet-50 p-2 text-sm">
          <p>
            <span className="font-medium">OCR suggestion:</span>{" "}
            <span
              className={
                packet.suggestion.status === "suggested"
                  ? "text-emerald-700"
                  : packet.suggestion.status === "ambiguous"
                    ? "text-amber-700"
                    : "text-slate-600"
              }
            >
              {packet.suggestion.status}
            </span>
            {packet.suggestion.basis
              ? ` (${packet.suggestion.basis}-based)`
              : ""}
            {packet.suggested_student_name
              ? ` → ${packet.suggested_student_name}`
              : ""}
          </p>
          {packet.suggestion.reasons && packet.suggestion.reasons.length > 0 ? (
            <ul className="mt-1 list-inside list-disc text-xs text-slate-600">
              {packet.suggestion.reasons.map((r, i) => (
                <li key={i}>{r}</li>
              ))}
            </ul>
          ) : null}
          {packet.suggestion_stale ? (
            <p className="mt-1 text-xs text-amber-700">
              Suggestion predates the current template revision — re-run
              OCR to refresh.
            </p>
          ) : null}
          <p className="mt-1 text-xs">
            <Button variant="text" size="xs"
              type="button"
              onClick={() => setShowOcr(false)}
              aria-expanded={true}
              className="text-violet-700 hover:bg-violet-100">
              Hide suggestion
            </Button>
            {" · "}
            <Button variant="text" size="xs"
              type="button"
              onClick={() => void toggleOcrDetail()}
              className="text-violet-700 hover:bg-violet-100">
              {ocrDetail !== null ? "Hide" : "Show"} OCR text
              {ocrDetailLoading ? "…" : ""}
            </Button>
            {packet.suggestion.engine
              ? ` · ${packet.suggestion.engine} ${packet.suggestion.engine_version ?? ""}`
              : ""}
          </p>
          {ocrDetail ? (
            <>
            <p className="mt-1 text-xs text-slate-600">
              Recognized text is best-effort OCR — approximate, never a
              faithful transcription.
            </p>
            <ul className="mt-1 space-y-1 text-xs">
              {ocrDetail.reads.length === 0 ? (
                <li className="text-slate-600">No identity reads recorded.</li>
              ) : (
                ocrDetail.reads.map((r) => (
                  <li key={r.id}>
                    <span className="font-medium">{r.kind}</span>
                    {r.error ? (
                      <span className="text-red-600"> — error: {r.error}</span>
                    ) : (
                      <>
                        {": "}
                        <code>{r.raw_text || "(empty)"}</code>
                        {r.confidence != null
                          ? ` (${Math.round(r.confidence * 100)}%)`
                          : ""}
                      </>
                    )}
                  </li>
                ))
              )}
            </ul>
            </>
          ) : null}
        </div>
      ) : null}

      <div className="mt-2">
        {crops === null ? (
          <InlineLoading as="p" size="xs" label="Loading identity crops…" />
        ) : crops.length === 0 ? (
          <p className="text-xs text-slate-600">
            No identity regions on this template revision.
          </p>
        ) : (
          <div className="flex flex-wrap gap-2">
            {crops.map((c, i) => (
              <figure key={i} className="w-56 max-w-full">
                <button
                  type="button"
                  aria-label={`View ${c.kind} crop on page ${c.page + 1} in PDF viewer for packet ${packet.packet_index + 1}`}
                  aria-describedby={`${cropCaptionBase}-crop-${i}`}
                  className="group relative block w-full cursor-zoom-in rounded focus-visible:outline-2 focus-visible:outline-sky-600"
                  onClick={() =>
                    setViewerTarget({
                      page: c.page + 1,
                      initialZoom: 2,
                      highlight: c.rect
                        ? { page: c.page + 1, rect: c.rect }
                        : undefined,
                    })
                  }
                >
                  {/* No alt: the visible figcaption labels the image via
                      aria-labelledby — one programmatic source (A11Y-15). */}
                  <img
                    src={`data:image/png;base64,${c.image}`}
                    aria-labelledby={`${cropCaptionBase}-crop-${i}`}
                    className="w-full rounded border border-slate-200 bg-white transition group-hover:border-sky-400 group-hover:shadow-md group-focus-visible:border-sky-400"
                  />
                  <span
                    aria-hidden="true"
                    className="pointer-events-none absolute inset-0 flex items-center justify-center rounded bg-slate-900/0 opacity-0 transition group-hover:bg-slate-900/20 group-hover:opacity-100 group-focus-visible:bg-slate-900/20 group-focus-visible:opacity-100"
                  >
                    <svg
                      viewBox="0 0 24 24"
                      className="h-8 w-8 text-white drop-shadow"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    >
                      <circle cx="11" cy="11" r="7" />
                      <path d="m21 21-4.3-4.3" />
                      <path d="M11 8v6M8 11h6" />
                    </svg>
                  </span>
                </button>
                <figcaption
                  id={`${cropCaptionBase}-crop-${i}`}
                  className="mt-0.5 text-xs text-slate-600"
                >
                  {c.kind} crop, page {c.page + 1}
                </figcaption>
              </figure>
            ))}
          </div>
        )}
      </div>
      <p className="mt-1 text-xs">
        <NewTabLink
          href={examPacketFileUrl(courseId, aid, packet.id)}
                  >
          Full packet PDF
        </NewTabLink>
        {" · "}
        <Button variant="text" size="sm"
          type="button"
          onClick={() => setShowPages((v) => !v)}
          aria-expanded={showPages}
        >
          {showPages ? "Hide" : "Show"} packet pages
        </Button>
      </p>

      {showPages ? (
        <div className="mt-2 flex flex-wrap gap-1">
          {packet.page_map.map((_, i) => (
            <PdfPageThumb
              key={i}
              src={packetPageImageUrl(
                courseId,
                aid,
                packet.id,
                i,
                packet.page_order_version,
                ink,
              )}
              label={`Packet ${packet.packet_index + 1} page ${i + 1}`}
              onOpen={() => setViewerTarget({ page: i + 1 })}
              imgClassName="h-20 w-[62px] object-contain"
            />
          ))}
        </div>
      ) : null}

      {error ? (
        <InlineError className="mt-2">{error}</InlineError>
      ) : null}

      {viewerTarget !== null ? (
        <PdfViewerDialog
          url={examPacketFileUrl(courseId, aid, packet.id, ink)}
          initialPage={viewerTarget.page}
          initialZoom={viewerTarget.initialZoom}
          pageCount={packet.page_map.length}
          label={`Packet ${packet.packet_index + 1}`}
          highlight={viewerTarget.highlight}
          onClose={() => setViewerTarget(null)}
        />
      ) : null}

      {canEdit ? (
        <div className="mt-3 space-y-2 border-t border-slate-100 pt-2">
          <RosterPicker
            courseId={courseId}
            actionLabel={packet.status === "confirmed" ? "Override" : "Confirm"}
            disabled={busy}
            onPick={(e) => void confirm(Number(e.id))}
          />
          {packet.status === "confirmed" ? (
            confirmUnconfirm ? (
              <span className="flex items-center gap-2 text-sm">
                <span className="text-amber-700">
                  Return this packet to unmatched?
                </span>
                <Button variant="warning" size="xs" className="py-1"
                  disabled={busy}
                  onClick={() => void unconfirm()}
                >
                  {busy ? "Working…" : "Unconfirm"}
                </Button>
                <Button
                  variant="secondary"
                  size="xs"
                  className="py-1"
                  type="button"
                  onClick={() => setConfirmUnconfirm(false)}
                >
                  Cancel
                </Button>
              </span>
            ) : (
              <Button variant="secondary" size="xs" className="py-1 border-amber-300 text-amber-700 hover:bg-amber-50"
                onClick={() => setConfirmUnconfirm(true)}
              >
                Unconfirm
              </Button>
            )
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
