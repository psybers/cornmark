import type { ReactNode } from "react";

import type {
  QuizQuestionNode,
  QuizStaffAnswerFeedback,
  QuizStaffResponse,
} from "../api/client";
import { QuizResponseValue } from "./QuizResponseValue";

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

function optionText(node: QuizQuestionNode | undefined, id: number): string {
  return node?.options.find((o) => o.id === id)?.text ?? `#${id}`;
}

function matchLeftText(node: QuizQuestionNode | undefined, id: number): string {
  return node?.match_items.find((m) => m.id === id)?.left ?? `#${id}`;
}

function ScalarAnswer({
  node,
  response,
  status,
}: {
  node: QuizQuestionNode | undefined;
  response: QuizStaffResponse | undefined;
  status: string;
}) {
  const payload = response?.payload ?? {};
  const tone =
    status === "correct"
      ? "text-green-800"
      : status === "incorrect"
        ? "text-red-800"
        : status === "partial"
          ? "text-amber-800"
          : "text-slate-700";
  let body: ReactNode = "—";
  if (node?.question_type === "short_answer") {
    body =
      typeof payload.text === "string" && payload.text !== "" ? (
        <span className="whitespace-pre-wrap">{payload.text}</span>
      ) : (
        <span className="text-slate-500">Empty answer</span>
      );
  } else if (node?.question_type === "numeric") {
    body = String(payload.value ?? "—");
  } else if (node?.question_type === "true_false") {
    body = payload.answer === true ? "True" : payload.answer === false ? "False" : "—";
  }
  return <div className={`text-sm ${tone}`}>{body}</div>;
}

function MultipleChoiceAnswer({
  node,
  feedback,
}: {
  node: QuizQuestionNode | undefined;
  feedback: Extract<QuizStaffAnswerFeedback, { question_type: "multiple_choice" }>;
}) {
  return (
    <ul className="space-y-1">
      {feedback.details.options.map((mark) => {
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
            key={mark.id}
            className={`flex items-center gap-2 rounded border px-2 py-1 text-sm ${className}`}
          >
            <span aria-hidden="true" className="w-4 text-center font-bold">
              {icon}
            </span>
            <span>{optionText(node, mark.id)}</span>
            <span className="sr-only">{description}</span>
          </li>
        );
      })}
    </ul>
  );
}

function OrderingAnswer({
  node,
  feedback,
}: {
  node: QuizQuestionNode | undefined;
  feedback: Extract<QuizStaffAnswerFeedback, { question_type: "ordering" }>;
}) {
  const { submitted_ids: submitted, correct_ids: correct } = feedback.details;
  return (
    <div className="space-y-2">
      <ol className="space-y-1">
        {submitted.map((id, index) => {
          const isCorrect = correct[index] === id;
          const correctPosition = correct.indexOf(id) + 1;
          return (
            <li
              key={`${id}-${index}`}
              className={`flex items-center gap-2 rounded border px-2 py-1 text-sm ${
                isCorrect
                  ? "border-green-200 bg-green-50 text-green-900"
                  : "border-red-200 bg-red-50 text-red-900"
              }`}
            >
              <span aria-hidden="true" className="w-4 text-center font-bold">
                {isCorrect ? "✓" : "✗"}
              </span>
              <span>
                {index + 1}. {optionText(node, id)}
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
      <div className="text-sm">
        <p className="font-medium text-slate-700">Correct order</p>
        <ol className="list-decimal pl-5">
          {correct.map((id) => (
            <li key={id}>{optionText(node, id)}</li>
          ))}
        </ol>
      </div>
    </div>
  );
}

function MatchingAnswer({
  node,
  feedback,
}: {
  node: QuizQuestionNode | undefined;
  feedback: Extract<QuizStaffAnswerFeedback, { question_type: "matching" }>;
}) {
  return (
    <ul className="space-y-1">
      {feedback.details.pairs.map((pair) => (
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
          {matchLeftText(node, pair.left_id)} → {pair.submitted_right ?? "No match"}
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
      const regex = feedback.details.regex;
      if (accepted.length === 0 && !regex) return null;
      body = (
        <div className="space-y-1">
          {accepted.length > 0 ? <p>Accepted answers: {accepted.join(", ")}</p> : null}
          {regex ? (
            <p>
              Any answer matching <code>{regex}</code>
            </p>
          ) : null}
        </div>
      );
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
            <li key={id}>{optionText(node, id)}</li>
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
    <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-700">
      <p className="font-medium">Correct answer</p>
      <div className="mt-1">{body}</div>
    </div>
  );
}

/** Render a staff response with server-computed auto-grading marks. */
export function QuizAutoGradedResponse({
  node,
  response,
  feedback,
}: {
  node: QuizQuestionNode | undefined;
  response: QuizStaffResponse | undefined;
  feedback: QuizStaffAnswerFeedback | undefined;
}) {
  if (!feedback || feedback.question_type !== node?.question_type) {
    return response ? (
      <QuizResponseValue node={node} response={response} />
    ) : (
      <p className="text-sm text-slate-500">No answer</p>
    );
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge status={feedback.status} />
        {!feedback.answered ? (
          <span className="text-sm text-slate-500">No answer submitted</span>
        ) : null}
      </div>
      {feedback.answered ? (
        feedback.question_type === "multiple_choice" ? (
          <MultipleChoiceAnswer node={node} feedback={feedback} />
        ) : feedback.question_type === "ordering" ? (
          <OrderingAnswer node={node} feedback={feedback} />
        ) : feedback.question_type === "matching" ? (
          <MatchingAnswer node={node} feedback={feedback} />
        ) : (
          <ScalarAnswer node={node} response={response} status={feedback.status} />
        )
      ) : null}
      <ExpectedAnswer node={node} feedback={feedback} />
    </div>
  );
}
