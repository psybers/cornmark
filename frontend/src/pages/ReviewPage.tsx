/**
 * Review totals page (P09-01): authoritative total statistics over fully
 * graded eligible active submissions, plus independent statistics for
 * fully graded question populations.
 *
 * The eligible denominator and incomplete/missing/excluded counts are
 * labeled explicitly; missing work is never treated as zero. The same
 * dataset backs the JSON document and the formula-escaped CSV export.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "react-router";
import { InlineRouterLink } from "../components/InlineLink";

import {
  ApiError,
  approveReview,
  gradebookExportUrl,
  getCourse,
  getExportPreview,
  getGradeExport,
  getGradeExports,
  getGradeRelease,
  getReviewApprovalState,
  getReviewTotals,
  reconcileGradeExport,
  releaseExamGrades,
  retryGradeExport,
  reviewExportUrl,
  startGradeExport,
  startGradeReexport,
  type ExportPreview,
  type GradeExportBatch,
  type GradeExportBatchDetail,
  type GradeRelease,
  type ReviewApprovalState,
  type ReviewTotals,
} from "../api/client";
import { ConfirmAction } from "../components/ConfirmAction";
import { ExamRegradeRequestsPanel } from "../components/ExamRegradeRequestsPanel";
import { PdfRegradeRequestsPanel } from "../components/PdfRegradeRequestsPanel";
import { HelpLink } from "../components/HelpLink";
import { ExportBatchStatusBadge, StatusBadge } from "../components/StatusBadge";
import { StatusText } from "../components/StatusText";
import { exportItemNeedsAction, filterExportItems } from "../lib/exportTriage";
import { EmptyState, ErrorState, InlineError, InlineLoading, LoadingState } from "../components/states";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import {
  sharedGradingPath,
  useSharedGradingRouteKind,
} from "../lib/sharedGradingPaths";
import { formatDateTimeInTimeZone, formatLocalDateTime } from "../lib/timezone";
import { formatPoints } from "../lib/points";
import { Button } from "../components/Button";
import { ScrollableList, ScrollRegion } from "../components/ScrollRegion";
import { MATRIX_PAGE_SIZE, MatrixPagination, totalMatrixPages } from "../components/MatrixPagination";
import {
  compareStudentNames,
  studentNameDisplayValue,
  studentNameSortDescending,
  studentNameSortFormat,
  type StudentNameSort,
} from "../lib/studentNameSort";
import {
  ColumnSortArrow,
  StudentNameSortHeaderControls,
} from "../components/StudentNameSortControls";

function errorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiError) return e.message;
  return fallback;
}

function Stat({ label, value }: { label: string; value: string | null }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-3 py-2">
      <div className="text-xs uppercase tracking-wide text-slate-600">{label}</div>
      <div className="text-lg font-semibold text-slate-900">{value ?? "—"}</div>
    </div>
  );
}


const ITEM_STATUS_LABEL: Record<string, string> = {
  pending: "Pending",
  sent: "Sent",
  accepted: "Accepted",
  failed: "Failed",
  uncertain: "Uncertain",
  not_sent: "Not sent",
};

type ReviewStudentSort = StudentNameSort | "total_asc" | "total_desc";

function decimalStringToCents(value: string): number {
  const negative = value.startsWith("-");
  const unsigned = negative ? value.slice(1) : value;
  const [whole, fraction = ""] = unsigned.split(".");
  const cents = Number(whole) * 100 + Number((fraction + "00").slice(0, 2));
  return negative ? -cents : cents;
}

function outcomeSummary(counts: Record<string, unknown>): string {
  const parts: string[] = [];
  for (const key of ["accepted", "failed", "uncertain", "not_sent", "pending", "sent"]) {
    const n = Number(counts[key] ?? 0);
    if (n > 0) parts.push(`${n} ${ITEM_STATUS_LABEL[key]?.toLowerCase() ?? key}`);
  }
  return parts.join(" · ") || "no items";
}

type ReviewBlocker = ReviewApprovalState["blockers"][number];

function blockerPresentation(
  blocker: ReviewBlocker,
  courseId: string,
  assignmentId: number,
): { to: string; linkLabel: string; summary: string; nextStep: string } {
  const examBase = `/courses/${courseId}/exams/${assignmentId}`;
  if (blocker.packet_id !== null && blocker.packet_index !== null) {
    const packetNumber = blocker.packet_index + 1;
    const label = `Batch ${blocker.batch_id}, packet ${packetNumber}`;
    return {
      to: `${examBase}/verify-matches?batch=${blocker.batch_id}&packet_number=${packetNumber}`,
      linkLabel: label,
      summary: `${blocker.match_status} match awaiting verification`,
      nextStep:
        "Open the filtered packet in Verify Matches, inspect the identity evidence, then confirm the correct roster student or override the match.",
    };
  }
  const label = `Batch ${blocker.batch_id}`;
  if (blocker.code === "batch_failed") {
    return {
      to: `${examBase}/scan-batches?batch=${blocker.batch_id}`,
      linkLabel: label,
      summary: "scan splitting failed",
      nextStep:
        "Open the scan batch and read the splitting error. If the scan itself is unchanged and the failure was transient, re-upload the identical PDF to retry splitting. If you replace it with a corrected scan, delete the failed batch after the replacement is in place; if deletion is refused because packets were confirmed, unconfirm those packets first. Otherwise the original failed batch continues to block approval.",
    };
  }
  return {
    to: `${examBase}/scan-batches?batch=${blocker.batch_id}`,
    linkLabel: label,
    summary: `scan batch is ${blocker.match_status}`,
    nextStep:
      "Open the scan batch to monitor splitting; once it finishes, return here. If it fails, inspect the batch error and correct or replace the scan.",
  };
}

function countLabel(count: number, singular: string): string {
  return `${count} ${singular}${count === 1 ? "" : "s"}`;
}

export function ReviewPage() {
  const { courseId, assignmentId } = useParams<{
    courseId: string;
    assignmentId: string;
  }>();
  const aid = Number(assignmentId);
  const routeKind = useSharedGradingRouteKind();
  const [data, setData] = useState<ReviewTotals | null>(null);
  const [approval, setApproval] = useState<ReviewApprovalState | null>(null);
  const [preview, setPreview] = useState<ExportPreview | null>(null);
  const [isInstructor, setIsInstructor] = useState(false);
  const [canReleaseGrades, setCanReleaseGrades] = useState(false);
  const [canExportGrades, setCanExportGrades] = useState(false);
  const [courseLmsLinked, setCourseLmsLinked] = useState(false);
  const [timeZone, setTimeZone] = useState<string | null>(null);
  const [approveBusy, setApproveBusy] = useState(false);
  const [approveError, setApproveError] = useState<string | null>(null);
  const [exports, setExports] = useState<GradeExportBatch[]>([]);
  const [exportsError, setExportsError] = useState<string | null>(null);
  const [exportDetails, setExportDetails] = useState<
    Record<number, GradeExportBatchDetail>
  >({});
  const [exportDetailErrors, setExportDetailErrors] = useState<
    Record<number, string>
  >({});
  const [expandedExport, setExpandedExport] = useState<number | null>(null);
  const [onlyActionExportItems, setOnlyActionExportItems] = useState(false);
  const [exportBusy, setExportBusy] = useState(false);
  const [exportActionBusy, setExportActionBusy] = useState<number | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [reexportBusy, setReexportBusy] = useState(false);
  const [release, setRelease] = useState<GradeRelease | null>(null);
  const [isPdfAssignment, setIsPdfAssignment] = useState(false);
  usePageTitle(isPdfAssignment ? "Assignment review & export" : "Exam review & export");
  const [releaseBusy, setReleaseBusy] = useState(false);
  const [releaseError, setReleaseError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [studentQuery, setStudentQuery] = useState("");
  const [studentStateFilter, setStudentStateFilter] = useState("all");
  const [studentSort, setStudentSort] = useState<ReviewStudentSort>("first_last_asc");
  const [studentNameSort, setStudentNameSort] = useState<StudentNameSort>("first_last_asc");
  const [studentPage, setStudentPage] = useState(1);

  function updateStudentTableFilters(action: () => void) {
    action();
    setStudentPage(1);
  }

  const refreshApproval = useCallback(() => {
    if (!courseId || !aid) return;
    getReviewApprovalState(courseId, aid)
      .then(setApproval)
      .catch(() => setApproval(null));
    getExportPreview(courseId, aid)
      .then(setPreview)
      .catch(() => setPreview(null));
    getGradeRelease(courseId, aid)
      .then(setRelease)
      .catch(() => setRelease(null));
  }, [courseId, aid]);

  const refreshExports = () => {
    if (!courseId || !aid) return Promise.resolve();
    return getGradeExports(courseId, aid)
      .then((b) => {
        setExports(b);
        setExportsError(null);
      })
      .catch((e) => {
        setExportsError(errorMessage(e, "Could not load export history."));
      });
  };

  const refreshExportDetail = (batchId: number) => {
    if (!courseId || !aid) return;
    getGradeExport(courseId, aid, batchId)
      .then((d) => {
        setExportDetails((prev) => ({ ...prev, [batchId]: d }));
        setExportDetailErrors((prev) => {
          const next = { ...prev };
          delete next[batchId];
          return next;
        });
      })
      .catch((e) => {
        setExportDetailErrors((prev) => ({
          ...prev,
          [batchId]: errorMessage(e, "Could not load export outcomes."),
        }));
      });
  };

  useEffect(() => {
    if (!courseId || !aid) return;
    let cancelled = false;
    Promise.all([
      getReviewTotals(courseId, aid),
      getReviewApprovalState(courseId, aid),
      getExportPreview(courseId, aid),
      getCourse(courseId),
      getGradeRelease(courseId, aid),
    ])
      .then(([d, a, p, c, r]) => {
        if (cancelled) return;
        setData(d);
        setApproval(a);
        setPreview(p);
        setIsInstructor(c.role === "instructor");
        setCanReleaseGrades(c.can_release_grades);
        setCanExportGrades(c.can_export_grades);
        setCourseLmsLinked(c.has_lms);
        setTimeZone(c.lms_time_zone ?? null);
        setRelease(r);
        setIsPdfAssignment(r.pdf_id != null);
      })
      .catch((e) => {
        if (!cancelled)
          setError(errorMessage(e, "Failed to load review totals."));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    getGradeExports(courseId, aid)
      .then((b) => {
        if (cancelled) return;
        setExports(b);
        setExportsError(null);
      })
      .catch((e) => {
        if (!cancelled)
          setExportsError(errorMessage(e, "Could not load export history."));
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, aid]);

  // Poll while any export batch is still queued/running so per-student
  // outcomes appear without a manual reload; failures keep the last
  // snapshot rather than breaking the page.
  const hasActiveExport = exports.some(
    (b) => b.status === "pending" || b.status === "running",
  );
  useEffect(() => {
    if (!hasActiveExport || !courseId || !aid) return;
    const timer = window.setInterval(() => {
      void refreshExports().then(() => {
        if (expandedExport !== null) refreshExportDetail(expandedExport);
      });
    }, 2500);
    return () => window.clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasActiveExport, courseId, aid, expandedExport]);

  // When the last active batch reaches a terminal state its accepted
  // items may have cleared needs_reexport marks — refetch the preview
  // so the re-export notice doesn't stay stale until a manual reload.
  const wasActiveExport = useRef(false);
  useEffect(() => {
    if (wasActiveExport.current && !hasActiveExport) refreshApproval();
    wasActiveExport.current = hasActiveExport;
  }, [hasActiveExport, refreshApproval]);

  const onApprove = async () => {
    if (!courseId || !aid || approveBusy) return;
    setApproveBusy(true);
    setApproveError(null);
    try {
      await approveReview(courseId, aid);
      refreshApproval();
    } catch (e) {
      setApproveError(errorMessage(e, "Approval failed."));
      refreshApproval();
    } finally {
      setApproveBusy(false);
    }
  };

  const onReleaseGrades = async () => {
    if (!courseId || !aid || releaseBusy) return;
    setReleaseBusy(true);
    setReleaseError(null);
    try {
      setRelease(await releaseExamGrades(courseId, aid));
    } catch (e) {
      setReleaseError(errorMessage(e, "Release failed."));
    } finally {
      setReleaseBusy(false);
    }
  };

  const onExport = async () => {
    if (!courseId || !aid || exportBusy) return;
    setExportBusy(true);
    setExportError(null);
    try {
      await startGradeExport(courseId, aid);
      await refreshExports();
    } catch (e) {
      setExportError(errorMessage(e, "Export could not be started."));
      await refreshExports();
    } finally {
      setExportBusy(false);
    }
  };

  // P19-04 (ADR 0072): targeted re-export writes only the students whose
  // approved total differs from their latest accepted export — the fix
  // for post-export resolutions and other score mutations.
  const onReexport = async () => {
    if (!courseId || !aid || reexportBusy || hasActiveExport) return;
    setReexportBusy(true);
    setExportError(null);
    try {
      await startGradeReexport(courseId, aid);
      await Promise.all([refreshExports(), refreshApproval()]);
    } catch (e) {
      setExportError(errorMessage(e, "Re-export could not be started."));
      await refreshExports();
    } finally {
      setReexportBusy(false);
    }
  };

  const onReconcileExport = async (batchId: number) => {
    if (!courseId || !aid || exportActionBusy !== null) return;
    setExportActionBusy(batchId);
    setExportError(null);
    try {
      await reconcileGradeExport(courseId, aid, batchId);
      await refreshExports();
      if (expandedExport === batchId) refreshExportDetail(batchId);
    } catch (e) {
      setExportError(errorMessage(e, "Reconciliation failed."));
    } finally {
      setExportActionBusy(null);
    }
  };

  const onRetryExport = async (batchId: number) => {
    if (!courseId || !aid || exportActionBusy !== null) return;
    setExportActionBusy(batchId);
    setExportError(null);
    try {
      await retryGradeExport(courseId, aid, batchId);
      await refreshExports();
      if (expandedExport === batchId) refreshExportDetail(batchId);
    } catch (e) {
      setExportError(errorMessage(e, "Retry failed."));
    } finally {
      setExportActionBusy(null);
    }
  };

  const toggleExportDetail = (batchId: number) => {
    setExpandedExport((prev) => {
      const next = prev === batchId ? null : batchId;
      if (next !== null && !exportDetails[next]) refreshExportDetail(next);
      return next;
    });
  };

  if (loading) return <LoadingState label="Loading review totals…" />;
  if (error) return <ErrorState title="Could not load review totals" detail={error} />;
  if (!data) return <EmptyState title="No review data" />;

  const { counts, totals, per_question, histogram, students } = data;
  const normalizedStudentQuery = studentQuery.trim().toLowerCase();
  const sortingByStudentName = studentSort !== "total_asc" && studentSort !== "total_desc";
  const studentHeaderSort: StudentNameSort = sortingByStudentName ? studentSort : studentNameSort;
  const studentNameFormat = studentNameSortFormat(studentHeaderSort);
  const filteredStudents = students
    .filter((student) => {
      if (studentStateFilter !== "all" && student.state !== studentStateFilter) return false;
      if (!normalizedStudentQuery) return true;
      const displayName = studentNameDisplayValue(
        student.student_name,
        studentNameFormat,
        student.student_name_is_person,
      );
      return (
        student.student_name.toLowerCase().includes(normalizedStudentQuery) ||
        displayName.toLowerCase().includes(normalizedStudentQuery)
      );
    })
    .sort((a, b) => {
      const nameTiebreak = compareStudentNames(a.student_name, b.student_name, "first_last_asc");
      if (studentSort === "total_desc" || studentSort === "total_asc") {
        const aTotal = a.total === null ? null : decimalStringToCents(a.total);
        const bTotal = b.total === null ? null : decimalStringToCents(b.total);
        if (aTotal === null && bTotal === null) return nameTiebreak;
        if (aTotal === null) return 1;
        if (bTotal === null) return -1;
        const diff = studentSort === "total_desc" ? bTotal - aTotal : aTotal - bTotal;
        return diff || nameTiebreak;
      }
      return compareStudentNames(a.student_name, b.student_name, studentSort);
    });
  const currentStudentPage = Math.min(studentPage, totalMatrixPages(filteredStudents.length));
  const pageStudents = filteredStudents.slice(
    (currentStudentPage - 1) * MATRIX_PAGE_SIZE,
    currentStudentPage * MATRIX_PAGE_SIZE,
  );
  const maxBucket = histogram.reduce((m, b) => Math.max(m, b.count), 0);
  const canStartExport = Boolean(
    canExportGrades &&
      approval?.approval_current &&
      approval.blockers.length === 0 &&
      preview?.destination &&
      !hasActiveExport,
  );
  const exportDisabledReason = !preview?.destination
    ? "Link this coursework to an LMS gradebook item before exporting."
    : approval && approval.blockers.length > 0
      ? "Resolve the review blockers before exporting."
      : !approval?.approval_current
        ? "Approve the current review before exporting."
        : hasActiveExport
          ? "Wait for the active export batch to finish before exporting."
          : undefined;
  const approvalReadiness = !approval
    ? "Unavailable"
    : approval.blockers.length > 0
      ? `${approval.blockers.length} unresolved blocker${approval.blockers.length === 1 ? "" : "s"}`
      : approval.approval_current
        ? `Current at revision ${approval.grading_revision}`
        : approval.approval
          ? "Stale — review state changed"
          : "Not approved";
  const revisionReadiness = preview
    ? approval && preview.grading_revision === approval.grading_revision
      ? `Preview matches current review revision ${preview.grading_revision}`
      : `Preview revision ${preview.grading_revision}; current review revision ${approval?.grading_revision ?? "unknown"}`
    : "Preview unavailable";
  const exportApprovedTotalCount = preview?.students.length ?? 0;
  const exportApprovedTotalLabel = isPdfAssignment
    ? countLabel(exportApprovedTotalCount, "approved learner/group grade total")
    : countLabel(exportApprovedTotalCount, "approved learner grade total");
  // Preview rows are approved totals, not guaranteed external writes: grouped
  // PDF totals fan out to members, and manual/non-LMS roster people can end
  // NOT_SENT without a provider write.
  const exportCountTerm = "approved-total count";
  const exportScopeCounts = preview?.counts ?? counts;
  const fullyGradedLabel = countLabel(data.complete_count, "fully graded submission");
  const incompleteLabel = countLabel(counts.incomplete, "incomplete submission");
  const missingLabel = countLabel(counts.missing, "missing submission");
  const excludedLabel = countLabel(counts.excluded, "excluded submission");
  const exportIncompleteLabel = countLabel(
    exportScopeCounts.incomplete,
    "active incomplete submission",
  );
  const exportMissingLabel = countLabel(exportScopeCounts.missing, "missing submission");
  const exportExcludedLabel = countLabel(exportScopeCounts.excluded, "excluded submission");
  const releaseVisibilityBehavior = isPdfAssignment
    ? "Approved learners can open the published assignment's released grade page even without eligible submitted work. Where an active individual or group attempt exists, currently graded per-question scores, rubric selections, and comments are visible to the learner or group members. Learners whose work is missing or excluded, and learners with no active submitted work, see no attempt, score, or feedback."
    : "Only learners with active matched exam work can open the released exam view. Where an active acknowledged version exists, currently graded per-question scores, rubric selections, and comments are visible. A replacement awaiting staff acknowledgement can leave the view ungraded until acknowledged; learners with missing or excluded work and learners without active matched work do not receive a grade view.";

  return (
    <div className="mx-auto space-y-6">
      <header>
        <div className="mt-1 flex flex-wrap items-center gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-2xl font-semibold text-slate-900">
              Review &amp; export
            </h1>
            <HelpLink {...STAFF_HELP.reviewExport} />
          </div>
          <a
            href={reviewExportUrl(courseId!, aid)}
            className="rounded border border-slate-300 px-3 py-1 text-sm text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-sky-600"
          >
            Download CSV
          </a>
          <a
            href={gradebookExportUrl(courseId!, aid)}
            title="Canvas gradebook-import format — real student names and IDs"
            className="rounded border border-slate-300 px-3 py-1 text-sm text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-sky-600"
          >
            Download gradebook CSV
          </a>
          <p className="basis-full text-xs text-slate-600">
            The gradebook CSV uses the Canvas import format and includes student
            names and IDs.
          </p>
        </div>
      </header>

      <section aria-labelledby="review-evidence-heading" className="space-y-6">
        <div>
          <h2 id="review-evidence-heading" className="text-lg font-semibold text-slate-900">
            Review evidence
          </h2>
          <p className="text-sm text-slate-600">
            {courseLmsLinked
              ? "Check the counts, distributions, per-question breakdown, and student totals before using the release, approval, or export actions below."
              : "Check the counts, distributions, per-question breakdown, and student totals before releasing grades, approving the review, or downloading CSV files."}
          </p>
        </div>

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
        <p className="text-xs text-slate-600">
          Total-score statistics cover only the {data.complete_count} fully graded
          eligible submission{data.complete_count === 1 ? "" : "s"}; missing
          and incomplete work is never counted as zero. Per-question statistics
          appear once that question is graded for every eligible submission where it applies.
        </p>

        {data.complete_count === 0 ? (
          <EmptyState
            title="No fully graded submission totals yet"
            description="Total-score statistics and the histogram appear once an eligible submission has every scored question graded. Fully graded question statistics may still appear in the per-question breakdown below."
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
              <h3 className="mb-2 text-sm font-semibold text-slate-800">
                Total score histogram
              </h3>
              <ul className="space-y-1">
                {histogram.map((b) => (
                  <li key={`${b.lower}-${b.upper}`} className="flex items-center gap-2 text-xs">
                    <span className="w-28 shrink-0 text-right text-slate-600">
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
          <h3 className="mb-2 text-sm font-semibold text-slate-800">
            Per-question breakdown
          </h3>
          <ScrollRegion label="Per-question breakdown table" className="overflow-x-auto rounded-lg border border-slate-200">
            <table className="w-full text-left text-sm tabular-nums">
              <thead className="border-b border-slate-200 bg-slate-50">
                <tr>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Question</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Points</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Graded / applicable</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">n</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Mean</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Median</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Std dev</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Min</th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">Max</th>
                </tr>
              </thead>
              <tbody>
                {per_question.map((q) => (
                  <tr key={q.question_id} className="border-t border-slate-100">
                    <th scope="row" className="px-3 py-2 text-left font-normal">{q.title}</th>
                    <td className="px-3 py-2">{q.points ?? "—"}</td>
                    <td className="px-3 py-2">{q.graded} of {q.applicable}</td>
                    <td className="px-3 py-2">{q.complete ? q.count : "—"}</td>
                    <td className="px-3 py-2">{q.mean ?? "—"}</td>
                    <td className="px-3 py-2">{q.median ?? "—"}</td>
                    <td className="px-3 py-2">{q.stddev ?? "—"}</td>
                    <td className="px-3 py-2">{q.min ?? "—"}</td>
                    <td className="px-3 py-2">{q.max ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </ScrollRegion>
        </section>

        <section aria-label="Student totals">
          <h3 className="mb-2 text-sm font-semibold text-slate-800">
            Student totals
          </h3>
          <div className="mb-3 flex flex-wrap items-end gap-3 rounded-lg border border-slate-200 bg-white p-4">
            <label className="text-sm">
              <span className="font-medium text-slate-700">Search student</span>
              <input
                type="search"
                className="mt-1 block w-56 max-w-full rounded border border-slate-300 px-2 py-1"
                value={studentQuery}
                onChange={(e) => updateStudentTableFilters(() => setStudentQuery(e.target.value))}
              />
            </label>
            <label className="text-sm">
              <span className="font-medium text-slate-700">Grading state</span>
              <select
                className="mt-1 block rounded border border-slate-300 px-2 py-1"
                value={studentStateFilter}
                onChange={(e) => updateStudentTableFilters(() => setStudentStateFilter(e.target.value))}
              >
                <option value="all">Complete and incomplete</option>
                <option value="complete">Complete</option>
                <option value="incomplete">Incomplete</option>
              </select>
            </label>
            <p role="status" className="pb-1 text-sm text-slate-600">
              Showing {filteredStudents.length} of {students.length} students.
            </p>
          </div>
          {filteredStudents.length === 0 ? (
            <EmptyState
              title="No students match"
              description="Adjust the search or grading-state filter to see student totals."
            />
          ) : (
            <>
          <ScrollRegion label="Student totals table" className="overflow-x-auto rounded-lg border border-slate-200">
            <table className="w-full text-left text-sm tabular-nums">
              <thead className="border-b border-slate-200 bg-slate-50">
                <tr>
                  <th
                    scope="col"
                    aria-sort={
                      sortingByStudentName
                        ? studentNameSortDescending(studentHeaderSort)
                          ? "descending"
                          : "ascending"
                        : undefined
                    }
                    className="px-3 py-2 text-left font-semibold"
                  >
                    <StudentNameSortHeaderControls
                      label="Student"
                      sort={studentHeaderSort}
                      active={sortingByStudentName}
                      className="inline-flex flex-wrap items-center gap-1"
                      buttonClassName="gap-1 whitespace-nowrap px-1 py-1 text-sm font-semibold"
                      onSortChange={(nextSort) =>
                        updateStudentTableFilters(() => {
                          setStudentNameSort(nextSort);
                          setStudentSort(nextSort);
                        })
                      }
                    />
                  </th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">State</th>
                  <th
                    scope="col"
                    aria-sort={
                      studentSort === "total_desc"
                        ? "descending"
                        : studentSort === "total_asc"
                          ? "ascending"
                          : undefined
                    }
                    className="px-3 py-2 font-semibold text-right"
                  >
                    <Button
                      variant="text"
                      size="xs"
                      type="button"
                      aria-label={
                        studentSort === "total_desc"
                          ? "Total, sorted high to low. Activate to sort low to high"
                          : studentSort === "total_asc"
                            ? "Total, sorted low to high. Activate to sort high to low"
                            : "Total, not sorted. Activate to sort high to low"
                      }
                      className="ml-auto gap-1 whitespace-nowrap px-1 py-1 text-sm font-semibold"
                      onClick={() =>
                        updateStudentTableFilters(() =>
                          setStudentSort(
                            studentSort === "total_desc"
                              ? "total_asc"
                              : studentSort === "total_asc"
                                ? "total_desc"
                                : "total_desc",
                          ),
                        )
                      }
                    >
                      <span>Total</span>
                      <ColumnSortArrow
                        direction={
                          studentSort === "total_desc"
                            ? "descending"
                            : studentSort === "total_asc"
                              ? "ascending"
                              : "none"
                        }
                      />
                    </Button>
                  </th>
                </tr>
              </thead>
              <tbody>
                {pageStudents.map((s) => (
                  <tr key={s.submission_id} className="border-t border-slate-100">
                    <th scope="row" className="px-3 py-2 text-left font-normal">
                      <InlineRouterLink to={`${sharedGradingPath(courseId ?? "", aid, routeKind, `grading/${s.version_id}`)}${
                          s.first_ungraded_question_id !== null
                            ? `?question=${s.first_ungraded_question_id}`
                            : ""
                        }`}>
                        {studentNameDisplayValue(
                          s.student_name,
                          studentNameFormat,
                          s.student_name_is_person,
                        )}
                      </InlineRouterLink>
                    </th>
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
                    <td className="px-3 py-2 text-right">
                      {s.total !== null ? formatPoints(s.total) : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </ScrollRegion>
              <div className="mt-3">
                <MatrixPagination
                  page={currentStudentPage}
                  count={filteredStudents.length}
                  itemLabel="students"
                  onPageChange={setStudentPage}
                />
              </div>
            </>
          )}
        </section>
      </section>

      <section
        aria-labelledby="release-export-readiness-heading"
        className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
      >
        <div>
          <h2 id="release-export-readiness-heading" className="text-lg font-semibold text-slate-900">
            {courseLmsLinked ? "Release and export readiness" : "Release readiness"}
          </h2>
          <p className="text-sm text-slate-600">
            {courseLmsLinked
              ? "Current scope from the review and export-preview data. Confirm it against the evidence above before taking an action."
              : "Current scope from the review data. Confirm it against the evidence above before releasing grades or downloading CSV files."}
          </p>
        </div>
        <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
            <dt className="text-xs font-semibold uppercase tracking-wide text-slate-600">Fully graded</dt>
            <dd className="mt-1 text-sm text-slate-900">
              {data.complete_count} of {counts.eligible} eligible submission{counts.eligible === 1 ? "" : "s"}
            </dd>
          </div>
          <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
            <dt className="text-xs font-semibold uppercase tracking-wide text-slate-600">Incomplete</dt>
            <dd className="mt-1 text-sm text-slate-900">
              {counts.incomplete} active submission{counts.incomplete === 1 ? "" : "s"}
            </dd>
          </div>
          <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
            <dt className="text-xs font-semibold uppercase tracking-wide text-slate-600">Missing / excluded</dt>
            <dd className="mt-1 text-sm text-slate-900">
              {counts.missing} missing · {counts.excluded} excluded
            </dd>
          </div>
          <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
            <dt className="text-xs font-semibold uppercase tracking-wide text-slate-600">Import / replacement</dt>
            <dd className="mt-1 text-sm text-slate-900">
              {counts.import_failed} import failed · {counts.pending_replacement} pending attempt{counts.pending_replacement === 1 ? "" : "s"}
            </dd>
          </div>
          <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
            <dt className="text-xs font-semibold uppercase tracking-wide text-slate-600">Approval</dt>
            <dd className="mt-1 text-sm text-slate-900">{approvalReadiness}</dd>
          </div>
          {courseLmsLinked ? (
            <>
              <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
                <dt className="text-xs font-semibold uppercase tracking-wide text-slate-600">Export destination</dt>
                <dd className="mt-1 break-words text-sm text-slate-900">
                  {preview?.destination
                    ? `${preview.destination.name} (${preview.destination.provider}: ${preview.destination.external_assignment_id})`
                    : "Not linked to an LMS gradebook item"}
                </dd>
              </div>
              <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
                <dt className="text-xs font-semibold uppercase tracking-wide text-slate-600">Revision currency</dt>
                <dd className="mt-1 text-sm text-slate-900">{revisionReadiness}</dd>
              </div>
              <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
                <dt className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                  Approved-total count
                </dt>
                <dd className="mt-1 text-sm text-slate-900">
                  {preview ? exportApprovedTotalLabel : "Unavailable until the preview loads"}
                </dd>
              </div>
            </>
          ) : null}
        </dl>
      </section>

      {release !== null && release.supported !== false && (
        <section
          aria-labelledby="learner-release-heading"
          className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
        >
          <h2 id="learner-release-heading" className="text-sm font-semibold text-slate-800">
            Learner grade release
          </h2>
          {release.released ? (
            <p className="text-sm text-slate-700">
              <StatusText as="span" className="rounded-full border border-emerald-300 bg-emerald-50 px-3 py-1 text-xs text-emerald-800">
                Grades released to learners
              </StatusText>{" "}
              {release.released_at
                ? `on ${formatDateTimeInTimeZone(release.released_at, timeZone)}`
                : ""}
              {release.released_by_email
                ? ` by ${release.released_by_email}`
                : ""}
              . Grades cannot be un-released.
            </p>
          ) : (
            <>
              <div className="space-y-2 text-sm text-slate-700">
                <p>
                  {`Release is one permanent course-wide state change for this assessment; learner access then follows the visibility rules below.${courseLmsLinked ? " It does not send anything to the LMS." : ""}`}
                </p>
                <p>{releaseVisibilityBehavior}</p>
                <p>
                  Incomplete visible work can expose partial grading, while ungraded
                  questions remain ungraded rather than zero. Missing, excluded, or
                  unsubmitted work never becomes graded or zero-filled.
                </p>
              </div>
              {canReleaseGrades && (
                <ConfirmAction
                  actionLabel="Release grades to learners"
                  confirmLabel="Yes, release grades"
                  busyLabel="Releasing…"
                  description={
                    <div className="space-y-2">
                      <p>
                        {`Release grades now? This is a permanent course-wide release state change for the assessment.${courseLmsLinked ? " It does not write anything to the LMS." : ""}`}
                      </p>
                      <ul className="list-disc space-y-1 pl-5">
                        <li>
                          {fullyGradedLabel} in active eligible review rows; complete
                          scores become visible when active acknowledged work is present.
                        </li>
                        <li>
                          {incompleteLabel} in active eligible review rows; partial
                          grading can become visible when active acknowledged work is
                          present, and ungraded questions remain ungraded — not zero.
                        </li>
                        <li>
                          {missingLabel} and {excludedLabel}; this work is not made
                          graded or zero-filled.
                        </li>
                      </ul>
                      <p>{releaseVisibilityBehavior}</p>
                    </div>
                  }
                  busy={releaseBusy}
                  error={releaseError}
                  onConfirm={() => void onReleaseGrades()}
                />
              )}
            </>
          )}
        </section>
      )}

      {approval && (
        <section
          aria-labelledby="review-approval-heading"
          className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
        >
          <div className="flex flex-wrap items-center gap-3">
            <h2 id="review-approval-heading" className="text-sm font-semibold text-slate-800">
              Review approval
            </h2>
            {approval.blockers.length > 0 ? (
              <StatusText as="span" className="rounded-full border border-red-300 bg-red-50 px-3 py-1 text-xs text-red-800">
                {approval.blockers.length} unresolved exam match issue
                {approval.blockers.length === 1 ? "" : "s"} block approval
              </StatusText>
            ) : approval.approval_current ? (
              <StatusText as="span" className="rounded-full border border-emerald-300 bg-emerald-50 px-3 py-1 text-xs text-emerald-800">
                Approved at revision {approval.grading_revision}
              </StatusText>
            ) : approval.approval ? (
              <StatusText as="span" className="rounded-full border border-amber-300 bg-amber-50 px-3 py-1 text-xs text-amber-800">
                Approval stale — review state changed
              </StatusText>
            ) : (
              <StatusText as="span" className="rounded-full border border-slate-300 bg-slate-100 px-3 py-1 text-xs text-slate-600">
                Not yet approved
              </StatusText>
            )}
            {isInstructor && approval.blockers.length === 0 && !approval.approval_current && (
              <Button variant="primary" size="sm"
                onClick={() => void onApprove()}
                disabled={approveBusy}
              >
                {approveBusy ? "Approving…" : "Approve current review"}
              </Button>
            )}
          </div>
          {approval.blockers.length > 0 && (
            <ul className="list-disc space-y-2 pl-5 text-sm text-red-800">
              {approval.blockers.map((b) => {
                const presentation = blockerPresentation(b, courseId!, aid);
                return (
                  <li key={`${b.code}-${b.packet_id ?? b.batch_id}`}>
                    <div>
                      <InlineRouterLink to={presentation.to}>
                        {presentation.linkLabel}
                      </InlineRouterLink>{" "}
                      — {presentation.summary}.
                      <p className="mt-0.5 text-xs text-slate-700">
                        Next step: {presentation.nextStep}
                      </p>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
          {approval.blockers.length > 0 && (
            <p className="text-xs text-slate-600">
              Batch numbers are system record identifiers (database IDs), not
              upload-order positions.
            </p>
          )}
          {approveError && (
            <InlineError>{approveError}</InlineError>
          )}
          {approval.approval && !approval.approval_current && (
            <p className="text-xs text-slate-600">
              Approved by {approval.approval.approved_by_email} at revision{" "}
              {approval.approval.grading_revision}; the review state has since
              changed{courseLmsLinked ? ", so export eligibility must be re-established" : ""}.
            </p>
          )}

          {courseLmsLinked && preview && (
            <div className="border-t border-slate-100 pt-3">
              <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-600">
                Export preview
              </h3>
              <div className="space-y-1 text-sm text-slate-700">
                <p>
                  Destination:{" "}
                  {preview.destination ? (
                    <>
                      <strong>{preview.destination.name}</strong> (
                      {preview.destination.provider}:{" "}
                      {preview.destination.external_assignment_id})
                    </>
                  ) : (
                    "coursework not linked to an LMS gradebook item"
                  )}
                </p>
                <p>
                  Export scope now: {exportCountTerm} is {exportApprovedTotalLabel} at revision{" "}
                  {preview.grading_revision}.
                </p>
                <p>
                  Writes are limited to the approved fully graded rows shown in the score snapshot. Counted omissions include{" "}
                  {exportIncompleteLabel}, {exportMissingLabel}, and {exportExcludedLabel};
                  this is not an exhaustive omission breakdown. Other omissions can include
                  learners without submissions, work without an active version, excused work,
                  and otherwise ineligible work. Nothing omitted is zero-filled.
                </p>
              </div>
              {preview.students.length > 0 && (
                <details className="mt-2">
                  <summary className="cursor-pointer py-1 text-sm text-sky-700 underline underline-offset-2 hover:text-sky-900 focus-visible:outline-2 focus-visible:outline-sky-600">
                    Score snapshot ({preview.students.length})
                  </summary>
                  <ScrollableList label="Score snapshot" className="mt-1 max-h-48 overflow-y-auto text-sm">
                    {preview.students.map((s) => (
                      <li
                        key={s.submission_id}
                        className="flex justify-between border-b border-slate-100 py-1"
                      >
                        <span>{s.student_name}</span>
                        <span className="font-medium">{formatPoints(s.total)}</span>
                      </li>
                    ))}
                  </ScrollableList>
                </details>
              )}
            </div>
          )}

          {/* Controlled grade export (P09-04/ADR 0136): explicit
              policy-authorized action bound to the current approval; per-student
              outcomes are persisted and polled while running. */}
          {courseLmsLinked ? (
          <div className="border-t border-slate-100 pt-3">
            <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-600">
              LMS export
            </h3>
            <p className="text-sm text-slate-700">
              Sends approved grade totals only — no comments — to{" "}
              {preview?.destination ? (
                <strong>{preview.destination.name}</strong>
              ) : (
                "the LMS"
              )}
              . Requires a current approval. Writes are limited to approved fully graded rows.
              Incomplete, missing, excluded, excused, or otherwise ineligible work is
              omitted; learners without submissions or active versions are also omitted.
              Nothing omitted is zero-filled.
            </p>
            {canExportGrades && (
              <div className="mt-2">
                <ConfirmAction
                  actionLabel="Export grades to LMS"
                  confirmLabel="Yes, export grades"
                  busyLabel="Starting export…"
                  description={
                    <div className="space-y-2">
                      <p>
                        Export {exportApprovedTotalLabel} — the current {exportCountTerm} — to{" "}
                        {preview?.destination ? <strong>{preview.destination.name}</strong> : "the linked coursework"}?
                        This uses the totals approved for review revision{" "}
                        {preview?.grading_revision ?? approval.grading_revision}.
                      </p>
                      <p>
                        Writes are limited to those approved fully graded rows. Counted omissions
                        include {exportIncompleteLabel}, {exportMissingLabel}, and{" "}
                        {exportExcludedLabel}; other omissions can include learners without
                        submissions, work without an active version, excused work, and
                        otherwise ineligible work. Nothing omitted is zero-filled.
                      </p>
                    </div>
                  }
                  disabled={!canStartExport}
                  disabledReason={exportDisabledReason}
                  busy={exportBusy}
                  onConfirm={() => void onExport()}
                />
              </div>
            )}
            {canExportGrades &&
              approval.approval_current &&
              approval.blockers.length === 0 &&
              preview?.destination &&
              (preview.needs_reexport ?? 0) > 0 && (
                <div className="mt-2 rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900">
                  <p>
                    {preview.needs_reexport} exported grade
                    {preview.needs_reexport === 1 ? "" : "s"} changed since the
                    last export — typically after a regrade resolution.
                  </p>
                  <div className="mt-2">
                    <ConfirmAction
                      actionLabel={`Re-export ${preview.needs_reexport} changed grade${preview.needs_reexport === 1 ? "" : "s"}`}
                      confirmLabel="Yes, re-export grades"
                      busyLabel="Starting re-export…"
                      tone="warning"
                      description={
                        <p>
                          Re-export only the grades that changed after a
                          previous accepted export? This writes the corrected
                          totals to the linked coursework.
                        </p>
                      }
                      disabled={hasActiveExport}
                      disabledReason={hasActiveExport ? "Wait for the active export batch to finish before re-exporting." : undefined}
                      busy={reexportBusy}
                      onConfirm={() => void onReexport()}
                    />
                  </div>
                </div>
              )}
            {exportError && (
              <InlineError className="mt-2">{exportError}</InlineError>
            )}
            {exportsError && (
              <InlineError panel className="mt-3 flex flex-wrap items-center gap-2">
                <span>{exportsError}</span>
                <Button variant="secondary" size="xs" className="border-red-400 text-red-800 hover:bg-red-100"
                  onClick={() => void refreshExports()}
                >
                  Retry
                </Button>
              </InlineError>
            )}
            {exports.length > 0 && (
              <ul className="mt-3 space-y-2">
                {exports.map((b) => {
                  const detail = exportDetails[b.id];
                  const expanded = expandedExport === b.id;
                  const visibleExportItems = detail
                    ? filterExportItems(detail.items, onlyActionExportItems)
                    : [];
                  const exportActionCount = detail
                    ? detail.items.filter(exportItemNeedsAction).length
                    : 0;
                  return (
                    <li
                      key={b.id}
                      className="rounded border border-slate-200 bg-slate-50 px-3 py-2 text-sm"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <StatusText
                          as="span"
                          tone={b.status === "failed" || b.status === "cancelled" ? "assertive" : "polite"}
                        >
                          <ExportBatchStatusBadge status={b.status} />
                        </StatusText>
                        {b.reexport ? (
                          <StatusBadge state="reexport" tone="warning">
                            Re-export
                          </StatusBadge>
                        ) : null}
                        <span className="text-slate-600">
                          {outcomeSummary(b.outcome_counts)}
                        </span>
                        <span className="text-xs text-slate-600">
                          {formatLocalDateTime(b.created_at)}
                          {b.requested_by_email
                            ? ` · ${b.requested_by_email}`
                            : ""}
                        </span>
                        {canExportGrades &&
                          Number(b.outcome_counts?.uncertain ?? 0) > 0 && (
                            <Button variant="text" size="xs"
                              type="button"
                              onClick={() => void onReconcileExport(b.id)}
                              disabled={exportActionBusy === b.id}
                            >
                              {exportActionBusy === b.id
                                ? "Reconciling…"
                                : "Reconcile uncertain"}
                            </Button>
                          )}
                        {canExportGrades &&
                          Number(b.outcome_counts?.failed ?? 0) > 0 &&
                          b.status !== "pending" &&
                          b.status !== "running" && (
                            <Button variant="text" size="xs"
                              type="button"
                              onClick={() => void onRetryExport(b.id)}
                              disabled={exportActionBusy === b.id}
                            >
                              {exportActionBusy === b.id
                                ? "Retrying…"
                                : "Retry failed"}
                            </Button>
                          )}
                        <Button variant="text" size="xs"
                          type="button"
                          onClick={() => toggleExportDetail(b.id)}
                          aria-expanded={expanded}
              className="ml-auto">
                          {expanded ? "Hide outcomes" : "Show outcomes"}
                        </Button>
                      </div>
                      {expanded && (
                        <div className="mt-2">
                          {exportDetailErrors[b.id] ? (
                            <InlineError size="xs" className="flex flex-wrap items-center gap-2">
                              <span>{exportDetailErrors[b.id]}</span>
                              <Button variant="secondary" size="xs" className="border-red-300 text-red-700 hover:bg-red-50"
                                onClick={() => {
                                  setExportDetailErrors((prev) => {
                                    const next = { ...prev };
                                    delete next[b.id];
                                    return next;
                                  });
                                  refreshExportDetail(b.id);
                                }}
                              >
                                Retry
                              </Button>
                            </InlineError>
                          ) : !detail ? (
                            <p>
                              <InlineLoading size="xs" label="Loading outcomes…" />
                            </p>
                          ) : detail.items.length === 0 ? (
                            <p className="text-xs text-slate-600">
                              No students were eligible for this export.
                            </p>
                          ) : (
                            <>
                              <div className="mb-2 flex flex-wrap items-center gap-3">
                                    <label className="flex items-center gap-2 text-xs font-medium text-slate-700">
                                      <input
                                        type="checkbox"
                                        checked={onlyActionExportItems}
                                        onChange={(e) => setOnlyActionExportItems(e.target.checked)}
                                      />
                                      Show only items needing action
                                    </label>
                                    <p role="status" className="text-xs text-slate-600">
                                      Showing {visibleExportItems.length} of {detail.items.length} items; {exportActionCount} need action.
                                    </p>
                                  </div>
                                  {visibleExportItems.length === 0 ? (
                                    <p className="rounded border border-slate-200 bg-white px-3 py-2 text-xs text-slate-600">
                                      No failed, uncertain, or changed items in this export.
                                    </p>
                                  ) : (
                            <table className="w-full text-left text-sm tabular-nums">
                              <thead className="border-b border-slate-200 bg-slate-50">
                                <tr>
                                  <th scope="col" className="px-3 py-2 text-left font-semibold">Student</th>
                                  <th scope="col" className="px-3 py-2 font-semibold text-right">
                                    Total
                                  </th>
                                  <th scope="col" className="px-3 py-2 text-left font-semibold">Outcome</th>
                                  <th scope="col" className="px-3 py-2 text-left font-semibold">Detail</th>
                                </tr>
                              </thead>
                              <tbody>
                                {visibleExportItems.map((item) => (
                                  <tr
                                    key={item.id}
                                    className="border-t border-slate-200"
                                  >
                                    <th scope="row" className="px-3 py-2 text-left font-normal">
                                      <InlineRouterLink
                                        to={item.version_id
                                          ? sharedGradingPath(courseId ?? "", aid, routeKind, `grading/${item.version_id}`)
                                          : `${sharedGradingPath(courseId ?? "", aid, routeKind, "grading-matrix")}?search=${encodeURIComponent(item.student_name)}`}
                                      >
                                        {item.student_name}
                                      </InlineRouterLink>
                                    </th>
                                    <td className="px-3 py-2 text-right">
                                      {formatPoints(item.intended_total)}
                                    </td>
                                    <td className="px-3 py-2">
                                      {ITEM_STATUS_LABEL[item.status] ??
                                        item.status}
                                      {item.needs_reexport ? (
                                        <span className="ml-1 rounded border border-amber-300 bg-amber-50 px-1 py-0.5 text-[10px] text-amber-800">
                                          changed
                                        </span>
                                      ) : null}
                                    </td>
                                    <td className="px-3 py-2 text-slate-600">
                                      {item.error ?? ""}
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                                  )}
                            </>
                          )}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
          ) : null}

        </section>
      )}

      {/* Learner regrade requests (P19, ADR 0071): course members work
          the dispute queue here — resolution re-saves through the same
          grading path as the workspace. */}
      <section
        aria-labelledby="regrade-requests-heading"
        className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
      >
        <div className="flex flex-wrap items-center gap-2">
          <h2
            id="regrade-requests-heading"
            className="text-sm font-semibold text-slate-800"
          >
            Regrade requests
          </h2>
        </div>
        {courseId && aid ? (
          release?.pdf_id != null ? (
            <PdfRegradeRequestsPanel
              courseId={courseId}
              pdfId={release.pdf_id}
              assignmentId={aid}
              timeZone={timeZone}
            />
          ) : (
            <ExamRegradeRequestsPanel courseId={courseId} assignmentId={aid} timeZone={timeZone} />
          )
        ) : null}
      </section>

    </div>
  );
}
