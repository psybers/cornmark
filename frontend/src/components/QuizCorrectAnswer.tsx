import type { ReactNode } from "react";

import type {
  LearnerQuizCorrectAnswer,
  LearnerQuizQuestionNode,
} from "../api/client";

function AnswerFrame({ children }: { children: ReactNode }) {
  return (
    <div className="mt-2 rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-950">
      <p className="font-medium">Correct answer</p>
      <div className="mt-1">{children}</div>
    </div>
  );
}

export function QuizCorrectAnswer({
  node,
  answer,
}: {
  node: LearnerQuizQuestionNode;
  answer: LearnerQuizCorrectAnswer | undefined;
}) {
  if (!answer || answer.question_type !== node.question_type) return null;

  let body: ReactNode;
  switch (answer.question_type) {
    case "short_answer": {
      if (answer.accepted.length === 0 && !answer.regex) return null;
      body = (
        <div className="space-y-1">
          {answer.accepted.length > 0 ? (
            <p>Accepted answers: {answer.accepted.join(", ")}</p>
          ) : null}
          {answer.regex ? (
            <p>
              Any answer matching <code>{answer.regex}</code>
            </p>
          ) : null}
        </div>
      );
      break;
    }
    case "numeric":
      body = (
        <p>
          {answer.value}
          {answer.tolerance !== null ? ` (±${answer.tolerance})` : ""}
        </p>
      );
      break;
    case "true_false":
      body = <p>{answer.answer ? "True" : "False"}</p>;
      break;
    case "multiple_choice": {
      const byId = new Map(node.options.map((o) => [o.id, o.text]));
      body = (
        <p>
          {answer.option_ids
            .map((id) => byId.get(id) ?? "Unknown option")
            .join("; ")}
        </p>
      );
      break;
    }
    case "ordering": {
      const byId = new Map(node.options.map((o) => [o.id, o.text]));
      body = (
        <ol className="list-decimal pl-5">
          {answer.option_ids.map((id) => (
            <li key={id}>{byId.get(id) ?? "Unknown option"}</li>
          ))}
        </ol>
      );
      break;
    }
    case "matching": {
      body = (
        <ul className="space-y-1">
          {node.match_lefts.map((left) => {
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
      break;
    }
    default:
      return null;
  }

  return <AnswerFrame>{body}</AnswerFrame>;
}
