import { useCallback, useEffect, useMemo, useState } from "react";

import {
  ApiError,
  getQuizQuestions,
  listQuizAttempts,
  type QuestionsDocument,
  type QuizQuestionNode,
  type QuizStaffAttemptView,
  type QuizStaffResponse,
} from "../api/client";
import { AnnotationMarkdown } from "./AnnotationMarkdown";
import { EmptyState, ErrorState, LoadingState } from "./states";
import { formatDateTimeInTimeZone } from "../lib/timezone";

function errorDetail(e: unknown, fallback: string): string {
  if (e instanceof ApiError) return e.message;
  return e instanceof Error ? e.message : fallback;
}

/** Render one saved response payload for staff review (no scores). */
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

function AttemptReview({
  attempt,
  questionsById,
  timeZone,
}: {
  attempt: QuizStaffAttemptView;
  questionsById: Map<number, QuizQuestionNode>;
  timeZone: string | null;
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
              {orderedQuestions
                .map((q) => {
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
}: {
  courseId: string;
  quizId: number;
  timeZone: string | null;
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
              attempt={a}
              questionsById={questionsById}
              timeZone={timeZone}
            />
          ))}
        </ul>
      )}
      <p className="text-xs text-slate-500">
        Scores are hidden until grades are released (Phase 28).
      </p>
    </section>
  );
}
