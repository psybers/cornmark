/**
 * Review totals page (P09-01): authoritative statistics over fully
 * graded eligible active submissions only.
 *
 * The eligible denominator and incomplete/missing/excluded counts are
 * labeled explicitly; missing work is never treated as zero. The same
 * dataset backs the JSON document and the formula-escaped CSV export.
 */

import { useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  getReviewTotals,
  reviewExportUrl,
  type ReviewTotals,
} from "../api/client";
import { EmptyState, ErrorState, LoadingState } from "../components/states";

function errorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiError) return e.message;
  return fallback;
}

function Stat({ label, value }: { label: string; value: string | null }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-3 py-2">
      <div className="text-xs uppercase tracking-wide text-slate-500">{label}</div>
      <div className="text-lg font-semibold text-slate-900">{value ?? "—"}</div>
    </div>
  );
}

export function ReviewPage() {
  const { courseId, assignmentId } = useParams<{
    courseId: string;
    assignmentId: string;
  }>();
  const aid = Number(assignmentId);
  const [data, setData] = useState<ReviewTotals | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!courseId || !aid) return;
    let cancelled = false;
    getReviewTotals(courseId, aid)
      .then((d) => {
        if (!cancelled) setData(d);
      })
      .catch((e) => {
        if (!cancelled)
          setError(errorMessage(e, "Failed to load review totals."));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, aid]);

  if (loading) return <LoadingState label="Loading review totals…" />;
  if (error) return <ErrorState title="Could not load review totals" detail={error} />;
  if (!data) return <EmptyState title="No review data." />;

  const { counts, totals, per_question, histogram, students } = data;
  const maxBucket = histogram.reduce((m, b) => Math.max(m, b.count), 0);

  return (
    <div className="mx-auto max-w-5xl space-y-6 p-4">
      <header className="flex flex-wrap items-center gap-3">
        <h1 className="text-lg font-semibold text-slate-900">Review totals</h1>
        <a
          href={reviewExportUrl(courseId!, aid)}
          className="rounded border border-slate-300 px-3 py-1 text-sm text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-sky-600"
        >
          Download CSV
        </a>
        <Link
          to={`/courses/${courseId}`}
          className="ml-auto text-sm text-sky-700 hover:underline focus-visible:outline-2 focus-visible:outline-sky-600"
        >
          Back to course
        </Link>
      </header>

      {/* Eligibility denominator + distinct non-eligible counts. */}
      <section aria-label="Eligibility counts" className="flex flex-wrap gap-2 text-sm">
        <span className="rounded-full border border-slate-300 bg-white px-3 py-1">
          Eligible: <strong>{counts.eligible}</strong>
        </span>
        <span className="rounded-full border border-emerald-300 bg-emerald-50 px-3 py-1 text-emerald-800">
          Fully graded: <strong>{data.complete_count}</strong>
        </span>
        <span className="rounded-full border border-sky-300 bg-sky-50 px-3 py-1 text-sky-800">
          Incomplete: <strong>{counts.incomplete}</strong>
        </span>
        <span className="rounded-full border border-slate-300 bg-slate-100 px-3 py-1 text-slate-600">
          Missing: <strong>{counts.missing}</strong>
        </span>
        <span className="rounded-full border border-slate-300 bg-slate-100 px-3 py-1 text-slate-600">
          Excluded: <strong>{counts.excluded}</strong>
        </span>
        {counts.import_failed > 0 && (
          <span className="rounded-full border border-red-300 bg-red-50 px-3 py-1 text-red-800">
            Import failed: <strong>{counts.import_failed}</strong>
          </span>
        )}
        {counts.pending_replacement > 0 && (
          <span className="rounded-full border border-amber-300 bg-amber-50 px-3 py-1 text-amber-800">
            Pending attempt: <strong>{counts.pending_replacement}</strong>
          </span>
        )}
      </section>
      <p className="text-xs text-slate-500">
        Statistics below cover only the {data.complete_count} fully graded
        eligible submission{data.complete_count === 1 ? "" : "s"}; missing
        and incomplete work is never counted as zero.
      </p>

      {data.complete_count === 0 ? (
        <EmptyState
          title="No fully graded eligible submissions yet"
          description="Statistics appear once every scored question is graded for an eligible submission."
        />
      ) : (
        <>
          <section aria-label="Total score statistics" className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <Stat label="Students" value={String(totals.count)} />
            <Stat label="Mean" value={totals.mean} />
            <Stat label="Median" value={totals.median} />
            <Stat label="Std dev" value={totals.stddev} />
            <Stat label="Min" value={totals.min} />
            <Stat label="Max" value={totals.max} />
          </section>

          <section aria-label="Score histogram">
            <h2 className="mb-2 text-sm font-semibold text-slate-800">
              Total score histogram
            </h2>
            <ul className="space-y-1">
              {histogram.map((b) => (
                <li key={`${b.lower}-${b.upper}`} className="flex items-center gap-2 text-xs">
                  <span className="w-28 shrink-0 text-right text-slate-500">
                    {b.lower}–{b.upper}
                  </span>
                  <span
                    className="h-4 rounded bg-sky-500"
                    style={{ width: `${maxBucket ? (b.count / maxBucket) * 60 : 0}%`, minWidth: b.count ? 4 : 0 }}
                    aria-hidden="true"
                  />
                  <span className="text-slate-700">{b.count}</span>
                </li>
              ))}
            </ul>
          </section>
        </>
      )}

      <section aria-label="Per-question breakdown">
        <h2 className="mb-2 text-sm font-semibold text-slate-800">
          Per-question breakdown
        </h2>
        <div className="overflow-x-auto rounded-lg border border-slate-200">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-3 py-2">Question</th>
                <th className="px-3 py-2">Points</th>
                <th className="px-3 py-2">n</th>
                <th className="px-3 py-2">Mean</th>
                <th className="px-3 py-2">Median</th>
                <th className="px-3 py-2">Std dev</th>
                <th className="px-3 py-2">Min</th>
                <th className="px-3 py-2">Max</th>
              </tr>
            </thead>
            <tbody>
              {per_question.map((q) => (
                <tr key={q.question_id} className="border-t border-slate-100">
                  <td className="px-3 py-2">{q.title}</td>
                  <td className="px-3 py-2">{q.points ?? "—"}</td>
                  <td className="px-3 py-2">{q.count}</td>
                  <td className="px-3 py-2">{q.mean ?? "—"}</td>
                  <td className="px-3 py-2">{q.median ?? "—"}</td>
                  <td className="px-3 py-2">{q.stddev ?? "—"}</td>
                  <td className="px-3 py-2">{q.min ?? "—"}</td>
                  <td className="px-3 py-2">{q.max ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section aria-label="Student totals">
        <h2 className="mb-2 text-sm font-semibold text-slate-800">
          Student totals
        </h2>
        <div className="overflow-x-auto rounded-lg border border-slate-200">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-3 py-2">Student</th>
                <th className="px-3 py-2">State</th>
                <th className="px-3 py-2 text-right">Total</th>
              </tr>
            </thead>
            <tbody>
              {students.map((s) => (
                <tr key={s.submission_id} className="border-t border-slate-100">
                  <td className="px-3 py-2">{s.student_name}</td>
                  <td className="px-3 py-2">
                    <span
                      className={
                        s.state === "complete"
                          ? "rounded-full border border-emerald-300 bg-emerald-50 px-2 py-0.5 text-xs text-emerald-800"
                          : "rounded-full border border-sky-300 bg-sky-50 px-2 py-0.5 text-xs text-sky-800"
                      }
                    >
                      {s.state === "complete" ? "Complete" : "Incomplete"}
                    </span>
                  </td>
                  <td className="px-3 py-2 text-right font-medium">
                    {s.total ?? "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
