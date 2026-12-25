import type { QuizQuestionNode, QuizStaffResponse } from "../api/client";
import { AnnotationMarkdown } from "./AnnotationMarkdown";
import { InlineLink } from "./InlineLink";

/** Render one saved response payload for staff review. */
export function QuizResponseValue({
  node,
  response,
}: {
  node: QuizQuestionNode | undefined;
  response: QuizStaffResponse;
}) {
  const payload = response.payload ?? {};
  const unanswered = Object.keys(payload).length === 0 && !response.file;

  if (unanswered) {
    return <p className="text-sm text-slate-600">No answer</p>;
  }

  if (response.file) {
    return (
      <p className="text-sm [overflow-wrap:anywhere]">
        <InlineLink
          href={response.file.url}
          download={response.file.filename ?? true}
        >
          {response.file.filename ?? "Download file"}
        </InlineLink>
        {response.file.size !== null ? (
          <span className="text-slate-600"> ({response.file.size} bytes)</span>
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
          <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">{payload.text}</p>
        )
      ) : (
        <p className="text-sm text-slate-600">Empty answer</p>
      );
    case "numeric":
      return <p className="[overflow-wrap:anywhere]">{String(payload.value ?? "—")}</p>;
    case "true_false":
      return (
        <p>{payload.answer === true ? "True" : payload.answer === false ? "False" : "—"}</p>
      );
    case "multiple_choice":
    case "ordering": {
      const ids = Array.isArray(payload.option_ids) ? (payload.option_ids as number[]) : [];
      const byId = new Map((node?.options ?? []).map((o) => [o.id, o.text]));
      if (ids.length === 0) return <p className="text-sm text-slate-600">No selection</p>;
      if (node?.question_type === "ordering") {
        return (
          <ol className="list-decimal pl-5 [overflow-wrap:anywhere]">
            {ids.map((id) => (
              <li key={id}>{byId.get(id) ?? `#${id}`}</li>
            ))}
          </ol>
        );
      }
      return (
        <ul className="list-disc pl-5 [overflow-wrap:anywhere]">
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
      if (entries.length === 0) return <p className="text-sm text-slate-600">No matches</p>;
      return (
        <ul className="space-y-1 [overflow-wrap:anywhere]">
          {entries.map(([leftId, right]) => (
            <li key={leftId}>
              {byId.get(Number(leftId))?.left ?? `#${leftId}`} → {right}
            </li>
          ))}
        </ul>
      );
    }
    default:
      return <p className="text-sm text-slate-600">—</p>;
  }
}
