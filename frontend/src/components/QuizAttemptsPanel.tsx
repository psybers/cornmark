import { useCallback, useEffect, useMemo, useState } from "react";

import {
  ApiError,
  getQuizQuestions,
  getQuizRelease,
  listQuizAttempts,
  releaseQuiz,
  saveQuizAttemptGrade,
  type QuestionsDocument,
  type QuizQuestionNode,
  type QuizReleaseState,
  type QuizStaffAttemptView,
  type QuizStaffGrade,
  type QuizStaffResponse,
} from "../api/client";
import { AnnotationMarkdown } from "./AnnotationMarkdown";
import { EmptyState, ErrorState, LoadingState } from "./states";
import { formatDateTimeInTimeZone } from "../lib/timezone";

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

/** Render one saved response payload for staff review. */
function ResponseValue({
  node,
  response,
}: {
  node: QuizQuestionNode | undefined;
  response: QuizStaffResponse;
}) {
  const payload = response.payload ?? {};
  const unanswered = Object.keys(payload).length === 0 && !response.file;

  if (unanswered) {
    return <p className="text-sm text-slate-500">No answer</p>;
  }

  if (response.file) {
    return (
      <p className="text-sm">
        <a
          href={response.file.url}
          className="text-sky-700 underline"
          download={response.file.filename ?? true}
        >
          {response.file.filename ?? "Download file"}
        </a>
        {response.file.size !== null ? (
          <span className="text-slate-500"> ({response.file.size} bytes)</span>
        ) : null}
      </p>
    );
  }

  switch (node?.question_type) {
    case "short_answer":
    case "essay":
      return typeof payload.text === "string" && payload.text !== "" ? (
        node.question_type === "essay" ? (
          <AnnotationMarkdown text={payload.text} />
        ) : (
          <p className="whitespace-pre-wrap">{payload.text}</p>
        )
      ) : (
        <p className="text-sm text-slate-500">Empty answer</p>
      );
    case "numeric":
      return <p>{String(payload.value ?? "—")}</p>;
    case "true_false":
      return (
        <p>{payload.answer === true ? "True" : payload.answer === false ? "False" : "—"}</p>
      );
    case "multiple_choice":
    case "ordering": {
      const ids = Array.isArray(payload.option_ids) ? (payload.option_ids as number[]) : [];
      const byId = new Map((node?.options ?? []).map((o) => [o.id, o.text]));
      if (ids.length === 0) return <p className="text-sm text-slate-500">No selection</p>;
      if (node?.question_type === "ordering") {
        return (
          <ol className="list-decimal pl-5">
            {ids.map((id) => (
              <li key={id}>{byId.get(id) ?? `#${id}`}</li>
            ))}
          </ol>
        );
      }
      return (
        <ul className="list-disc pl-5">
          {ids.map((id) => (
            <li key={id}>{byId.get(id) ?? `#${id}`}</li>
          ))}
        </ul>
      );
    }
    case "matching": {
      const matches = (payload.matches ?? {}) as Record<string, string>;
      const items = node?.match_items ?? [];
      const byId = new Map(items.map((m) => [m.id, m]));
      const entries = Object.entries(matches);
      if (entries.length === 0) return <p className="text-sm text-slate-500">No matches</p>;
      return (
        <ul className="space-y-1">
          {entries.map(([leftId, right]) => (
            <li key={leftId}>
              {byId.get(Number(leftId))?.left ?? `#${leftId}`} → {right}
            </li>
          ))}
        </ul>
      );
    }
    default:
      return <p className="text-sm text-slate-500">—</p>;
  }
}

function gradeSummary(grade: QuizStaffGrade | undefined): string {
  if (!grade || grade.state === "ungraded") return "Ungraded";
  if (grade.state === "excluded") return "Excluded";
  const src =
    grade.source === "auto" ? "Auto" : grade.source === "manual" ? "Manual" : "";
  const label = src ? `${src}: ` : "";
  return `${label}${grade.points ?? "—"} / ${grade.max_points}`;
}

/** Per-question manual grade editor (score, comment, exclude, CAS). */
function GradeEditor({
  courseId,
  quizId,
  attemptId,
  questionId,
  maxPoints,
  grade,
  onSaved,
}: {
  courseId: string;
  quizId: number;
  attemptId: number;
  questionId: number;
  maxPoints: string | null;
  grade: QuizStaffGrade | undefined;
  onSaved: () => void;
}) {
  const [points, setPoints] = useState(grade?.points ?? "");
  const [comment, setComment] = useState(grade?.comment ?? "");
  const [excluded, setExcluded] = useState(grade?.state === "excluded");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedNote, setSavedNote] = useState(false);
  // Latest known grade revision — updated from each PUT response so
  // rapid successive saves don't send a stale CAS token.
  const [revision, setRevision] = useState(grade?.revision ?? 0);

  const save = async () => {
    setBusy(true);
    setError(null);
    setSavedNote(false);
    try {
      const trimmed = points.trim();
      const currentPoints = grade?.points ?? "";
      const body: Parameters<typeof saveQuizAttemptGrade>[4] = {
        comment,
        excluded,
        expected_revision: revision,
      };
      if (excluded) {
        body.points = null;
      } else if (trimmed !== currentPoints) {
        // Only send points when changed: an unchanged value would flip
        // an auto grade to manual for no reason; omitting the key lets
        // the backend preserve the score on comment-only edits.
        body.points = trimmed === "" ? null : trimmed;
      }
      const saved = await saveQuizAttemptGrade(
        courseId,
        quizId,
        attemptId,
        questionId,
        body,
      );
      setRevision(saved.revision);
      setSavedNote(true);
      onSaved();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        // Stale CAS token — resync from the server so the next save works.
        onSaved();
      }
      setError(errorDetail(e, "Could not save the grade."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-2 space-y-2 rounded border border-slate-200 bg-slate-50 p-3">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <span className="font-medium">Grade:</span>
        <span>{gradeSummary(grade)}</span>
        {grade?.source === "manual" ? (
          <span className="text-xs text-slate-500">(staff override — autosave will not change it)</span>
        ) : null}
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">
          <span className="mb-1 block text-slate-600">
            Points{maxPoints ? ` (max ${maxPoints})` : ""}
          </span>
          <input
            type="text"
            inputMode="decimal"
            value={points}
            disabled={excluded}
            onChange={(e) => setPoints(e.target.value)}
            className="w-24 rounded border border-slate-300 px-2 py-1 disabled:bg-slate-100"
            aria-label={`Points for question ${questionId}`}
          />
        </label>
        <label className="min-w-48 flex-1 text-sm">
          <span className="mb-1 block text-slate-600">Comment</span>
          <input
            type="text"
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            className="w-full rounded border border-slate-300 px-2 py-1"
            aria-label={`Grade comment for question ${questionId}`}
          />
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={excluded}
            onChange={(e) => setExcluded(e.target.checked)}
          />
          Exclude
        </label>
        {excluded ? (
          <span className="w-full text-xs text-slate-500">
            Excluding clears the score; re-including requires re-entering points.
          </span>
        ) : null}
        <button
          type="button"
          disabled={busy}
          onClick={() => void save()}
          className="rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          {busy ? "Saving…" : "Save grade"}
        </button>
      </div>
      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}
      {savedNote ? <p className="text-xs text-green-700">Grade saved.</p> : null}
    </div>
  );
}

function AttemptReview({
  courseId,
  quizId,
  attempt,
  questionsById,
  timeZone,
  onSaved,
}: {
  courseId: string;
  quizId: number;
  attempt: QuizStaffAttemptView;
  questionsById: Map<number, QuizQuestionNode>;
  timeZone: string | null;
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
          {attempt.anon_id ? (
            <span className="ml-2 text-sm text-slate-500">({attempt.anon_id})</span>
          ) : null}
        </span>
        <span className="text-sm text-slate-600">
          {attempt.state === "submitted" ? "Submitted" : "In progress"}
          {attempt.submitted_at
            ? ` · ${formatDateTimeInTimeZone(attempt.submitted_at, timeZone)}`
            : ""}
          {attempt.grade_totals
            ? ` · ${attempt.grade_totals.earned}/${attempt.grade_totals.possible} pts`
            : ""}
          {attempt.grade_totals && !attempt.grade_totals.complete
            ? " (incomplete)"
            : ""}
          {" · "}
          {open ? "Hide responses" : "Review responses"}
        </span>
      </button>
      {open ? (
        <div className="border-t border-slate-200 px-4 py-3">
          {orderedQuestions.length === 0 ? (
            <p className="text-sm text-slate-500">No questions.</p>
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
                    {response ? (
                      <ResponseValue node={q} response={response} />
                    ) : (
                      <p className="text-sm text-slate-500">No answer</p>
                    )}
                    <GradeEditor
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

function ReleaseControl({
  courseId,
  quizId,
  release,
  onChange,
  onReleased,
}: {
  courseId: string;
  quizId: number;
  release: QuizReleaseState | null;
  onChange: (r: QuizReleaseState) => void;
  onReleased?: () => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (release?.released) {
    return (
      <p className="text-sm text-green-800">
        Grades released
        {release.released_at ? ` ${formatDateTimeInTimeZone(release.released_at, null)}` : ""}
        {release.released_by ? ` by ${release.released_by}` : ""} — learners can now see
        their scores. This cannot be undone.
      </p>
    );
  }

  const doRelease = async () => {
    setBusy(true);
    setError(null);
    try {
      onChange(await releaseQuiz(courseId, quizId));
      onReleased?.();
      setConfirming(false);
    } catch (e) {
      setError(errorDetail(e, "Could not release grades."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-2">
      {confirming ? (
        <div className="rounded border border-amber-300 bg-amber-50 p-3 text-sm">
          <p className="mb-2">
            Release all current grades to learners? They will see per-question
            scores and comments. This cannot be undone.
          </p>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => void doRelease()}
              className="rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
            >
              {busy ? "Releasing…" : "Yes, release grades"}
            </button>
            <button
              type="button"
              onClick={() => setConfirming(false)}
              className="rounded border border-slate-300 px-3 py-1.5 text-sm"
            >
              Cancel
            </button>
          </div>
        </div>
      ) : (
        <button
          type="button"
          onClick={() => setConfirming(true)}
          className="rounded border border-sky-700 px-3 py-1.5 text-sm font-medium text-sky-800 hover:bg-sky-50"
        >
          Release grades to learners
        </button>
      )}
      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}
    </div>
  );
}

export function QuizAttemptsPanel({
  courseId,
  quizId,
  timeZone,
  onReleased,
}: {
  courseId: string;
  quizId: number;
  timeZone: string | null;
  onReleased?: () => void;
}) {
  const [attempts, setAttempts] = useState<QuizStaffAttemptView[] | null>(null);
  const [questions, setQuestions] = useState<QuestionsDocument | null>(null);
  const [release, setRelease] = useState<QuizReleaseState | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [att, doc, rel] = await Promise.all([
        listQuizAttempts(courseId, quizId),
        getQuizQuestions(courseId, quizId),
        getQuizRelease(courseId, quizId),
      ]);
      setAttempts(att.attempts);
      setQuestions(doc);
      setRelease(rel);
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
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">Learner attempts</h2>
        {release !== null ? (
          <ReleaseControl
            courseId={courseId}
            quizId={quizId}
            release={release}
            onChange={setRelease}
            onReleased={onReleased}
          />
        ) : null}
      </div>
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
              onSaved={() => void load()}
            />
          ))}
        </ul>
      )}
      {!release?.released ? (
        <p className="text-xs text-slate-500">
          Learners cannot see scores until you release grades.
        </p>
      ) : null}
    </section>
  );
}
