import type { ReactNode } from "react";

import type {
  LearnerQuizAnswerFeedback,
  LearnerQuizQuestionNode,
  LearnerQuizSavedResponse,
  QuizQuestionNode,
  QuizStaffAnswerFeedback,
  QuizStaffResponse,
} from "../api/client";
import { AnnotationMarkdown } from "./AnnotationMarkdown";
import { QuizResponseValue } from "./QuizResponseValue";

/** Option identifiers are DB ids for staff and ``public_id`` UUIDs for learners. */
type OptionId = string | number;

type AnyAnswerFeedback = QuizStaffAnswerFeedback | LearnerQuizAnswerFeedback;

/** Minimal question shape the mark renderers need across staff/learner docs. */
interface MarkupNode {
  options?: readonly { id: OptionId; text: string }[];
  match_items?: readonly { id: number; left: string }[];
  match_lefts?: readonly { id: number; text: string }[];
}

const STATUS_STYLES: Record<string, string> = {
  correct: "bg-green-100 text-green-800",
  partial: "bg-amber-100 text-amber-800",
  incorrect: "bg-red-100 text-red-800",
  unanswered: "bg-slate-100 text-slate-700",
};

const STATUS_LABELS: Record<string, string> = {
  correct: "Correct",
  partial: "Partially correct",
  incorrect: "Incorrect",
  unanswered: "No answer",
};

function StatusBadge({ status }: { status: string }) {
  return (
    <span
      className={`inline-flex rounded px-2 py-0.5 text-xs font-medium ${
        STATUS_STYLES[status] ?? STATUS_STYLES.unanswered
      }`}
    >
      {STATUS_LABELS[status] ?? status}
    </span>
  );
}

function AnsweredBadge({ answered }: { answered: boolean }) {
  return answered ? null : (
    <span className="text-sm text-slate-600">No answer submitted</span>
  );
}

function optionText(node: MarkupNode | undefined, id: OptionId): string {
  return node?.options?.find((o) => o.id === id)?.text ?? `#${id}`;
}

function matchLeftText(node: MarkupNode | undefined, id: number): string {
  const staffItem = node?.match_items?.find((m) => m.id === id);
  if (staffItem) return staffItem.left;
  return node?.match_lefts?.find((m) => m.id === id)?.text ?? `#${id}`;
}

function ScalarAnswer({
  questionType,
  payload,
  status,
}: {
  questionType: string | null | undefined;
  payload: Record<string, unknown>;
  status: string;
}) {
  const tone =
    status === "correct"
      ? "text-green-800"
      : status === "incorrect"
        ? "text-red-800"
        : status === "partial"
          ? "text-amber-800"
          : "text-slate-700";
  let body: ReactNode = "—";
  if (questionType === "short_answer") {
    body =
      typeof payload.text === "string" && payload.text !== "" ? (
        <span className="whitespace-pre-wrap">{payload.text}</span>
      ) : (
        <span className="text-slate-600">Empty answer</span>
      );
  } else if (questionType === "numeric") {
    body = String(payload.value ?? "—");
  } else if (questionType === "true_false") {
    body = payload.answer === true ? "True" : payload.answer === false ? "False" : "—";
  }
  return <div className={`[overflow-wrap:anywhere] text-sm ${tone}`}>{body}</div>;
}

function MultipleChoiceAnswer({
  marks,
  optionTextFor,
}: {
  marks: readonly { id: OptionId; selected: boolean; correct: boolean }[];
  optionTextFor: (id: OptionId) => string;
}) {
  return (
    <ul className="space-y-1 [overflow-wrap:anywhere]">
      {marks.map((mark) => {
        const selected = mark.selected;
        const correct = mark.correct;
        const className = selected
          ? correct
            ? "border-green-200 bg-green-50 text-green-900"
            : "border-red-200 bg-red-50 text-red-900"
          : correct
            ? "border-amber-200 bg-amber-50 text-amber-900"
            : "border-slate-200 text-slate-700";
        const icon = selected ? (correct ? "✓" : "✗") : correct ? "!" : "";
        const description = selected
          ? correct
            ? "selected correct option"
            : "selected incorrect option"
          : correct
            ? "correct option not selected"
            : "incorrect option not selected";
        return (
          <li
            key={String(mark.id)}
            className={`flex items-center gap-2 rounded border px-2 py-1 text-sm ${className}`}
          >
            <span aria-hidden="true" className="w-4 shrink-0 text-center font-bold">
              {icon}
            </span>
            <span className="min-w-0">{optionTextFor(mark.id)}</span>
            <span className="sr-only">{description}</span>
          </li>
        );
      })}
    </ul>
  );
}

function OrderingAnswer({
  submittedIds,
  correctIds,
  optionTextFor,
  showCorrectOrder,
}: {
  submittedIds: readonly OptionId[];
  correctIds: readonly OptionId[];
  optionTextFor: (id: OptionId) => string;
  showCorrectOrder: boolean;
}) {
  return (
    <div className="space-y-2 [overflow-wrap:anywhere]">
      <ol className="space-y-1">
        {submittedIds.map((id, index) => {
          const isCorrect = correctIds[index] === id;
          const correctPosition = correctIds.indexOf(id) + 1;
          return (
            <li
              key={`${String(id)}-${index}`}
              className={`flex items-center gap-2 rounded border px-2 py-1 text-sm ${
                isCorrect
                  ? "border-green-200 bg-green-50 text-green-900"
                  : "border-red-200 bg-red-50 text-red-900"
              }`}
            >
              <span aria-hidden="true" className="w-4 shrink-0 text-center font-bold">
                {isCorrect ? "✓" : "✗"}
              </span>
              <span className="min-w-0">
                {index + 1}. {optionTextFor(id)}
              </span>
              <span className="sr-only">
                {isCorrect ? (
                  "correct position"
                ) : correctPosition > 0 ? (
                  `incorrect position; correct position ${correctPosition}`
                ) : (
                  "incorrect position"
                )}
              </span>
            </li>
          );
        })}
      </ol>
      {showCorrectOrder ? (
        <div className="text-sm">
          <p className="font-medium text-slate-700">Correct order</p>
          <ol className="list-decimal pl-5">
            {correctIds.map((id) => (
              <li key={String(id)}>{optionTextFor(id)}</li>
            ))}
          </ol>
        </div>
      ) : null}
    </div>
  );
}

function MatchingAnswer({
  pairs,
  matchLeftTextFor,
}: {
  pairs: readonly {
    left_id: number;
    submitted_right: string | null;
    correct_right: string;
    correct: boolean;
  }[];
  matchLeftTextFor: (id: number) => string;
}) {
  return (
    <ul className="space-y-1 [overflow-wrap:anywhere]">
      {pairs.map((pair) => (
        <li
          key={pair.left_id}
          className={`rounded border px-2 py-1 text-sm ${
            pair.correct
              ? "border-green-200 bg-green-50 text-green-900"
              : "border-red-200 bg-red-50 text-red-900"
          }`}
        >
          <span aria-hidden="true" className="mr-2 font-bold">
            {pair.correct ? "✓" : "✗"}
          </span>
          {matchLeftTextFor(pair.left_id)} → {pair.submitted_right ?? "No match"}
          {!pair.correct ? (
            <span className="ml-2 text-xs">Correct: {pair.correct_right}</span>
          ) : null}
          <span className="sr-only">
            {pair.correct ? "correct match" : `incorrect match; correct answer ${pair.correct_right}`}
          </span>
        </li>
      ))}
    </ul>
  );
}

/** Per-type right/wrong rendering of the submitted answer itself. */
function MarkedAnswerBody({
  feedback,
  node,
  payload,
  showCorrectOrder,
}: {
  feedback: AnyAnswerFeedback;
  node: MarkupNode | undefined;
  payload: Record<string, unknown>;
  showCorrectOrder: boolean;
}) {
  const textFor = (id: OptionId) => optionText(node, id);
  const leftFor = (id: number) => matchLeftText(node, id);
  switch (feedback.question_type) {
    case "multiple_choice":
      return <MultipleChoiceAnswer marks={feedback.details.options} optionTextFor={textFor} />;
    case "ordering":
      return (
        <OrderingAnswer
          submittedIds={feedback.details.submitted_ids}
          correctIds={feedback.details.correct_ids}
          optionTextFor={textFor}
          showCorrectOrder={showCorrectOrder}
        />
      );
    case "matching":
      return <MatchingAnswer pairs={feedback.details.pairs} matchLeftTextFor={leftFor} />;
    default:
      return (
        <ScalarAnswer
          questionType={feedback.question_type}
          payload={payload}
          status={feedback.status}
        />
      );
  }
}

/** Render a staff response with server-computed auto-grading marks. */
export function QuizAutoGradedResponse({
  node,
  response,
  feedback,
  showExpectedAnswer = true,
}: {
  node: QuizQuestionNode | undefined;
  response: QuizStaffResponse | undefined;
  feedback: QuizStaffAnswerFeedback | undefined;
  /** Set false when the surrounding view already renders the answer key. */
  showExpectedAnswer?: boolean;
}) {
  if (!feedback || feedback.question_type !== node?.question_type) {
    return response ? (
      <QuizResponseValue node={node} response={response} />
    ) : (
      <p className="text-sm text-slate-600">No answer</p>
    );
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge status={feedback.status} />
        <AnsweredBadge answered={feedback.answered} />
      </div>
      {feedback.answered ? (
        <MarkedAnswerBody
          feedback={feedback}
          node={node}
          payload={response?.payload ?? {}}
          showCorrectOrder
        />
      ) : null}
      {showExpectedAnswer ? <ExpectedAnswer node={node} feedback={feedback} /> : null}
    </div>
  );
}

/**
 * Render a learner's own answer with post-release right/wrong marks.
 * The answer key itself is rendered separately by ``QuizCorrectAnswer``.
 */
export function QuizLearnerAutoGradedResponse({
  node,
  titleId,
  saved,
  feedback,
}: {
  node: LearnerQuizQuestionNode;
  titleId: string;
  saved: LearnerQuizSavedResponse | undefined;
  feedback: LearnerQuizAnswerFeedback;
}) {
  const bodyId = node.body ? `${titleId}-body` : undefined;
  const answerLabelId = `${titleId}-graded-answer-label`;
  return (
    <div className="space-y-2">
      {node.body ? (
        <div id={bodyId}>
          <AnnotationMarkdown text={node.body} />
        </div>
      ) : null}
      <div
        role="group"
        aria-labelledby={`${titleId} ${answerLabelId}`}
        aria-describedby={bodyId}
        className="space-y-2"
      >
        <span id={answerLabelId} className="sr-only">
          Graded answer
        </span>
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge status={feedback.status} />
          <AnsweredBadge answered={feedback.answered} />
        </div>
        {feedback.answered ? (
          <MarkedAnswerBody
            feedback={feedback}
            node={node}
            payload={saved?.payload ?? {}}
            showCorrectOrder={false}
          />
        ) : null}
      </div>
    </div>
  );
}

function ExpectedAnswer({
  node,
  feedback,
}: {
  node: QuizQuestionNode | undefined;
  feedback: QuizStaffAnswerFeedback;
}) {
  let body: ReactNode;
  switch (feedback.question_type) {
    case "short_answer": {
      const accepted = feedback.details.accepted;
      if (accepted.length === 0) return null;
      if (feedback.details.regex_enabled) {
        body = (
          <div className="space-y-1">
            <p>Matching patterns:</p>
            <ul className="list-disc space-y-0.5 pl-5">
              {accepted.map((pattern, index) => (
                <li key={`${pattern}-${index}`}>
                  <code>{pattern}</code>
                </li>
              ))}
            </ul>
          </div>
        );
      } else {
        body = <p>Accepted answers: {accepted.join(", ")}</p>;
      }
      break;
    }
    case "numeric":
      body = (
        <p>
          {feedback.details.value}
          {feedback.details.tolerance !== null &&
          Number(feedback.details.tolerance) !== 0
            ? ` (±${feedback.details.tolerance})`
            : ""}
        </p>
      );
      break;
    case "true_false":
      body = <p>{feedback.details.answer ? "True" : "False"}</p>;
      break;
    case "multiple_choice": {
      const correct = feedback.details.options.filter((o) => o.correct);
      body = (
        <p>{correct.map((o) => optionText(node, o.id)).join("; ") || "—"}</p>
      );
      break;
    }
    case "ordering":
      body = (
        <ol className="list-decimal pl-5">
          {feedback.details.correct_ids.map((id) => (
            <li key={String(id)}>{optionText(node, id)}</li>
          ))}
        </ol>
      );
      break;
    case "matching":
      body = (
        <ul className="space-y-1">
          {feedback.details.pairs.map((pair) => (
            <li key={pair.left_id}>
              {matchLeftText(node, pair.left_id)} → {pair.correct_right}
            </li>
          ))}
        </ul>
      );
      break;
    default:
      return null;
  }
  return (
    <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-700 [overflow-wrap:anywhere]">
      <p className="font-medium">Correct answer</p>
      <div className="mt-1">{body}</div>
    </div>
  );
}
