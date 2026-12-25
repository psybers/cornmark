/**
 * Learner-facing released grades for one PDF assignment (ADR 0115).
 *
 * Rendered inside ``LearnerPdfAssignmentPage`` once the assignment's
 * ``grade_released`` flag is set: per-leaf-question scores, applied
 * rubric entries, point adjustments, instructor comments, and the
 * regrade-request history/dispute form — the same learner surface as
 * the exam grade view (ADR 0070/0071), minus the PDF-pane split.
 */

import { useCallback, useEffect, useState } from "react";

import {
  ApiError,
  createLearnerPdfRegradeRequest,
  getLearnerPdfGrades,
  learnerPdfAnswerCropUrl,
  type LearnerPdfGradeQuestion,
  type LearnerPdfGrades,
  type LearnerPdfRegradeRequestSummary,
} from "../api/client";
import {
  RegradeDisputeForm,
  RegradeRequestStatus,
  useRegradeDisputeFocus,
} from "./RegradeRequestStatus";
import { EmptyState, ErrorState, LoadingState } from "./states";
import { InstructorComment, ScoreLine } from "./feedback";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { formatPoints, formatScoreOutOf } from "../lib/points";
import { useObserverContext } from "../lib/observer";

function errorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiError) return e.message;
  return fallback;
}

function PdfGradeQuestionResult({
  question,
  courseId,
  pdfId,
  requestsEnabled,
  onRequestFiled,
  timeZone,
}: {
  question: LearnerPdfGradeQuestion;
  courseId: string;
  pdfId: number;
  requestsEnabled: boolean;
  onRequestFiled: (
    questionId: number,
    summary: LearnerPdfRegradeRequestSummary,
  ) => void;
  timeZone: string | null;
}) {
  const observer = useObserverContext();
  const result = question.result;
  const summaries = question.regrade_requests ?? [];
  // A dispute needs a persisted grade to contest and an open request
  // window; the status component offers re-dispute whenever the latest
  // request is resolved.
  const canDispute = !observer && result !== null && requestsEnabled;
  const [disputing, setDisputing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [disputeError, setDisputeError] = useState<unknown>(null);
  const [cropFailed, setCropFailed] = useState(false);
  const { refs: disputeFocusRefs, onClosed: disputeClosed } =
    useRegradeDisputeFocus(disputing);

  async function submitDispute(reason: string) {
    setBusy(true);
    setDisputeError(null);
    try {
      const created = await createLearnerPdfRegradeRequest(courseId, pdfId, {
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
        <h3 className="text-sm font-semibold text-slate-900">{question.title}</h3>
        <span className="text-sm text-slate-600">
          {result ? (
<ScoreLine score={result.score} maxPoints={question.points} />
          ) : question.points !== null ? (
            <>{formatPoints(question.points)}</>
          ) : null}
        </span>
      </div>
      {question.answer_crop_available ? (
        <div className="rounded border border-slate-200 bg-white px-3 py-2">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-600">
            Your answer
          </p>
          {cropFailed ? (
            <p className="mt-2 text-sm text-slate-600">
              The answer image is unavailable.
            </p>
          ) : (
            <img
              src={learnerPdfAnswerCropUrl(courseId, pdfId, question.id)}
              alt={`Your answer for ${question.title}`}
              className="mt-2 max-w-full rounded border border-slate-100"
              loading="lazy"
              decoding="async"
              onError={() => setCropFailed(true)}
            />
          )}
        </div>
      ) : null}
      {result === null ? (
        <p className="text-sm text-slate-600">Not graded.</p>
      ) : (
        <>
          {result.status !== "graded" ? (
            <p className="text-sm text-slate-600">{result.status}.</p>
          ) : null}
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

export function LearnerPdfGradesSection({
  courseId,
  pdfId,
}: {
  courseId: string;
  pdfId: number;
}) {
  const [grades, setGrades] = useState<LearnerPdfGrades | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    getLearnerPdfGrades(courseId, pdfId)
      .then((doc) => {
        setGrades(doc);
        setError(null);
      })
      .catch((e) => setError(errorMessage(e, "Could not load grades.")));
  }, [courseId, pdfId]);

  useEffect(() => {
    load();
  }, [load]);

  const onRequestFiled = useCallback(
    (questionId: number, summary: LearnerPdfRegradeRequestSummary) => {
      setGrades((prev) =>
        prev === null
          ? prev
          : {
              ...prev,
              questions: prev.questions.map((q) =>
                q.id === questionId
                  ? {
                      ...q,
                      regrade_requests: [
                        ...(q.regrade_requests ?? []),
                        summary,
                      ],
                    }
                  : q,
              ),
            },
      );
    },
    [],
  );

  return (
    <section
      aria-labelledby="pdf-grades-heading"
      className="rounded-lg border border-slate-200 bg-white p-6"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="pdf-grades-heading" className="text-lg font-semibold">
          Your grades
        </h2>
        {grades?.total != null ? (
          <p className="text-sm text-slate-600">
            {grades.all_graded ? "Score" : "Partial score"}:{" "}
            <span className="font-semibold text-slate-900">{grades.total}</span> /{" "}
            {formatPoints(grades.points_possible)}
            {grades.late_penalty && Number(grades.late_penalty) > 0 ? (
              <span className="text-amber-700">
                {" "}
                — late penalty −{formatPoints(grades.late_penalty)}
                {grades.adjusted_total != null
                  ? `, adjusted ${formatPoints(grades.adjusted_total)}`
                  : ""}
              </span>
            ) : null}
          </p>
        ) : null}
        {grades?.regrade_requests_enabled && grades.regrade_request_deadline ? (
          <p className="w-full text-xs text-slate-600">
            Regrade requests close{" "}
            {formatDateTimeInTimeZone(grades.regrade_request_deadline, grades.time_zone)}
          </p>
        ) : null}
        {grades?.released_at && !grades.regrade_requests_enabled ? (
          <p className="w-full text-xs text-slate-600">
            Regrade requests are closed for this assignment.
          </p>
        ) : null}
      </div>
      {error ? (
        <ErrorState detail={error} onRetry={load} />
      ) : grades === null ? (
        <LoadingState label="Loading grades…" />
      ) : grades.version === null ? (
        <div className="mt-3">
          <EmptyState
            title="No submitted work"
            description="There is no submitted work to show grades for."
          />
        </div>
      ) : grades.questions.length === 0 ? (
        <div className="mt-3">
          <EmptyState
            title="No graded questions"
            description="This assignment has no graded questions yet."
          />
        </div>
      ) : (
        <ol className="mt-4 space-y-6">
          {grades.questions.map((q) => (
            <li key={q.id} className="border-t border-slate-100 pt-4 first:border-0 first:pt-0">
              <PdfGradeQuestionResult
                question={q}
                courseId={courseId}
                pdfId={pdfId}
                requestsEnabled={grades.regrade_requests_enabled}
                onRequestFiled={onRequestFiled}
                timeZone={grades.time_zone}
              />
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
