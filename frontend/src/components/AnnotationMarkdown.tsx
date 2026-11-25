import ReactMarkdown from "react-markdown";

/** Render an annotation body as Markdown with compact list styling. */
export function AnnotationMarkdown({ text }: { text: string }) {
  return (
    <div className="annotation-body">
      <ReactMarkdown>{text}</ReactMarkdown>
    </div>
  );
}
