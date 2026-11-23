import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  bulkExamMatch,
  confirmExamPacket,
  examPacketCrops,
  examPacketFileUrl,
  excludeExamPacket,
  getCourse,
  getExamVerification,
  getPacketMatchSuggestion,
  listExamPackets,
  packetPageImageUrl,
  runExamOcr,
  searchRoster,
  type BulkMatchItem,
  type BulkMatchResponse,
  type ExamPacketMatch,
  type ExamVerification,
  type IdentityCrop,
  type PacketMatchSuggestion,
  type RosterEnrollment,
} from "../api/client";
import { EmptyState, LoadingState } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";

const STATUS_FILTERS = [
  { value: "", label: "All" },
  { value: "candidate", label: "Unmatched" },
  { value: "confirmed", label: "Confirmed" },
  { value: "excluded", label: "Excluded" },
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
  const [isInstructor, setIsInstructor] = useState(false);
  const [packets, setPackets] = useState<ExamPacketMatch[]>([]);
  const [count, setCount] = useState(0);
  const [page, setPage] = useState(1);
  const [hasNext, setHasNext] = useState(false);
  const [hasPrev, setHasPrev] = useState(false);
  const [status, setStatus] = useState("");
  const [suggestion, setSuggestion] = useState("");
  const [q, setQ] = useState("");
  const [ocrBusy, setOcrBusy] = useState(false);
  const [ocrMessage, setOcrMessage] = useState<string | null>(null);
  const [verification, setVerification] = useState<ExamVerification | null>(
    null,
  );
  const [verificationError, setVerificationError] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bulkMode, setBulkMode] = useState<"confirm" | "exclude" | null>(null);
  const [bulkPicks, setBulkPicks] = useState<Map<number, RosterEnrollment>>(
    new Map(),
  );
  const [bulkReason, setBulkReason] = useState("");
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkResult, setBulkResult] = useState<string | null>(null);
  const [bulkDetails, setBulkDetails] = useState<
    BulkMatchResponse["results"] | null
  >(null);

  const load = useCallback(async () => {
    if (!courseId || !aid) return;
    setLoading(true);
    try {
      const [res, ver] = await Promise.all([
        listExamPackets(courseId, aid, {
          status: status || undefined,
          suggestion: suggestion || undefined,
          q: q || undefined,
          page,
        }),
        getExamVerification(courseId, aid).then(
          (v) => ({ ok: true as const, v }),
          () => ({ ok: false as const, v: null }),
        ),
      ]);
      setVerification(ver.ok ? ver.v : null);
      setVerificationError(!ver.ok);
      setPackets(res.results);
      setCount(res.count);
      setHasNext(res.next !== null);
      setHasPrev(res.previous !== null);
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Failed to load packets.");
    } finally {
      setLoading(false);
    }
  }, [courseId, aid, status, suggestion, q, page]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  useEffect(() => {
    void Promise.resolve().then(async () => {
      if (!courseId) return;
      try {
        const course = await getCourse(courseId);
        setIsInstructor(course.role === "instructor");
      } catch {
        /* role stays false */
      }
    });
  }, [courseId]);

  const changeFilter = (nextStatus: string, nextQ: string) => {
    setStatus(nextStatus);
    setQ(nextQ);
    setPage(1);
  };

  const selectedPackets = packets.filter((p) => selected.has(p.id));
  const suggestedPicks = selectedPackets.filter(
    (p) =>
      p.suggestion?.status === "suggested" && p.suggested_enrollment_id != null,
  );

  const runBulk = async (items: BulkMatchItem[]) => {
    setBulkBusy(true);
    setBulkResult(null);
    setBulkDetails(null);
    try {
      const res = await bulkExamMatch(courseId!, aid, items);
      setBulkResult(`Applied ${res.applied}, failed ${res.failed}.`);
      setBulkDetails(res.results);
      const failedIds = new Set(
        res.results.filter((r) => !r.ok).map((r) => r.packet_id),
      );
      setSelected(
        new Set(
          items
            .map((i) => i.packet_id)
            .filter((id) => failedIds.has(id)),
        ),
      );
      if (failedIds.size > 0) {
        setBulkPicks(
          (m) => new Map([...m].filter(([id]) => failedIds.has(id))),
        );
      } else {
        setBulkPicks(new Map());
        setBulkMode(null);
        setBulkReason("");
      }
      await load();
    } catch (e) {
      setBulkResult(
        e instanceof ApiError ? e.message : "Bulk action failed.",
      );
    } finally {
      setBulkBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <Link
          to={`/courses/${courseId}/assignments/${aid}/scan-batches`}
          className="text-sm text-sky-700 hover:underline"
        >
          ← Scan batches
        </Link>
        <h1 className="mt-2 text-2xl font-bold">Verify matches</h1>
        <p className="mt-1 text-sm text-slate-600">
          Review every exam packet across all batches. Confirm each packet
          to a roster student or exclude it with a reason — unconfirmed
          packets cannot be graded.
        </p>
      </div>

      {verification ? (
        verification.complete ? (
          <p className="rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">
            Verification complete — {verification.confirmed} confirmed,{" "}
            {verification.excluded} excluded, no candidates remaining.
          </p>
        ) : verification.all_candidates_resolved ? (
          <p className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
            All packets reviewed, but verification is not complete — at
            least one packet must be confirmed to a student (
            {verification.confirmed} confirmed,{" "}
            {verification.excluded} excluded).
          </p>
        ) : (
          <p className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
            Verification incomplete — {verification.candidate} of{" "}
            {verification.total} packets still need review ({" "}
            {verification.confirmed} confirmed,{" "}
            {verification.excluded} excluded). New batches reopen
            verification automatically.
          </p>
        )
      ) : null}
      {verificationError ? (
        <p className="rounded border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-600">
          Verification status unavailable — the rollup request failed.
          Packet list below may be current; reload to retry.
        </p>
      ) : null}

      <div className="flex flex-wrap items-center gap-3">
        <div className="flex gap-1" role="tablist" aria-label="Status filter">
          {STATUS_FILTERS.map((f) => (
            <button
              key={f.value}
              type="button"
              role="tab"
              aria-selected={status === f.value}
              onClick={() => changeFilter(f.value, q)}
              className={`rounded px-3 py-1 text-sm ${
                status === f.value
                  ? "bg-sky-600 text-white"
                  : "bg-slate-100 text-slate-700 hover:bg-slate-200"
              }`}
            >
              {f.label}
            </button>
          ))}
        </div>
        <input
          type="search"
          placeholder="Search confirmed student…"
          value={q}
          onChange={(e) => changeFilter(status, e.target.value)}
          className="rounded border border-slate-300 px-2 py-1 text-sm"
          aria-label="Search confirmed student"
        />
        <select
          value={suggestion}
          onChange={(e) => {
            setSuggestion(e.target.value);
            setPage(1);
          }}
          className="rounded border border-slate-300 px-2 py-1 text-sm"
          aria-label="OCR suggestion filter"
        >
          {SUGGESTION_FILTERS.map((f) => (
            <option key={f.value} value={f.value}>
              {f.label}
            </option>
          ))}
        </select>
        {isInstructor ? (
          <button
            type="button"
            disabled={ocrBusy}
            onClick={() => {
              void (async () => {
                setOcrBusy(true);
                setOcrMessage(null);
                try {
                  const job = await runExamOcr(courseId!, aid);
                  setOcrMessage(
                    `OCR job #${job.id} queued (${job.total_items} packets).`,
                  );
                } catch (e) {
                  setOcrMessage(
                    e instanceof ApiError ? e.message : "OCR run failed.",
                  );
                } finally {
                  setOcrBusy(false);
                }
              })();
            }}
            className="rounded bg-violet-600 px-3 py-1 text-sm text-white disabled:opacity-50"
          >
            {ocrBusy ? "Queueing…" : "Run OCR"}
          </button>
        ) : null}
        {ocrMessage ? (
          <span className="text-sm text-slate-600">{ocrMessage}</span>
        ) : null}
        <span className="text-sm text-slate-500">{count} packets</span>
      </div>

      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}
      {loading ? <LoadingState /> : null}
      {!loading && packets.length === 0 && !error ? (
        <EmptyState title="No packets" description="No packets match this filter." />
      ) : null}

      {selectedPackets.length > 0 && isInstructor ? (
        <div className="fixed inset-x-4 bottom-3 z-20 mx-auto max-h-[60vh] max-w-6xl space-y-2 overflow-y-auto rounded-lg border border-slate-200 bg-white p-3 text-sm shadow-lg">
          <div className="flex flex-wrap items-center gap-2">
            <span>{selectedPackets.length} selected</span>
            <button
              type="button"
              disabled={bulkBusy || suggestedPicks.length === 0}
              title={
                suggestedPicks.length === 0
                  ? "No selected packet has an OCR suggestion to confirm."
                  : undefined
              }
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
              className="rounded bg-emerald-600 px-3 py-1 text-white disabled:opacity-50"
            >
              Confirm {suggestedPicks.length} suggestion
              {suggestedPicks.length === 1 ? "" : "s"}
            </button>
            <button
              type="button"
              onClick={() => {
                setBulkMode("confirm");
                setBulkResult(null);
              }}
              className="rounded bg-sky-600 px-3 py-1 text-white"
            >
              Confirm selected…
            </button>
            <button
              type="button"
              onClick={() => {
                setBulkMode("exclude");
                setBulkResult(null);
              }}
              className="rounded bg-slate-600 px-3 py-1 text-white"
            >
              Exclude selected…
            </button>
            {bulkMode ? (
              <button
                type="button"
                onClick={() => {
                  setBulkMode(null);
                  setBulkPicks(new Map());
                  setBulkReason("");
                }}
                className="rounded border px-3 py-1"
              >
                Cancel
              </button>
            ) : null}
            {bulkResult ? (
              <span className="text-slate-600">{bulkResult}</span>
            ) : null}
          </div>

          {bulkMode === "confirm" ? (
            <div className="space-y-2">
              {packets
                .filter((p) => selected.has(p.id))
                .map((p) => {
                  const pick = bulkPicks.get(p.id);
                  return (
                    <div
                      key={p.id}
                      className="rounded border border-slate-200 p-2"
                    >
                      <p className="font-medium">
                        Packet {p.packet_index + 1}
                        <span className="ml-2 text-xs font-normal text-slate-500">
                          batch {p.batch_id}
                          {p.status !== "candidate"
                            ? ` · currently ${p.status}`
                            : ""}
                        </span>
                      </p>
                      {pick ? (
                        <p className="mt-1 flex items-center gap-2">
                          <span>
                            → <strong>{pick.student_name}</strong>
                          </span>
                          <button
                            type="button"
                            onClick={() =>
                              setBulkPicks((m) => {
                                const next = new Map(m);
                                next.delete(p.id);
                                return next;
                              })
                            }
                            className="text-xs text-sky-700 hover:underline"
                          >
                            change
                          </button>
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
              <button
                type="button"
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
                className="rounded bg-sky-600 px-3 py-1 text-white disabled:opacity-50"
              >
                Confirm {selectedPackets.length} packet{selectedPackets.length === 1 ? "" : "s"}
              </button>
              {bulkPicks.size !== selectedPackets.length ? (
                <span className="ml-2 text-xs text-slate-500">
                  Assign a student to every selected packet to confirm.
                </span>
              ) : null}
            </div>
          ) : null}

          {bulkMode === "exclude" ? (
            <div className="flex flex-wrap items-center gap-2">
              <input
                type="text"
                placeholder="Reason for excluding selected…"
                value={bulkReason}
                onChange={(e) => setBulkReason(e.target.value)}
                className="rounded border border-slate-300 px-2 py-1"
                aria-label="Bulk exclusion reason"
              />
              <button
                type="button"
                disabled={bulkBusy || !bulkReason.trim()}
                onClick={() => {
                  void runBulk(
                    selectedPackets.map((p) => ({
                      packet_id: p.id,
                      action: "exclude" as const,
                      reason: bulkReason.trim(),
                      expected_match_version: p.match_version,
                    })),
                  );
                }}
                className="rounded bg-slate-600 px-3 py-1 text-white disabled:opacity-50"
              >
                Exclude {selectedPackets.length} packet
                {selectedPackets.length === 1 ? "" : "s"}
              </button>
            </div>
          ) : null}
        </div>
      ) : null}

      {bulkDetails && bulkDetails.some((r) => !r.ok) ? (
        <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm">
          <p className="font-medium text-red-800">
            {bulkDetails.filter((r) => !r.ok).length} packet
            {bulkDetails.filter((r) => !r.ok).length === 1 ? "" : "s"} failed
            — still selected for retry:
          </p>
          <ul className="mt-1 space-y-1">
            {bulkDetails
              .filter((r) => !r.ok)
              .map((r) => {
                const p = packets.find((x) => x.id === r.packet_id);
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

      <div className="grid gap-4 lg:grid-cols-2">
        {packets.map((p) => (
          <PacketCard
            key={p.id}
            courseId={courseId!}
            aid={aid}
            packet={p}
            canEdit={isInstructor}
            selected={selected.has(p.id)}
            onToggleSelect={(id, on) =>
              setSelected((prev) => {
                const next = new Set(prev);
                if (on) next.add(id);
                else next.delete(id);
                return next;
              })
            }
            onChanged={() => {
              setSelected(new Set());
              void load();
            }}
          />
        ))}
      </div>


      <div className="flex items-center gap-3 text-sm">
        <button
          type="button"
          disabled={!hasPrev}
          onClick={() => setPage((p) => Math.max(1, p - 1))}
          className="rounded border px-3 py-1 disabled:opacity-40"
        >
          ← Prev
        </button>
        <span>Page {page}</span>
        <button
          type="button"
          disabled={!hasNext}
          onClick={() => setPage((p) => p + 1)}
          className="rounded border px-3 py-1 disabled:opacity-40"
        >
          Next →
        </button>
      </div>
      {selectedPackets.length > 0 && isInstructor ? <div className="h-40" /> : null}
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

  const search = async () => {
    setSearching(true);
    setError(null);
    try {
      const res = await searchRoster(courseId, query);
      setResults(res.results.slice(0, 10));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Roster search failed.");
    } finally {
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
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && void search()}
          className="flex-1 rounded border border-slate-300 px-2 py-1 text-sm"
          aria-label="Search roster"
        />
        <button
          type="button"
          onClick={() => void search()}
          disabled={searching || !query.trim()}
          className="rounded bg-slate-200 px-3 py-1 text-sm disabled:opacity-50"
        >
          {searching ? "…" : "Search"}
        </button>
      </div>
      {error ? (
        <p role="alert" className="text-xs text-red-700">
          {error}
        </p>
      ) : null}
      {results.length > 0 ? (
        <ul className="max-h-40 overflow-y-auto rounded border border-slate-200 text-sm">
          {results.map((r) => (
            <li
              key={r.id}
              className="flex items-center justify-between px-2 py-1"
            >
              <span>
                {r.student_name}
                <span className="ml-1 text-xs text-slate-500">
                  {r.provider_user_id}
                </span>
              </span>
              <button
                type="button"
                disabled={disabled}
                onClick={() => onPick(r)}
                className="rounded bg-sky-600 px-2 py-0.5 text-xs text-white disabled:opacity-50"
              >
                {actionLabel}
              </button>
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
  selected,
  onToggleSelect,
  onChanged,
}: {
  courseId: string;
  aid: number;
  packet: ExamPacketMatch;
  canEdit: boolean;
  selected: boolean;
  onToggleSelect: (id: number, on: boolean) => void;
  onChanged: () => void;
}) {
  const [crops, setCrops] = useState<IdentityCrop[] | null>(null);
  const [showPages, setShowPages] = useState(false);
  const [excludeReason, setExcludeReason] = useState("");
  const [ocrDetail, setOcrDetail] = useState<PacketMatchSuggestion | null>(null);
  const [ocrDetailLoading, setOcrDetailLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const res = await examPacketCrops(courseId, aid, packet.id);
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
  }, [courseId, aid, packet.id]);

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

  const exclude = async () => {
    if (!excludeReason.trim()) {
      setError("A reason is required to exclude a packet.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await excludeExamPacket(
        courseId,
        aid,
        packet.id,
        excludeReason.trim(),
        packet.match_version,
      );
      onChanged();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Exclude failed.");
    } finally {
      setBusy(false);
    }
  };

  const statusBadge =
    packet.status === "confirmed"
      ? "bg-emerald-100 text-emerald-800"
      : packet.status === "excluded"
        ? "bg-slate-200 text-slate-600"
        : "bg-amber-100 text-amber-800";

  return (
    <section className="rounded-lg border border-slate-200 bg-white p-3">
      <header className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={selected}
            onChange={(e) => onToggleSelect(packet.id, e.target.checked)}
            aria-label={`Select packet ${packet.packet_index + 1}`}
          />
          <h2 className="font-medium">
            Packet {packet.packet_index + 1}
            <span className="ml-2 text-xs font-normal text-slate-500">
              batch {packet.batch_id} · pages {packet.page_map.join(", ")}
            </span>
          </h2>
        </div>
        <span
          className={`rounded px-2 py-0.5 text-xs font-medium ${statusBadge}`}
        >
          {packet.status}
        </span>
      </header>

      {packet.status === "confirmed" && packet.student_name ? (
        <p className="mt-1 text-sm">
          <span className="text-slate-500">Matched to:</span>{" "}
          <strong>{packet.student_name}</strong>
          {canEdit ? (
            <span className="ml-1 text-xs text-slate-500">(override below)</span>
          ) : null}
        </p>
      ) : null}
      {packet.status === "excluded" ? (
        <p className="mt-1 text-sm text-slate-600">
          Excluded: {packet.excluded_reason}
        </p>
      ) : null}

      {packet.match_history.length > 0 ? (
        <details className="mt-1 text-xs text-slate-500">
          <summary className="cursor-pointer rounded focus-visible:outline-2 focus-visible:outline-sky-600">
            Match history ({packet.match_history.length})
          </summary>
          <ul className="mt-1 space-y-0.5">
            {[...packet.match_history].reverse().map((h, i) => (
              <li key={i}>
                <span className="font-medium">{h.action}</span>
                {typeof h.reason === "string" && h.reason
                  ? ` — ${h.reason}`
                  : ""}
                {h.previous && typeof h.previous === "object"
                  ? ` (was ${h.previous.status ?? "?"})`
                  : ""}
                {typeof h.at === "string" ? ` · ${new Date(h.at).toLocaleString()}` : ""}
              </li>
            ))}
          </ul>
        </details>
      ) : null}

      {packet.suggestion?.status ? (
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
            <button
              type="button"
              onClick={() => void toggleOcrDetail()}
              className="text-violet-700 hover:underline"
            >
              {ocrDetail !== null ? "Hide" : "Show"} OCR text
              {ocrDetailLoading ? "…" : ""}
            </button>
            {packet.suggestion.engine
              ? ` · ${packet.suggestion.engine} ${packet.suggestion.engine_version ?? ""}`
              : ""}
          </p>
          {ocrDetail ? (
            <ul className="mt-1 space-y-1 text-xs">
              {ocrDetail.reads.length === 0 ? (
                <li className="text-slate-500">No identity reads recorded.</li>
              ) : (
                ocrDetail.reads.map((r) => (
                  <li key={r.id}>
                    <span className="font-medium">
                      {r.kind} p{r.page + 1}
                    </span>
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
          ) : null}
        </div>
      ) : null}

      <div className="mt-2">
        {crops === null ? (
          <p className="text-xs text-slate-500">Loading identity crops…</p>
        ) : crops.length === 0 ? (
          <p className="text-xs text-slate-500">
            No identity regions on this template revision.
          </p>
        ) : (
          <div className="flex flex-wrap gap-2">
            {crops.map((c, i) => (
              <figure key={i} className="w-32">
                <img
                  src={`data:image/png;base64,${c.image}`}
                  alt={`${c.kind} crop, page ${c.page + 1}`}
                  className="w-full rounded border border-slate-200"
                />
                <figcaption className="text-xs text-slate-500">
                  {c.kind} · p{c.page + 1}
                </figcaption>
              </figure>
            ))}
          </div>
        )}
      </div>
      <p className="mt-1 text-xs">
        <a
          href={examPacketFileUrl(courseId, aid, packet.id)}
          target="_blank"
          rel="noreferrer"
          className="text-sky-700 hover:underline"
        >
          Full packet PDF ↗
        </a>
        {" · "}
        <button
          type="button"
          onClick={() => setShowPages((v) => !v)}
          aria-expanded={showPages}
          className="text-sky-700 hover:underline"
        >
          {showPages ? "Hide" : "Show"} packet pages
        </button>
      </p>

      {showPages ? (
        <div className="mt-2 flex flex-wrap gap-1">
          {packet.page_map.slice(0, 4).map((_, i) => (
            <img
              key={i}
              src={packetPageImageUrl(
                courseId,
                aid,
                packet.id,
                i,
                packet.page_order_version,
              )}
              alt={`Packet ${packet.packet_index + 1} page ${i + 1}`}
              className="h-20 rounded border border-slate-200"
            />
          ))}
          {packet.page_map.length > 4 ? (
            <span className="self-center text-xs text-slate-500">
              +{packet.page_map.length - 4} more
            </span>
          ) : null}
        </div>
      ) : null}

      {error ? (
        <p role="alert" className="mt-2 text-sm text-red-700">
          {error}
        </p>
      ) : null}

      {canEdit ? (
        <div className="mt-3 space-y-2 border-t border-slate-100 pt-2">
          <RosterPicker
            courseId={courseId}
            actionLabel={packet.status === "confirmed" ? "Override" : "Confirm"}
            disabled={busy}
            onPick={(e) => void confirm(Number(e.id))}
          />
          <div className="flex gap-2">
            <input
              type="text"
              placeholder="Exclusion reason…"
              value={excludeReason}
              onChange={(e) => setExcludeReason(e.target.value)}
              className="flex-1 rounded border border-slate-300 px-2 py-1 text-sm"
              aria-label="Exclusion reason"
            />
            <button
              type="button"
              disabled={busy || !excludeReason.trim()}
              onClick={() => void exclude()}
              className="rounded bg-slate-600 px-3 py-1 text-sm text-white disabled:opacity-50"
            >
              Exclude
            </button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
