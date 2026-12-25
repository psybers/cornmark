/**
 * Learner exam grade view (ADR 0070).
 *
 * Read-only counterpart of the grading workspace: once staff release an
 * exam's grades, the learner sees their own submission PDF beside a
 * per-question breakdown — score, applied rubric entries, adjustment,
 * and instructor comment. The endpoint 404s until release and for
 * unmatched work, so this page is only reachable from released
 * coursework cards.
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from "react";
import { useParams, useSearchParams } from "react-router";

import {
  getLearnerExamFilePageText,
  ApiError,
  createLearnerExamRegradeRequest,
  getLearnerExam,
  learnerExamFileUrl,
  type InkVariant,
  type LearnerExamDetail,
  type LearnerExamQuestion,
  type LearnerExamRegradeRequestSummary,
} from "../api/client";
import {
  RegradeDisputeForm,
  RegradeRequestStatus,
  regradeStatusExplanation,
  useRegradeDisputeFocus,
} from "../components/RegradeRequestStatus";
import { InkToggle } from "../components/InkToggle";
import { InstructorComment, ScoreLine } from "../components/feedback";
import {
  MAX_ZOOM as PDF_MAX_ZOOM,
  MIN_ZOOM as PDF_MIN_ZOOM,
  PdfPane,
  rotateRegionRect,
} from "../components/PdfPane";
import {
  PageTextTranscript,
  usePageTextDocument,
} from "../components/PageTextTranscript";
import { QuestionRegionDescription } from "../components/QuestionRegionDescription";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { formatPoints, formatScoreOutOf } from "../lib/points";
import { useObserverContext } from "../lib/observer";
import { ScrollRegion } from "../components/ScrollRegion";
import { RegradeStatusBadge } from "../components/StatusBadge";

function errorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiError) return e.message;
  return fallback;
}

const FRAME_MARGIN = 0.85;

function QuestionResult({
  question,
  courseId,
  assignmentId,
  applicable,
  requestsEnabled,
  onRequestFiled,
  timeZone,
  headingRef,
}: {
  question: LearnerExamQuestion;
  courseId: string;
  assignmentId: number;
  applicable: boolean;
  requestsEnabled: boolean;
  onRequestFiled: (questionId: number, summary: LearnerExamRegradeRequestSummary) => void;
  timeZone: string | null;
  headingRef: RefObject<HTMLHeadingElement | null>;
}) {
  const observer = useObserverContext();
  const result = question.result;
  const summaries = question.regrade_requests ?? [];
  // A dispute needs a persisted grade to contest and an open request
  // window; the status component offers re-dispute whenever the latest
  // request is resolved (ADR 0071).
  const canDispute = !observer && applicable && result !== null && requestsEnabled;
  const [disputing, setDisputing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [disputeError, setDisputeError] = useState<unknown>(null);
  const { refs: disputeFocusRefs, onClosed: disputeClosed } =
    useRegradeDisputeFocus(disputing);

  async function submitDispute(reason: string) {
    setBusy(true);
    setDisputeError(null);
    try {
      const created = await createLearnerExamRegradeRequest(courseId, assignmentId, {
        question_id: question.id,
        reason,
      });
      disputeClosed();
      onRequestFiled(question.id, {
        id: created.id,
        reason: created.reason,
        status: created.status,
        resolution_note: created.resolution_note,
        created_at: created.created_at,
        resolved_at: created.resolved_at,
        // A freshly filed request is pending — no resolution scores yet.
        score_before: null,
        score_after: null,
      });
      setDisputing(false);
    } catch (e) {
      setDisputeError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3">
      <div className="flex items-baseline justify-between gap-2">
        <h2
          ref={headingRef}
          tabIndex={-1}
          className="text-sm font-semibold text-slate-900 focus-visible:outline-2 focus-visible:outline-sky-600"
        >
          {question.title}
        </h2>
        <span className="text-sm text-slate-600">
          {result ? (
<ScoreLine score={result.score} maxPoints={question.points} />
          ) : question.points !== null ? (
            <>{formatPoints(question.points)}</>
          ) : null}
        </span>
      </div>
      {result === null ? (
        <p className="text-sm text-slate-600">Not graded.</p>
      ) : (
        <>
          {result.adjustment !== "0.00" && result.adjustment !== "0" ? (
            <p className="text-sm text-slate-600">
              Adjustment: {formatPoints(result.adjustment)}
            </p>
          ) : null}
          {result.items.length > 0 ? (
            <ul className="space-y-2">
              {result.items.map((item) => (
                <li
                  key={item.id}
                  className="rounded border border-slate-200 bg-slate-50 px-3 py-2"
                >
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="text-sm font-medium text-slate-800">
                      {item.title}
                    </span>
                    <span className="text-xs text-slate-600">
                      {item.points !== null ? `${formatPoints(item.points)}` : ""}
                      {item.group ? ` · ${item.group}` : ""}
                    </span>
                  </div>
                  {item.description ? (
                    <p className="mt-1 text-xs text-slate-600">{item.description}</p>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : null}
          {result.comment ? (
            <InstructorComment comment={result.comment} />
          ) : null}
        </>
      )}
      {disputing ? (
        <RegradeDisputeForm
          itemLabel={question.title}
          busy={busy}
          error={disputeError}
          onSubmit={(reason) => void submitDispute(reason)}
          onCancel={() => {
            disputeClosed();
            setDisputing(false);
            setDisputeError(null);
          }}
        />
      ) : (
        <RegradeRequestStatus
          summaries={summaries}
          canDispute={canDispute}
          onDispute={() => setDisputing(true)}
          timeZone={timeZone}
          focusRefs={disputeFocusRefs}
          currentScore={
            result ? formatScoreOutOf(result.score, question.points) : null
          }
        />
      )}
    </div>
  );
}

export function LearnerExamPage() {
  const { courseId, assignmentId } = useParams<{
    courseId: string;
    assignmentId: string;
  }>();
  const aid = Number(assignmentId);
  const aidValid = Number.isInteger(aid) && aid > 0;
  const [searchParams, setSearchParams] = useSearchParams();

  const [exam, setExam] = useState<LearnerExamDetail | null>(null);
  usePageTitle(exam ? `${exam.name} — Exam grades` : "Exam grades");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  // Viewer state (local only — learners have no saved-view persistence).
  const [fileId, setFileId] = useState<number | null>(null);
  const [page, setPage] = useState(1);
  const [zoom, setZoom] = useState(1);
  const [rotation, setRotation] = useState(0);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [numPages, setNumPages] = useState<number | null>(null);
  const [ink, setInk] = useState<InkVariant>("");
  const [restoreAnchor, setRestoreAnchor] = useState<{
    x: number;
    y: number;
  } | null>(null);
  const pageSizeRef = useRef<{ w: number; h: number; page: number } | null>(null);
  const pdfViewportRef = useRef<HTMLDivElement>(null);
  // One-shot region frame requested on question selection: applied by
  // onPageSize once the target page has rendered.
  const pendingFrameRef = useRef<{
    page: number;
    rect: [number, number, number, number];
  } | null>(null);

  useEffect(() => {
    if (!courseId || !aidValid) {
      void Promise.resolve().then(() => {
        setError("This exam link is invalid.");
        setLoading(false);
      });
      return;
    }
    let cancelled = false;
    void Promise.resolve().then(() => {
      if (cancelled) return;
      setLoading(true);
      setError(null);
      getLearnerExam(courseId, aid)
        .then((doc) => {
          if (cancelled) return;
          setExam(doc);
          const first =
            doc.files.find((f) => f.status === "imported") ?? null;
          setFileId(first?.id ?? null);
        })
        .catch((e) => {
          if (!cancelled)
            setError(errorMessage(e, "Failed to load the exam."));
        })
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
    });
    return () => {
      cancelled = true;
    };
  }, [courseId, aid, aidValid, reloadKey]);

  // Question selection derives from the URL (falling back to the first
  // applicable question) so the PDF framing and the panel stay in sync.
  const requestedQuestion = Number(searchParams.get("question"));
  const questions = useMemo(() => exam?.questions ?? [], [exam]);
  const applicableIds = exam?.applicable_question_ids ?? null;
  const isApplicable = useCallback(
    (id: number) => applicableIds === null || applicableIds.includes(id),
    [applicableIds],
  );
  const questionId =
    questions.find((q) => q.id === requestedQuestion && isApplicable(q.id))
      ?.id ??
    questions.find((q) => isApplicable(q.id))?.id ??
    questions[0]?.id ??
    null;
  const selectedQuestion = questions.find((q) => q.id === questionId) ?? null;
  const selectedQuestionHeadingRef = useRef<HTMLHeadingElement | null>(null);
  const focusQuestionAfterNavigationRef = useRef(false);

  useEffect(() => {
    if (!focusQuestionAfterNavigationRef.current || !selectedQuestion) return;
    const frame = window.requestAnimationFrame(() => {
      focusQuestionAfterNavigationRef.current = false;
      // No preventScroll: in the narrow/stacked layout the detail panel sits
      // below the full-height PDF pane, so the focus movement must scroll the
      // panel (and the heading inside its scroll region) into view or keyboard
      // users activating "View details for Question N" see nothing happen.
      selectedQuestionHeadingRef.current?.focus();
    });
    return () => window.cancelAnimationFrame(frame);
  }, [selectedQuestion]);

  // The detail panel's scroll region is a persistent element whose scrollTop
  // survives question switches; the remounted content is a *different*
  // question, so a stale mid-scroll position would hide the new question's
  // heading and score. Reset it on every switch — including switches that do
  // not move focus (question strip, select, previous/next).
  useEffect(() => {
    const heading = selectedQuestionHeadingRef.current;
    const scroller = heading?.closest("[data-scroll-region]");
    if (scroller instanceof HTMLElement) scroller.scrollTop = 0;
  }, [questionId]);

  const onRequestFiled = useCallback(
    (qid: number, summary: LearnerExamRegradeRequestSummary) => {
      setExam((prev) =>
        prev === null
          ? prev
          : {
              ...prev,
              questions: prev.questions.map((q) =>
                q.id === qid
                  ? { ...q, regrade_requests: [...(q.regrade_requests ?? []), summary] }
                  : q,
              ),
            },
      );
    },
    [],
  );

  const regionsForQuestion = useMemo(
    () =>
      questionId === null
        ? []
        : exam?.question_regions[String(questionId)] ?? [],
    [exam, questionId],
  );

  // Selecting a question with marked regions jumps the PDF to the first
  // region's page (regions are 0-based template pages). Deferred a
  // microtask so the state update doesn't run synchronously in the
  // effect body (react-hooks/set-state-in-effect).
  useEffect(() => {
    const region = regionsForQuestion[0];
    if (!region) return;
    void Promise.resolve().then(() => {
      const target = region.page + 1;
      pendingFrameRef.current = {
        page: target,
        rect: region.rect as [number, number, number, number],
      };
      setPage(target);
    });
  }, [questionId, regionsForQuestion]);

  const onQuestionChange = useCallback(
    (qid: number) => {
      setSearchParams({ question: String(qid) }, { replace: true });
    },
    [setSearchParams],
  );

  const onOverviewQuestionChange = useCallback(
    (qid: number) => {
      if (qid === questionId) {
        selectedQuestionHeadingRef.current?.focus();
        return;
      }
      focusQuestionAfterNavigationRef.current = true;
      onQuestionChange(qid);
    },
    [onQuestionChange, questionId],
  );

  const stepQuestion = useCallback(
    (delta: 1 | -1) => {
      if (questionId === null || questions.length === 0) return;
      let idx = questions.findIndex((q) => q.id === questionId);
      for (let step = 0; step < questions.length; step += 1) {
        idx = (idx + delta + questions.length) % questions.length;
        const next = questions[idx];
        if (next && next.id !== questionId && isApplicable(next.id)) {
          onQuestionChange(next.id);
          return;
        }
      }
    },
    [questionId, questions, isApplicable, onQuestionChange],
  );

  // Region outlines for the selected question on the displayed page.
  const regionRects = useMemo(() => {
    const rects = regionsForQuestion
      .filter((r) => r.page + 1 === page)
      .map((r) => r.rect as [number, number, number, number]);
    return rects.length > 0 ? rects : undefined;
  }, [regionsForQuestion, page]);

  const applyPendingFrame = useCallback(
    (w: number, h: number) => {
      const frame = pendingFrameRef.current;
      const vp = pdfViewportRef.current;
      if (!frame || !vp || frame.page !== page) return;
      pendingFrameRef.current = null;
      const [rx, ry, rw, rh] = rotateRegionRect(frame.rect, rotation);
      const baseW = w / zoom;
      const baseH = h / zoom;
      if (!(rw > 0) || !(rh > 0) || baseW <= 0 || baseH <= 0) return;
      const fit = Math.min(
        vp.clientWidth / (rw * baseW),
        vp.clientHeight / (rh * baseH),
      );
      const z = Math.min(
        PDF_MAX_ZOOM,
        Math.max(PDF_MIN_ZOOM, fit * FRAME_MARGIN),
      );
      setZoom(z);
      setPan({
        x: vp.clientWidth / 2 - (rx + rw / 2) * baseW * z,
        y: vp.clientHeight / 2 - (ry + rh / 2) * baseH * z,
      });
    },
    [page, zoom, rotation],
  );

  const onPageSize = useCallback(
    (w: number, h: number) => {
      pageSizeRef.current = { w, h, page };
      applyPendingFrame(w, h);
    },
    [page, applyPendingFrame],
  );

  const onAnchorConsumed = useCallback(() => setRestoreAnchor(null), []);

  const basePageSize = useCallback(() => {
    const size = pageSizeRef.current;
    if (!size || size.w <= 0 || size.h <= 0) return null;
    return { w: size.w / zoom, h: size.h / zoom };
  }, [zoom]);

  const fitZoomFor = useCallback((base: { w: number; h: number }) => {
    const vp = pdfViewportRef.current;
    if (!vp) return 1;
    const fit =
      Math.min(vp.clientWidth / base.w, vp.clientHeight / base.h) * 0.95;
    return Math.min(
      PDF_MAX_ZOOM,
      Math.max(PDF_MIN_ZOOM, Math.round(fit * 100) / 100),
    );
  }, []);

  // Full page: scale so the whole page fits inside the PDF viewport.
  const fitPage = useCallback(() => {
    const vp = pdfViewportRef.current;
    const base = basePageSize();
    if (!vp || !base) {
      setZoom(1);
      return;
    }
    const z = fitZoomFor(base);
    setZoom(z);
    setPan({
      x: vp.clientWidth / 2 - (base.w * z) / 2,
      y: vp.clientHeight / 2 - (base.h * z) / 2,
    });
  }, [basePageSize, fitZoomFor]);

  const goToPage = useCallback(
    (next: number) => {
      if (next === page || next < 1 || !numPages || next > numPages) return;
      // A pending question-region frame belongs to the question-selection
      // path only; manual page navigation must not consume it later.
      pendingFrameRef.current = null;
      setRestoreAnchor({ x: 0.5, y: 0.5 });
      setPage(next);
    },
    [page, numPages],
  );

  const rotate = useCallback(() => {
    setRotation((r) => ((r + 90) % 360) as 0 | 90 | 180 | 270);
  }, []);

  const handlePdfLoadError = useCallback(() => {
    if (ink !== "enhance") return;
    setInk("");
  }, [ink]);

  const importedFiles = useMemo(
    () => exam?.files.filter((f) => f.status === "imported") ?? [],
    [exam],
  );
  const currentFile =
    importedFiles.find((f) => f.id === fileId) ?? null;

  // Packet-backed versions expose an ink-enhanced PDF variant (same
  // page count/order, handwriting tinted dark red). LMS-imported
  // files have no packet and keep the plain URL.
  const pdfUrl = useMemo(() => {
    if (fileId === null || !courseId || aid === 0) return null;
    const packetId = exam?.packet_id ?? null;
    const enhance =
      ink === "enhance" &&
      packetId !== null &&
      currentFile?.page_count === exam?.packet_page_count;
    return learnerExamFileUrl(courseId, aid, fileId, enhance ? "enhance" : "");
  }, [exam, ink, fileId, currentFile, courseId, aid]);

  const pageTextFetcher = useCallback(() => {
    if (!courseId || fileId === null) return Promise.reject(new Error("no file"));
    return getLearnerExamFilePageText(courseId, aid, fileId);
  }, [courseId, aid, fileId]);
  const { doc: pageTextDoc, error: pageTextError } = usePageTextDocument(
    fileId !== null && currentFile ? pageTextFetcher : null,
    [fileId],
  );

  const hasQuestionRegion = regionsForQuestion.length > 0;

  if (loading) {
    return <LoadingState label="Loading exam…" />;
  }
  if (error || !exam) {
    return (
      <ErrorState
        detail={error ?? "Failed to load the exam."}
        onRetry={() => setReloadKey((k) => k + 1)}
      />
    );
  }

  // The viewport-height split only applies at lg: narrower viewports
  // flow vertically in normal document order. This is a minimum rather
  // than a fixed height so the opened transcript and the PDF workspace's
  // own minimum can extend the page instead of overlapping the footer or
  // squeezing the viewer away in wide-but-short viewports.
  return (
    <div className="flex min-h-0 flex-col gap-3 p-4 lg:min-h-[calc(100vh-4rem)]">
      <header className="flex flex-wrap items-center gap-3">
        <div>
          <h1 className="text-lg font-semibold text-slate-900">{exam.name}</h1>
          <p className="text-sm text-slate-600">
            {exam.total !== null ? (
              <>
                {exam.all_graded ? "Score" : "Partial score"}:{" "}
                <span className="font-semibold">{exam.total}</span> /{" "}
                {formatPoints(exam.points_possible)}
                {exam.all_graded ? "" : " (not all questions graded)"}
              </>
            ) : (
              `${formatPoints(exam.points_possible)}`
            )}
            {exam.released_at
              ? ` · Grades released ${formatDateTimeInTimeZone(exam.released_at, exam.time_zone)}`
              : ""}
            {exam.regrade_requests_enabled && exam.regrade_request_deadline
              ? ` · Regrade requests close ${formatDateTimeInTimeZone(exam.regrade_request_deadline, exam.time_zone)}`
              : ""}
            {exam.released_at && !exam.regrade_requests_enabled
              ? " · Regrade requests are closed"
              : ""}
          </p>
        </div>
      </header>

      {questions.length === 0 ? (
        <EmptyState
          title="No questions"
          description="This exam has no graded questions yet."
        />
      ) : exam.version === null ? (
        <EmptyState
          title="No submitted work"
          description="There is no submitted exam to show grades for."
        />
      ) : (
        <>
          {/* Per-question score strip. */}
          <div
            className="flex flex-wrap items-center gap-1.5"
            role="group"
            aria-label="Per-question results"
          >
            {questions.map((q) => {
              const applicable = isApplicable(q.id);
              if (!applicable) {
                return (
                  <span
                    key={q.id}
                    className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-xs font-medium text-slate-600"
                    title="Not on your exam version"
                  >
                    {q.title}: N/A
                    <span className="ml-1 font-normal">
                      (not on your exam version)
                    </span>
                  </span>
                );
              }
              const result = q.result;
              const cls =
                result !== null
                  ? "border-emerald-300 bg-emerald-50 text-emerald-800"
                  : "border-slate-200 bg-white text-slate-600";
              return (
                <button
                  key={q.id}
                  type="button"
                  onClick={() => onQuestionChange(q.id)}
                  aria-pressed={q.id === questionId}
                  className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${cls} ${
                    q.id === questionId ? "ring-2 ring-sky-500" : ""
                  } hover:opacity-80 focus-visible:outline-2 focus-visible:outline-sky-600`}
                >
                  {q.title}:{" "}
                  {result !== null ? result.score : "—"}
                </button>
              );
            })}
          </div>

          <section
            aria-labelledby="question-overview-heading"
            className="rounded-lg border border-slate-200 bg-white px-3 py-2"
          >
            <h2
              id="question-overview-heading"
              className="text-sm font-semibold text-slate-900"
            >
              All-question overview
            </h2>
            <ul className="mt-1 divide-y divide-slate-100">
              {questions.map((q) => {
                const applicable = isApplicable(q.id);
                const latestRequest = q.regrade_requests?.at(-1);
                const score = !applicable
                  ? "Not on this exam version"
                  : q.result
                    ? formatScoreOutOf(q.result.score, q.points)
                    : q.points !== null
                      ? `Not graded (max ${formatPoints(q.points)})`
                      : "Not graded";
                return (
                  <li key={q.id} className="py-2 text-xs text-slate-700">
                    <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                      <span className="font-medium">
                        {applicable ? (
                          <button
                            type="button"
                            aria-label={`View details for ${q.title}`}
                            aria-controls="question-detail-panel"
                            onClick={() => onOverviewQuestionChange(q.id)}
                            className="rounded text-left text-sky-800 underline decoration-sky-700 underline-offset-2 hover:text-sky-900 focus-visible:outline-2 focus-visible:outline-sky-600"
                          >
                            {q.title}
                          </button>
                        ) : (
                          q.title
                        )}
                      </span>
                      <span>
                        <span className="font-medium">Earned / max:</span>{" "}
                        {score}
                      </span>
                    </div>
                    <p className="mt-1">
                      <span className="font-medium">Feedback:</span>{" "}
                      {!applicable
                        ? "Not on your exam version."
                        : q.result?.comment
                          ? q.result.comment
                          : q.result && q.result.items.length > 0
                            ? "Rubric feedback is available in the detailed question panel."
                            : q.result
                              ? "No written comment."
                              : "Not available until this question is graded."}
                    </p>
                    {applicable && latestRequest ? (
                      <div className="mt-1">
                        <p>
                          <span className="font-medium">Latest regrade request:</span>{" "}
                          <RegradeStatusBadge status={latestRequest.status} />{" "}
                          {regradeStatusExplanation(latestRequest.status)}
                        </p>
                        <p className="mt-1">
                          <span className="font-medium">Your request:</span>{" "}
                          {latestRequest.reason}
                        </p>
                        {latestRequest.resolution_note ? (
                          <p className="mt-1">
                            <span className="font-medium">Note from staff:</span>{" "}
                            {latestRequest.resolution_note}
                          </p>
                        ) : null}
                      </div>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          </section>

          <div className="flex min-h-0 flex-1 flex-col gap-3 lg:min-h-[34rem] lg:flex-row">
            {/* Left pane: the learner's own exam PDF. */}
            <section
              aria-label="Exam PDF"
              className="flex min-h-[24rem] min-w-0 flex-1 flex-col overflow-hidden rounded-lg border border-slate-200 bg-white lg:min-h-0"
            >
              {importedFiles.length > 1 ? (
                <div className="flex flex-wrap items-center gap-2 border-b border-slate-200 px-3 py-2">
                  <label className="text-sm text-slate-600">
                    File{" "}
                    <select
                      aria-label="Exam file"
                      value={fileId ?? ""}
                      onChange={(e) => {
                        setFileId(Number(e.target.value));
                        setPage(1);
                        setPan({ x: 0, y: 0 });
                        setNumPages(null);
                        pendingFrameRef.current = null;
                      }}
                      className="rounded border border-slate-300 px-2 py-1 focus-visible:outline-2 focus-visible:outline-sky-600"
                    >
                      {exam.files.map((f) => (
                        <option
                          key={f.id}
                          value={f.id}
                          disabled={f.status !== "imported"}
                        >
                          {f.filename}
                          {f.page_count ? ` (${f.page_count}p)` : ""}
                          {f.status !== "imported" ? ` — ${f.status}` : ""}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
              ) : null}
              <div className="min-h-0 flex-1">
                {fileId !== null && currentFile && pdfUrl ? (
                  <>
                    <QuestionRegionDescription
                      questionTitle={selectedQuestion?.title ?? "Selected question"}
                      regions={regionsForQuestion}
                      rotation={rotation}
                    />
                    <PdfPane
                    url={pdfUrl}
                    page={page}
                    onPageChange={goToPage}
                    zoom={zoom}
                    onZoomChange={setZoom}
                    rotation={rotation}
                    onRotate={rotate}
                    onPageSize={onPageSize}
                    pan={pan}
                    onPanChange={setPan}
                    restoreAnchor={restoreAnchor}
                    onAnchorConsumed={onAnchorConsumed}
                    numPages={numPages}
                    onNumPages={setNumPages}
                    onLoadError={handlePdfLoadError}
                    regionRects={regionRects}
                    innerViewportRef={pdfViewportRef}
                    toolbarActions={
                      <Button variant="secondary" size="sm" className="px-2"
                        onClick={() => {
                          const region = regionsForQuestion[0];
                          if (!region) return;
                          const target = region.page + 1;
                          pendingFrameRef.current = {
                            page: target,
                            rect: region.rect as [
                              number,
                              number,
                              number,
                              number,
                            ],
                          };
                          if (page === target) {
                            const size = pageSizeRef.current;
                            if (size && size.page === target) {
                              applyPendingFrame(size.w, size.h);
                            }
                          } else {
                            setPage(target);
                          }
                        }}
                        disabled={!hasQuestionRegion}
                      >
                        Zoom question
                      </Button>
                    }
                    toolbarEnd={
                      <>
                        {exam.packet_id != null &&
                        currentFile?.page_count === exam.packet_page_count ? (
                          <InkToggle value={ink} onChange={setInk} />
                        ) : null}
                        <Button variant="secondary" size="sm" onClick={fitPage}>
                          Full page
                        </Button>
                      </>
                    }
                  />
                  </>
                ) : (
                  <p className="p-4 text-sm text-slate-600">
                    No exam PDF is available for this submission.
                  </p>
                )}
              </div>
              {fileId !== null && currentFile ? (
                <ScrollRegion
                  label="Text transcript of the PDF"
                  className="max-h-56 overflow-y-auto border-t border-slate-200 px-3 py-2"
                >
                  <PageTextTranscript doc={pageTextDoc} error={pageTextError} />
                </ScrollRegion>
              ) : null}
            </section>

            {/* Right pane: per-question grade detail. */}
            <aside
              id="question-detail-panel"
              aria-label="Question results"
              tabIndex={-1}
              className="flex min-h-[16rem] w-full flex-col overflow-hidden rounded-lg border border-slate-200 bg-white lg:w-96 lg:min-h-0"
            >
              <div className="border-b border-slate-200 px-3 py-2">
                <div className="flex items-center justify-between">
                  <label
                    className="text-sm font-medium text-slate-700"
                    htmlFor="question-select"
                  >
                    Question
                  </label>
                  <span className="flex gap-1">
                    <Button
                      variant="secondary"
                      size="xs"
                      type="button"
                      onClick={() => stepQuestion(-1)}
                      disabled={questions.length < 2}
                      aria-label="Previous question"
                    >
                      ‹
                    </Button>
                    <Button
                      variant="secondary"
                      size="xs"
                      type="button"
                      onClick={() => stepQuestion(1)}
                      disabled={questions.length < 2}
                      aria-label="Next question"
                    >
                      ›
                    </Button>
                  </span>
                </div>
                <select
                  id="question-select"
                  value={questionId ?? ""}
                  onChange={(e) => onQuestionChange(Number(e.target.value))}
                  className="mt-1 w-full rounded border border-slate-300 px-2 py-1 focus-visible:outline-2 focus-visible:outline-sky-600"
                >
                  {questions.map((q) => (
                    <option key={q.id} value={q.id}>
                      {q.title}
                    </option>
                  ))}
                </select>
              </div>
              <ScrollRegion label="Question panel" className="min-h-0 flex-1 overflow-y-auto p-3">
                {selectedQuestion ? (
                  <QuestionResult
                    key={selectedQuestion.id}
                    question={selectedQuestion}
                    courseId={courseId ?? ""}
                    assignmentId={aid}
                    applicable={isApplicable(selectedQuestion.id)}
                    requestsEnabled={exam.regrade_requests_enabled}
                    onRequestFiled={onRequestFiled}
                    timeZone={exam.time_zone}
                    headingRef={selectedQuestionHeadingRef}
                  />
                ) : (
                  <p className="text-sm text-slate-600">
                    No questions are defined for this exam yet.
                  </p>
                )}
              </ScrollRegion>
            </aside>
          </div>
        </>
      )}
    </div>
  );
}

export default LearnerExamPage;
