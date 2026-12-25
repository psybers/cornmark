import type { ReactNode } from "react";

import type {
  LearnerQuizQuestionNode,
  QuizCorrectAnswerDocument,
  QuizQuestionNode,
} from "../api/client";

type AnswerOption = { id: string; text: string };
type AnswerMatchLeft = { id: number; text: string };

function AnswerFrame({ children }: { children: ReactNode }) {
  return (
    <div className="mt-2 rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-950 [overflow-wrap:anywhere]">
      <p className="font-medium">Correct answer</p>
      <div className="mt-1">{children}</div>
    </div>
  );
}

function CorrectAnswerBody({
  answer,
  options,
  matchLefts,
}: {
  answer: QuizCorrectAnswerDocument;
  options: AnswerOption[];
  matchLefts: AnswerMatchLeft[];
}): ReactNode {
  switch (answer.question_type) {
    case "short_answer": {
      if (answer.accepted.length === 0) return null;
      if (answer.regex_enabled) {
        return (
          <div className="space-y-1">
            <p>Matching patterns:</p>
            <ul className="list-disc space-y-0.5 pl-5">
              {answer.accepted.map((pattern, index) => (
                <li key={`${pattern}-${index}`}>
                  <code>{pattern}</code>
                </li>
              ))}
            </ul>
          </div>
        );
      }
      return <p>Accepted answers: {answer.accepted.join(", ")}</p>;
    }
    case "numeric":
      return (
        <p>
          {answer.value}
          {answer.tolerance !== null ? ` (±${answer.tolerance})` : ""}
        </p>
      );
    case "true_false":
      return <p>{answer.answer ? "True" : "False"}</p>;
    case "multiple_choice": {
      const byId = new Map(options.map((o) => [o.id, o.text]));
      return (
        <p>
          {answer.option_ids
            .map((id) => byId.get(id) ?? "Unknown option")
            .join("; ")}
        </p>
      );
    }
    case "ordering": {
      const byId = new Map(options.map((o) => [o.id, o.text]));
      return (
        <ol className="list-decimal pl-5">
          {answer.option_ids.map((id) => (
            <li key={id}>{byId.get(id) ?? "Unknown option"}</li>
          ))}
        </ol>
      );
    }
    case "matching":
      return (
        <ul className="space-y-1">
          {matchLefts.map((left) => {
            const leftId = String(left.id);
            const right = answer.matches[leftId];
            if (right === undefined) return null;
            return (
              <li key={leftId}>
                {left.text} → {right}
              </li>
            );
          })}
        </ul>
      );
    default:
      return null;
  }
}

function CorrectAnswerView({
  answer,
  options,
  matchLefts,
}: {
  answer: QuizCorrectAnswerDocument;
  options: AnswerOption[];
  matchLefts: AnswerMatchLeft[];
}) {
  const body = CorrectAnswerBody({ answer, options, matchLefts });
  return body ? <AnswerFrame>{body}</AnswerFrame> : null;
}

export function QuizCorrectAnswer({
  node,
  answer,
}: {
  node: LearnerQuizQuestionNode;
  answer: QuizCorrectAnswerDocument | undefined;
}) {
  if (!answer || answer.question_type !== node.question_type) return null;
  return (
    <CorrectAnswerView
      answer={answer}
      options={node.options}
      matchLefts={node.match_lefts}
    />
  );
}

export function QuizStaffCorrectAnswer({
  question,
  answer,
}: {
  question: QuizQuestionNode;
  answer: QuizCorrectAnswerDocument | null | undefined;
}) {
  if (!answer || answer.question_type !== question.question_type) return null;
  return (
    <CorrectAnswerView
      answer={answer}
      options={question.options.map((o) => ({
        id: o.public_id,
        text: o.text,
      }))}
      matchLefts={question.match_items.map((m) => ({
        id: m.id,
        text: m.left,
      }))}
    />
  );
}
