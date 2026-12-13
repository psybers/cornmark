import { useCallback, useEffect, useMemo, useState } from "react";

import {
  ApiError,
  getQuizQuestions,
  grantQuizAttemptExtraTime,
  listQuizAttempts,
  type QuestionsDocument,
  type QuizQuestionNode,
  type QuizStaffAttemptView,
} from "../api/client";
import { QuizAutoGradedResponse } from "./QuizAutoGradedResponse";
import { QuizGradeEditor } from "./QuizGradeEditor";
import { AnnotationMarkdown } from "./AnnotationMarkdown";
import { EmptyState, ErrorState, InlineError, LoadingState } from "./states";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { formatPoints, formatScoreOutOf } from "../lib/points";

function errorDetail(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    const fieldErrors = e.fieldErrors
      ? Object.entries(e.fieldErrors)
          .map(([field, msgs]) => `${field}: ${msgs.join(" ")}`)
          .join("; ")
      : "";
    return fieldErrors ? `${e.message} (${fieldErrors})` : e.message;
  }
  return e instanceof Error ? e.message : fallback;
}

function ExtraTimeControl({
  courseId,
  quizId,
  attempt,
  timeZone,
  onSaved,
}: {
  courseId: string;
  quizId: number;
  attempt: QuizStaffAttemptView;
  timeZone: string | null;
  onSaved: () => void;
}) {
  const [minutes, setMinutes] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const grant = async () => {
    const n = Number(minutes);
    if (!Number.isInteger(n) || n === 0 || Math.abs(n) > 10_080) {
      setError("Enter a nonzero whole number of minutes up to 10080.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await grantQuizAttemptExtraTime(courseId, quizId, attempt.id, n);
      setMinutes("");
      onSaved();
    } catch (e) {
      setError(errorDetail(e, "Could not adjust extra time."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 px-4 py-2 text-sm">
      <span className="text-slate-600">
        Extra time: {(attempt.extra_time_minutes ?? 0) > 0
          ? `${attempt.extra_time_minutes} min granted`
          : "none granted"}
        {attempt.auto_submit_at
          ? ` · auto-submit ${formatDateTimeInTimeZone(attempt.auto_submit_at, timeZone)}`
          : ""}
      </span>
      <input
        type="number"
        step={1}
        value={minutes}
        onChange={(e) => setMinutes(e.target.value)}
        placeholder="±min"
        aria-label={`Extra minutes for attempt ${attempt.id}`}
        className="w-20 rounded border border-slate-300 px-2 py-1 text-sm"
      />
      <button
        type="button"
        onClick={() => void grant()}
        disabled={busy}
        className="rounded bg-sky-700 px-3 py-1 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
      >
        {busy ? "Saving…" : Number(minutes) < 0 ? "Revoke" : "Grant extra time"}
      </button>
      {error ? (
        <InlineError size="xs">{error}</InlineError>
      ) : null}
    </div>
  );
}

function AttemptReview({
  courseId,
  quizId,
  attempt,
  questionsById,
  timeZone,
  timed,
  onSaved,
}: {
  courseId: string;
  quizId: number;
  attempt: QuizStaffAttemptView;
  questionsById: Map<number, QuizQuestionNode>;
  timeZone: string | null;
  timed: boolean;
  onSaved: () => void;
}) {
  const [open, setOpen] = useState(false);
  const responseByQuestion = useMemo(
    () => new Map(attempt.responses.map((r) => [r.question_id, r])),
    [attempt.responses],
  );
  // The question document is already depth-first in authored order;
  // `position` is sibling-scoped, so re-sorting would scramble nested
  // quizzes. Preserve document order and show leaves only.
  const orderedQuestions = useMemo(
    () => [...questionsById.values()].filter((q) => q.kind === "leaf"),
    [questionsById],
  );

  return (
    <li className="rounded-lg border border-slate-200 bg-white">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex w-full flex-wrap items-center justify-between gap-2 px-4 py-3 text-left"
      >
        <span>
          <span className="font-medium">
            {attempt.student_name || `Learner #${attempt.enrollment_id}`}
          </span>
        </span>
        <span className="text-sm text-slate-600">
          {attempt.state === "submitted" ? "Submitted" : "In progress"}
          {attempt.submitted_at
            ? ` · ${formatDateTimeInTimeZone(attempt.submitted_at, timeZone)}`
            : ""}
          {attempt.grade_totals
            ? ` · ${formatScoreOutOf(attempt.grade_totals.earned, attempt.grade_totals.possible)}`
            : ""}
          {attempt.grade_totals?.late_penalty &&
          Number(attempt.grade_totals.late_penalty) > 0
            ? ` · late −${formatPoints(attempt.grade_totals.late_penalty)}` +
              (attempt.grade_totals.adjusted
                ? ` → ${formatPoints(attempt.grade_totals.adjusted)}`
                : "")
            : ""}
          {attempt.grade_totals && !attempt.grade_totals.complete
            ? " (incomplete)"
            : ""}
          {" · "}
          {open ? "Hide responses" : "Review responses"}
        </span>
      </button>
      {timed ? (
        <ExtraTimeControl
          courseId={courseId}
          quizId={quizId}
          attempt={attempt}
          timeZone={timeZone}
          onSaved={onSaved}
        />
      ) : null}
      {open ? (
        <div className="border-t border-slate-200 px-4 py-3">
          {orderedQuestions.length === 0 ? (
            <p className="text-sm text-slate-600">No questions.</p>
          ) : (
            <ol className="space-y-4">
              {orderedQuestions.map((q) => {
                const response = responseByQuestion.get(q.id);
                return (
                  <li key={q.id} className="space-y-1">
                    <p className="text-sm font-medium">{q.title}</p>
                    {q.body ? (
                      <div className="text-sm text-slate-600">
                        <AnnotationMarkdown text={q.body} />
                      </div>
                    ) : null}
                    <QuizAutoGradedResponse
                      node={q}
                      response={response}
                      feedback={attempt.answer_feedback?.[String(q.id)]}
                    />
                    <QuizGradeEditor
                      key={`${attempt.id}:${q.id}:${attempt.grades[String(q.id)]?.revision ?? 0}`}
                      courseId={courseId}
                      quizId={quizId}
                      attemptId={attempt.id}
                      questionId={q.id}
                      maxPoints={q.points}
                      grade={attempt.grades[String(q.id)]}
                      onSaved={onSaved}
                    />
                  </li>
                );
              })}
            </ol>
          )}
        </div>
      ) : null}
    </li>
  );
}

export function QuizAttemptsPanel({
  courseId,
  quizId,
  timeZone,
  timeLimitMinutes,
}: {
  courseId: string;
  quizId: number;
  timeZone: string | null;
  timeLimitMinutes?: number | null;
}) {
  const [attempts, setAttempts] = useState<QuizStaffAttemptView[] | null>(null);
  const [questions, setQuestions] = useState<QuestionsDocument | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [att, doc] = await Promise.all([
        listQuizAttempts(courseId, quizId),
        getQuizQuestions(courseId, quizId),
      ]);
      setAttempts(att.attempts);
      setQuestions(doc);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load attempts."));
    }
  }, [courseId, quizId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const questionsById = useMemo(() => {
    const map = new Map<number, QuizQuestionNode>();
    for (const q of questions?.questions ?? []) map.set(q.id, q);
    return map;
  }, [questions]);

  return (
    <section className="space-y-3" aria-label="Quiz attempts">
      <h2 className="text-lg font-semibold">Learner attempts</h2>
      {error ? (
        <ErrorState detail={error} onRetry={() => void load()} />
      ) : attempts === null || questions === null ? (
        <LoadingState label="Loading attempts…" />
      ) : attempts.length === 0 ? (
        <EmptyState
          title="No attempts yet"
          description="Learner attempts will appear here once students start the quiz."
        />
      ) : (
        <ul className="space-y-3">
          {attempts.map((a) => (
            <AttemptReview
              key={a.id}
              courseId={courseId}
              quizId={quizId}
              attempt={a}
              questionsById={questionsById}
              timeZone={timeZone}
              timed={timeLimitMinutes != null}
              onSaved={() => void load()}
            />
          ))}
        </ul>
      )}
      <p className="text-xs text-slate-600">
        For question-by-question grading with same-answer groups, use the
        Grading section. Learners cannot see scores until grades are released
        on the Review &amp; export page.
      </p>
    </section>
  );
}
